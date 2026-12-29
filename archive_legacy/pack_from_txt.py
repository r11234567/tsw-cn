"""Pack edited EN:/ZH: TXT files directly into TSW7-ZH-DLC.pak and TSW7-ZH-Mods.pak offline (zero GPU)."""

import argparse
import csv
import io
import json
import shutil
import tempfile
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

from archive_legacy import audit_repair
from archive_legacy import export_pending
from tools import text_ops

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / 'output' / 'TSW7-Clean-Input.zip'
DEFAULT_TXT_DIR = ROOT / 'output' / 'pending_export'
DEFAULT_OUT_DIR = ROOT / 'output' / 'local_paks'


def _discover_txt_files(txt_path: Path) -> list[tuple[str, Path]]:
    """Collect (scope_hint, path) pairs from pending_export subdirs, a flat folder, or a single TXT file."""
    if not txt_path.exists():
        raise FileNotFoundError(f'找不到 TXT 路径: {txt_path}')
    if txt_path.is_file():
        return [('unknown', txt_path)]

    found: list[tuple[str, Path]] = []
    dlc_sub = txt_path / 'txt_by_dlc'
    mod_sub = txt_path / 'txt_by_mod'
    if dlc_sub.is_dir() or mod_sub.is_dir():
        if dlc_sub.is_dir():
            found.extend(('dlc', p) for p in sorted(dlc_sub.glob('*.txt')))
        if mod_sub.is_dir():
            found.extend(('mod', p) for p in sorted(mod_sub.glob('*.txt')))
    else:
        found.extend(('unknown', p) for p in sorted(txt_path.glob('*.txt')))
    return found


