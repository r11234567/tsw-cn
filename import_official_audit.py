"""Import TSW7 official-ZH audit ZIP into official_fixes.json (incremental whitelist) and audit_retranslate_clean.json.

Guarantees:
1) Slot path normalization: inserts '/zh/' before the .locres filename so keys match dlc_catalog & resolve_fixes().
2) Incremental merge into official_fixes.json: preserves all existing manual entries; skips conflicting (slot, key).
3) Pre-validation: checks non-empty, changed text, TOKEN.findall(en) == TOKEN.findall(new), and computes native_hash(en).
4) Longest-match-first & English-conditioned whitelist rules (prevents '牵引手柄手柄' and 'Service {Service}' mis-fixes).
5) Strict mutual exclusion: keys in audit_retranslate_clean.json (or overhaul_paks) are never written to official_fixes.json.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

from tools.locres import native_hash
from tools.text_ops import TOKEN, is_translatable, check_hard_p1_issues

ROOT = Path(__file__).resolve().parent

# Each rule: (audit_find_value, [(zh_old, zh_new), ...] longest-first, en_regex_or_None, reason)
WHITELIST_RULES: list[tuple[str, list[tuple[str, str]], re.Pattern | None, str]] = [
    ('集电弓', [('集电弓', '受电弓')], None, '大陆标准术语应为受电弓'),
    ('轻型机车', [('轻型机车', '单机')], None, 'Light Loco 误译为轻型机车'),
    ('高架电缆', [('高架电缆', '接触网')], None, '铁路专业术语应为接触网'),
    ('哈宾斯', [('哈宾斯', 'Habbiins')], None, 'UIC 货车代号不应音译'),
    ('维克创', [('维克创', 'Vectron')], None, '机车品牌名不应强行音译'),
    ('空挡滑行', [('空挡滑行', '惰行')], None, '铁路专业术语 Coasting 为惰行'),
    ('右操作杆', [('右操作杆', '右摇杆')], None, '统一手柄术语为右摇杆'),
    ('列车员', [('列车员', '列车长')], re.compile(r'\bGuard\b', re.I), 'Guard 在铁路语境下指列车长'),
    ('节流阀', [('节流阀手柄', '牵引手柄'), ('节流阀', '牵引手柄')], re.compile(r'\bThrottle\b', re.I), 'Throttle 应译为牵引手柄，勿译节流阀'),
    ('已使用', [('已使用', '已施加')], re.compile(r'\bApplied\b', re.I), '制动状态 Applied 应译为已施加'),
    ('应用', [('应用', '施加')], re.compile(r'\bAppl(?:y|ied|ication)\b', re.I), '铁路制动术语 Apply 应译为施加'),
]


def to_zh_slot(slot: str) -> str:
    """Ensure canonical audit slot path includes '/zh/' before the .locres filename."""
    s = (slot or '').replace('\\', '/').strip()
    if not s or '/zh/' in s or not s.endswith('.locres'):
        return s
    parent, _, fname = s.rpartition('/')
    return f'{parent}/zh/{fname}' if parent else f'zh/{fname}'


def _apply_ordered_replacements(zh: str, pairs: list[tuple[str, str]]) -> str:
    """Apply replacements longest-match-first in a single pass so shorter rules never double-expand."""
    ordered = sorted(pairs, key=lambda p: len(p[0]), reverse=True)
    pat = re.compile('|'.join(re.escape(old) for old, _ in ordered))
    lut = dict(ordered)
    return pat.sub(lambda m: lut[m.group(0)], zh)


def import_audit_zip(
    audit_zip: Path,
    fixes_path: Path = ROOT / 'data/official_fixes.json',
    retranslate_out: Path = ROOT / 'data/audit_retranslate_clean.json',
    *,
    dry_run: bool = False,
) -> dict:
    with ZipFile(audit_zip) as zf:
        scorecard = list(csv.DictReader(io.TextIOWrapper(zf.open('00_dlc_scorecard.csv'), encoding='utf-8-sig')))
        raw_retranslate = json.loads(zf.read('02_retranslate_keys.json').decode('utf-8'))

        # 1) Determine full-overhaul DLCs & clean retranslate keys
        overhaul_paks = sorted({r['dlc_pak'].strip() for r in scorecard if r.get('recommend_action') == 'overhaul_full'})
        overhaul_set = set(overhaul_paks)

        clean_ret_keys: list[dict] = []
        retranslate_slot_keys: set[tuple[str, str]] = set()
        objective_placeholder_fixes: list[tuple[str, str, str, str, str]] = []
        skipped_placeholder = 0
        skipped_k_false = 0
        for pak, items in sorted(raw_retranslate.items()):
            if pak in overhaul_set:
                continue
            for it in items:
                en = str(it.get('en', ''))
                zh_old = str(it.get('zh', ''))
                reason = str(it.get('reason', '')).strip()
                zh_slot = to_zh_slot(str(it.get('slot', '')))
                loc_key = str(it.get('loc_key', '')).strip()
                if not is_translatable(en):
                    en_toks = TOKEN.findall(en)
                    if zh_old.strip() and en_toks and en_toks != TOKEN.findall(zh_old) and zh_slot and loc_key:
                        objective_placeholder_fixes.append((pak, zh_slot, loc_key, en, zh_old))
                        continue
                    skipped_placeholder += 1
                    continue
                if reason == 'K (替换片段校验未通过)':
                    skipped_k_false += 1
                    continue
                if not zh_slot or not loc_key:
                    continue
                retranslate_slot_keys.add((zh_slot, loc_key))
                clean_ret_keys.append({
                    'pak': pak,
                    'slot': zh_slot,
                    'loc_key': loc_key,
                    'en': en,
                    'zh': str(it.get('zh', '')),
                    'reason': reason,
                    'stage': str(it.get('stage', '')),
                })

        # 2) Load existing official_fixes.json as base table
        existing_fixes = json.loads(fixes_path.read_text(encoding='utf-8')) if fixes_path.is_file() else []
        existing_slot_keys: set[tuple[str, str]] = {
            (str(g['slot']), str(k)) for g in existing_fixes for k in g.get('keys', ())
        }

        # 3) Stream 03_full_audit_detail.csv and apply curated whitelist rules
        rule_by_find: dict[str, list[tuple[list[tuple[str, str]], re.Pattern | None, str]]] = defaultdict(list)
        for find_k, pairs, en_re, why in WHITELIST_RULES:
            rule_by_find[find_k].append((pairs, en_re, why))

        grouped_new: dict[tuple[str, str, int, str, str, str, str], set[str]] = defaultdict(set)
        seen_new_slot_keys: set[tuple[str, str]] = set()
        stats = {
            'overhaul_paks': overhaul_paks,
            'clean_retranslate_rows': len(clean_ret_keys),
            'clean_retranslate_unique_en': len({r['en'] for r in clean_ret_keys}),
            'skipped_placeholder': skipped_placeholder,
            'skipped_k_false': skipped_k_false,
            'existing_fix_groups': len(existing_fixes),
            'existing_fix_keys': len(existing_slot_keys),
            'new_fix_keys': 0,
            'objective_fix_keys': 0,
            'skipped_existing_conflict': 0,
            'skipped_retranslate_mutex': 0,
            'skipped_validation': 0,
        }

        for pak, zh_slot, loc_key, en, old_zh in objective_placeholder_fixes:
            uid = (zh_slot, loc_key)
            if uid in existing_slot_keys or uid in seen_new_slot_keys:
                stats['skipped_existing_conflict'] += 1
                continue
            h = native_hash(en)
            seen_new_slot_keys.add(uid)
            grouped_new[(pak, zh_slot, h, en, old_zh, en, '占位符损坏还原为原文占位符')].add(loc_key)
            stats['new_fix_keys'] += 1
            stats['objective_fix_keys'] += 1

        with io.TextIOWrapper(zf.open('03_full_audit_detail.csv'), encoding='utf-8-sig') as f:
            for row in csv.DictReader(f):
                if row.get('verdict') != 'batch_replace':
                    continue
                pak = (row.get('dlc_pak') or '').strip()
                if not pak or pak in overhaul_set:
                    continue
                en = row.get('en') or ''
                old_zh = row.get('zh') or ''
                zh_slot = to_zh_slot(row.get('slot') or '')
                loc_key = (row.get('loc_key') or '').strip()
                if not zh_slot or not loc_key or not en.strip() or not old_zh.strip():
                    continue
                uid = (zh_slot, loc_key)
                if uid in retranslate_slot_keys:
                    stats['skipped_retranslate_mutex'] += 1
                    continue
                if uid in existing_slot_keys or uid in seen_new_slot_keys:
                    stats['skipped_existing_conflict'] += 1
                    continue

                find_v = (row.get('find') or '').strip()
                repl_v = (row.get('replace') or '').strip()
                candidates = rule_by_find.get(find_v)
                new_zh = ''
                why = ''
                is_objective = False
                if candidates:
                    matched_rule = None
                    for pairs, en_re, rule_why in candidates:
                        if en_re is not None and not en_re.search(en):
                            continue
                        matched_rule = (pairs, rule_why)
                        break
                    if matched_rule is not None:
                        pairs, why = matched_rule
                        new_zh = _apply_ordered_replacements(old_zh, pairs)
                elif find_v and repl_v and find_v in old_zh:
                    old_p1 = check_hard_p1_issues(en, old_zh)
                    if old_p1:
                        cand_zh = old_zh.replace(find_v, repl_v)
                        if cand_zh != old_zh and not check_hard_p1_issues(en, cand_zh):
                            new_zh = cand_zh
                            why = f'客观P1硬错误直通修复({"|".join(old_p1)})'
                            is_objective = True
                if not new_zh:
                    continue
                if not new_zh.strip() or new_zh == old_zh or TOKEN.findall(en) != TOKEN.findall(new_zh):
                    stats['skipped_validation'] += 1
                    continue

                h = native_hash(en)
                seen_new_slot_keys.add(uid)
                grouped_new[(pak, zh_slot, h, en, old_zh, new_zh, why)].add(loc_key)
                stats['new_fix_keys'] += 1
                if is_objective:
                    stats['objective_fix_keys'] += 1

    new_groups = [
        {
            'pak': pak,
            'slot': zh_slot,
            'native_hash': h,
            'source': en,
            'previous': old_zh,
            'translation': new_zh,
            'reason': why,
            'keys': sorted(keys),
        }
        for (pak, zh_slot, h, en, old_zh, new_zh, why), keys in sorted(grouped_new.items())
    ]
    stats['new_fix_groups'] = len(new_groups)

    if not dry_run:
        merged = existing_fixes + new_groups
        lines = ['[']
        for idx, obj in enumerate(merged):
            comma = ',' if idx + 1 < len(merged) else ''
            lines.append(json.dumps(obj, ensure_ascii=False) + comma)
        lines.append(']')
        fixes_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')

        retranslate_payload = {
            'source_zip': audit_zip.name,
            'overhaul_paks': overhaul_paks,
            'stats': {
                'clean_rows': stats['clean_retranslate_rows'],
                'unique_en': stats['clean_retranslate_unique_en'],
                'skipped_placeholder': skipped_placeholder,
                'skipped_k_false': skipped_k_false,
            },
            'keys': clean_ret_keys,
        }
        retranslate_out.write_text(json.dumps(retranslate_payload, ensure_ascii=False, indent=2), encoding='utf-8')

    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description='Import official-ZH audit ZIP into official_fixes.json and audit_retranslate_clean.json')
    parser.add_argument('audit_zip', type=Path, help='Path to TSW7-Official-Audit-Results-*.zip')
    parser.add_argument('--fixes', type=Path, default=ROOT / 'data/official_fixes.json', help='Target official_fixes.json (incremental merge)')
    parser.add_argument('--retranslate-out', type=Path, default=ROOT / 'data/audit_retranslate_clean.json', help='Output cleaned retranslate JSON')
    parser.add_argument('--dry-run', action='store_true', help='Preview counts without writing files')
    args = parser.parse_args()
    stats = import_audit_zip(args.audit_zip, fixes_path=args.fixes, retranslate_out=args.retranslate_out, dry_run=args.dry_run)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
