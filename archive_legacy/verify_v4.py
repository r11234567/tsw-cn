"""Offline V4 release checks. Stock output never consults a translated PAK or TXT."""
import argparse
import csv
import hashlib
import json
import sqlite3
import subprocess
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

from archive_legacy import audit_repair
from tools import locres
from tools import qa_check
from extract_pack import CACHE_DIR, REPAK, discover_steam_tsw7, pak_stat
from tools.filter_official import dump_csv, rejected
from tools.official_sources import PREFIX
from tools.text_ops import text_sha16

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'output'


def check(condition, message):
    if not condition:
        raise ValueError(message)


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        yield from csv.DictReader(stream)


def original(pak, dlc):
    root = CACHE_DIR/'extracted'/'DLC'/(PREFIX + pak)
    stamp = json.loads((root/'.cache_stamp.json').read_text(encoding='utf-8'))
    check(pak_stat(dlc/(root.name+'.pak')) == (stamp['size'], stamp['mtime_ns']),
          f'原包已变，请重新提取 {pak}')
    return root


def verify_reference(report, memory, policy):
    uri = (report/'official_evidence.sqlite').resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        checked = set()
        for sid, source, zh, pak in db.execute('SELECT * FROM origins'):
            check(sid == text_sha16(source) and memory.get(sid) == zh
                  and pak not in policy['hold_paks'] and not rejected(source, zh, policy['reject_pairs']),
                  f'异常引用 {sid} {pak}')
            checked.add(sid)
        check(checked == memory.keys(), '部分官中记忆缺少出处')
        sources = set(db.execute('SELECT sid,pak FROM origins'))
        approved = 0
        for sid,pak,source,lang,zh,h in db.execute('SELECT sid,pak,source,src_lang,zh,native_hash FROM approved'):
            check(lang in ('en','en-GB') and locres.native_hash(source)==h
                  and memory.get(sid)==zh and sid==text_sha16(source), f'引用键来源不符 {sid}')
            sources.discard((sid,pak))
            approved += 1
        check(not sources, '引用包缺少可追溯键')
        return dict(memory=len(checked), evidence=db.execute('SELECT COUNT(*) FROM evidence').fetchone()[0],
                    approved_keys=approved)


def cold_plan(archive, meta, tables, memory):
    strings = json.loads(archive.read('strings.json'))
    with tempfile.TemporaryDirectory(dir=CACHE_DIR) as tmp:
        ns = audit_repair._load_colab_namespace(Path(tmp),'v4.zip','cold',reuse_drive_tm=False)
        ns['META'] = meta
        ns['ZIP_CURATED_OVERRIDES'] = json.loads(archive.read('curated_overrides.json'))
        ns['ZIP_DICTIONARIES'] = json.loads(archive.read('dictionaries.json'))
        plan = ns['compute_work_plan'](strings,tables,json.loads(archive.read('mod_tables.json')),
            memory,json.loads(archive.read('glossary.json')),use_imported_paks=False)
        for (_,sid),zh in plan['resolved_scoped'].items():
            check(not ns['_blocked_pair'](strings[sid]['s'],zh),f'已知错译回流 {sid}')
        return dict(unique=len(strings), intersect=len(strings.keys() & memory.keys()),
                    official=plan['layer_counts']['official_mem'], station=len(plan['station_queue']),
                    individual=len(plan['individual_queue']))


def stock_package(out, dlc, tables, fixes):
    resources = {}
    counts = Counter()
    for state, pak, slot, key, h, source, before, after, reason in fixes:
        if state != 'apply':
            continue
        if slot not in resources:
            check(tables[slot]['pak'] == pak, slot)
            resources[slot] = locres.read(original(pak, dlc)/slot)
        check(locres.native_hash(source) == h and resources[slot].get(key) == (h, before),
              f'原包与修复清单不一致 {slot} {key}')
        resources[slot][key] = (h, after)
        counts[reason] += 1
    check(resources, '没有适用的官中修复')
    for slot, expected in resources.items():
        actual = {row[0]: (row[1], row[2]) for row in tables[slot]['entries'] if row[3] is None}
        check(actual == expected and len(tables[slot]['entries']) == len(expected),
              f'该表还包含其他修改或待译项，请分开处理 {slot}')
    dest = out/'stock-only'
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE_DIR) as tmp:
        ns = audit_repair._load_colab_namespace(Path(tmp), 'stock', 'stock-only')
        ns['OUTPUT_DIR'] = dest
        ns['build_pak_from_resources']('TSW7-ZH-StockFixes.pak', resources, REPAK)
    return resources, dict(tables=len(resources), keys=sum(map(len, resources.values())),
                           changes=sum(counts.values()), reasons=dict(counts))


def check_assets(archive, meta, regression, dlc):
    files = meta.get('binary_sources', {})
    if not files:
        return 0
    with tempfile.TemporaryDirectory(dir=CACHE_DIR) as tmp:
        subprocess.run([str(REPAK), 'unpack', str(regression/'TSW7-ZH-Assets.pak'), '-o', tmp, '-q'], check=True)
        check({p.relative_to(tmp).as_posix() for p in Path(tmp).rglob('*') if p.is_file()} == files.keys(),
              '资产清单不一致')
        for rel, item in files.items():
            raw = (original(item['pak'],dlc)/rel).read_bytes()
            check(hashlib.sha256(raw).hexdigest() == item['original_sha256'], f'原版资产发生变化 {rel}')
            check((Path(tmp)/rel).read_bytes() == archive.read('binary_patches/'+rel), rel)
    return len(files)


