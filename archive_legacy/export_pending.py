"""Export pending untranslated strings per DLC / Mod as editable TXT files and re-import to manual_overrides.csv."""

import argparse
import csv
import io
import json
import re
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

from tools import text_ops

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / 'output' / 'TSW7-Clean-Input.zip'
DEFAULT_OUT_DIR = ROOT / 'output' / 'pending_export'
DEFAULT_IMPORT_OUT = ROOT / 'output' / 'scoped_candidates.csv'

_SAFE_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_UNESCAPE_RE = re.compile(r'\\([\\rn])')


def _safe_stem(name: str) -> str:
    cleaned = _SAFE_NAME_RE.sub('_', (name or 'unknown').strip()).strip(' .')
    return cleaned or 'unknown'


def _escape_line(text: str) -> str:
    return text.replace('\\', '\\\\').replace('\r', '\\r').replace('\n', '\\n')


def _unescape_line(text: str) -> str:
    return _UNESCAPE_RE.sub(lambda m: {'\\': '\\', 'r': '\r', 'n': '\n'}[m.group(1)], text)


def _collect_pak_sids(dlc_tables: dict, mod_tables: dict, strings: dict, *,
                      skip_locked=False) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    dlc_by_pak: dict[str, set[str]] = defaultdict(set)
    for tbl in dlc_tables.values():
        pak = tbl.get('pak') or 'unknown_dlc'
        for entry_row in tbl.get('entries', ()):
            _k, _h, _lit, sid = entry_row[:4]
            if sid and sid in strings:
                if skip_locked and tbl.get('key_edits', {}).get(_k, [])[:2] == [_h, strings[sid]['s']]:
                    continue
                dlc_by_pak[pak].add(sid)

    mod_by_pak: dict[str, set[str]] = defaultdict(set)
    for mod_name, mod_data in mod_tables.get('mods', {}).items():
        for rows in mod_data.get('native_tables', {}).values():
            for entry_row in rows:
                _k, _h, _lit, sid = entry_row[:4]
                if sid and sid in strings:
                    mod_by_pak[mod_name].add(sid)
        for _k, _h, sid in mod_data.get('core_additions', ()):
            if sid and sid in strings:
                mod_by_pak[mod_name].add(sid)
    return dict(dlc_by_pak), dict(mod_by_pak)


