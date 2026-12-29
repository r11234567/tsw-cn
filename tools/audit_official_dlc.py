"""Temporary one-click exporter: extract ALL DLC (DLC-only, no Mods/Core) EN/DE/ZH parallel tables into one ZIP.

Reuses extract_pack.py's local pak_index_cache & unpacked .locres cache for speed.

Usage:
    python audit_official_dlc.py
    python audit_official_dlc.py --dlc-dir "E:\\SteamLibrary\\...\\DLC" --out output\\TSW7-All-DLC-EN-DE-ZH.zip

Output:
    output/TSW7-All-DLC-EN-DE-ZH.zip
        00_DLC_Index.csv        # Summary of every DLC (key counts, zh coverage, stale/untranslated counts)
        dlc/<pak>.csv           # Full EN / DE / ZH parallel table for each DLC (UTF-8-SIG for Excel)
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import extract_pack as ep
from tools.locres import read as read_locres
from tools.text_ops import HAN

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / 'output' / 'TSW7-All-DLC-EN-DE-ZH.zip'
PREFIX = 'TS2Prototype-WindowsNoEditor-'


def _safe_name(name: str) -> str:
    return re.sub(r'[^A-Za-z0-9._-]+', '_', name).strip('_') or 'unknown'


def _csv_bytes(header: list[str], rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(header)
    for r in rows:
        w.writerow(r)
    return buf.getvalue().encode('utf-8-sig')


def _run_pool(fn, items: list, max_workers: int = 6) -> list:
    if not items:
        return []
    results = [None] * len(items)
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        fut_map = {pool.submit(fn, item): idx for idx, item in enumerate(items)}
        try:
            for fut in as_completed(fut_map):
                results[fut_map[fut]] = fut.result()
        except BaseException:
            for f in fut_map:
                f.cancel()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return results


def main() -> None:
    discovered_dlc, _ = ep.discover_steam_tsw7()
    parser = argparse.ArgumentParser(
        description='一键提取全部 DLC（仅含 DLC）的中/英/德完整对照表并打包成单个 ZIP。'
    )
    parser.add_argument('--dlc-dir', type=Path, default=discovered_dlc, help='Steam TSW7 Content\\DLC 目录')
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT, help=f'输出 ZIP 路径（默认 {DEFAULT_OUT}）')
    parser.add_argument('--force-rescan', action='store_true', help='忽略本地缓存重新解包 .locres')
    args = parser.parse_args()

    t0 = time.perf_counter()
    if not ep.REPAK.is_file():
        raise FileNotFoundError(f'缺少 repak.exe: {ep.REPAK}')
    if not args.dlc_dir.is_dir():
        raise FileNotFoundError(f'找不到 DLC 目录: {args.dlc_dir}')

    dlc_paks = sorted(args.dlc_dir.glob('*.pak'))
    if not dlc_paks:
        raise FileNotFoundError(f'DLC 目录为空: {args.dlc_dir}')
    print(f'[1/3] 发现 {len(dlc_paks)} 个 DLC .pak（目录: {args.dlc_dir}）')

    ep.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    index_cache = (
        {}
        if args.force_rescan or not ep.INDEX_CACHE_PATH.is_file()
        else json.loads(ep.INDEX_CACHE_PATH.read_text(encoding='utf-8'))
    )

    # 1. Index all DLC PAKs (uses pak_index_cache.json for unchanged PAKs)
    pak_paths: dict[Path, list[str]] = {}
    need_list: list[Path] = []
    for pak in dlc_paks:
        key = str(pak.resolve())
        size, mtime_ns = ep.pak_stat(pak)
        cached = index_cache.get(key)
        if not args.force_rescan and cached and cached.get('size') == size and cached.get('mtime_ns') == mtime_ns:
            pak_paths[pak] = cached['paths']
        else:
            need_list.append(pak)

    if need_list:
        print(f'      正在索引 {len(need_list)} 个未缓存 DLC...')
        def _idx(p: Path):
            local = {}
            paths = ep.list_pak(p, local, force=True)
            return p, local[str(p.resolve())], paths

        for p, entry, paths in _run_pool(_idx, need_list, max_workers=6):
            index_cache[str(p.resolve())] = entry
            pak_paths[p] = paths
        tmp_idx = ep.INDEX_CACHE_PATH.with_suffix('.json.tmp')
        tmp_idx.write_text(json.dumps(index_cache, ensure_ascii=False), encoding='utf-8')
        tmp_idx.replace(ep.INDEX_CACHE_PATH)

    # 2. Select EN / DE / ZH .locres files per DLC PAK
    wanted_locales = set(ep.LOCALES)  # en-GB, en, de, zh, zh-CN, zh-Hans
    dlc_wanted: dict[Path, list[str]] = {}
    for pak in dlc_paks:
        wanted = [
            p for p in pak_paths[pak]
            if p.endswith('.locres') and Path(p).parent.name in wanted_locales
        ]
        if wanted:
            dlc_wanted[pak] = sorted(wanted)

    print(f'[2/3] 正在读取 {len(dlc_wanted)} 个含多语种 .locres 的 DLC（优先复用本地缓存）...')

    def _unpack(pak: Path):
        return pak, ep.unpack_selected(pak, 'DLC', dlc_wanted[pak], force=args.force_rescan), dlc_wanted[pak]

    args.out.parent.mkdir(parents=True, exist_ok=True)
    index_rows: list[list] = []
    total_keys_all = 0
    total_dlc_written = 0

    with ZipFile(args.out, 'w', compression=ZIP_DEFLATED, compresslevel=6) as zf:
        for pak, root, wanted in _run_pool(_unpack, list(dlc_wanted), max_workers=6):
            pak_name = pak.stem.removeprefix(PREFIX)
            # slot -> locale -> {loc_key: (hash, text)}
            tables_by_slot: dict[str, dict[str, dict[str, tuple[int, str]]]] = defaultdict(dict)
            for rel_str in wanted:
                rel = Path(rel_str)
                locale = rel.parent.name
                slot = (rel.parent.parent / rel.name).as_posix()
                loc_file = root / rel_str
                if loc_file.is_file():
                    tables_by_slot[slot][locale] = read_locres(loc_file)

            dlc_rows: list[list] = []
            en_n = de_n = zh_ok = zh_stale = zh_no_han = zh_missing = 0

            for slot, loc_map in sorted(tables_by_slot.items()):
                en_tbl = ep.select_locales(loc_map, ('en-GB', 'en'))
                de_tbl = ep.select_locales(loc_map, ('de',))
                zh_tbl = ep.select_locales(loc_map, ('zh', 'zh-CN', 'zh-Hans'))
                all_keys = sorted(set(en_tbl) | set(de_tbl) | set(zh_tbl))

                for k in all_keys:
                    en_pair = en_tbl.get(k)
                    de_pair = de_tbl.get(k)
                    zh_pair = zh_tbl.get(k)
                    en_h, en_s = en_pair if en_pair else (0, '')
                    _, de_s = de_pair if de_pair else (0, '')
                    zh_h, zh_s = zh_pair if zh_pair else (0, '')

                    if en_s:
                        en_n += 1
                    if de_s:
                        de_n += 1

                    if not zh_s:
                        status = 'missing'
                        zh_missing += 1
                    elif not HAN.search(zh_s):
                        status = 'untranslated_no_han'
                        zh_no_han += 1
                    elif en_pair and zh_h != en_h:
                        status = 'stale_hash'
                        zh_stale += 1
                    else:
                        status = 'ok'
                        zh_ok += 1

                    dlc_rows.append([slot, k, en_s, de_s, zh_s, status])

            if not dlc_rows:
                continue

            total_dlc_written += 1
            total_keys_all += len(dlc_rows)
            cov = (zh_ok * 100.0 / en_n) if en_n else 0.0
            index_rows.append([
                pak_name,
                len(tables_by_slot),
                len(dlc_rows),
                en_n,
                de_n,
                zh_ok,
                zh_stale,
                zh_no_han,
                zh_missing,
                f'{cov:.1f}%',
            ])
            zf.writestr(
                f'dlc/{_safe_name(pak_name)}.csv',
                _csv_bytes(['locres_table', 'loc_key', 'en', 'de', 'zh', 'zh_status'], dlc_rows),
            )

        index_rows.sort(key=lambda r: r[0].lower())
        zf.writestr(
            '00_DLC_Index.csv',
            _csv_bytes(
                ['dlc_pak', 'tables', 'total_keys', 'en_keys', 'de_keys', 'zh_ok', 'zh_stale_hash', 'zh_no_han', 'zh_missing', 'zh_ok_rate'],
                index_rows,
            ),
        )

    zip_mb = args.out.stat().st_size / (1024 * 1024)
    print(f'[3/3] 完成！耗时 {time.perf_counter() - t0:.1f}s')
    print(f'      输出 ZIP: {args.out} ({zip_mb:.2f} MB)')
    print(f'      共打包 {total_dlc_written} 个 DLC，合计 {total_keys_all:,} 条中/英/德对照记录。')


if __name__ == '__main__':
    main()
