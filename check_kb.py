#!/usr/bin/env python3
"""Offline validation gate for the kb/ knowledge base (zero GPU / zero CU cost).

Checks:
1) Prompts exist and all {{slot}} placeholders resolve cleanly (no dangling slots).
2) Examples JSON schema and unique IDs.
3) Rules JSON schema, globally unique IDs, valid stages/actions, and regex pre-compilation.
4) Policies (dlc_selection.json) schema and referenced file existence.
5) Consistency: enabled examples, eval/golden_eval.jsonl (read-only), and eval/regression_cases.jsonl
   good_zh cases must pass all enabled hard_reject / p1_blockers regex rules with zero false positives.

Optional: pass --audit-dicts to run a read-only check of kb/dictionaries.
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
                ('brake_bad_zh_regex', 'brake_bad_zh_flags'),
                ('de_brake_regex', 'de_brake_flags'),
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


def _audit_dicts(kb, repo_root: Path, errors: list[str]) -> None:
    from tswloc.rules_engine import RulesEngine
    from tswloc.text_utils import HAN, TOKEN

    eng = RulesEngine(kb)
    d = kb.load_raw_dictionaries(repo_root)
    eff = kb.load_effective_dictionaries(repo_root)
    tiered = eff['tiered_dicts']
    glossary = eff['glossary']
    curated = eff['curated_overrides']
    routes = eff['routes']
    valid_regions = {'uk', 'de', 'at', 'de_at', 'us', 'ca', 'ch', 'cz', 'fr', 'jp', 'nl'}

    print(
        f"[dict-audit] source={d['source']} | L1={len(d['L1'])} (eff={len(tiered['L1'])}) | "
        f"L2={sum(len(v) for v in d['L2'].values())} ({len(d['L2'])} files) | "
        f"L3={sum(len(v) for v in d['L3'].values())} ({len(d['L3'])} files) | "
        f"stations={len(tiered['stations'])} | glossary={len(glossary)} | "
        f"routes_countries={len((routes or {}).get('countries', {}))}"
    )

    # 1. routes.json region codes
    for sec in ('countries', 'stations'):
        for k, reg in ((routes or {}).get(sec) or {}).items():
            if str(reg).lower() not in valid_regions:
                errors.append(f'[dict:routes.{sec}] invalid region {reg!r} for {k!r}')

    # 1b. rail_terms.tsv validation & exact station sync with routes.json
    rt_path = (kb.root or (repo_root / 'kb')) / 'dictionaries' / 'rail_terms.tsv'
    if rt_path.is_file():
        from tools.rail_terms import terms as load_rail_terms
        try:
            load_rail_terms(rt_path)
        except ValueError as exc:
            errors.append(f'[dict:rail_terms.tsv] {exc}')
    tsv_stations = set((tiered.get('stations') or {}).keys())
    route_stations = set(((routes or {}).get('stations') or {}).keys())
    if tsv_stations - route_stations:
        errors.append(f'[dict:stations_sync] in rail_terms.tsv but missing from routes.json: {sorted(tsv_stations - route_stations)[:20]}')
    if route_stations - tsv_stations:
        errors.append(f'[dict:stations_sync] in routes.json but missing from rail_terms.tsv: {sorted(route_stations - tsv_stations)[:20]}')

    # 2. Check all dictionary maps against P1, fixed-text domain gate, canonical terms & non-HAN deadlocks
    all_maps: list[tuple[str, dict[str, str]]] = [
        ('L1_global', d['L1']),
        ('L1_effective', tiered['L1']),
        ('stations', tiered['stations']),
        ('glossary', glossary),
        ('curated_overrides', {k: v for k, v in curated.items() if isinstance(v, str)}),
    ]
    if isinstance(curated.get('by_region'), dict):
        for reg, smap in sorted(curated['by_region'].items()):
            if str(reg).lower() not in valid_regions:
                errors.append(f'[dict:curated_overrides/by_region] invalid region {reg!r}')
            if isinstance(smap, dict):
                all_maps.append((f'curated_overrides/by_region/{reg}', smap))
    if isinstance(curated.get('by_pak'), dict):
        for pak, smap in sorted(curated['by_pak'].items()):
            if isinstance(smap, dict):
                all_maps.append((f'curated_overrides/by_pak/{pak}', smap))
    for reg, mp in sorted(d['L2'].items()):
        all_maps.append((f'L2/{reg}', mp))
    for pak, mp in sorted(d['L3'].items()):
        all_maps.append((f'L3/{pak}', mp))

    for map_name, mp in all_maps:
        for src, zh in mp.items():
            if not isinstance(src, str) or not isinstance(zh, str):
                continue
            p1 = eng.check_p1_tags(src, zh, stage='pack_gate')
            if p1:
                errors.append(f'[dict:{map_name}] P1 {p1} on {src!r} -> {zh!r}')
            dom = [h.rule_id for h in eng.check_fixed_text_domain_issues(src, zh, stage='extract_official')]
            if dom:
                errors.append(f'[dict:{map_name}] domain {dom} on {src!r} -> {zh!r}')
            if '您' in zh:
                errors.append(f'[dict:{map_name}] forbidden pronoun 您 on {src!r} -> {zh!r}')
            if '紧急停机开启' in zh or '紧急停机停止' in zh:
                errors.append(f'[dict:{map_name}] inverted MU shutdown polarity on {src!r} -> {zh!r}')
            if not HAN.search(zh) and not eng.is_valid_non_han_override(src, zh):
                errors.append(f'[dict:{map_name}] invalid non-HAN value (missing_han risk) on {src!r} -> {zh!r}')

    # 3. Canonical term alignment assertions
    if tiered['L1'].get('Parking Brake') != '停放制动':
        errors.append(f"[dict:canonical] L1 effective Parking Brake expected '停放制动', got {tiered['L1'].get('Parking Brake')!r}")
    if (d['L2'].get('us') or {}).get('Cut-In') != '切入':
        errors.append(f"[dict:canonical] L2/us Cut-In expected '切入', got {(d['L2'].get('us') or {}).get('Cut-In')!r}")
    if glossary.get('Cut-In') != '切入':
        errors.append(f"[dict:canonical] glossary Cut-In expected '切入', got {glossary.get('Cut-In')!r}")
    if 'Pacer' in (d['L2'].get('uk') or {}) and d['L2']['uk']['Pacer'] == '步行者':
        errors.append("[dict:canonical] L2/uk must not map Pacer -> 步行者")

    # 4. Validate data/official_fixes.json
    fx_path = repo_root / 'data' / 'official_fixes.json'
    if fx_path.is_file():
        fixes = json.loads(fx_path.read_text(encoding='utf-8'))
        for idx, g in enumerate(fixes):
            src, zh = g.get('source', ''), g.get('translation', '')
            if TOKEN.findall(src) != TOKEN.findall(zh):
                errors.append(f'[official_fixes[{idx}]] token mismatch: {src!r} -> {zh!r}')
            p1 = eng.check_p1_tags(src, zh, stage='pack_gate')
            if p1:
                errors.append(f'[official_fixes[{idx}]] P1 {p1}: {src!r} -> {zh!r}')
            dom = [h.rule_id for h in eng.check_fixed_text_domain_issues(src, zh, stage='extract_official')]
            if dom:
                errors.append(f'[official_fixes[{idx}]] domain {dom}: {src!r} -> {zh!r}')


def main() -> int:
    ap = argparse.ArgumentParser(description='Offline validation gate for kb/')
    ap.add_argument('--kb-dir', type=Path, default=ROOT / 'kb')
    ap.add_argument('--audit-dicts', action='store_true', help='Validate kb/dictionaries and data/official_fixes.json (blocking)')
    args = ap.parse_args()

    kb = load_kb(args.kb_dir)
    errors: list[str] = []

    _check_prompts(kb, errors)
    ex_count = _check_examples(kb, errors)
    compiled_checks, rule_count = _check_rules(kb, errors)
    _check_policies(kb, ROOT, errors)
    pos_count = _check_positive_consistency(kb, compiled_checks, ROOT, errors)

    if args.audit_dicts:
        _audit_dicts(kb, ROOT, errors)
    else:
        print('check_kb: dictionaries skipped (pass --audit-dicts for blocking audit)')

    print(
        f'check_kb: sha256={kb.sha256[:12]} | prompts={len(kb.prompts)} | '
        f'examples={ex_count} | rules={rule_count} | positives_checked={pos_count} | errors={len(errors)}'
    )

    if errors:
        for e in errors[:30]:
            print('  ERROR:', e)
        if len(errors) > 30:
            print(f'  ... ({len(errors) - 30} more errors)')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
