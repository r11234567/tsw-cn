"""Bind an earlier local release to an updated input by logical key and native hash."""
import argparse
import csv
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from tools import qa_check
from tools import text_ops


def entries(strings, dlc, mods):
    for slot, table in dlc.items():
        for entry_row in table['entries']:
            key, h, _, sid = entry_row[:4]
            if sid:
                yield ('dlc', table['pak'], strings[sid]['s'], slot, key, h), sid
    for pak, table in mods.get('mods', {}).items():
        for slot, rows in table.get('native_tables', {}).items():
            for entry_row in rows:
                key, h, _, sid = entry_row[:4]
                if sid:
                    yield ('mod', pak, strings[sid]['s'], slot, key, h), sid
        for key, h, sid in table.get('core_additions', []):
            yield ('mod', pak, strings[sid]['s'], mods['core_path'], key, h), sid


def read_input(z):
    return [json.loads(z.read(n+'.json')) for n in ('strings', 'dlc_tables', 'mod_tables')]


def read_release(data, folder):
    strings, dlc, mods = data
    maps = {kind: qa_check.unpack_locres_map(folder/f'TSW7-ZH-{title}.pak')
            for kind, title in [('dlc','DLC'), ('mod','Mods')]}
    carrier = qa_check.detect_mod_additions_slot(maps['mod'], mods, dlc)
    for ident, sid in entries(*data):
        kind, pak, src, slot, key, h = ident
        physical = carrier if kind == 'mod' and slot == mods['core_path'] else slot
        actual, zh = maps[kind][physical][key]
        if actual != h or not zh:
            raise ValueError(f'基线键不匹配 {pak} {physical} {key}')
        yield ident, sid, physical, zh


def approvals(path):
    if path:
        with path.open(encoding='utf-8-sig', newline='') as handle:
            for row in csv.DictReader(handle):
                yield (*[row[k] for k in ('scope','pak','source','slot','key')], int(row['hash'])), row['zh']


def add_vehicle_aliases(inputs, retained, aliases):
    """Transfer unanimous same-table translations to verified runtime menu aliases."""
    additions = {}
    for ident in inputs:
        kind, pak, src, slot, key, h = ident
        if kind != 'dlc' or ident in retained:
            continue
        originals = aliases.get(slot, {}).get(key)
        if not originals:
            continue
        values = {retained.get((kind,pak,src,slot,original,h)) for original in originals}
        if len(values) == 1 and None not in values:
            additions[ident] = values.pop()
    retained.update(additions)
    return len(additions)


def build(previous, folder, current, output, edits=None):
    approved = dict(approvals(edits))
    with ZipFile(previous) as old, ZipFile(current) as new:
        inputs = dict(entries(*read_input(new)))
        retained = {}
        for ident, _, _, zh in read_release(read_input(old), folder):
            if ident in inputs and not text_ops.hard_rejection_reasons(ident[2], zh):
                retained[ident] = zh
        aliases = json.loads(new.read('meta.json')).get('vehicle_aliases', {})
        added = add_vehicle_aliases(inputs, retained, aliases)
        if added:
            print(f'补齐 {added} 个车辆菜单资源键')
        for ident, zh in approved.items():
            if retained.get(ident) != zh:
                raise ValueError(f'定稿未命中或原文/译文已变化 {ident}')
        rows = [[kind,pak,sid,slot,key,h,retained[ident],ident in approved]
                for ident, sid in inputs.items() if ident in retained
                for kind,pak,src,slot,key,h in [ident]]
        print(f'继承 {len(rows)} 键，核准 {len(approved)} 键，其余 {len(inputs)-len(rows)} 键重新规划')
        with ZipFile(output, 'x', compression=ZIP_DEFLATED) as out:
            for name in new.namelist():
                if name != 'baseline.json':
                    out.writestr(name, new.read(name))
            out.writestr('baseline.json', json.dumps(rows, ensure_ascii=False, separators=(',',':')))


def verify(current, folder, edits, report):
    expected = dict(approvals(edits))
    hits = set()
    with ZipFile(current) as z, report.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(['scope','pak','source','slot','key','hash','physical','zh'])
        for ident, _, physical, zh in read_release(read_input(z), folder):
            if ident in expected:
                if zh != expected[ident]:
                    raise ValueError(f'回读译文不同 {ident}')
                hits.add(ident)
                writer.writerow([*ident,physical,zh])
    if hits != expected.keys():
        raise ValueError(f'缺少定稿 {list(expected.keys()-hits)[:3]}')
    print(f'回读命中 {len(hits)} 键，其中 Mod {sum(k[0]=="mod" for k in hits)} 键')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous', type=Path)
    parser.add_argument('--folder', type=Path, required=True)
    parser.add_argument('--current', type=Path, required=True)
    parser.add_argument('--edits', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.previous:
        build(args.previous, args.folder, args.current, args.output, args.edits)
    elif args.edits:
        verify(args.current, args.folder, args.edits, args.output)
    else:
        parser.error('回读时需要 --edits')
