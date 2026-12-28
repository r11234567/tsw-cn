#!/usr/bin/env python3
"""Golden Eval benchmark runner for TSW7 Chinese localization (offline guardrail + online LLM eval)."""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import text_ops  # noqa: E402

DEFAULT_GOLDEN = Path(__file__).resolve().parent / 'golden_eval.jsonl'


def load_golden(path: Path = DEFAULT_GOLDEN) -> list[dict]:
    items: list[dict] = []
    with path.open(encoding='utf-8') as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            for req in ('id', 'region', 'pak', 'role', 'src', 'ref_zh'):
                if req not in row:
                    raise ValueError(f'{path}:{lineno} missing required key {req!r}')
            items.append(row)
    return items


def load_region_glossary(region: str) -> dict[str, str]:
    p = ROOT / 'dictionaries' / 'L2_region' / f'{region}.json'
    if not p.is_file():
        return {}
    return json.loads(p.read_text(encoding='utf-8'))


def evaluate_item(item: dict, candidate_zh: str, *, check_region_glossary: bool = False) -> dict:
    src = item['src']
    expected_region = item['region']
    inferred_region = text_ops.infer_pak_region_context([item['pak']])[0]
    audit_issues = text_ops.audit_translation(src, candidate_zh)
    hard_issues = text_ops.hard_rejection_reasons(src, candidate_zh)
    missing_req = [s for s in (item.get('must_contain') or ()) if s not in candidate_zh]
    hit_forbid = [s for s in (item.get('must_not_contain') or ()) if s in candidate_zh]
    glossary_viol: list[str] = []
    if check_region_glossary:
        g = load_region_glossary(expected_region)
        glossary_viol = text_ops.find_glossary_violations(src, candidate_zh, g)
    region_ok = inferred_region == expected_region
    passed = region_ok and not audit_issues and not hard_issues and not missing_req and not hit_forbid and not glossary_viol
    return {
        'id': item['id'],
        'region': expected_region,
        'inferred_region': inferred_region,
        'region_ok': region_ok,
        'passed': passed,
        'candidate_zh': candidate_zh,
        'ref_zh': item['ref_zh'],
        'audit_issues': audit_issues,
        'hard_issues': hard_issues,
        'missing_req': missing_req,
        'hit_forbid': hit_forbid,
        'glossary_viol': glossary_viol,
    }


def evaluate_dataset(
    items: list[dict],
    predictions: dict[str, str] | None = None,
    *,
    check_region_glossary: bool = False,
) -> tuple[list[dict], dict]:
    results: list[dict] = []
    by_region: dict[str, Counter] = defaultdict(Counter)
    for item in items:
        cand = predictions[item['id']] if (predictions is not None and item['id'] in predictions) else item['ref_zh']
        r = evaluate_item(item, cand, check_region_glossary=check_region_glossary)
        results.append(r)
        by_region[item['region']]['total'] += 1
        if r['passed']:
            by_region[item['region']]['passed'] += 1
    total = len(results)
    passed = sum(1 for r in results if r['passed'])
    summary = {
        'total': total,
        'passed': passed,
        'pass_rate': round(passed / total, 4) if total else 0.0,
        'by_region': {k: dict(v) for k, v in sorted(by_region.items())},
    }
    return results, summary


def load_v10_prod_helpers(kb_dir: Path | None = None) -> dict:
    """Load V10 production prompts, stopwords, and tiered dictionaries from kb/ + tswloc (no legacy runtime)."""
    from tswloc.kb_loader import load_kb
    from tswloc.rules_engine import RulesEngine

    kb = load_kb(kb_dir=kb_dir or (ROOT / 'kb'))
    engine = RulesEngine(kb)
    raw_dicts = kb.load_raw_dictionaries(repo_root=ROOT)
    role_suffixes = {
        k[len('roles/'):]: v
        for k, v in kb.prompts.items()
        if k.startswith('roles/')
    }

    def _build_matcher(compiled):
        def _match(src: str) -> dict[str, str]:
            out: dict[str, str] = {}
            for pat, en, zh in compiled:
                if pat.search(src):
                    out[en] = zh
            return out
        return _match

    return {
        'mode': 'v10_kb',
        '_KB': kb,
        '_RULES': engine,
        '_ROLE_PROMPT_CORE': kb.render_prompt('core_rules'),
        'ROLE_PROMPT_SUFFIXES': role_suffixes,
        '_PROMPT_TERM_STOPWORDS': engine.prompt_stopwords,
        'load_tiered_dictionaries': lambda zip_dicts=None, drive_dir=None: {
            'L1': dict(raw_dicts.get('L1') or {}),
            'L2': dict(raw_dicts.get('L2') or {}),
            'L3': dict(raw_dicts.get('L3') or {}),
        },
        'build_term_matcher': _build_matcher,
    }


