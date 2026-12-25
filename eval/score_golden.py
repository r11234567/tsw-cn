#!/usr/bin/env python3
"""Golden Eval benchmark runner for TSW7 Chinese localization (offline guardrail + online LLM eval)."""
from __future__ import annotations

import argparse
import json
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


def translate_online(items: list[dict], endpoint: str, model: str, api_key: str = '') -> dict[str, str]:
    url = endpoint.rstrip('/') + '/v1/chat/completions'
    sys_prompt = (
        '《模拟火车世界》简中本地化。只翻译 src，统一用大陆铁路术语（受电弓、反向器、缓解制动、驾驶室）；'
        '英铁保留 Class XX（勿译“XX型”），捷克 Class 750 译作 750 型；保留列控简称与占位符。'
        '按序返回 {"rows":[{"id":0,"zh":"译文"}]}。'
    )
    preds: dict[str, str] = {}
    batch_size = 12
    for i in range(0, len(items), batch_size):
        chunk = items[i:i + batch_size]
        user_rows = [{'id': j, 'region': it['region'], 'role': it['role'], 'src': it['src']} for j, it in enumerate(chunk)]
        payload = {
            'model': model,
            'temperature': 0.1,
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
                preds[chunk[idx]['id']] = str(row.get('zh', '')).strip()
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
    ap.add_argument('--strict', action='store_true', help='Exit non-zero if any item fails')
    args = ap.parse_args(argv)

    items = load_golden(args.golden)
    preds: dict[str, str] | None = None
    if args.mode == 'online':
        if not args.endpoint:
            raise SystemExit('--endpoint is required when --mode online')
        preds = translate_online(items, args.endpoint, args.model, args.api_key)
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
        print(f"  {reg:6s}: {stat['passed']}/{stat['total']}")
    failures = [r for r in results if not r['passed']]
    if failures:
        print(f"\nFailures ({len(failures)}):")
        for r in failures:
            print(f"  [{r['id']}][{r['region']}] audit={r['audit_issues']} hard={r['hard_issues']} miss={r['missing_req']} forbid={r['hit_forbid']} reg_ok={r['region_ok']}")
            print(f"    cand: {r['candidate_zh']}")
            print(f"    ref : {r['ref_zh']}")
    return 1 if (args.strict and failures) else 0


if __name__ == '__main__':
    raise SystemExit(main())