def compare_txt(diagnosis, dest, actual, locked):
    # The baseline compared normalized text. V4 preserves the edited TXT literally.
    history = {(x['scope'],x['pak'],x['source']):x for x in rows(diagnosis/'pak_diff.csv')}
    data, totals, old_counts = [], Counter(), Counter()
    for row in rows(diagnosis/'paired.csv'):
        ident = row['scope'],row['pak'],row['source']
        source, want = ident[2],row['gemini']
        values = actual.get(ident, set())
        if values == {want}:
            status = 'exact'
        elif values and values == locked.get(ident):
            status = 'key_decision'
        elif values and all(v.strip() == want.strip() for v in values):
            status = 'boundary_whitespace'
        else:
            status = 'review'
        totals[status] += 1
        prev = history.get(ident)
        if prev or status != 'exact':
            reason = ''
            if prev:
                old = prev['packed']
                if old == source:
                    reason = 'source_fallback'
                elif prev['matches_any_variant'] == 'True':
                    reason = 'other_txt_variant'
                elif old.replace('：',' - ') == prev['Gemini_normalized']:
                    reason = 'service_separator'
                else:
                    reason = 'other_override'
                old_counts[reason] += 1
            data.append([*ident, reason, prev['packed'] if prev else '', want, ' | '.join(sorted(values)), status])
    dump_csv(dest/'txt_comparison.csv', ['scope','pak','source','old_category','old_pak','txt','new_pak','result'], data)
    check(sum(old_counts.values()) == len(history), '旧差异清单不完整')
    return dict(status=dict(totals), old=dict(old_counts))


def regression_check(folder, archive, dlc, stock, tables, meta, diagnosis):
    d = qa_check.unpack_locres_map(folder/'TSW7-ZH-DLC.pak')
    m = qa_check.unpack_locres_map(folder/'TSW7-ZH-Mods.pak')
    mods = json.loads(archive.read('mod_tables.json'))
    strings = json.loads(archive.read('strings.json'))
    host = qa_check.detect_mod_additions_slot(m,mods,tables)
    actual, locked = defaultdict(set), defaultdict(set)
    for slot in stock:
        check(d.get(slot) == stock[slot], f'回归包覆盖了官中修复 {slot}')

    def record(scope, pak, slot, key, h, sid):
        rh, text = (d if scope == 'dlc' else m)[slot][key]
        check(rh == h, f'回读哈希错误 {slot} {key}')
        if sid:
            actual[scope,pak,strings[sid]['s']].add(text)

    locks = 0
    for slot, table in tables.items():
        for row in table['entries']:
            key, h, _, sid = row[:4]
            record('dlc',table['pak'],slot,key,h,sid)
        for key,(h,source,zh,_) in table.get('key_edits',{}).items():
            check(d[slot][key] == (h,zh), f'逐键定稿不一致 {slot} {key}')
            locked['dlc',table['pak'],source].add(zh)
            locks += 1
    for pak, table in mods['mods'].items():
        for slot, entries in table.get('native_tables',{}).items():
            for row in entries:
                key, h, _, sid = row[:4]
                record('mod',pak,slot,key,h,sid)
        for key,h,sid in table.get('core_additions',[]):
            record('mod',pak,host,key,h,sid)
    pending = list(rows(folder/'fallback.csv'))
    for r in pending:
        scope, slot = r['scope'], r['slot']
        if scope == 'mod' and slot == mods.get('core_path'):
            slot = host
        check((d if scope == 'dlc' else m)[slot][r['key']] == (int(r['hash']),r['source']),
              f"回退清单不符 {r['key']}")
    result = dict(locks=locks, assets=check_assets(archive,meta,folder,dlc),
                  fallback_keys=len(pending), fallback_sources=len({r['source'] for r in pending}))
    if diagnosis:
        result['comparison'] = compare_txt(diagnosis, folder, actual, locked)
        check(not result['comparison']['status'].get('review'), '存在未解释的 TXT 差异，见 txt_comparison.csv')
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', type=Path, default=OUTPUT/'v4'/'TSW7-V4-Input.zip')
    p.add_argument('--reports', type=Path)
    p.add_argument('--dlc-dir', type=Path, default=discover_steam_tsw7()[0])
    p.add_argument('--regression', type=Path)
    p.add_argument('--diagnosis', type=Path)
    args = p.parse_args()
    out = args.input.parent
    with ZipFile(args.input) as z:
        meta = json.loads(z.read('meta.json'))
        tables = json.loads(z.read('dlc_tables.json'))
        mem = json.loads(z.read('official_memory.json'))
        result = verify_reference(args.reports or args.input.with_suffix('.reports'), mem, meta['reference_v4']['policy'])
        result['cold'] = cold_plan(z,meta,tables,mem)
        stock, result['stock'] = stock_package(out,args.dlc_dir,tables,json.loads(z.read('stock_fixes.json')))
        if args.regression:
            result['regression'] = regression_check(args.regression,z,args.dlc_dir,stock,tables,meta,args.diagnosis)
    summary = json.dumps(result,indent=2,ensure_ascii=False)
    (out/'verification.json').write_text(summary+'\n',encoding='utf-8')
    print(summary)


if __name__ == '__main__':
    main()