def load_prod_runtime_helpers(*, legacy_v9: bool = False) -> dict:
    """Load production helpers (defaults to V10 kb/ + tswloc; pass legacy_v9=True only for V9.4 comparison)."""
    if not legacy_v9:
        return load_v10_prod_helpers()
    src = (ROOT / 'archive_legacy' / 'colab_runtime.py').read_text(encoding='utf-8')
    tree = ast.parse(src)
    ns: dict = {'re': re, 'json': json, 'Path': Path, 'ZIP_DICTIONARIES': {}, 'DICTIONARIES_DIR': ROOT / 'dictionaries'}
    wanted_assigns = {'_ROLE_PROMPT_CORE', 'ROLE_PROMPT_SUFFIXES', '_PROMPT_TERM_STOPWORDS'}
    wanted_funcs = {'_clean_dict_kv', 'load_tiered_dictionaries', '_is_short_upper_acronym', 'build_term_matcher'}
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in wanted_assigns:
                nodes.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in wanted_funcs:
            nodes.append(node)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'colab_runtime.py', 'exec'), ns)
    if not ns.get('_ROLE_PROMPT_CORE') or not ns.get('ROLE_PROMPT_SUFFIXES') or not ns.get('load_tiered_dictionaries'):
        raise RuntimeError('Failed to extract production runtime helpers from colab_runtime.py')
    return ns


def load_prod_role_prompts(*, legacy_v9: bool = False) -> tuple[str, dict[str, str]]:
    """Return (core_prompt, role_suffixes) from V10 kb/ by default, or legacy V9.4 when legacy_v9=True."""
    ns = load_prod_runtime_helpers(legacy_v9=legacy_v9)
    return ns['_ROLE_PROMPT_CORE'], ns['ROLE_PROMPT_SUFFIXES']


def build_prod_matcher_for(region: str, pak: str = '', helpers: dict | None = None):
    """Build production-aligned tiered term matcher (L1 + filtered parent L2 + L2[region] + L3[pak], matching colab_runtime.scope_bundle_for with use_builtin_overrides=False)."""
    ns = helpers if helpers is not None else load_prod_runtime_helpers()
    tiered = ns['load_tiered_dictionaries'](zip_dicts={}, drive_dir=ROOT / 'dictionaries')
    merged: dict[str, str] = {}
    merged.update(tiered.get('L1', {}))
    parent_region = {'ca': 'us', 'ch': 'de_at'}.get(region)
    if parent_region:
        merged.update(text_ops.filter_inherited_region_dict(parent_region, (tiered.get('L2') or {}).get(parent_region, {})))
    merged.update((tiered.get('L2') or {}).get(region, {}))
    if pak and pak in (tiered.get('L3') or {}):
        merged.update(tiered['L3'][pak])
    stopwords = ns.get('_PROMPT_TERM_STOPWORDS') or set()
    compiled = [
        (re.compile(r'(?<!\w)' + re.escape(en) + r'(?!\w)', re.I), en, zh)
        for en, zh in merged.items()
        if en and zh and en.lower() not in stopwords
    ]
    return ns['build_term_matcher'](compiled)