def pack_from_txt(
    input_zip: Path,
    txt_dir: Path,
    out_dir: Path,
    *,
    scope: str = 'all',
    import_paks: list[Path] | None = None,
    imports_dir: Path | None = None,
    only_touched: bool = False,
    strict: bool = False,
    use_official: bool = True,
    overrides: Path | None = None,
    repak_bin: Path | None = None,
) -> dict:
    """Build TSW7-ZH-DLC.pak and/or TSW7-ZH-Mods.pak directly from filled EN:/ZH: TXT files without GPU."""
    repak = repak_bin or (audit_repair.REPAK if audit_repair.REPAK.is_file() else None)
    if repak is None:
        which_repak = shutil.which('repak')
        if not which_repak:
            raise FileNotFoundError(f'未找到 repak.exe（期望位于 {audit_repair.REPAK}）')
        repak = Path(which_repak)

    with ZipFile(input_zip) as zf:
        zip_names = set(zf.namelist())
        meta = json.loads(zf.read('meta.json'))
        glossary = json.loads(zf.read('glossary.json'))
        if 'curated_overrides.json' in zip_names:
            zip_curated = json.loads(zf.read('curated_overrides.json'))
        elif (ROOT / 'kb/dictionaries/curated_overrides.json').is_file():
            zip_curated = json.loads((ROOT / 'kb/dictionaries/curated_overrides.json').read_text(encoding='utf-8'))
        else:
            zip_curated = {}
        zip_dictionaries = json.loads(zf.read('dictionaries.json')) if 'dictionaries.json' in zip_names else {}
        official_mem = json.loads(zf.read('official_memory.json'))
        strings = json.loads(zf.read('strings.json'))
        dlc_tables = json.loads(zf.read('dlc_tables.json'))
        mod_tables = json.loads(zf.read('mod_tables.json'))
        dlc_binary_patches = {
            name[len('binary_patches/'):]: zf.read(name)
            for name in zip_names
            if name.startswith('binary_patches/') and not name.endswith('/')
        }

    all_dlc_paks = {tbl['pak'] for tbl in dlc_tables.values() if tbl.get('pak')}
    all_mod_paks = set(mod_tables.get('mods', {}).keys())
    stem_to_dlc = {export_pending._safe_stem(p): p for p in all_dlc_paks}
    stem_to_mod = {export_pending._safe_stem(p): p for p in all_mod_paks}

    txt_items = _discover_txt_files(txt_dir)
    global_vals: dict[str, list[str]] = defaultdict(list)
    per_pak_pairs: list[tuple[str, str, str, str]] = []
    touched_dlc: set[str] = set()
    touched_mods: set[str] = set()
    filled_count = 0

    for scope_hint, txt_file in txt_items:
        pairs = export_pending._parse_txt_blocks(txt_file)
        if not pairs:
            continue
        stem = txt_file.stem
        if scope_hint == 'dlc' or (scope_hint == 'unknown' and stem in stem_to_dlc):
            pak_name = stem_to_dlc.get(stem, stem)
            resolved_scope = 'dlc'
            touched_dlc.add(pak_name)
        elif scope_hint == 'mod' or (scope_hint == 'unknown' and stem in stem_to_mod):
            pak_name = stem_to_mod.get(stem, stem)
            resolved_scope = 'mod'
            touched_mods.add(pak_name)
        else:
            pak_name = stem
            resolved_scope = 'unknown'

        for src, zh in pairs:
            filled_count += 1
            if zh not in global_vals[src]:
                global_vals[src].append(zh)
            per_pak_pairs.append((resolved_scope, pak_name, src, zh))

    conflicts = {src: vals for src, vals in global_vals.items() if len(vals) > 1}
    non_conflicting = {src: vals[0] for src, vals in global_vals.items() if len(vals) == 1}

    out_dir.mkdir(parents=True, exist_ok=True)
    manual_out_csv = out_dir / 'unique_candidates.csv'
    buf = io.StringIO(newline='')
    w = csv.DictWriter(buf, ['source', 'zh'])
    w.writeheader()
    for src, zh in non_conflicting.items():
        w.writerow({'source': src, 'zh': zh})
    manual_out_csv.write_bytes(buf.getvalue().encode('utf-8-sig'))

    excl_dlc: list[str] = []
    excl_mod: list[str] = []
    effective_scope = scope
    if only_touched:
        want_dlc = scope in ('all', 'dlc') and bool(touched_dlc)
        want_mod = scope in ('all', 'mods') and bool(touched_mods)
        if not want_dlc and not want_mod:
            print('未在 TXT 中检测到任何已填写的 ZH: 译文（--only-touched 模式下已跳过打包）。')
            return {
                'built_paks': [],
                'filled_entries': 0,
                'unique_manual': 0,
                'conflicts': 0,
                'touched_dlc': [],
                'touched_mods': [],
                'manual_csv': manual_out_csv,
                'review_csv': None,
            }
        if want_dlc and not want_mod:
            effective_scope = 'dlc'
        elif want_mod and not want_dlc:
            effective_scope = 'mods'
        excl_dlc = sorted(p for p in all_dlc_paks if p not in touched_dlc)
        excl_mod = sorted(p for p in all_mod_paks if p not in touched_mods)

    with tempfile.TemporaryDirectory(dir=ROOT / 'cache' if (ROOT / 'cache').is_dir() else None) as tmp:
        ws = Path(tmp) / 'ws'
        ns = audit_repair._load_colab_namespace(
            ws, input_zip.name, 'local-txt', scope=effective_scope, reuse_drive_tm=True,
        )
        ns['META'] = meta
        ns['SEPARATE_ASSETS'] = meta.get('binary_mode') == 'separate'
        ns['ZIP_CURATED_OVERRIDES'] = zip_curated
        ns['ZIP_DICTIONARIES'] = zip_dictionaries
        ns['DLC_BINARY_PATCHES'] = dlc_binary_patches
        ns['BUILTIN_TERM_OVERRIDES'] = ns['load_curated_overrides']()
        ns['TIERED_DICTIONARIES'] = ns['load_tiered_dictionaries']()

        # TXT is scoped input for this build, never a global manual override or AI memory.
        if overrides:
            shutil.copyfile(overrides, ws/'library'/'scoped_overrides.csv')
        scoped = ns['TXT_CANDIDATES'] = {}
        rejected = []
        valid_targets = dict(zip(('dlc','mod'), export_pending._collect_pak_sids(dlc_tables,mod_tables,strings)))
        for kind, pak_name, src, zh in per_pak_pairs:
            if text_ops.text_sha16(src) not in valid_targets.get(kind, {}).get(pak_name, set()):
                rejected.append((kind,pak_name,src,zh,'unknown_target'))
                continue
            # Restore boundary control characters missing from line-based imports.
            if not text_ops.is_valid_translation(src, zh):
                zh = src[:len(src)-len(src.lstrip())] + zh.strip() + src[len(src.rstrip()):]
            if not text_ops.is_valid_translation(src, zh) or ns['_blocked_pair'](src, zh):
                rejected.append((kind,pak_name,src,zh,'invalid_or_blocked'))
                continue
            ident = (kind,pak_name,src)
            if scoped.setdefault(ident, zh) != zh:
                raise ValueError(f'同一包内有冲突，请用逐键定稿表处理: {ident}')
        with (out_dir/'txt_rejected.csv').open('w', encoding='utf-8-sig',newline='') as f:
            w = csv.writer(f)
            w.writerow(['scope','pak','source','zh','reason'])
            w.writerows(rejected)
        if strict and rejected:
            raise ValueError(f'有 {len(rejected)} 条未通过导入校验，详见 txt_rejected.csv')

        # Stage optional fallback .pak imports
        use_imports = False
        imp_sources: list[Path] = []
        if imports_dir and imports_dir.is_dir():
            imp_sources.extend(sorted(imports_dir.glob('*.pak')))
        if import_paks:
            imp_sources.extend(p for p in import_paks if p.is_file())
        for src_pak in imp_sources:
            shutil.copy2(src_pak, ws / 'imports' / src_pak.name)
            use_imports = True

        built_tmp = ns['pack_outputs'](
            strings,
            dlc_tables,
            mod_tables,
            official_mem if use_official else {},
            glossary,
            bundle_mode=meta.get('bundle_mode', 'full'),
            scope=effective_scope,
            reuse_drive_tm=True,
            reuse_official_tm=use_official,
            use_imported_paks=use_imports,
            exclude_dlc_paks=excl_dlc,
            exclude_mod_paks=excl_mod,
            allow_partial=not strict,
            active_mod_paks=meta.get('active_mod_paks'),
            dlc_binary_patches=dlc_binary_patches,
            repak_bin=repak,
        )

        final_paks: list[Path] = []
        for p in built_tmp:
            dst = out_dir / p.name
            shutil.copy2(p, dst)
            final_paks.append(dst)

        review_dst = out_dir / 'review_report.csv'
        shutil.copy2(ws / 'outputs' / 'fallback.csv', out_dir / 'fallback.csv')
        review_src = ws / 'outputs' / 'review_report.csv'
        if review_src.is_file():
            shutil.copy2(review_src, review_dst)
        else:
            review_dst = None

    print(
        f'本地 TXT 打包完成: {[p.name for p in final_paks]} -> {out_dir}\n'
        f'  读取已填 ZH: {filled_count:,} 条（去重 {len(non_conflicting):,} 条，跨文件分歧保留分包隔离 {len(conflicts):,} 条）\n'
        f'  跨包无分歧候选清单（不自动复用）: {manual_out_csv}，拒收 {len(rejected)} 条'
    )
    return {
        'built_paks': final_paks,
        'filled_entries': filled_count,
        'unique_manual': len(non_conflicting),
        'conflicts': len(conflicts),
        'touched_dlc': sorted(touched_dlc),
        'touched_mods': sorted(touched_mods),
        'manual_csv': manual_out_csv,
        'review_csv': review_dst,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description='TSW7 本地免 GPU 按已填 TXT 直接打包 .pak 工具')
    parser.add_argument('--input', type=Path, default=DEFAULT_INPUT, help='extract_pack.py 生成的输入 ZIP 路径')
    parser.add_argument('--txt-dir', type=Path, default=DEFAULT_TXT_DIR, help='含 txt_by_dlc/ 与 txt_by_mod/ 的目录，或单个 .txt 文件')
    parser.add_argument('--out-dir', type=Path, default=DEFAULT_OUT_DIR, help='输出 .pak 与导入报告目录')
    parser.add_argument('--overrides', type=Path, help='按包或逐键定稿 CSV')
    parser.add_argument('--scope', default='all', choices=['all', 'dlc', 'mods'], help='打包范围（默认 all）')
    parser.add_argument('--import-pak', action='append', type=Path, default=[], help='可选作为底座复用的已有 .pak（可多次传入）')
    parser.add_argument('--imports-dir', type=Path, default=None, help='可选包含底座复用 .pak 的目录')
    parser.add_argument('--only-touched', action='store_true', help='仅打包实际已填写 ZH: 的 DLC / Mod')
    parser.add_argument('--strict', action='store_true', help='严格模式：若范围内仍有未填词条则报错中止')
    parser.add_argument('--no-official', action='store_true', help='不复用 official_memory.json 官方简中记忆')
    parser.add_argument('--repak', type=Path, default=None, help='自定义 repak.exe 路径')
    args = parser.parse_args(argv)

    pack_from_txt(
        args.input,
        args.txt_dir,
        args.out_dir,
        scope=args.scope,
        import_paks=args.import_pak,
        imports_dir=args.imports_dir,
        only_touched=args.only_touched,
        strict=args.strict,
        use_official=not args.no_official,
        overrides=args.overrides,
        repak_bin=args.repak,
    )


if __name__ == '__main__':
    main()
