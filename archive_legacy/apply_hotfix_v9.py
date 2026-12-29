"""One-shot verified hotfix for V9 DLC PAKs: fixes all P1 operational errors + '超控控制' tautology.

Usage:
    python apply_hotfix_v9.py
    python apply_hotfix_v9.py --base output/hotfix_v9_base --out output/hotfix_v9
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import subprocess
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

from tools import locres

ROOT = Path(__file__).resolve().parents[1]
REPAK = ROOT / 'tools' / 'repak.exe'
DEFAULT_BASE = ROOT / 'output' / 'hotfix_v9_base'
DEFAULT_OUT = ROOT / 'output' / 'hotfix_v9'
V9_INPUT_ZIP = ROOT / 'output' / 'v9' / 'TSW7-V9-Full-Input.zip'
V21_AUDIT_ZIP = ROOT / 'output' / 'TSW7-Official-Audit-Results-official-audit-v21.zip'

COUPLING_BAD_RE = re.compile(r'过近|太近|在连挂距离内|已在连挂范围|在连挂范围内停车')
COUPLING_FIXED_ZH = '你停车位置未进入连挂范围。缓解制动并施加牵引，向前靠近。'

EXACT_KEY_FIXES: dict[tuple[str, str], tuple[str, str]] = {
    # (locres_basename, key) -> (category, new_zh)
    ('CRG_KasselWurzburg_Expert_Gameplay.locres', '/7B8737AC476E652D519AB4B07E0DF864'): (
        'P1_按钮模式左右', '在空气制动（pn）下缓解列车制动'
    ),
    ('NRM_DB_BR422.locres', '/FD2D07DD4FD11F37807CECB2059B7A3B'): (
        'P1_按钮模式左右', '打开/关闭右侧乘客门'
    ),
    ('TSG_Vossloh_G6_Gameplay.locres', '/C1780AB7462502243A38E3957BC66F90'): (
        'P1_按钮模式左右', '按下左方向键将摄像机视角更改为 MTD 视角'
    ),
    ('ManchesterGlossop_Route_Gameplay.locres', '/2A55ED64488DA8C1B0168FB823739EB1'): (
        'P1_目的地车次', '6F36 布林德尔希思—朗科恩福利巷'
    ),
    ('CTP_KolnAachen.locres', '/981A697B4328D7C9243F41B33078B91B'): (
        'P1_目的地车次', 'RB27 10645 明兴格拉德巴赫火车总站—林茨（莱茵）'
    ),
    ('KolnAachen_Route_Gameplay.locres', '/BB350126410D3DDD515204ABEF063CDC'): (
        'P1_目的地车次', 'RB27 10645 明兴格拉德巴赫火车总站—林茨（莱茵）'
    ),
    ('LFR_DB_BR103.locres', '/41D12A464C187A1CCDE23191B1E000C2'): ('P1_变量占位符', '{Step}'),
    ('LFR_DB_BR103.locres', '/4E8B55B94C489773698915ABBB6C3E20'): ('P1_变量占位符', '{Step}'),
    ('LFR_DB_BR110.locres', '/988139D84663783E13C66A880181704A'): ('P1_变量占位符', '{Step}'),
}

BAKERLOO_HEADCODE_FIXES: dict[str, tuple[str, str]] = {
    '/4E1C00084B50EFC8EC3ADBB5370A8649': ('240-10', '204-10'),
    '/519FD69F45E918A54A7CEB864690E130': ('201D-10', '202D-10'),
    '/5FE8CCE5492E77BCBF68BE81F354BBDE': ('225-16', '222-16'),
    '/6FBF93F84EC0CA64FFE71DA58B33DD2A': ('240-22', '204-22'),
    '/A96300014498B06ED56B18B84FB76A7B': ('201D-1', '202D-1'),
    '/BBB5F5BA42D61C20A8FD3C998B5D7308': ('201D-12', '202D-12'),
    '/CCBE23154D452B3A6D6704B37BAF6EE9': ('201D-14', '202D-14'),
    '/E8F2297A49BE3A9B110AD3AD434B69D7': ('201D-13', '202D-13'),
}

CIRCUIT_BREAKER_EXACT_ZH: dict[str, str] = {
    '主电路断路器打开了。试试重新关掉主电路断路器。': '主电路断路器已断开。请尝试重新合上主电路断路器。',
    '打开然后再关闭主电路断路器': '先断开再合上主电路断路器',
    '当电路断电器开启时，关闭 LZB/PZB 列车保护系统断流阀以缓解紧急制动。': '当电路断路器断开时，关闭 LZB/PZB 列车保护系统断流阀以缓解紧急制动。',
    '当电路断电器开启时，关闭失知制动断流阀以缓解紧急制动。': '当电路断路器断开时，关闭失知制动断流阀以缓解紧急制动。',
}


def load_en_lookup() -> dict[tuple[str, str], str]:
    en_map: dict[tuple[str, str], str] = {}
    if V9_INPUT_ZIP.is_file():
        with zipfile.ZipFile(V9_INPUT_ZIP) as zf:
            strings = json.loads(zf.read('strings.json'))
            dlc_tables = json.loads(zf.read('dlc_tables.json'))
            for slot, tbl in dlc_tables.items():
                entries = tbl.get('entries', {})
                if isinstance(entries, dict):
                    for k, v in entries.items():
                        if isinstance(v, list) and len(v) >= 3 and v[2] is not None:
                            rec = strings.get(v[2])
                            if rec and rec.get('s'):
                                en_map[(slot, k)] = rec['s']
                elif isinstance(entries, list):
                    for row in entries:
                        if isinstance(row, list) and len(row) >= 4 and row[3] is not None:
                            rec = strings.get(row[3])
                            if rec and rec.get('s'):
                                en_map[(slot, row[0])] = rec['s']
    if V21_AUDIT_ZIP.is_file():
        with zipfile.ZipFile(V21_AUDIT_ZIP) as zf:
            with io.TextIOWrapper(zf.open('03_full_audit_detail.csv'), encoding='utf-8-sig') as f:
                for row in csv.DictReader(f):
                    slot = (row.get('slot') or '').replace('\\', '/').strip()
                    if slot and '/zh/' not in slot and slot.endswith('.locres'):
                        p, _, fn = slot.rpartition('/')
                        slot = f'{p}/zh/{fn}' if p else f'zh/{fn}'
                    k = (row.get('loc_key') or '').strip()
                    if slot and k and row.get('en'):
                        en_map.setdefault((slot, k), row['en'])
    return en_map


def compute_fix(slot: str, key: str, en: str, zh: str) -> tuple[str, str] | None:
    fname = slot.rsplit('/', 1)[-1]

    # 1. Exact key fixes (BR101 pn, NRM right door, G6 left arrow, Glossop 6F36, Linz, {Step})
    if (fname, key) in EXACT_KEY_FIXES:
        cat, new_zh = EXACT_KEY_FIXES[(fname, key)]
        return (cat, new_zh) if new_zh != zh else None

    # 2. Bakerloo headcode mismatches (8 keys)
    if fname == 'Bakerloo_Route_Gameplay.locres' and key in BAKERLOO_HEADCODE_FIXES:
        bad_hc, good_hc = BAKERLOO_HEADCODE_FIXES[key]
        if bad_hc in zh:
            return ('P1_目的地车次', zh.replace(bad_hc, good_hc, 1))

    # 3. MarseilleAvignon Service Retention regression (15 keys)
    if fname == 'MarseilleAvignon_Route_Gameplay.locres' and zh == '按下保持制动按钮':
        return ('P1_按钮模式左右', '按下保持运行按钮')

    # 4. PrestonCrewe Runcorn -> 兰开斯特 (11 keys, guarded strictly by EN containing Runcorn)
    if fname == 'WCMLCrewePres_Route_Gameplay.locres' and '兰开斯特' in zh and 'Runcorn' in en:
        return ('P1_目的地车次', zh.replace('兰开斯特', '朗科恩'))

    # 5. Circuit breaker open/close reversals (20 keys)
    if zh in CIRCUIT_BREAKER_EXACT_ZH:
        return ('P1_断路器', CIRCUIT_BREAKER_EXACT_ZH[zh])

    # 6. Coupling distance reversals (176 keys)
    if ('靠近' in zh or '连挂' in zh or '车钩' in zh) and COUPLING_BAD_RE.search(zh):
        return ('P1_连挂距离', COUPLING_FIXED_ZH)

    # 7. Self-inflicted post-processing tautology: 超控控制 -> 超控
    if '超控控制' in zh:
        return ('热修_超控控制', zh.replace('超控控制', '超控'))

    return None


def unpack(pak: Path, dest: Path) -> dict[str, Path]:
    subprocess.run([str(REPAK), 'unpack', str(pak), '-o', str(dest), '-q'], check=True)
    return {p.relative_to(dest).as_posix(): p for p in dest.rglob('*') if p.is_file()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=DEFAULT_BASE)
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    en_map = load_en_lookup()
    print(f'Loaded EN lookup entries: {len(en_map):,}')

    all_changes: list[dict] = []
    cat_counts: Counter = Counter()

    with tempfile.TemporaryDirectory(prefix='tsw7_hotfix_v9_') as tmp_s:
        work = Path(tmp_s)
        for pak_name in ('TSW7-ZH-DLC.pak', 'TSW7-ZH-OfficialOverhaul_P.pak'):
            src_pak = args.base / pak_name
            if not src_pak.is_file():
                raise FileNotFoundError(f'Missing base pak: {src_pak}')
            stage = work / (pak_name + '.src')
            files = unpack(src_pak, stage)
            modified_tables: dict[str, dict] = {}
            pak_edits = 0

            for rel, fpath in sorted(files.items()):
                if not rel.endswith('.locres'):
                    continue
                table = locres.read(fpath)
                changed = False
                for key, (hv, zh) in list(table.items()):
                    en = en_map.get((rel, key), '')
                    res = compute_fix(rel, key, en, zh)
                    if res is None:
                        continue
                    cat, new_zh = res
                    if new_zh == zh:
                        continue
                    table[key] = (hv, new_zh)
                    changed = True
                    pak_edits += 1
                    cat_counts[cat] += 1
                    all_changes.append({
                        'file': pak_name,
                        'slot': rel,
                        'key': key,
                        'hash': hv,
                        'category': cat,
                        'source': en,
                        'old_zh': zh,
                        'zh': new_zh,
                    })
                if changed:
                    locres.save(fpath, table)
                    modified_tables[rel] = table

            dst_pak = args.out / pak_name
            if pak_edits == 0:
                dst_pak.write_bytes(src_pak.read_bytes())
                print(f'{pak_name}: 0 edits (copied as-is)')
                continue

            subprocess.run(
                [str(REPAK), 'pack', str(stage), str(dst_pak), '--version', 'V11', '--compression', 'Zlib', '-q'],
                check=True,
            )

            # Full round-trip verification
            rebuilt = unpack(dst_pak, work / (pak_name + '.verify'))
            if rebuilt.keys() != files.keys():
                raise RuntimeError(f'File list mismatch after repack: {pak_name}')
            for rel, rp in rebuilt.items():
                if rel in modified_tables:
                    if locres.read(rp) != modified_tables[rel]:
                        raise RuntimeError(f'Locres round-trip mismatch: {pak_name} {rel}')
                else:
                    if rp.read_bytes() != files[rel].read_bytes():
                        raise RuntimeError(f'Unmodified file changed: {pak_name} {rel}')

            print(f'{pak_name}: applied {pak_edits} edits across {len(modified_tables)} tables; all {len(files)} files verified.')

    csv_path = args.out / 'hotfix_v9_changes.csv'
    with csv_path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['file', 'slot', 'key', 'hash', 'category', 'source', 'old_zh', 'zh'])
        writer.writeheader()
        writer.writerows(all_changes)

    print('\nSummary by category:')
    for cat, cnt in sorted(cat_counts.items()):
        print(f'  {cat}: {cnt}')
    print(f'Total edits: {len(all_changes)} | Log: {csv_path}')


if __name__ == '__main__':
    main()
