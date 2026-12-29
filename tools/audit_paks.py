"""Read-only PAK audit using the current locale reader and QA tools."""
from __future__ import annotations

import csv
import io
import json
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZipFile

from tswloc import locres
from tools import qa_check, text_ops

REPAK = qa_check.REPAK


def audit_paks(
    input_zip: Path,
    dlc_pak: Path | None = None,
    mods_pak: Path | None = None,
    *,
    repak_bin: Path = REPAK,
    out_csv: Path | None = None,
) -> dict:
    """Audit built DLC and/or Mods .pak files offline against the extraction ZIP."""
    if not dlc_pak and not mods_pak:
        raise ValueError('请至少指定 --dlc-pak 或 --mods-pak 之一进行核对。')
    if not repak_bin.is_file():
        import shutil
        found = shutil.which('repak')
        if not found:
            raise FileNotFoundError(f'Missing repak binary at {repak_bin}')
        repak_bin = Path(found)

    with ZipFile(input_zip) as zf:
        strings = json.loads(zf.read('strings.json'))
        dlc_tables = json.loads(zf.read('dlc_tables.json'))
        mod_tables = json.loads(zf.read('mod_tables.json'))

    dlc_map = qa_check.unpack_locres_map(dlc_pak, repak_bin) if dlc_pak else {}
    mod_map = qa_check.unpack_locres_map(mods_pak, repak_bin) if mods_pak else {}

    struct_counts = Counter()
    hard_counts = Counter()
    soft_counts = Counter()
    station_variants = defaultdict(lambda: defaultdict(set))
    route_targets = defaultdict(dict)
    targets = {}
    target_strings = {}
    seen_hard_sids: set[str] = set()
    hard_rows: list[dict] = []
    soft_rows: list[dict] = []
    struct_rows: list[dict] = []
    checked = 0

    def inspect_entry(kind: str, pak_name: str, tables_map: dict, slot: str, key: str, expected_hash: int, sid: str | None, literal: str | None):
        nonlocal checked
        checked += 1
        tbl = tables_map.get(slot)
        if tbl is None or key not in tbl:
            struct_counts['missing_key'] += 1
            struct_rows.append({
                'severity': 'STRUCT', 'kind': kind, 'pak': pak_name, 'slot': slot, 'key': key,
                'issues': 'missing_key', 'source': strings[sid]['s'] if sid else (literal or ''), 'zh': '', 'hint': '缺少本地化键',
            })
            return
        actual_hash, zh = tbl[key]
        if actual_hash != expected_hash:
            struct_counts['hash_mismatch'] += 1
            struct_rows.append({
                'severity': 'STRUCT', 'kind': kind, 'pak': pak_name, 'slot': slot, 'key': key,
                'issues': 'hash_mismatch', 'source': strings[sid]['s'] if sid else (literal or ''), 'zh': zh, 'hint': '原文哈希不一致',
            })
        if sid is None:
            if zh != literal:
                struct_counts['literal_changed'] += 1
                struct_rows.append(dict(severity='STRUCT', kind=kind, pak=pak_name, slot=slot, key=key,
                                        issues='literal_changed', source=literal, zh=zh, hint='固定文本与输入包不符'))
            return
        src = strings[sid]['s']
        identity = (kind, pak_name, slot, key)
        targets[identity] = zh
        target_strings[identity] = strings[sid]
        edit = dlc_tables.get(slot, {}).get('key_edits', {}).get(key) if kind == 'DLC' else None
        if edit and edit == [expected_hash, src, zh, 'preserve']:
            return
        route_targets[pak_name][identity] = zh
        qa_check.record_service_stations(src, zh, station_variants[pak_name])

        hard = text_ops.hard_rejection_reasons(src, zh, mode='general')
        if hard:
            for tag in hard:
                hard_counts[tag] += 1
            seen_hard_sids.add(sid)
            hard_rows.append({
                'severity': 'HARD', 'kind': kind, 'pak': pak_name, 'slot': slot, 'key': key,
                'issues': '|'.join(hard), 'source': src, 'zh': zh,
                'hint': text_ops.describe_defects(src, zh, hard),
            })
            return

        soft = text_ops.audit_translation(src, zh)
        if soft:
            for tag in soft:
                soft_counts[tag] += 1
            if len(soft_rows) < 5000:
                soft_rows.append({
                    'severity': 'WARN', 'kind': kind, 'pak': pak_name, 'slot': slot, 'key': key,
                    'issues': '|'.join(soft), 'source': src, 'zh': zh, 'hint': '',
                })

    if dlc_pak:
        for slot, tbl_meta in dlc_tables.items():
            if slot not in dlc_map:
                struct_counts['missing_table'] += 1
                struct_rows.append({
                    'severity': 'STRUCT', 'kind': 'DLC', 'pak': tbl_meta['pak'], 'slot': slot, 'key': '',
                    'issues': 'missing_table', 'source': '', 'zh': '', 'hint': '缺少 .locres 表',
                })
                continue
            for entry_row in tbl_meta['entries']:
                key, h, literal, sid = entry_row[:4]
                inspect_entry('DLC', tbl_meta['pak'], dlc_map, slot, key, h, sid, literal)

    if mods_pak:
        additions_slot = qa_check.detect_mod_additions_slot(mod_map, mod_tables, dlc_tables)
        for mod_name, mod_data in mod_tables.get('mods', {}).items():
            for slot, rows in mod_data.get('native_tables', {}).items():
                for entry_row in rows:
                    key, h, literal, sid = entry_row[:4]
                    inspect_entry('MOD', mod_name, mod_map, slot, key, h, sid, literal)
            for key, h, sid in mod_data.get('core_additions', []):
                inspect_entry('MOD', mod_name, mod_map, additions_slot, key, h, sid, None)

    drift_map = {}
    for pak_name, variants in station_variants.items():
        for st, vs in variants.items():
            if len(vs) > 1:
                struct_counts['inconsistent_station'] += 1
                struct_rows.append({
                    'severity': 'STRUCT', 'kind': 'STATION', 'pak': pak_name, 'slot': '', 'key': '',
                    'issues': 'inconsistent_station', 'source': st, 'zh': ' | '.join(sorted(vs)), 'hint': '站名译法不一致',
                })
        canonical = {st: next(iter(vs)) for st, vs in variants.items() if len(vs) == 1}
        drift_map.update(text_ops.find_station_consistency_issues(route_targets[pak_name], target_strings, canonical))
    if drift_map:
        soft_counts['station_drift'] += len(drift_map)
        for sid, hints in drift_map.items():
            if len(soft_rows) < 5000:
                kind, pak_name, slot, key = sid
                soft_rows.append({
                    'severity': 'WARN', 'kind': kind, 'pak': pak_name, 'slot': slot, 'key': key,
                    'issues': 'station_drift', 'source': target_strings[sid]['s'], 'zh': targets[sid],
                    'hint': '；'.join(hints),
                })

    all_rows = struct_rows + hard_rows + soft_rows
    if out_csv is not None:
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        buf = io.StringIO(newline='')
        w = csv.DictWriter(buf, ['severity', 'kind', 'pak', 'slot', 'key', 'issues', 'source', 'zh', 'hint'])
        w.writeheader()
        w.writerows(all_rows)
        out_csv.write_bytes(buf.getvalue().encode('utf-8-sig'))

    return {
        'checked_entries': checked,
        'struct_counts': dict(struct_counts),
        'hard_counts': dict(hard_counts),
        'hard_unique_count': len(seen_hard_sids),
        'soft_counts': dict(soft_counts),
        'hard_rows': hard_rows,
        'struct_rows': struct_rows,
    }


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--dlc-pak', type=Path)
    parser.add_argument('--mods-pak', type=Path)
    parser.add_argument('--out', type=Path, default=Path('output/audit_report.csv'))
    args = parser.parse_args()
    if not (args.dlc_pak or args.mods_pak):
        parser.error('Supply --dlc-pak or --mods-pak')
    result = audit_paks(args.input, dlc_pak=args.dlc_pak, mods_pak=args.mods_pak, out_csv=args.out)
    print(result['checked_entries'], result['struct_counts'], result['hard_counts'], args.out)
