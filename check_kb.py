#!/usr/bin/env python3
"""Offline validation gate for the kb/ knowledge base (zero GPU / zero CU cost).

Checks:
1) Prompts exist and all {{slot}} placeholders resolve cleanly (no dangling slots).
2) Examples JSON schema and unique IDs.
3) Rules JSON schema, globally unique IDs, valid stages/actions, and regex pre-compilation.
4) Policies (dlc_selection.json) schema and referenced file existence.
5) Consistency: enabled examples, eval/golden_eval.jsonl (read-only), and eval/regression_cases.jsonl
   good_zh cases must pass all enabled hard_reject / p1_blockers regex rules with zero false positives.

Optional: pass --audit-dicts to run a read-only check of existing legacy dictionaries.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tswloc.kb_loader import compile_flags, load_kb  # noqa: E402

VALID_STAGES = {
    'extract_official',
    'translate_hard',
    'review_selector',
    'writeback_guard',
    'pack_gate',
    'pack_normalize',
    'term_match',
    'qa_warn',
    'dict_merge',
}
VALID_ACTIONS = {'block', 'warn', 'stage_proposal', 'allow_direct'}
REQUIRED_PROMPTS = [
    'core_rules',
    'station',
    'roles/cab_ui',
    'roles/timetable',
    'roles/objective',
    'roles/dialogue',
    'roles/lore',
    'roles/general',
    'critic_checks',
    'critic',
    'critic_fast',
    'arbiter',
    'polish',
    'dossier_plan',
    'dossier_verify',
]
_UNRESOLVED_SLOT_RE = re.compile(r'\{\{[a-zA-Z0-9_:.-]+\}\}')


def _check_prompts(kb, errors: list[str]) -> None:
    for name in REQUIRED_PROMPTS:
        if name not in kb.prompts:
            errors.append(f'[prompt] missing template: kb/prompts/{name}.md')
            continue
        rendered = kb.render_prompt(name)
        leftover = _UNRESOLVED_SLOT_RE.findall(rendered)
        if leftover:
            errors.append(f'[prompt] unresolved slots in {name}.md: {leftover}')
        if not rendered.strip():
            errors.append(f'[prompt] empty rendered template: {name}.md')


def _check_examples(kb, errors: list[str]) -> int:
    seen_ids: set[str] = set()
    total = 0
    for role, rows in sorted(kb.examples.items()):
        if not isinstance(rows, list):
            errors.append(f'[examples] kb/examples/{role}.json must be a JSON list')
            continue
        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                errors.append(f'[examples] {role}[{idx}] must be an object')
                continue
            eid = str(row.get('id', '')).strip()
            if not eid:
                errors.append(f'[examples] {role}[{idx}] missing id')
            elif eid in seen_ids:
                errors.append(f'[examples] duplicate id: {eid}')
            seen_ids.add(eid)
            for req in ('src', 'zh'):
                if not isinstance(row.get(req), str) or not row[req].strip():
                    errors.append(f'[examples] {eid or f"{role}[{idx}]"} missing non-empty {req}')
            if 'enabled' in row and not isinstance(row['enabled'], bool):
                errors.append(f'[examples] {eid} enabled must be boolean')
            total += 1
    return total


def _check_rules(kb, errors: list[str]) -> tuple[list[tuple[dict, re.Pattern | None, re.Pattern | None]], int]:
    required_files = [
        'hard_reject',
        'p1_blockers',
        'review_selectors',
        'writeback_guard',
        'post_normalize',
        'stopwords_and_safe',
        'inherit_filters',
    ]
    for rf in required_files:
        if rf not in kb.rules:
            errors.append(f'[rules] missing kb/rules/{rf}.json')

    seen_ids: set[str] = set()
    compiled_checks: list[tuple[dict, re.Pattern | None, re.Pattern | None]] = []
    rule_count = 0

    for rf in ('hard_reject', 'p1_blockers', 'review_selectors', 'writeback_guard'):
        payload = kb.rules.get(rf)
        if not isinstance(payload, dict) or not isinstance(payload.get('rules'), list):
            continue
        for entry in payload['rules']:
            rule_count += 1
            rid = str(entry.get('id', '')).strip()
            if not rid:
                errors.append(f'[rules] {rf}: entry missing id')
                continue
            if rid in seen_ids:
                errors.append(f'[rules] duplicate rule id: {rid}')
            seen_ids.add(rid)
            stages = entry.get('stages')
            if not isinstance(stages, list) or not stages or any(s not in VALID_STAGES for s in stages):
                errors.append(f'[rules] {rid}: invalid stages={stages!r}')
            action = entry.get('action')
            if action not in VALID_ACTIONS:
                errors.append(f'[rules] {rid}: invalid action={action!r}')
            if not isinstance(entry.get('enabled', True), bool):
                errors.append(f'[rules] {rid}: enabled must be boolean')

            # Pre-compile regex fields
            src_pat = None
            bad_pat = None
            for pat_key, flag_key in (
                ('src_regex', 'src_flags'),
                ('bad_zh_regex', 'bad_zh_flags'),
                ('phrasal_strip_regex', ''),
                ('harmless_paren_regex', ''),
                ('right_only_src_regex', 'src_flags'),
                ('left_only_src_regex', 'src_flags'),
                ('headcode_regex', ''),
            ):
                raw_pat = entry.get(pat_key)
                if raw_pat:
                    try:
                        fl = compile_flags(entry.get(flag_key, '') if flag_key else '')
                        comp = re.compile(raw_pat, fl)
                        if pat_key == 'src_regex':
                            src_pat = comp
                        elif pat_key == 'bad_zh_regex':
                            bad_pat = comp
                    except (re.error, ValueError) as exc:
                        errors.append(f'[rules] {rid}: bad {pat_key}: {exc}')

            if rf in ('hard_reject', 'p1_blockers') and entry.get('enabled', True) and bad_pat is not None:
                compiled_checks.append((entry, src_pat, bad_pat))

    # Validate inherit_filters regexes
    inh = kb.rules.get('inherit_filters')
    if isinstance(inh, dict):
        for reg, spec in (inh.get('exclude_regex') or {}).items():
            try:
                re.compile(spec['pattern'], compile_flags(spec.get('flags', '')))
            except (KeyError, re.error, ValueError) as exc:
                errors.append(f'[rules] inherit_filters.{reg}: {exc}')

    # Validate post_normalize arrays
    pn = kb.rules.get('post_normalize')
    if isinstance(pn, dict):
        for key in ('global_subs', 'route_title_subs', 'br204_subs'):
            pairs = pn.get(key, [])
            if not isinstance(pairs, list) or any(not (isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p)) for p in pairs):
                errors.append(f'[rules] post_normalize.{key} must be list of [old, new] string pairs')

    return compiled_checks, rule_count


def _check_policies(kb, repo_root: Path, errors: list[str]) -> None:
    pol = kb.load_dlc_selection()
    if not pol:
        errors.append('[policies] missing kb/policies/dlc_selection.json')
        return
    if pol.get('reuse_official_as_tm') is not False:
        errors.append('[policies] dlc_selection.reuse_official_as_tm expected False')
    if pol.get('official_dlc_mode') not in {'audit_driven', 'all_untrusted', 'trust_all'}:
        errors.append(f'[policies] invalid official_dlc_mode: {pol.get("official_dlc_mode")!r}')
    thr = pol.get('overhaul_retranslate_rate_threshold')
    if not isinstance(thr, (int, float)) or not (0.0 <= thr <= 1.0):
        errors.append(f'[policies] invalid overhaul_retranslate_rate_threshold: {thr!r}')
    for label, rel in (pol.get('paths') or {}).items():
        if not (repo_root / rel).is_file():
            errors.append(f'[policies] dlc_selection.paths.{label} not found: {rel}')


def _check_positive_consistency(
    kb,
    compiled_checks: list[tuple[dict, re.Pattern | None, re.Pattern | None]],
    repo_root: Path,
    errors: list[str],
) -> int:
    positives: list[tuple[str, str, str]] = []
    for role, rows in sorted(kb.examples.items()):
        for row in rows:
            if row.get('enabled', True):
                positives.append((f'example:{row["id"]}', row['src'], row['zh']))

    golden_path = repo_root / 'eval' / 'golden_eval.jsonl'
    if golden_path.is_file():
        for line in golden_path.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            positives.append((f'golden:{obj["id"]}', obj['src'], obj['ref_zh']))

    reg_path = repo_root / 'eval' / 'regression_cases.jsonl'
    if reg_path.is_file():
        for line in reg_path.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            if obj.get('expect_good_clean') and obj.get('good_zh'):
                positives.append((f'regression:{obj["id"]}', obj['src'], obj['good_zh']))

    for tag, src, zh in positives:
        for entry, src_pat, bad_pat in compiled_checks:
            if src_pat is not None and not src_pat.search(src):
                continue
            if bad_pat is not None and bad_pat.search(zh):
                errors.append(
                    f'[consistency] false positive on {tag} by rule {entry["id"]}: '
                    f'src={src[:50]!r} zh={zh[:50]!r} ({entry.get("message", "")})'
                )
    return len(positives)


def _audit_legacy_dicts_readonly(kb, repo_root: Path) -> None:
    d = kb.load_raw_dictionaries(repo_root)
    print(
        f"[dict-readonly] source={d['source']} | L1={len(d['L1'])} | "
        f"L2={sum(len(v) for v in d['L2'].values())} ({len(d['L2'])} files) | "
        f"L3={sum(len(v) for v in d['L3'].values())} ({len(d['L3'])} files) | "
        f"routes_countries={len((d['routes'] or {}).get('countries', {}))}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description='Offline validation gate for kb/')
    ap.add_argument('--kb-dir', type=Path, default=ROOT / 'kb')
    ap.add_argument('--audit-dicts', action='store_true', help='Print read-only summary of dictionaries (no edits)')
    args = ap.parse_args()

    kb = load_kb(args.kb_dir)
    errors: list[str] = []

    _check_prompts(kb, errors)
    ex_count = _check_examples(kb, errors)
    compiled_checks, rule_count = _check_rules(kb, errors)
    _check_policies(kb, ROOT, errors)
    pos_count = _check_positive_consistency(kb, compiled_checks, ROOT, errors)

    print(
        f'check_kb: sha256={kb.sha256[:12]} | prompts={len(kb.prompts)} | '
        f'examples={ex_count} | rules={rule_count} | positives_checked={pos_count} | errors={len(errors)}'
    )
    if args.audit_dicts:
        _audit_legacy_dicts_readonly(kb, ROOT)
    else:
        print('check_kb: dictionaries skipped (deferred to dedicated cleanup phase; pass --audit-dicts for read-only stats)')

    if errors:
        for e in errors[:30]:
            print('  ERROR:', e)
        if len(errors) > 30:
            print(f'  ... ({len(errors) - 30} more errors)')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
