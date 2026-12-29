"""Build a conservative experimental ZIP from a snapshot. Never edits the original."""
import argparse
import csv
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from tools.locres import native_hash
from tools.text_ops import hard_rejection_reasons, is_polysemous_ctx_term, text_sha16

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'output'
CORE_SLOT = 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres'


def dump_csv(path, fields, rows):
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(fields)
        w.writerows(rows)


def rejected(source, zh, rules):
    return next((why for src, bad, why in rules if src.casefold() in source.casefold() and bad in zh), '')


def assess(db, tables, old, policy, decisions=None):
    by_sid = {}
    eligible = defaultdict(set)
    all_choices = defaultdict(set)
    totals = Counter()
    detail = Counter()
    bad_keys = []
    denied = set()
    for rowid, kind, pak, slot, key, native, lang, src, de, zh, ok in db.execute(
        'SELECT rowid,kind,pak,slot,loc_key,native_hash,src_lang,source,de,zh,format_ok FROM evidence'
    ):
        sid = text_sha16(src)
        if by_sid.setdefault(sid, src) != src:
            raise ValueError('SID collision')
        if ok:
            all_choices[sid].add(zh)
        why = rejected(src, zh, policy['reject_pairs'])
        if why:
            denied.add((sid, zh))
            bad_keys.append([pak, slot, key, native, src, de, zh, why])
            status = 'reject'
        elif not ok:
            status = 'format'
        elif pak in policy['hold_paks']:
            status = 'pak_hold'
        elif tables.get((pak, slot)) in policy['hold_table_types']:
            status = 'table_hold'
        elif tables.get((pak, slot)) != 'official_ok' and not (kind == 'core' and slot == CORE_SLOT):
            status = 'unknown_table'
        elif lang == 'de':
            status = 'de_fallback'
        elif native_hash(src) != native:
            status = 'source_hash_mismatch'
        elif old.get(sid) != zh:
            status = 'not_in_original_memory'
        else:
            status = 'candidate'
            eligible[sid].add(pak)
        totals[status] += 1
        detail[pak, status] += 1
        if decisions is not None:
            decisions.append((rowid, sid, status))
    # Do not accidentally mix a new extraction with an old evidence database.
    if any(all_choices.get(k) != {zh} for k, zh in old.items()):
        raise ValueError('原 ZIP 和官中证据库不匹配，请用同一版本重新提取。')
    kept = {}
    reasons = {}
    for sid, zh in old.items():
        src = by_sid[sid]
        if (sid, zh) in denied:
            reason = 'reject_pair'
        elif not eligible[sid]:
            reason = 'no_eligible_source'
        elif len(eligible[sid]) < policy['min_paks']:
            reason = 'insufficient_paks'
        elif is_polysemous_ctx_term(src):
            reason = 'context'
        elif hard_rejection_reasons(src, zh):
            reason = 'qa'
        else:
            reason = 'keep'
            kept[sid] = zh
        reasons[sid] = reason
    return kept, reasons, totals, detail, bad_keys, eligible


def build(input_zip, database, report, policy_file, dest, strict=False):
    policy = json.loads(policy_file.read_text(encoding='utf-8'))
    if strict:
        policy['min_paks'] = max(2, policy['min_paks'])
        dest = dest / 'strict'
    with report.open(encoding='utf-8-sig', newline='') as f:
        tables = {(r['pak'], r['locres_path']): r['table_type'] for r in csv.DictReader(f)}
    dest.mkdir(parents=True, exist_ok=True)
    new_zip = dest / ('TSW7-V4-Strict.zip' if strict else 'TSW7-V4-Reference-Pilot.zip')
    if new_zip.resolve() == input_zip.resolve():
        raise ValueError('输出不能覆盖原始输入')
    with ZipFile(input_zip) as src:
        old = json.loads(src.read('official_memory.json'))
        strings = json.loads(src.read('strings.json'))
        meta = json.loads(src.read('meta.json'))
        with closing(sqlite3.connect(database.resolve().as_uri()+'?mode=ro', uri=True)) as db:
            kept, reasons, totals, detail, bad, eligible = assess(db, tables, old, policy)
        active = set(strings) & set(old)
        summary = dict(
            policy=policy, input_sha256=hashlib.sha256(input_zip.read_bytes()).hexdigest(),
            evidence=dict(totals), memory=dict(Counter(reasons.values())),
            matched_before=len(active), matched_after=len(active & set(kept)),
            flagged_keys=len(bad), flagged_pairs=len({(r[4], r[6]) for r in bad}),
            flagged_old_memory=len({text_sha16(r[4]) for r in bad if old.get(text_sha16(r[4])) == r[6]})
        )
        meta['stats']['official_memory'] = len(kept)
        meta['reference_pilot'] = summary
        with ZipFile(new_zip, 'w', compression=ZIP_DEFLATED) as dst:
            for name in src.namelist():
                if name not in ('official_memory.json', 'meta.json'):
                    dst.writestr(name, src.read(name))
            for name, obj in [('official_memory.json', kept), ('meta.json', meta)]:
                dst.writestr(name, json.dumps(obj, ensure_ascii=False, separators=(',', ':')))
        with ZipFile(new_zip) as check:
            assert check.testzip() is None and set(src.namelist()) == set(check.namelist())
            assert all(src.read(n) == check.read(n) for n in src.namelist()
                       if n not in ('official_memory.json', 'meta.json'))
            assert json.loads(check.read('official_memory.json')) == kept
            assert all(old[k] == v for k, v in kept.items())
            assert all(kept.get(text_sha16(row[4])) != row[6] for row in bad)
    dump_csv(dest/'blocked_keys.csv', ['包名','文件','键','原文哈希','原文','德文','原官中','拦截原因'], sorted(bad))
    dump_csv(dest/'sources.csv', ['包名','状态','键数'], ([pak, state, n] for (pak,state),n in sorted(detail.items())))
    dump_csv(dest/'impact.csv', ['SID','原文','原官中','状态','通过来源初筛的包'],
             ([sid, strings[sid]['s'], old[sid], reasons[sid], ' | '.join(sorted(eligible[sid]))] for sid in sorted(active)))
    (dest/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input-zip', type=Path, default=OUT/'TSW7-Clean-Input.zip')
    p.add_argument('--database', type=Path, default=OUT/'diagnosis'/'official_evidence.sqlite')
    p.add_argument('--report', type=Path, default=OUT/'DLC-report.csv')
    p.add_argument('--policy-file', type=Path, default=ROOT / 'data/reference_policy.json')
    p.add_argument('--dest', type=Path, default=OUT/'v4-pilot')
    p.add_argument('--strict', action='store_true', help='额外要求至少两个包支持，同名输出写入 strict 子目录')
    build(**vars(p.parse_args()))