def translate_online(items: list[dict], endpoint: str, model: str, api_key: str = '', *, legacy_v9: bool = False) -> dict[str, str]:
    import reference_pass

    url = endpoint.rstrip('/') + '/v1/chat/completions'
    helpers = load_prod_runtime_helpers(legacy_v9=legacy_v9)
    core_prompt = helpers['_ROLE_PROMPT_CORE']
    role_suffixes = helpers['ROLE_PROMPT_SUFFIXES']
    matcher_cache: dict[tuple[str, str], object] = {}
    dossier_cache: dict[tuple[str, str], str] = {}
    grouped: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for it in items:
        grouped[(it['region'], it.get('pak', ''), it['role'])].append(it)

    response_schema = {
        'type': 'object',
        'properties': {
            'rows': {
                'type': 'array',
                'items': {
                    'type': 'object',
                    'properties': {'id': {'type': 'integer'}, 'zh': {'type': 'string'}},
                    'required': ['id', 'zh'],
                    'additionalProperties': False,
                },
            }
        },
        'required': ['rows'],
        'additionalProperties': False,
    }

    preds: dict[str, str] = {}
    batch_size = 12
    for (region, pak, role), group_items in sorted(grouped.items()):
        mkey = (region, pak)
        if mkey not in matcher_cache:
            matcher_cache[mkey] = build_prod_matcher_for(region, pak, helpers)
        if mkey not in dossier_cache:
            tiered = helpers['load_tiered_dictionaries'](zip_dicts={}, drive_dir=ROOT / 'dictionaries')
            locked: dict[str, str] = dict(tiered.get('L1', {}))
            parent_reg = {'ca': 'us', 'ch': 'de_at'}.get(region)
            if parent_reg:
                locked.update(text_ops.filter_inherited_region_dict(parent_reg, (tiered.get('L2') or {}).get(parent_reg, {})))
            locked.update((tiered.get('L2') or {}).get(region, {}))
            if pak and pak in (tiered.get('L3') or {}):
                locked.update(tiered['L3'][pak])
            dos = reference_pass.build_pak_dossier(
                pak or region, region, [x['src'] for x in group_items],
                locked_terms=locked, online=False, save_cache=False,
            )
            dossier_cache[mkey] = reference_pass.format_pak_dossier_prompt(dos, include_wiki=False)
        dossier_block = dossier_cache[mkey]
        _dos_part = (dossier_block if dossier_block.startswith('\n') else f'\n{dossier_block}') if dossier_block else ''
        sys_prompt = core_prompt + _dos_part + role_suffixes.get(role, role_suffixes.get('general', ''))
        for i in range(0, len(group_items), batch_size):
            chunk = group_items[i:i + batch_size]
            user_rows = []
            saved_tokens = []
            for j, it in enumerate(chunk):
                masked_src, saved = text_ops.mask_protected(it['src'], include_rail_codes=False)
                saved_tokens.append(saved)
                _, _, ctx_label = text_ops.infer_pak_region_context([pak])
                row_obj: dict = {'id': j, 'role': role, 'ctx': ctx_label, 'src': masked_src}
                terms = matcher_cache[mkey](it['src'])
                if terms:
                    row_obj['terms'] = terms
                user_rows.append(row_obj)
            payload = {
                'model': model,
                'temperature': 0.1,
                'chat_template_kwargs': {'enable_thinking': False},
                'response_format': {'type': 'json_schema', 'schema': response_schema},
                'messages': [
                    {'role': 'system', 'content': sys_prompt},
                    {'role': 'user', 'content': json.dumps(user_rows, ensure_ascii=False)},
                ],
            }
            headers = {'Content-Type': 'application/json'}
            if api_key:
                headers['Authorization'] = f'Bearer {api_key}'
            req = urllib.request.Request(url, data=json.dumps(payload).encode('utf-8'), headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode('utf-8'))
            content = data['choices'][0]['message']['content']
            start = content.find('{')
            end = content.rfind('}')
            parsed = json.loads(content[start:end + 1])
            for row in parsed.get('rows', []):
                idx = int(row['id'])
                if 0 <= idx < len(chunk):
                    raw_zh = str(row.get('zh', '')).strip()
                    restored = text_ops.unmask_protected(raw_zh, saved_tokens[idx]) or raw_zh
                    normed = text_ops.normalize_zh_punctuation(chunk[idx]['src'], restored)
                    preds[chunk[idx]['id']] = text_ops.restore_line_endings(chunk[idx]['src'], normed)
    return preds


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Evaluate TSW7 localization against eval/golden_eval.jsonl')
    ap.add_argument('--golden', type=Path, default=DEFAULT_GOLDEN)
    ap.add_argument('--mode', choices=('offline', 'online'), default='offline')
    ap.add_argument('--pred', type=Path, default=None, help='Optional JSONL file with {"id": ..., "zh": ...} predictions')
    ap.add_argument('--endpoint', default='', help='OpenAI-compatible base endpoint for online mode')
    ap.add_argument('--model', default='qwen')
    ap.add_argument('--api-key', default='')
    ap.add_argument('--out', type=Path, default=None, help='Optional JSONL output path for online predictions')
    ap.add_argument('--check-glossary', action='store_true')
    ap.add_argument('--legacy-v9', action='store_true', help='Evaluate using archived V9.4 prompts for historical comparison')
    ap.add_argument('--strict', action='store_true', help='Exit non-zero if any item fails')
    args = ap.parse_args(argv)

    items = load_golden(args.golden)
    preds: dict[str, str] | None = None
    if args.mode == 'online':
        if not args.endpoint:
            raise SystemExit('--endpoint is required when --mode online')
        preds = translate_online(items, args.endpoint, args.model, args.api_key, legacy_v9=args.legacy_v9)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open('w', encoding='utf-8') as f:
                for it in items:
                    f.write(json.dumps({'id': it['id'], 'zh': preds.get(it['id'], '')}, ensure_ascii=False) + '\n')
    elif args.pred:
        preds = {}
        with args.pred.open(encoding='utf-8') as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    preds[r['id']] = r['zh']

    results, summary = evaluate_dataset(items, preds, check_region_glossary=args.check_glossary)
    print(f"Golden Eval: {summary['passed']}/{summary['total']} passed ({summary['pass_rate'] * 100:.1f}%)")
    for reg, stat in summary['by_region'].items():
        print(f"  {reg:6s}: {stat.get('passed', 0)}/{stat.get('total', 0)}")
    failures = [r for r in results if not r['passed']]
    if failures:
        print(f"\nFailures ({len(failures)}):")
        for r in failures:
            print(f"  [{r['id']}][{r['region']}] audit={r['audit_issues']} hard={r['hard_issues']} miss={r['missing_req']} forbid={r['hit_forbid']} gloss={r['glossary_viol']} reg_ok={r['region_ok']}")
            print(f"    cand: {r['candidate_zh']}")
            print(f"    ref : {r['ref_zh']}")
    return 1 if (args.strict and failures) else 0


if __name__ == '__main__':
    raise SystemExit(main())