def export_pending(
    input_zip: Path,
    out_dir: Path,
    *,
    include_official: bool = False,
    with_de: bool = False,
) -> dict:
    """Export per-DLC and per-Mod EN:/ZH: TXT files plus index.csv and all_unique_pending.csv."""
    with ZipFile(input_zip) as zf:
        strings = json.loads(zf.read('strings.json'))
        dlc_tables = json.loads(zf.read('dlc_tables.json'))
        mod_tables = json.loads(zf.read('mod_tables.json'))
        official_mem = json.loads(zf.read('official_memory.json'))

    dlc_by_pak, mod_by_pak = _collect_pak_sids(dlc_tables, mod_tables, strings, skip_locked=True)
    dlc_dir = out_dir / 'txt_by_dlc'
    mod_dir = out_dir / 'txt_by_mod'
    dlc_dir.mkdir(parents=True, exist_ok=True)
    mod_dir.mkdir(parents=True, exist_ok=True)

    # Clear stale .txt files from earlier exports while leaving anything else untouched
    for old_dir in (dlc_dir, mod_dir):
        for old_f in old_dir.glob('*.txt'):
            old_f.unlink()

    def _sort_key(sid: str):
        s = strings[sid]['s']
        return (text_ops.clustering_stem_key(s), s.lower(), sid)

    index_rows: list[dict] = []
    exported_sids: set[str] = set()
    dlc_files = 0
    mod_files = 0

    for scope_name, pak_map, target_dir in (
        ('dlc', dlc_by_pak, dlc_dir),
        ('mod', mod_by_pak, mod_dir),
    ):
        for pak in sorted(pak_map, key=str.lower):
            all_sids = pak_map[pak]
            if include_official:
                pending_sids = sorted(all_sids, key=_sort_key)
                skipped = 0
            else:
                pending_sids = sorted((sid for sid in all_sids if sid not in official_mem), key=_sort_key)
                skipped = len(all_sids) - len(pending_sids)

            if not pending_sids:
                index_rows.append({
                    'scope': scope_name,
                    'pak': pak,
                    'total_unique': len(all_sids),
                    'official_skipped': skipped,
                    'to_translate': 0,
                    'file': '',
                })
                continue

            fname = f'{_safe_stem(pak)}.txt'
            out_path = target_dir / fname
            lines: list[str] = []
            for sid in pending_sids:
                rec = strings[sid]
                exported_sids.add(sid)
                lines.append(f"EN: {_escape_line(rec['s'])}")
                if with_de and rec.get('de'):
                    lines.append(f"DE: {_escape_line(rec['de'])}")
                lines.append('ZH: ')
                lines.append('')
            out_path.write_text('\n'.join(lines), encoding='utf-8')
            if scope_name == 'dlc':
                dlc_files += 1
            else:
                mod_files += 1
            index_rows.append({
                'scope': scope_name,
                'pak': pak,
                'total_unique': len(all_sids),
                'official_skipped': skipped,
                'to_translate': len(pending_sids),
                'file': out_path.relative_to(out_dir).as_posix(),
            })

    index_csv = out_dir / 'index.csv'
    buf = io.StringIO(newline='')
    w = csv.DictWriter(buf, ['scope', 'pak', 'total_unique', 'official_skipped', 'to_translate', 'file'])
    w.writeheader()
    w.writerows(index_rows)
    index_csv.write_bytes(buf.getvalue().encode('utf-8-sig'))

    unique_csv = out_dir / 'all_unique_pending.csv'
    buf_u = io.StringIO(newline='')
    wu = csv.DictWriter(buf_u, ['sid', 'scopes', 'paks', 'source', 'de', 'zh'])
    wu.writeheader()
    for sid in sorted(exported_sids, key=_sort_key):
        rec = strings[sid]
        wu.writerow({
            'sid': sid,
            'scopes': '|'.join(rec.get('scopes', ())),
            'paks': '|'.join(rec.get('paks', ())),
            'source': rec['s'],
            'de': rec.get('de', ''),
            'zh': '',
        })
    unique_csv.write_bytes(buf_u.getvalue().encode('utf-8-sig'))

    return {
        'dlc_files': dlc_files,
        'mod_files': mod_files,
        'unique_strings': len(exported_sids),
        'index_rows': len(index_rows),
        'index_csv': index_csv,
        'unique_csv': unique_csv,
    }


def _parse_txt_blocks(path: Path) -> list[tuple[str, str]]:
    """Parse EN:/ZH: blocks from an exported TXT file, returning (source, zh) pairs with non-empty ZH."""
    pairs: list[tuple[str, str]] = []
    cur_en: str | None = None
    for raw_line in path.read_text(encoding='utf-8-sig').splitlines():
        if raw_line.startswith('EN:'):
            en_val = raw_line[4:] if raw_line.startswith('EN: ') else raw_line[3:]
            cur_en = _unescape_line(en_val)
        elif raw_line.startswith('ZH:'):
            zh_raw = raw_line[4:] if raw_line.startswith('ZH: ') else raw_line[3:]
            if cur_en is not None and zh_raw.strip():
                pairs.append((cur_en, _unescape_line(zh_raw)))
            cur_en = None
    return pairs


