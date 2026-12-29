import argparse
import csv
import io
import json
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from tools.locres import read
from tools.text_ops import audit_translation, decompose_service

ROOT = Path(__file__).resolve().parents[1]
REPAK = ROOT / 'tools' / 'repak.exe'


def unpack_locres_map(pak_path: Path, repak_bin: Path = REPAK) -> dict[str, dict[str, tuple[int, str]]]:
    listing = [
        line.strip()
        for line in subprocess.check_output(
            [str(repak_bin), 'list', str(pak_path)], text=True, encoding='utf-8', errors='replace'
        ).splitlines()
        if line.strip().endswith('.locres')
    ]
    tables: dict[str, dict[str, tuple[int, str]]] = {}
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        subprocess.run([str(repak_bin), 'unpack', str(pak_path), '-o', str(tmp_dir), '-q'], check=True)
        for rel_str in listing:
            tables[rel_str] = read(tmp_dir.joinpath(*PurePosixPath(rel_str).parts))
    return tables


def detect_mod_additions_slot(unpacked_tables: dict, mod_tables: dict, dlc_tables: dict) -> str:
    mod_plugin_slot = 'TS2Prototype/Plugins/DLC/TSW7_ZH_Mods/Content/Localization/TSW7_ZH_Mods/zh/TSW7_ZH_Mods.locres'
    host_slot = (mod_tables.get('host_dlc') or {}).get('slot', '')
    core_path = mod_tables.get('core_path', '')
    for cand in (host_slot, mod_plugin_slot, core_path):
        if cand and cand in unpacked_tables:
            return cand
    if mod_tables.get('mods') and len(unpacked_tables) == 1:
        sole_slot = next(iter(unpacked_tables))
        if sole_slot not in dlc_tables:
            return sole_slot
    return ''


def record_service_stations(source: str, zh: str, station_variants: dict[str, set[str]]) -> None:
    parts = decompose_service(source)
    if parts and ' — ' in zh:
        prefix = parts.get('lead_ws', '') + parts['prefix']
        suffix_zh = parts['suffix_zh'] + parts.get('trail_ws', '')
        body_zh = zh[len(prefix):] if zh.startswith(prefix) else zh
        if suffix_zh and body_zh.endswith(suffix_zh):
            body_zh = body_zh[:-len(suffix_zh)]
        segs = body_zh.split(' — ')
        if len(segs) == 2:
            station_variants[parts['origin']].add(segs[0].strip())
            station_variants[parts['destination']].add(segs[1].strip())


def inspect_pak(input_zip: Path, pak_path: Path, repak_bin: Path = REPAK) -> tuple[Counter, list[dict]]:
    if not repak_bin.is_file():
        raise FileNotFoundError(f'Missing repak.exe at {repak_bin}')
    with ZipFile(input_zip) as zf:
        strings = json.loads(zf.read('strings.json'))
        dlc_tables = json.loads(zf.read('dlc_tables.json'))
        mod_tables = json.loads(zf.read('mod_tables.json'))

    unpacked_tables = unpack_locres_map(pak_path, repak_bin)

    summary = Counter()
    issues_out: list[dict] = []
    station_variants: dict[str, set[str]] = defaultdict(set)

    def check_entry(pak_name: str, slot: str, key: str, expected_hash: int, sid: str | None, literal: str | None):
        summary['checked_entries'] += 1
        tbl = unpacked_tables.get(slot)
        if tbl is None or key not in tbl:
            summary['missing_key'] += 1
            issues_out.append({
                'pak': pak_name, 'slot': slot, 'key': key, 'issues': 'missing_key',
                'source': strings[sid]['s'] if sid else (literal or ''), 'zh': '',
            })
            return
        actual_hash, zh = tbl[key]
        if actual_hash != expected_hash:
            summary['hash_mismatch'] += 1
            issues_out.append({
                'pak': pak_name, 'slot': slot, 'key': key, 'issues': 'hash_mismatch',
                'source': strings[sid]['s'] if sid else (literal or ''), 'zh': zh,
            })
        if sid is None:
            return
        src = strings[sid]['s']
        tags = audit_translation(src, zh)
        if tags:
            for t in tags:
                summary[f'qa:{t}'] += 1
            issues_out.append({
                'pak': pak_name, 'slot': slot, 'key': key, 'issues': '|'.join(tags),
                'source': src, 'zh': zh,
            })
        record_service_stations(src, zh, station_variants)

    # Detect whether this PAK is DLC or Mods based on internal paths
    additions_slot = detect_mod_additions_slot(unpacked_tables, mod_tables, dlc_tables)

    if additions_slot and additions_slot in unpacked_tables:
        summary['pak_kind_mods'] = 1
        for mod_name, mod_data in mod_tables.get('mods', {}).items():
            for slot, rows in mod_data.get('native_tables', {}).items():
                for entry_row in rows:
                    key, h, literal, sid = entry_row[:4]
                    check_entry(mod_name, slot, key, h, sid, literal)
            for key, h, sid in mod_data.get('core_additions', []):
                check_entry(mod_name, additions_slot, key, h, sid, None)
    else:
        summary['pak_kind_dlc'] = 1
        for slot, tbl_meta in dlc_tables.items():
            if slot not in unpacked_tables:
                summary['missing_table'] += 1
                issues_out.append({'pak': tbl_meta['pak'], 'slot': slot, 'key': '', 'issues': 'missing_table', 'source': '', 'zh': ''})
                continue
            for entry_row in tbl_meta['entries']:
                key, h, literal, sid = entry_row[:4]
                check_entry(tbl_meta['pak'], slot, key, h, sid, literal)

    inconsistent = {st: sorted(vars_set) for st, vars_set in station_variants.items() if len(vars_set) > 1}
    summary['inconsistent_stations'] = len(inconsistent)
    for st, variants in sorted(inconsistent.items()):
        issues_out.append({
            'pak': 'STATION_CONSISTENCY', 'slot': '', 'key': '',
            'issues': 'inconsistent_station', 'source': st, 'zh': ' | '.join(variants),
        })
    return summary, issues_out


def main(argv=None):
    parser = argparse.ArgumentParser(description='Verify a built TSW7 Chinese .pak against its input ZIP.')
    parser.add_argument('--input', required=True, type=Path, help='Input ZIP generated by extract_pack.py')
    parser.add_argument('--pak', required=True, type=Path, help='Built .pak file (e.g. TSW7-ZH-DLC.pak)')
    parser.add_argument('--out', type=Path, default=ROOT / 'output' / 'qa-report.csv', help='CSV output path')
    args = parser.parse_args(argv)

    summary, issues = inspect_pak(args.input, args.pak)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO(newline='')
    w = csv.DictWriter(buf, ['pak', 'slot', 'key', 'issues', 'source', 'zh'])
    w.writeheader()
    w.writerows(issues)
    args.out.write_bytes(buf.getvalue().encode('utf-8-sig'))
    print(f'QA finished for {args.pak.name}: {dict(summary)}')
    print(f'Flagged rows: {len(issues)} -> {args.out}')


if __name__ == '__main__':
    main()
