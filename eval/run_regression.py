#!/usr/bin/env python3
"""Offline regression suite runner for eval/regression_cases.jsonl.

Verifies two invariants with zero GPU/CU cost:
1) Every good_zh control case must pass check_hard_p1_issues and hard_rejection_reasons (0 false positives).
2) Every bad_zh expected to be caught by code guards (p1 / hard / review_guard) must still be caught
   (0 regressions during refactoring). Cases tagged dict_or_station_guard are reported separately as
   dictionary/station-table anchors.

Note: regression_cases.jsonl is strictly for testing and MUST NEVER be injected into LLM prompts.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import text_ops  # noqa: E402

DEFAULT_CASES = Path(__file__).resolve().parent / 'regression_cases.jsonl'


def load_cases(path: Path = DEFAULT_CASES) -> list[dict]:
    items: list[dict] = []
    with path.open(encoding='utf-8') as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            for req in ('id', 'category', 'src', 'bad_zh', 'good_zh', 'expect_bad_caught_by', 'expect_good_clean'):
                if req not in obj:
                    raise ValueError(f'{path}:{lineno} missing key {req!r}')
            items.append(obj)
    return items


def run_regression(cases: list[dict]) -> tuple[dict, list[dict]]:
    stats = Counter()
    failures: list[dict] = []

    for c in cases:
        cid = c['id']
        src = c['src']
        bad_zh = c['bad_zh']
        good_zh = c['good_zh']
        expect = set(c['expect_bad_caught_by'])
        stats['total'] += 1

        ev = c.get('evidence')

        # 1) Good-control check (must not false-positive)
        if c['expect_good_clean'] and good_zh:
            p1_g = text_ops.check_hard_p1_issues(src, good_zh)
            hard_g = text_ops.hard_rejection_reasons(src, good_zh, evidence=ev)
            if p1_g or hard_g:
                stats['good_false_positive'] += 1
                failures.append({
                    'id': cid,
                    'kind': 'good_false_positive',
                    'category': c['category'],
                    'src': src,
                    'good_zh': good_zh,
                    'p1': p1_g,
                    'hard': hard_g,
                })
            else:
                stats['good_clean'] += 1

        # 2) Bad-case detection check
        p1_b = text_ops.check_hard_p1_issues(src, bad_zh)
        hard_b = text_ops.hard_rejection_reasons(src, bad_zh, evidence=ev)
        rg_b = []
        if good_zh and bad_zh:
            flagged = text_ops.detect_suspicious_review_changes([
                {'sid': cid, 'ctx': 'regression', 'source': src, 'old_zh': good_zh, 'new_zh': bad_zh}
            ])
            if flagged:
                rg_b = list(flagged[0].get('flags', []))

        actual = set()
        if p1_b:
            actual.add('p1')
        if hard_b:
            actual.add('hard')
        if rg_b:
            actual.add('review_guard')

        code_expected = expect & {'p1', 'hard', 'review_guard'}
        if not code_expected:
            stats['dict_or_station_anchor'] += 1
            if actual:
                stats['dict_anchor_now_caught_by_code'] += 1
            continue

        stats['code_guard_expected'] += 1
        missing = sorted(code_expected - actual)
        if missing:
            stats['bad_missed_regression'] += 1
            failures.append({
                'id': cid,
                'kind': 'bad_missed_regression',
                'category': c['category'],
                'src': src,
                'bad_zh': bad_zh,
                'missing_guards': missing,
                'actual_guards': sorted(actual),
            })
        else:
            stats['bad_caught'] += 1

    return dict(stats), failures


def main() -> int:
    ap = argparse.ArgumentParser(description='Run offline regression suite for TSW7 refactor')
    ap.add_argument('--cases', type=Path, default=DEFAULT_CASES)
    args = ap.parse_args()
    cases = load_cases(args.cases)
    stats, failures = run_regression(cases)
    print(
        f"Regression: total={stats.get('total', 0)} | "
        f"good_clean={stats.get('good_clean', 0)} (fp={stats.get('good_false_positive', 0)}) | "
        f"bad_caught={stats.get('bad_caught', 0)}/{stats.get('code_guard_expected', 0)} "
        f"(missed={stats.get('bad_missed_regression', 0)}) | "
        f"dict_or_station_anchor={stats.get('dict_or_station_anchor', 0)}"
    )
    if failures:
        for f in failures[:20]:
            print('  FAIL:', json.dumps(f, ensure_ascii=False))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