def import_pending_txts(
    export_dir: Path,
    out_csv: Path,
    *,
    merge_existing: bool = True,
) -> dict:
    """Import filled ZH: translations from txt_by_dlc/ and txt_by_mod/ into manual_overrides.csv."""
    merged = {}
    if merge_existing and out_csv.is_file():
        with out_csv.open('r', encoding='utf-8-sig', newline='') as f:
            for row in csv.DictReader(f):
                s, z = row.get('source'), row.get('zh')
                if s and z:
                    merged[tuple(row.get(k) or '' for k in ('scope','pak','slot','key','hash')) + (s,)] = z

    txt_files = sorted(
        list((export_dir / 'txt_by_dlc').glob('*.txt')) + list((export_dir / 'txt_by_mod').glob('*.txt'))
    )
    imported = 0
    conflicts: list[tuple[str, str, str, str]] = []
    seen_here: dict[str, tuple[str, str]] = {}
    seen_local = {}
    original_names = {}
    if (export_dir/'index.csv').is_file():
        with (export_dir/'index.csv').open(encoding='utf-8-sig', newline='') as f:
            original_names = {row['file']:row['pak'] for row in csv.DictReader(f) if row['file']}
    for txt_path in txt_files:
        for src, zh in _parse_txt_blocks(txt_path):
            imported += 1
            prev = seen_here.get(src)
            if prev and prev[0] != zh:
                conflicts.append((src, prev[1], prev[0], f'{txt_path.name}: {zh}'))
            seen_here[src] = (zh, txt_path.name)
            pak = original_names.get(txt_path.relative_to(export_dir).as_posix(),txt_path.stem)
            identity = (txt_path.parent.name.removeprefix('txt_by_'),pak,'','','',src)
            if seen_local.setdefault(identity,zh) != zh:
                raise ValueError(f'同包原文冲突，需提供逐键译文: {pak} {src!r}')
            merged[identity] = zh

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO(newline='')
    w = csv.writer(buf)
    w.writerow(['scope','pak','slot','key','hash','source','zh'])
    for identity, zh in merged.items():
        w.writerow([*identity, zh])
    out_csv.write_bytes(buf.getvalue().encode('utf-8-sig'))
    return {
        'files_scanned': len(txt_files),
        'imported_entries': imported,
        'total_rows': len(merged),
        'conflicts': conflicts,
        'out_csv': out_csv,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description='TSW7 待译文本按 DLC/Mod 导出与回导工具')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_exp = sub.add_parser('export', help='将输入 ZIP 中的待译文本按 DLC / Mod 导出为 EN:/ZH: TXT')
    p_exp.add_argument('--input', type=Path, default=DEFAULT_INPUT, help='extract_pack.py 生成的输入 ZIP 路径')
    p_exp.add_argument('--out-dir', type=Path, default=DEFAULT_OUT_DIR, help='导出目录（默认 output/pending_export）')
    p_exp.add_argument('--include-official', action='store_true', help='包含已命中官方简中记忆库的条目（默认跳过）')
    p_exp.add_argument('--with-de', action='store_true', help='在 EN 与 ZH 之间附加 DE: 德文参考行')

    p_imp = sub.add_parser('import', help='将填好 ZH: 的 TXT 汇总写入分包候选表')
    p_imp.add_argument('--dir', type=Path, default=DEFAULT_OUT_DIR, help='含 txt_by_dlc/ 与 txt_by_mod/ 的导出目录')
    p_imp.add_argument('--out', type=Path, default=DEFAULT_IMPORT_OUT, help='输出的分包候选 CSV 路径')
    p_imp.add_argument('--no-merge', action='store_true', help='覆盖输出文件而不保留已有条目')

    args = parser.parse_args(argv)
    if args.cmd == 'export':
        res = export_pending(
            args.input, args.out_dir,
            include_official=args.include_official, with_de=args.with_de,
        )
        print(
            f"导出完成: {res['dlc_files']} 个 DLC TXT + {res['mod_files']} 个 Mod TXT | "
            f"去重后共 {res['unique_strings']:,} 条待译文本\n"
            f"汇总索引: {res['index_csv']}\n"
            f"唯一待译表: {res['unique_csv']}"
        )
    else:
        res = import_pending_txts(args.dir, args.out, merge_existing=not args.no_merge)
        print(
            f"回导完成: 扫描 {res['files_scanned']} 个 TXT，读取已填译文 {res['imported_entries']:,} 条，"
            f"输出共 {res['total_rows']:,} 条 -> {res['out_csv']}"
        )
        if res['conflicts']:
            print(f"[注意] 发现 {len(res['conflicts'])} 条同原文不同译文，已按包分别保留")
            for src, f1, z1, f2z2 in res['conflicts'][:10]:
                print(f"  {src!r}: {f1}={z1!r} vs {f2z2}")


if __name__ == '__main__':
    main()
