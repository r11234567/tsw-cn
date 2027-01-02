import argparse
import csv
import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from tswloc.kb_loader import load_kb
from tswloc.locres import asset_text, native_hash, patch_culture_invariant_ftext, read
from tools.official_sources import build_reference, resolve_fixes
from tools.rail_terms import build_terms
from tools.filter_official import dump_csv
from tswloc.rules_engine import RulesEngine
from tswloc.text_utils import (HAN, TOKEN, SLOT_CONTEXT_VERSION, infer_text_role, input_context_coverage,
                               is_ambiguous_short_control, is_translatable, nearby_sources, text_sha16)

ROOT = Path(__file__).resolve().parent
REPAK = ROOT / 'tools' / 'repak.exe'
GLOSSARY_CSV = ROOT / 'kb/dictionaries/glossary.csv'
CURATED_OVERRIDES_PATH = ROOT / 'kb/dictionaries/curated_overrides.json'
DICTIONARIES_DIR = ROOT / 'kb/dictionaries'
CACHE_DIR = ROOT / 'tsw-cn' / 'cache' / 'extract'
INDEX_CACHE_PATH = CACHE_DIR / 'pak_index_cache.json'
MOD_SNAPSHOT_PATH = CACHE_DIR / 'last_mod_snapshot.json'
MOD_KEY_REGISTRY_PATH = CACHE_DIR / 'mod_key_registry.json'
OUTPUT_DIR = ROOT / 'tsw-cn' / 'inputs'

DEFAULT_DLC_DIR = Path(r'E:\SteamLibrary\steamapps\common\Train Sim World 7\WindowsNoEditor\TS2Prototype\Content\DLC')
DEFAULT_CORE_DIR = Path(r'E:\SteamLibrary\steamapps\common\Train Sim World 7\WindowsNoEditor\TS2Prototype\Content\Paks')
CORE_PATH = 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres'

LOCALES = ('en-GB', 'en', 'de', 'zh', 'zh-CN', 'zh-Hans')
LOC_PATCH_PREFIXES = ('zhloc', 'tsw7-zh-', 'tsw7-fresh-', 'tsw7-dlc-zh-')

MOD_TEXT = re.compile(
    r'/(?:Timetables?|TempTimetables|Scenarios?|RouteDefinitions?|RouteOrganization|Gameplay|Themes?|Stations?|Objectives?|'
    r'RailVehicleDefinitions?|RVD|RollingStock|Formations?|FormationDesigner|TimetableFormations|VehicleDefinitions?|Liveries|'
    r'Substitution|DataAssets|Data|PIS|FrontEnd|Rewards?|Tutorials?|Training|FreeRoam|RailDriver|Widgets?|RouteMapWidget|L10N)/'
    r'|/(?:RVD|TT|DLC|RV|RD|LIV|Livery|RFD|RVV|FRM|Formation|Scenario|SD|Obj|EHC|ObjectiveAction|DT|4024Title|SC|ATB)_'
    r'|(?:Definition|DisplayName|Destination|Timetable|Formation|DataTrack|ContentManifest|Manifest|RouteDef|Theme|_TT)\.uexp$',
    re.I,
)
DLC_BINARY_PATCH_SPECS = [
    (
        'TS2Prototype/Plugins/DLC/MedwayValley/Content/RouteDefinition/MedwayValleyRouteDefinition',
        'Medway Valley Line',
        '梅德韦河谷线',
    ),
]
DLC_UNLISTED_TEXT = re.compile(
    r'/(?:Timetables?|Rewards?|RouteDefinitions?|Themes?)/.*\.uexp$'
    r'|/(?:Scenarios?|Tutorials?|Training)/.*(?:Dialogue|Objective|Definition|Scenario_[A-Z])[^/]*\.uexp$',
    re.I,
)
# Cooked rolling stock can use different FText IDs from the shipped English table.
VEHICLE_MENU = re.compile(r'/(?:RVD|FRM|Livery|LiveryEditor)/|/(?:RVD|FRM)_[^/]+\.uexp$', re.I)


def _neighbors_at(en_items, idx: int, cur_src: str, *, is_mod: bool = False, stopwords=None) -> list[str]:
    """Weak context from the same ordered localization table, never a different file."""
    if not is_ambiguous_short_control(cur_src, stopwords):
        return []
    return nearby_sources(cur_src, idx, len(en_items), lambda i: en_items[i][1][1], is_mod=is_mod)


def menu_donors(asset, slots, catalog, source):
    """Only bind a cooked menu label to exact, same-plugin English text and CRC."""
    plugin, sep, _ = asset.partition('/Content/')
    if not sep or not VEHICLE_MENU.search(asset):
        return None
    candidates = []
    expected = (native_hash(source), source)
    for slot in slots:
        if slot.startswith(plugin + sep):
            english = select_locales(catalog[slot], ('en-GB', 'en'))
            keys = sorted(k for k, value in english.items() if value == expected)
            if keys:
                candidates.append((slot, keys))
    return candidates[0] if len(candidates) == 1 else None


EXCLUDE_ASSET = re.compile(
    r'/(?:Maps?|Tiles|Materials?|Textures?|Audio|Sound|Characters|Meshes|Animations?|Lighting|Foliage|Props|Decals|VFX)/|_BuiltData\.',
    re.I,
)


def discover_steam_tsw7() -> tuple[Path, Path]:
    """Probe Steam registry + libraryfolders.vdf for Train Sim World 7 Content dirs."""
    steam_roots: list[Path] = []
    if os.name == 'nt':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam') as key:
                val, _ = winreg.QueryValueEx(key, 'SteamPath')
                if val:
                    steam_roots.append(Path(val))
        except OSError:
            pass
    for candidate in (Path(r'C:\Program Files (x86)\Steam'), Path(r'E:\SteamLibrary')):
        if candidate not in steam_roots and candidate.is_dir():
            steam_roots.append(candidate)

    libraries: list[Path] = []
    for root in steam_roots:
        if root not in libraries:
            libraries.append(root)
        vdf = root / 'steamapps' / 'libraryfolders.vdf'
        if vdf.is_file():
            try:
                text = vdf.read_text(encoding='utf-8', errors='replace')
                for match in re.finditer(r'"path"\s+"([^"]+)"', text):
                    lib = Path(match.group(1).replace('\\\\', '\\'))
                    if lib not in libraries:
                        libraries.append(lib)
            except OSError:
                pass

    for lib in libraries:
        content = lib / 'steamapps' / 'common' / 'Train Sim World 7' / 'WindowsNoEditor' / 'TS2Prototype' / 'Content'
        dlc = content / 'DLC'
        core = content / 'Paks'
        if dlc.is_dir() and core.is_dir():
            return dlc, core
    return DEFAULT_DLC_DIR, DEFAULT_CORE_DIR


def default_mod_dir() -> Path:
    docs = None
    if os.name == 'nt':
        try:
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                docs = Path(buf.value)
        except Exception:
            docs = None
    if docs is None:
        docs = Path.home() / 'Documents'
    return docs / 'My Games' / 'TrainSimWorld7' / 'Saved' / 'UserContent'


def load_glossary() -> dict[str, str]:
    if not GLOSSARY_CSV.is_file():
        return {}
    rows = {}
    with GLOSSARY_CSV.open(encoding='utf-8-sig', newline='') as f:
        for row in csv.reader(f):
            if len(row) >= 2 and row[0].strip() and row[1].strip():
                rows[row[0].strip()] = row[1].strip()
    return rows


def _clean_dict_kv(raw: dict) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {
        str(k).strip(): str(v).strip()
        for k, v in raw.items()
        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
    }


def load_tiered_dictionaries() -> dict:
    """Load L1_global, L2_region/*.json, and L3_dlc/*.json into a single JSON-serializable bundle."""
    l1: dict[str, str] = {}
    l1_path = DICTIONARIES_DIR / 'L1_global.json'
    if l1_path.is_file():
        try:
            l1 = _clean_dict_kv(json.loads(l1_path.read_text(encoding='utf-8')))
        except Exception:
            l1 = {}

    l2: dict[str, dict[str, str]] = {}
    l2_dir = DICTIONARIES_DIR / 'L2_region'
    if l2_dir.is_dir():
        for p in sorted(l2_dir.glob('*.json')):
            try:
                l2[p.stem] = _clean_dict_kv(json.loads(p.read_text(encoding='utf-8')))
            except Exception:
                pass

    l3: dict[str, dict[str, str]] = {}
    l3_dir = DICTIONARIES_DIR / 'L3_dlc'
    if l3_dir.is_dir():
        for p in sorted(l3_dir.glob('*.json')):
            try:
                l3[p.stem] = _clean_dict_kv(json.loads(p.read_text(encoding='utf-8')))
            except Exception:
                pass
    return {'L1': l1, 'L2': l2, 'L3': l3}


def load_curated_overrides() -> dict:
    if not CURATED_OVERRIDES_PATH.is_file():
        return {}
    try:
        data = json.loads(CURATED_OVERRIDES_PATH.read_text(encoding='utf-8'))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict = {}
    for k, v in data.items():
        if k in ('by_pak', 'by_region') and isinstance(v, dict):
            scoped_out = {}
            for sk, smap in v.items():
                cleaned = _clean_dict_kv(smap)
                if cleaned:
                    scoped_out[str(sk).strip()] = cleaned
            if scoped_out:
                out[k] = scoped_out
        elif isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
            out[k.strip()] = v.strip()
    return out


def pak_stat(path: Path) -> tuple[int, int]:
    st = path.stat()
    return st.st_size, st.st_mtime_ns


def list_pak(pak: Path, index_cache: dict, force: bool = False) -> list[str]:
    key = str(pak.resolve())
    size, mtime_ns = pak_stat(pak)
    cached = index_cache.get(key)
    if not force and cached and cached.get('size') == size and cached.get('mtime_ns') == mtime_ns:
        return cached['paths']
    res = subprocess.run([str(REPAK), 'list', str(pak)], capture_output=True, text=True, encoding='utf-8', errors='replace')
    if res.returncode != 0:
        raise RuntimeError(f'repak list failed for {pak.name}: {res.stderr.strip()}')
    paths = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    index_cache[key] = {'size': size, 'mtime_ns': mtime_ns, 'paths': paths}
    return paths


def unpack_selected(pak: Path, kind: str, wanted: list[str], force: bool = False) -> Path:
    target = CACHE_DIR / 'extracted' / kind / pak.stem
    stamp_path = target / '.cache_stamp.json'
    size, mtime_ns = pak_stat(pak)

    if force or stamp_path.is_file():
        if stamp_path.is_file():
            try:
                stamp = json.loads(stamp_path.read_text(encoding='utf-8'))
            except Exception:
                stamp = {}
        else:
            stamp = {}
        if force or stamp.get('size') != size or stamp.get('mtime_ns') != mtime_ns:
            if target.exists():
                shutil.rmtree(target)

    target.mkdir(parents=True, exist_ok=True)
    missing = [p for p in sorted(set(wanted)) if not (target / p).is_file()]
    for start in range(0, len(missing), 80):
        cmd = [str(REPAK), 'unpack', str(pak), '-o', str(target), '-f']
        for item in missing[start:start + 80]:
            cmd.extend(['--include', item])
        res = subprocess.run(cmd, capture_output=True)
        if res.returncode != 0:
            err = res.stderr.decode('utf-8', 'replace').strip()
            raise RuntimeError(f'repak unpack failed for {pak.name}: {err}')

    stamp_path.write_text(json.dumps({'size': size, 'mtime_ns': mtime_ns}), encoding='utf-8')
    return target


def select_locales(tables: dict[str, dict[str, tuple[int, str]]], locales: tuple[str, ...]) -> dict[str, tuple[int, str]]:
    merged: dict[str, tuple[int, str]] = {}
    for loc in reversed(locales):
        merged.update(tables.get(loc, {}))
    return merged


def is_loc_patch_pak(pak: Path, paths: list[str]) -> bool:
    stem_low = pak.stem.lower()
    if any(stem_low.startswith(prefix) for prefix in LOC_PATCH_PREFIXES):
        return True
    patch_exts = ('.locres', '.locmeta', '.uplugin', '.upluginmanifest', '.ugc')
    locres_files = [p for p in paths if p.endswith('.locres')]
    has_locres = bool(locres_files)
    has_uexp = any(p.endswith('.uexp') for p in paths)
    if has_locres and not has_uexp:
        return True
    if locres_files:
        has_zh_locres = any('/zh/' in p or '/zh-CN/' in p or '/zh-Hans/' in p for p in locres_files)
        has_en_locres = any('/en/' in p or '/en-GB/' in p for p in locres_files)
        if has_zh_locres and not has_en_locres:
            return True
        if len(locres_files) >= 5 and len(locres_files) / max(len(paths), 1) >= 0.5:
            return True
    return bool(paths) and not has_uexp and all(p.endswith(patch_exts) for p in paths)


def locres_paths_from_list(paths: list[str], dlc_only: bool = False) -> list[str]:
    out = []
    for p in paths:
        if not p.endswith('.locres'):
            continue
        parts = p.split('/')
        if len(parts) < 2 or parts[-2] not in LOCALES:
            continue
        if dlc_only and not p.startswith('TS2Prototype/Plugins/DLC/'):
            continue
        out.append(p)
    return out


def zip_write_json(archive: ZipFile, name: str, data) -> None:
    raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    archive.writestr(ZipInfo(name), raw, compress_type=ZIP_DEFLATED)


def csv_bytes(fields: list[str], rows: list[dict]) -> bytes:
    buf = io.StringIO(newline='')
    w = csv.DictWriter(buf, fields)
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode('utf-8-sig')


def _module_from_uexp_path(rel_str: str) -> str:
    """Derive a clean logical module name (Scenario/Training/Timetable/Vehicle) from a .uexp asset path."""
    parts = [p for p in rel_str.replace('\\', '/').split('/') if p]
    stem = Path(rel_str).stem
    for idx, seg in enumerate(parts):
        low = seg.lower()
        if low in ('scenarios', 'scenario') and idx + 1 < len(parts):
            nxt = Path(parts[idx + 1]).stem
            return f'Scenario:{nxt}'
        if low in ('training', 'tutorials', 'tutorial') and idx + 1 < len(parts):
            nxt = Path(parts[idx + 1]).stem
            return f'Training:{nxt}'
        if low in ('timetables', 'timetable', 'servicemode') and idx + 1 < len(parts):
            nxt = Path(parts[idx + 1]).stem
            return f'Timetable:{nxt}'
        if low in ('journey', 'journeys') and idx + 1 < len(parts):
            nxt = Path(parts[idx + 1]).stem
            return f'Journey:{nxt}'
    if re.search(r'/(?:RailVehicles|Vehicles|Cab|Controls|SimuGraph)/', rel_str, re.I) or re.match(r'^(?:RVM|RVD|RVV|BP)_', stem, re.I):
        return f'Vehicle:{stem}'
    return f'Asset:{stem}'


def main(argv=None):
    discovered_dlc, discovered_core = discover_steam_tsw7()
    parser = argparse.ArgumentParser(description='Extract untranslated TSW7 DLC and Mod strings into a content-addressed Colab input ZIP.')
    parser.add_argument('--mode', choices=('all', 'dlc', 'mods'), default='all', help='Extraction scope (default: all)')
    parser.add_argument('--dlc-scope', choices=('missing-and-fixes', 'all-gaps'), default='missing-and-fixes',
                        help='DLC selection scope: unlocalized tables + official-fix/stale keys, or all official gaps')
    parser.add_argument('--trust-official', action='store_true', default=False,
                        help='Legacy mode: trust stock official-ZH tables directly instead of routing them through the translation pipeline')
    parser.add_argument('--trust-official-paks', nargs='+', default=[], metavar='PAK',
                        help='Optional allowlist of reference-answer DLC PAKs whose stock official-ZH may be kept directly')
    parser.add_argument('--overhaul-official-paks', nargs='+', default=[], metavar='PAK',
                        help='Force full AI retranslation of specified official-zh DLC PAKs (packed separately as TSW7-ZH-OfficialOverhaul.pak)')
    parser.add_argument('--audit-retranslate', type=Path, default=None,
                        help='Cleaned official-audit retranslate JSON (exact pak/slot/loc_key + overhaul_paks)')
    parser.add_argument('--dlc-selection', type=Path, default=ROOT / 'kb' / 'policies' / 'dlc_selection.json',
                        help='Path to declarative DLC selection policy JSON (Scheme B audit_driven by default)')
    parser.add_argument('--no-dlc-selection', action='store_true', default=False,
                        help='Disable kb/policies/dlc_selection.json and fall back to legacy CLI flags')
    parser.add_argument('--kb-dir', type=Path, default=ROOT / 'kb',
                        help='Knowledge-base directory to embed read-only into the output ZIP under kb/')
    parser.add_argument('--include-held-paks', action='store_true', default=False,
                        help='Override dlc_selection.json hold_paks isolation list and include held DLCs')
    parser.add_argument('--fix-ref-dir', type=Path,
                        help='Optional reference .locres tree used strictly to locate known-bad official keys')
    parser.add_argument('--no-fix-ref', action='store_true', help='Disable locating official-fix keys from --fix-ref-dir')
    parser.add_argument('--no-binary-patches', action='store_true', help='Disable generating embedded CultureInvariant .uasset/.uexp patches')
    parser.add_argument('--fix-manifest', type=Path, default=ROOT / 'data/official_fixes.json')
    parser.add_argument('--reference-policy', type=Path, default=ROOT / 'data/reference_policy.json')
    parser.add_argument('--no-stock-fixes', action='store_true', help='禁用内置逐键官翻修正，仍保留来源过滤')
    parser.add_argument('--key-decisions', type=Path, default=ROOT / 'data/key_decisions.csv')
    parser.add_argument('--reports', type=Path, help='诊断输出目录，默认在输入 ZIP 旁新建同名目录')
    parser.add_argument('--diff-against', type=Path, default=None, help='Optional prior input ZIP to compute removed/added tables')
    parser.add_argument('--only-mods', nargs='+', metavar='MOD', help='Extract only matching Mod PAKs (implies mods_delta)')
    parser.add_argument('--changed-mods', action='store_true', help='Extract only newly added or modified Mod PAKs since last snapshot')
    parser.add_argument('--dlc-dir', type=Path, default=discovered_dlc)
    parser.add_argument('--core-dir', type=Path, default=discovered_core)
    parser.add_argument('--mod-dir', type=Path, default=None)
    parser.add_argument('--out', type=Path, default=None)
    parser.add_argument('--force-rescan', action='store_true', help='Ignore local PAK index & unpack cache')
    args = parser.parse_args(argv)

    if args.only_mods and args.changed_mods:
        parser.error('Use either --only-mods or --changed-mods, not both.')

    if args.only_mods or args.changed_mods:
        bundle_mode = 'mods_delta'
    elif args.mode == 'dlc':
        bundle_mode = 'dlc'
    elif args.mode == 'mods':
        bundle_mode = 'mods'
    else:
        bundle_mode = 'full'

    include_dlc = bundle_mode in ('full', 'dlc')
    include_mods = bundle_mode in ('full', 'mods', 'mods_delta')

    mod_dir = args.mod_dir or default_mod_dir()
    if args.out:
        out_zip = args.out
    else:
        default_name = {
            'full': 'TSW7-Full-Input.zip',
            'dlc': 'TSW7-DLC-Input.zip',
            'mods': 'TSW7-Mods-Input.zip',
            'mods_delta': 'TSW7-Mods-Delta-Input.zip',
        }[bundle_mode]
        out_zip = OUTPUT_DIR / default_name
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    reports = args.reports or out_zip.with_suffix('.reports')
    reports.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    if not REPAK.is_file():
        raise FileNotFoundError(f'Missing repak.exe at {REPAK}')

    index_cache = {} if args.force_rescan or not INDEX_CACHE_PATH.is_file() else json.loads(
        INDEX_CACHE_PATH.read_text(encoding='utf-8')
    )

    core_paks = sorted(args.core_dir.glob('*.pak')) if args.core_dir.is_dir() else []
    dlc_paks = sorted(args.dlc_dir.glob('*.pak')) if args.dlc_dir.is_dir() else []
    mod_paks_all = sorted(mod_dir.glob('*.pak')) if mod_dir.is_dir() else []

    if not core_paks:
        raise FileNotFoundError(f'No core .pak files found in {args.core_dir}')
    if include_dlc and not dlc_paks:
        raise FileNotFoundError(f'No DLC .pak files found in {args.dlc_dir}')

    # 1. Index PAKs concurrently (list_pak uses cache for unchanged files)
    all_to_index = [('core', p) for p in core_paks]
    if include_dlc or include_mods:
        all_to_index.extend(('DLC', p) for p in dlc_paks)
    if include_mods:
        all_to_index.extend(('user-mod', p) for p in mod_paks_all)

    pak_paths_map: dict[Path, list[str]] = {}
    need_list = []
    for kind, pak in all_to_index:
        key = str(pak.resolve())
        size, mtime_ns = pak_stat(pak)
        cached = index_cache.get(key)
        if not args.force_rescan and cached and cached.get('size') == size and cached.get('mtime_ns') == mtime_ns:
            pak_paths_map[pak] = cached['paths']
        else:
            need_list.append(pak)

    def _run_cancellable_pool(fn, items, max_workers: int = 6):
        """Bounded parallel runner that cancels pending futures immediately on KeyboardInterrupt/error."""
        items = list(items)
        if not items:
            return []
        results = [None] * len(items)
        pool = ThreadPoolExecutor(max_workers=max_workers)
        futs: dict = {}
        interrupted = False
        try:
            queue = iter(enumerate(items))
            while True:
                while len(futs) < max_workers:
                    nxt = next(queue, None)
                    if nxt is None:
                        break
                    idx, item = nxt
                    futs[pool.submit(fn, item)] = idx
                if not futs:
                    break
                done = next(as_completed(futs))
                idx = futs.pop(done)
                results[idx] = done.result()
        except BaseException:
            interrupted = True
            for f in futs:
                f.cancel()
            raise
        finally:
            pool.shutdown(wait=not interrupted, cancel_futures=True)
        return results

    if need_list:
        print(f'Indexing {len(need_list)} new/updated PAKs...', flush=True)
        indexed = _run_cancellable_pool(lambda p: (p, list_pak(p, {}, force=True)), need_list, max_workers=6)
        for pak, paths in indexed:
            size, mtime_ns = pak_stat(pak)
            index_cache[str(pak.resolve())] = {'size': size, 'mtime_ns': mtime_ns, 'paths': paths}
            pak_paths_map[pak] = paths

    _idx_tmp = INDEX_CACHE_PATH.with_suffix('.json.tmp')
    _idx_tmp.write_text(json.dumps(index_cache, ensure_ascii=False), encoding='utf-8')
    _idx_tmp.replace(INDEX_CACHE_PATH)

    # 2. Extract Core locres + coredata DLC locres
    core_tables = defaultdict(dict)
    dlc_catalog = defaultdict(dict)
    dlc_owners = defaultdict(set)
    official_keys: set[str] = set()

    def process_core_pak(pak: Path):
        paths = pak_paths_map[pak]
        wanted = []
        for p in paths:
            if p.endswith('.locres') and p.split('/')[-2] in LOCALES:
                if 'Localization/CSXHeavyHaul/' in p or p.startswith('TS2Prototype/Plugins/DLC/'):
                    wanted.append(p)
        if not wanted:
            return pak, None, []
        root = unpack_selected(pak, 'core', wanted, force=args.force_rescan)
        return pak, root, wanted

    for pak, root, wanted in _run_cancellable_pool(process_core_pak, core_paks, max_workers=6):
            if not root:
                continue
            for rel_str in wanted:
                rel = Path(rel_str)
                locale = rel.parent.name
                slot = (rel.parent.parent / 'zh' / rel.name).as_posix()
                entries = read(root / rel_str)
                official_keys.update(entries.keys())
                if rel_str.startswith('TS2Prototype/Plugins/DLC/'):
                    dlc_owners[slot].add(pak.stem)
                    dlc_catalog[slot].setdefault(locale, {}).update(entries)
                else:
                    core_tables[slot].setdefault(locale, {}).update(entries)

    # 3. Extract all DLC locres
    dlc_locres_wanted: dict[Path, list[str]] = {}
    for pak in dlc_paks:
        wanted = locres_paths_from_list(pak_paths_map[pak], dlc_only=False)
        if wanted:
            dlc_locres_wanted[pak] = wanted

    def unpack_dlc_locres(pak: Path):
        wanted = dlc_locres_wanted[pak]
        return pak, unpack_selected(pak, 'DLC', wanted, force=args.force_rescan), wanted

    for pak, root, wanted in _run_cancellable_pool(unpack_dlc_locres, list(dlc_locres_wanted), max_workers=6):
            for rel_str in wanted:
                rel = Path(rel_str)
                locale = rel.parent.name
                slot = (rel.parent.parent / 'zh' / rel.name).as_posix()
                entries = read(root / rel_str)
                official_keys.update(entries.keys())
                dlc_owners[slot].add(pak.stem)
                dlc_catalog[slot].setdefault(locale, {}).update(entries)

    # Load kb/ + RulesEngine early so policy thresholds & P1 checks run through the single source of truth.
    active_kb = load_kb(args.kb_dir) if (args.kb_dir and args.kb_dir.is_dir()) else load_kb()
    rules_engine = RulesEngine(active_kb)
    neighbors_at = partial(_neighbors_at, stopwords=rules_engine.prompt_stopwords)

    dlc_selection_cfg: dict = {}
    if not args.trust_official and not args.no_dlc_selection:
        if args.dlc_selection and args.dlc_selection.is_file():
            dlc_selection_cfg = json.loads(args.dlc_selection.read_text(encoding='utf-8-sig'))
        else:
            dlc_selection_cfg = active_kb.load_dlc_selection()
    audit_driven_mode = (not args.trust_official) and (dlc_selection_cfg.get('official_dlc_mode') == 'audit_driven')
    unlocalized_threshold = float(dlc_selection_cfg.get('unlocalized_han_ratio_threshold', 0.70))
    overhaul_rate_threshold = float(dlc_selection_cfg.get('overhaul_retranslate_rate_threshold', 0.05))
    reuse_official_as_tm = bool(dlc_selection_cfg.get('reuse_official_as_tm', False)) if audit_driven_mode else bool(args.trust_official)
    reuse_previous_drive_tm = bool(dlc_selection_cfg.get('reuse_previous_drive_tm', False)) if audit_driven_mode else False
    output_overhaul_separate = bool(dlc_selection_cfg.get('output_overhaul_to_separate_pak', True)) if audit_driven_mode else True
    exclude_zero_change_official = bool(dlc_selection_cfg.get('exclude_zero_change_official_tables', True)) if audit_driven_mode else True
    kick_official_p1 = bool(dlc_selection_cfg.get('kick_official_p1_failures_to_retranslate', True)) if audit_driven_mode else True
    policy_hold_paks = dict(dlc_selection_cfg.get('hold_paks') or {}) if (audit_driven_mode and not args.include_held_paks) else {}
    policy_hold_low = {str(p).strip().lower() for p in policy_hold_paks.keys() if str(p).strip()}
    policy_force_overhaul = [str(p).strip() for p in (dlc_selection_cfg.get('force_overhaul_paks') or ()) if str(p).strip()]
    policy_audit_ret_path = None
    if audit_driven_mode:
        rel_audit_path = (dlc_selection_cfg.get('paths') or {}).get('audit_retranslate')
        if rel_audit_path:
            cand = Path(rel_audit_path)
            policy_audit_ret_path = cand if cand.is_absolute() else (ROOT / cand)
    effective_audit_ret_path = args.audit_retranslate or (
        policy_audit_ret_path if (policy_audit_ret_path and policy_audit_ret_path.is_file()) else None
    )

    # 4. Classify DLC tables (unlocalized vs healthy official) & locate known-bad official fix keys
    fix_ref_tables: dict[str, dict[str, tuple[int, str]]] = {}
    if not args.no_fix_ref and args.fix_ref_dir and args.fix_ref_dir.is_dir():
        for ref_file in sorted(args.fix_ref_dir.rglob('*.locres')):
            fix_ref_tables[ref_file.relative_to(args.fix_ref_dir).as_posix()] = read(ref_file)

    slot_classification: dict[str, tuple[bool, set[str]]] = {}
    bad_official_pairs: set[tuple[str, str]] = set()
    for slot, tables in sorted(dlc_catalog.items()):
        en = select_locales(tables, LOCALES[:3])
        zh = select_locales(tables, LOCALES[3:])
        translatable_total = sum(1 for _, (_, src) in en.items() if is_translatable(src))
        official_valid_han = sum(
            1 for k, (h, src) in en.items()
            if is_translatable(src) and k in zh and zh[k][0] == h and HAN.search(zh[k][1])
        )
        is_unlocalized = (translatable_total > 0) and (official_valid_han / translatable_total < unlocalized_threshold)
        fix_keys: set[str] = set()
        if not is_unlocalized and slot in fix_ref_tables:
            up = fix_ref_tables[slot]
            for k, (h, src) in en.items():
                if not is_translatable(src):
                    continue
                if k in up and up[k][0] == h and k in zh and zh[k][0] == h:
                    old_t, new_t = zh[k][1], up[k][1]
                    if (
                        old_t != new_t
                        and HAN.search(new_t)
                        and old_t.replace('\xa0', ' ').strip() != new_t.replace('\xa0', ' ').strip()
                    ):
                        fix_keys.add(k)
                        bad_official_pairs.add((text_sha16(src), old_t))
        slot_classification[slot] = (is_unlocalized, fix_keys)

    policy = json.loads(args.reference_policy.read_text(encoding='utf-8'))
    trusted_official_targets = {
        t.strip().lower()
        for t in list(args.trust_official_paks or ()) + list(policy.get('trusted_official_paks') or ())
        if str(t).strip()
    }
    exact_fixes, fix_audit = ({}, []) if args.no_stock_fixes else resolve_fixes(
        args.fix_manifest, dlc_catalog, dlc_owners, LOCALES)
    dump_csv(reports/'fix_keys.csv', ['state','pak','slot','key','hash','source','previous','translation','reason'], fix_audit)
    # Official-ZH TM control is decoupled from retaining healthy official tables:
    # in audit_driven mode, reuse_official_as_tm=False keeps official_memory empty permanently.
    donors = {}
    if args.trust_official or trusted_official_targets or (audit_driven_mode and reuse_official_as_tm):
        official_mem_candidates: dict[str, set[str]] = defaultdict(set)
        for cat in (dlc_catalog, core_tables):
            for slot, tables in cat.items():
                if not args.trust_official and not (audit_driven_mode and reuse_official_as_tm) and cat is dlc_catalog:
                    owners_s = dlc_owners.get(slot, ())
                    if len(owners_s) != 1:
                        continue
                    p_stem = next(iter(owners_s)).lower()
                    p_name = p_stem.removeprefix('ts2prototype-windowsnoeditor-')
                    if not any(t == p_name or t == p_stem or t in p_name or t in p_stem for t in trusted_official_targets):
                        continue
                elif not args.trust_official and not (audit_driven_mode and reuse_official_as_tm):
                    continue
                en = select_locales(tables, LOCALES[:3])
                zh = select_locales(tables, LOCALES[3:])
                for k, (h, src) in en.items():
                    oz = zh.get(k)
                    if src.strip() and oz and oz[0] == h and HAN.search(oz[1]) and TOKEN.findall(src) == TOKEN.findall(oz[1]):
                        official_mem_candidates[src].add(oz[1])
        official_memory = {
            text_sha16(src): next(iter(choices))
            for src, choices in official_mem_candidates.items()
            if len(choices) == 1
            and (text_sha16(src), next(iter(choices))) not in bad_official_pairs
        }
        official_memory, reference_summary = build_reference(
            reports, dlc_catalog, core_tables, dlc_owners, select_locales, LOCALES,
            slot_classification, official_memory, exact_fixes, policy, keep_db=include_dlc, donors=donors)
        print('官中筛选(白名单)', reference_summary['memory'], flush=True)
    elif audit_driven_mode:
        official_memory = {}
        reference_summary = {
            'mode': 'audit_driven_no_tm',
            'trusted_official_paks': [],
            'reuse_official_as_tm': False,
            'audit_source': dlc_selection_cfg.get('audit_source', ''),
            'memory': {'kept': 0},
        }
        print('[DLC分级策略 audit_driven] 保留健康官中表，禁用官中跨包当 TM (official_memory=0)', flush=True)
    else:
        official_memory = {}
        reference_summary = {'mode': 'zero_trust', 'trusted_official_paks': [], 'memory': {'kept': 0}}
        print('官中信任已禁用（zero-trust）：全部非白名单官中将进入待译池与双语终检', flush=True)
    strings_map: dict[str, dict] = {}

    def _extract_ns(key_str: str, pak_name: str) -> str:
        if '/' not in key_str:
            return ''
        ns = key_str.split('/', 1)[0].strip()
        if not ns or len(ns) > 32 or ns.lower() == pak_name.lower() or re.fullmatch(r'[0-9A-Fa-f]{16,32}', ns):
            return ''
        return ns

    def register_string(
        source: str,
        scope: str,
        pak_name: str,
        german: str = '',
        key_str: str = '',
        slot: str = '',
        seq: int | None = None,
        mod: str = '',
        mod_ord: int | None = None,
        neighbors: list[str] | None = None,
    ) -> str:
        sid = text_sha16(source)
        ns = _extract_ns(key_str, pak_name)
        slot_tag = Path(slot).stem if slot else ''
        role = infer_text_role(source, slot_tag, ns)
        rec = strings_map.get(sid)
        if rec is None:
            rec = {'s': source, 'de': german if german and german != source else '', 'scopes': [scope], 'paks': [pak_name], 'role': role}
            if ns:
                rec['ns'] = ns
            if slot_tag:
                rec['slot'] = slot_tag
            if seq is not None:
                rec['seq'] = seq
            if mod:
                rec['mod'] = mod
            if mod_ord is not None:
                rec['ord'] = mod_ord
            strings_map[sid] = rec
        else:
            if not rec['de'] and german and german != source:
                rec['de'] = german
            if ns and not rec.get('ns'):
                rec['ns'] = ns
            if slot_tag and not rec.get('slot'):
                rec['slot'] = slot_tag
            if rec.get('role', 'general') == 'general' and role != 'general':
                rec['role'] = role
            if seq is not None and 'seq' not in rec:
                rec['seq'] = seq
            if mod and not rec.get('mod'):
                rec['mod'] = mod
            if mod_ord is not None and 'ord' not in rec:
                rec['ord'] = mod_ord
            if scope not in rec['scopes']:
                rec['scopes'].append(scope)
            if pak_name not in rec['paks']:
                rec['paks'].append(pak_name)
        if slot_tag:
            sc_key = f'{pak_name}::{slot_tag}'
            sc_map = rec.setdefault('slot_ctx', {})
            clean_de = german if german and german != source else ''
            existing_sc = sc_map.get(sc_key)
            if existing_sc is None:
                sc_data = {'de': clean_de, 'role': role, 'seq': seq, 'ns': ns}
                if key_str:
                    sc_data['_all_key_de'] = {key_str: clean_de}
                if neighbors:
                    sc_data['neighbors'] = list(neighbors)
                sc_map[sc_key] = sc_data
            else:
                if key_str:
                    all_kd = existing_sc.setdefault('_all_key_de', {})
                    all_kd[key_str] = clean_de
                    non_empty_de = {v for v in all_kd.values() if v}
                    if len(non_empty_de) > 1:
                        existing_sc.update(de='', de_conflict=True)
                    elif len(non_empty_de) == 1 and not existing_sc.get('de_conflict'):
                        existing_sc['de'] = next(iter(non_empty_de))
                elif existing_sc.get('de') and clean_de and existing_sc['de'] != clean_de:
                    existing_sc.update(de='', de_conflict=True)
                elif not existing_sc.get('de') and clean_de and not existing_sc.get('de_conflict'):
                    existing_sc['de'] = clean_de
                if not existing_sc.get('neighbors') and neighbors:
                    existing_sc['neighbors'] = list(neighbors)
        return sid

    # 5. Process DLC tables + unlisted_key recovery
    dlc_tables_out: dict[str, dict] = {}
    dlc_report: list[dict] = []

    recovered = []
    vehicle_aliases = defaultdict(dict)
    audit_force_pairs: set[tuple[str, str]] = set()
    audit_force_meta: dict[str, dict[str, str]] = {}
    resolved_overhaul_paks: set[str] = set()
    overhaul_sources: dict[str, list[str]] = {'force_list': [], 'cli': [], 'audit_json': [], 'threshold': []}
    overhaul_slots: set[str] = set()
    held_slots: set[str] = set()
    if include_dlc:
        def _to_zh_slot(s: str) -> str:
            s = (s or '').replace('\\', '/').strip()
            if not s or '/zh/' in s or not s.endswith('.locres'):
                return s
            parent, _, fname = s.rpartition('/')
            return f'{parent}/zh/{fname}' if parent else f'zh/{fname}'

        def _is_held(pak_name: str, pak_stem: str) -> bool:
            if not policy_hold_low:
                return False
            return pak_name.lower() in policy_hold_low or pak_stem.lower() in policy_hold_low

        overhaul_sources['force_list'] = sorted(policy_force_overhaul)
        overhaul_sources['cli'] = sorted(str(p).strip() for p in (args.overhaul_official_paks or ()) if str(p).strip())
        overhaul_targets = [
            t.strip().lower()
            for t in list(policy_force_overhaul) + list(args.overhaul_official_paks or ())
            if t and t.strip()
        ]
        resolved_overhaul_paks.update(overhaul_sources['force_list'])
        resolved_overhaul_paks.update(overhaul_sources['cli'])
        audit_retranslate_exact: set[tuple[str, str, str]] = set()
        audit_retranslate_info: dict[tuple[str, str, str], dict[str, str]] = {}
        if effective_audit_ret_path and effective_audit_ret_path.is_file():
            raw_audit = json.loads(effective_audit_ret_path.read_text(encoding='utf-8'))
            if isinstance(raw_audit, dict) and ('keys' in raw_audit or 'overhaul_paks' in raw_audit):
                for p in raw_audit.get('overhaul_paks', ()):
                    ps = str(p).strip()
                    if ps:
                        overhaul_targets.append(ps.lower())
                        resolved_overhaul_paks.add(ps)
                        overhaul_sources['audit_json'].append(ps)
                for item in raw_audit.get('keys', ()):
                    pk = str(item.get('pak', '')).strip().removeprefix('TS2Prototype-WindowsNoEditor-')
                    sl = _to_zh_slot(str(item.get('slot', '')))
                    lk = str(item.get('loc_key', '')).strip()
                    if pk and sl and lk:
                        audit_retranslate_exact.add((pk, sl, lk))
                        reason = str(item.get('reason', '')).strip()
                        prev_bad = str(item.get('zh', '')).strip()
                        if reason or prev_bad:
                            audit_retranslate_info[(pk, sl, lk)] = {'reason': reason, 'prev_bad': prev_bad}
            elif isinstance(raw_audit, dict):
                for pk, items in raw_audit.items():
                    pk_clean = str(pk).strip().removeprefix('TS2Prototype-WindowsNoEditor-')
                    for item in (items or ()):
                        sl = _to_zh_slot(str(item.get('slot', '')))
                        lk = str(item.get('loc_key', '')).strip()
                        if pk_clean and sl and lk:
                            audit_retranslate_exact.add((pk_clean, sl, lk))
                            reason = str(item.get('reason', '')).strip()
                            prev_bad = str(item.get('zh', '')).strip()
                            if reason or prev_bad:
                                audit_retranslate_info[(pk_clean, sl, lk)] = {'reason': reason, 'prev_bad': prev_bad}
            print(f'[官中审计重翻] 加载精准重翻键 {len(audit_retranslate_exact):,} 个（含错因 {len(audit_retranslate_info):,} 个），整包重翻目标 {len(set(overhaul_targets))} 个', flush=True)

        # Dynamically promote any official DLC whose audit retranslate rate >= overhaul_retranslate_rate_threshold
        threshold_metrics: dict[str, dict[str, Any]] = {}
        threshold_all_exceeded: list[str] = []
        if audit_driven_mode and audit_retranslate_exact and overhaul_rate_threshold > 0:
            pak_trans_total: Counter[str] = Counter()
            pak_bad_total: Counter[str] = Counter()
            for slot, tables in dlc_catalog.items():
                if slot_classification[slot][0]:
                    continue
                pk_stem = sorted(dlc_owners[slot])[-1]
                pk_name = pk_stem.removeprefix('TS2Prototype-WindowsNoEditor-')
                en_t = select_locales(tables, LOCALES[:3])
                for k, (_h, src) in en_t.items():
                    if not is_translatable(src):
                        continue
                    pak_trans_total[pk_name] += 1
                    if (pk_name, slot, k) in audit_retranslate_exact:
                        pak_bad_total[pk_name] += 1
            for pk_name, total_k in sorted(pak_trans_total.items()):
                bad_k = pak_bad_total.get(pk_name, 0)
                if total_k > 0:
                    rate = bad_k / total_k
                    threshold_metrics[pk_name] = {'bad': bad_k, 'total': total_k, 'rate': round(rate, 4)}
                    if rate >= overhaul_rate_threshold:
                        threshold_all_exceeded.append(pk_name)
                        overhaul_sources['threshold'].append(pk_name)
                        overhaul_targets.append(pk_name.lower())
                        resolved_overhaul_paks.add(pk_name)
            newly_promoted = sorted(set(threshold_all_exceeded) - set(overhaul_sources['force_list']))
            if newly_promoted:
                print(
                    f'[DLC分级阈值] 依据 retranslate_rate >= {overhaul_rate_threshold:.1%} '
                    f'自动晋升整包重翻: {newly_promoted}',
                    flush=True,
                )

        def _matches_overhaul(pak_name: str, pak_stem: str) -> bool:
            if not overhaul_targets:
                return False
            pn, ps = pak_name.lower(), pak_stem.lower()
            for t in overhaul_targets:
                t_norm = t.removeprefix('ts2prototype-windowsnoeditor-')
                if pn == t_norm or ps == t or ps == f'ts2prototype-windowsnoeditor-{t_norm}':
                    return True
            return False

        no_zh_paks: set[str] = set()
        pak_to_slots: dict[str, list[str]] = defaultdict(list)
        for slot, tables in sorted(dlc_catalog.items()):
            pak_stem = sorted(dlc_owners[slot])[-1]
            pak_name = pak_stem.removeprefix('TS2Prototype-WindowsNoEditor-')
            pak_to_slots[pak_stem].append(slot)
            if slot_classification[slot][0] or _matches_overhaul(pak_name, pak_stem):
                no_zh_paks.add(pak_stem)


        DLC_MODULE_UEXP = re.compile(
            r'/(?:Scenarios?|Tutorials?|Training|Journey|Gameplay|Timetables?|ServiceMode|RailVehicles|Vehicles|Cab|Controls|SimuGraph|RouteDefinitions?|FrontEnd)/.*\.uexp$'
            r'|/(?:RVM|RVD|RVV|SC|TR|TT)_[^/]+\.uexp$',
            re.I,
        )

        unlisted_by_slot: dict[str, list[tuple[str, int, str]]] = defaultdict(list)
        key_modules_by_pak: dict[str, dict[str, tuple[str, int]]] = defaultdict(dict)
        unlisted_tasks = []
        dlc_pak_by_stem = {p.stem: p for p in dlc_paks}
        for pak_stem in sorted(no_zh_paks):
            pak = dlc_pak_by_stem.get(pak_stem)
            if not pak:
                continue
            broad_scan = pak_stem.removeprefix('TS2Prototype-WindowsNoEditor-') in {
                'BRClass90Freight','BRClass805','ECWClass171','GWRHSTFarewellRailtour',
                'BR145Expert','LiberecStaraPaka','WCMLTrentValleyCreweMiltonKeynes_2'}
            uexps, menu_only, module_only = [], set(), set()
            for p in pak_paths_map[pak]:
                if not p.endswith('.uexp') or EXCLUDE_ASSET.search(p):
                    continue
                if DLC_UNLISTED_TEXT.search(p) or (
                    broad_scan and re.search(r'/(Journey|Training|Tutorials?|Scenarios?|Gameplay|ServiceMode)/|/RVM_[^/]+\.uexp$', p, re.I)
                    and '/Models/' not in p and 'DataTrack' not in p
                ):
                    uexps.append(p)
                elif VEHICLE_MENU.search(p):
                    menu_only.add(p)
                    uexps.append(p)
                elif DLC_MODULE_UEXP.search(p) and '/Models/' not in p and 'DataTrack' not in p:
                    module_only.add(p)
                    uexps.append(p)
            if uexps:
                unlisted_tasks.append((pak, uexps, menu_only, module_only))

        def scan_dlc_unlisted(task):
            pak, uexps, menu_only, module_only = task
            root = unpack_selected(pak, 'DLC', uexps)
            found = []
            mod_index: dict[str, tuple[str, int]] = {}
            mod_counters: dict[str, int] = defaultdict(int)
            for rel_str in sorted(uexps):
                data = (root / rel_str).read_bytes()
                mod_name = _module_from_uexp_path(rel_str)
                raw_pairs = asset_text(data)
                for key, source in raw_pairs:
                    if key not in mod_index:
                        mod_index[key] = (mod_name, mod_counters[mod_name])
                        mod_counters[mod_name] += 1
                if rel_str in module_only:
                    continue
                for key, source in sorted(set(raw_pairs)):
                    if key not in official_keys and is_translatable(source):
                        found.append((rel_str, key, source))
            # Preserve existing recovery if both scans see the same FText.
            found.sort(key=lambda row: row[0] in menu_only)
            return pak.stem, found, menu_only, mod_index

        if unlisted_tasks:
            print(f'Scanning {len(unlisted_tasks)} no-zh DLC PAKs for unlisted keys & .uexp module sequence...', flush=True)
            for pak_stem, found, menu_only, mod_index in _run_cancellable_pool(scan_dlc_unlisted, unlisted_tasks, max_workers=6):
                    if mod_index:
                        key_modules_by_pak[pak_stem].update(mod_index)
                    slots = pak_to_slots.get(pak_stem, [])
                    if not slots or not found:
                        continue
                    gameplay_slot = next((s for s in slots if s.endswith('_Gameplay.locres')), None)
                    default_slot = next((s for s in slots if not s.endswith('_Gameplay.locres')), slots[0])
                    variants = defaultdict(set)
                    for _, k, s in found:
                        variants[k].add(s)
                    seen_keys = set()
                    for rel_str, key, source in found:
                        if key in seen_keys:
                            continue
                        seen_keys.add(key)
                        plugin = rel_str.partition('/Content/')[0]
                        direct = [s for s in slots if s.startswith(plugin + '/Content/')]
                        target_slot = direct[0] if len(direct) == 1 else (
                            gameplay_slot if gameplay_slot and re.search('/(Timetable|Scenario|Tutorial|Training|Gameplay)', rel_str)
                            else default_slot)
                        if len(variants[key]) != 1:
                            recovered.append([pak_stem, rel_str, target_slot, key, native_hash(source), source, 'ambiguous'])
                            continue
                        if rel_str in menu_only:
                            match_menu = menu_donors(rel_str, slots, dlc_catalog, source)
                            if not match_menu or not slot_classification[match_menu[0]][0]:
                                recovered.append([pak_stem, rel_str, '', key, native_hash(source), source, 'menu_unmatched'])
                                continue
                            target_slot, originals = match_menu
                            vehicle_aliases[target_slot][key] = originals
                        recovered.append([pak_stem, rel_str, target_slot, key, native_hash(source), source, 'recovered'])
                        unlisted_by_slot[target_slot].append((key, native_hash(source), source))

        for slot, tables in sorted(dlc_catalog.items()):
            pak_stem = sorted(dlc_owners[slot])[-1]
            pak_name = pak_stem.removeprefix('TS2Prototype-WindowsNoEditor-')
            pak_mod_index = key_modules_by_pak.get(pak_stem, {})
            en = select_locales(tables, LOCALES[:3])
            zh = select_locales(tables, LOCALES[3:])
            de_tbl = tables.get('de', {})
            is_unlocalized, fix_keys = slot_classification[slot]
            if _is_held(pak_name, pak_stem):
                held_slots.add(slot)
                dlc_report.append({
                    'pak': pak_name,
                    'locres_path': slot,
                    'table_type': 'held',
                    'source_keys': len(en),
                    'official_zh': 0,
                    'literal': 0,
                    'fix_keys': 0,
                    'stock_corrected': 0,
                    'skipped_gap': 0,
                    'unlisted_recovered': 0,
                    'pending': 0,
                })
                continue
            is_overhaul = _matches_overhaul(pak_name, pak_stem)
            if is_overhaul:
                overhaul_slots.add(slot)
            counts = Counter()
            entries_out = []
            slot_key_modules: dict[str, list] = {}

            en_items = list(en.items())

            for seq_idx, (key, (h, source)) in enumerate(en_items):
                oz = zh.get(key)
                m_info = pak_mod_index.get(key)
                m_name, m_ord = (m_info[0], m_info[1]) if m_info else ('', None)
                is_audit_ret = (pak_name, slot, key) in audit_retranslate_exact
                fixed = exact_fixes.get((slot, key))
                german_here = de_tbl[key][1] if key in de_tbl and de_tbl[key][0] == h else ''
                role_here = infer_text_role(source, Path(slot).stem, _extract_ns(key, pak_name))
                ev_here = {'role': role_here, 'de_ref': german_here, 'pak': pak_name, 'slot': slot, 'loc_key': key}
                fix_tags = (rules_engine.fixed_review_tags(source, rules_engine.normalize_post(fixed, pak_name, source=source), evidence=ev_here)
                            if fixed is not None else [])
                if is_overhaul or is_audit_ret or fix_tags:
                    if not is_translatable(source):
                        entries_out.append([key, h, source, None])
                        counts['literal'] += 1
                    else:
                        german = de_tbl[key][1] if key in de_tbl and de_tbl[key][0] == h else ''
                        sid = register_string(source, 'dlc', pak_name, german, key, slot=slot, seq=seq_idx, mod=m_name, mod_ord=m_ord, neighbors=neighbors_at(en_items, seq_idx, source))
                        entries_out.append([key, h, None, sid])
                        audit_force_pairs.add((pak_name, sid))
                        if fix_tags:
                            audit_force_meta.setdefault(f'{pak_name}::{sid}', {
                                'reason': f'逐键修复需要复核: {"|".join(fix_tags)}', 'prev_bad': fixed,
                            })
                        if is_audit_ret:
                            af_info = audit_retranslate_info.get((pak_name, slot, key))
                            if af_info:
                                audit_force_meta.setdefault(f'{pak_name}::{sid}', af_info)
                        if m_info:
                            slot_key_modules[key] = [m_name, m_ord]
                        if is_audit_ret:
                            counts['fix_keys'] += 1
                        counts['pending'] += 1
                elif fixed is not None:
                    entries_out.append([key, h, fixed, None, source])
                    counts['stock_corrected'] += 1
                elif key in fix_keys:
                    german = de_tbl[key][1] if key in de_tbl and de_tbl[key][0] == h else ''
                    sid = register_string(source, 'dlc', pak_name, german, key, slot=slot, seq=seq_idx, mod=m_name, mod_ord=m_ord, neighbors=neighbors_at(en_items, seq_idx, source))
                    entries_out.append([key, h, None, sid])
                    if m_info:
                        slot_key_modules[key] = [m_name, m_ord]
                    counts['fix_keys'] += 1
                    counts['pending'] += 1
                elif oz and oz[0] == h:
                    pn_low, ps_low = pak_name.lower(), pak_stem.lower()
                    is_trusted_ref = args.trust_official or any(
                        t == pn_low or t == ps_low or t in pn_low or t in ps_low
                        for t in trusted_official_targets
                    )
                    if not is_trusted_ref and not audit_driven_mode:
                        if not is_translatable(source):
                            entries_out.append([key, h, source, None])
                            counts['literal'] += 1
                        else:
                            german = de_tbl[key][1] if key in de_tbl and de_tbl[key][0] == h else ''
                            sid = register_string(source, 'dlc', pak_name, german, key, slot=slot, seq=seq_idx, mod=m_name, mod_ord=m_ord, neighbors=neighbors_at(en_items, seq_idx, source))
                            entries_out.append([key, h, None, sid])
                            if m_info:
                                slot_key_modules[key] = [m_name, m_ord]
                            counts['official_untrusted'] += 1
                            counts['pending'] += 1
                    else:
                        oz_norm = rules_engine.normalize_post(oz[1], pak_name, source=source)
                        p1_bad = (rules_engine.check_p1_tags(source, oz_norm, stage='extract_official')
                                  if is_trusted_ref or kick_official_p1 else [])
                        bad_tags = list(dict.fromkeys(p1_bad + rules_engine.fixed_review_tags(source, oz_norm, evidence=ev_here)))
                        if bad_tags:
                            if not is_translatable(source):
                                entries_out.append([key, h, source, None])
                                counts['stock_p1_autohealed'] += 1
                            else:
                                german = de_tbl[key][1] if key in de_tbl and de_tbl[key][0] == h else ''
                                sid = register_string(source, 'dlc', pak_name, german, key, slot=slot, seq=seq_idx, mod=m_name, mod_ord=m_ord, neighbors=neighbors_at(en_items, seq_idx, source))
                                entries_out.append([key, h, None, sid])
                                audit_force_pairs.add((pak_name, sid))
                                audit_force_meta.setdefault(f'{pak_name}::{sid}', {
                                    'reason': f'官中提取期体检命中硬错误: {"|".join(bad_tags)}',
                                    'prev_bad': oz[1],
                                })
                                if m_info:
                                    slot_key_modules[key] = [m_name, m_ord]
                                counts['stock_p1_kicked'] += 1
                                counts['pending'] += 1
                        else:
                            entries_out.append([key, h, oz[1], None, source])
                            counts['official_zh'] += 1
                elif not is_translatable(source):
                    entries_out.append([key, h, source, None])
                    counts['literal'] += 1
                elif is_unlocalized or args.dlc_scope == 'all-gaps' or (oz is not None and oz[0] != h):
                    german = de_tbl[key][1] if key in de_tbl and de_tbl[key][0] == h else ''
                    sid = register_string(source, 'dlc', pak_name, german, key, slot=slot, seq=seq_idx, mod=m_name, mod_ord=m_ord, neighbors=neighbors_at(en_items, seq_idx, source))
                    entries_out.append([key, h, None, sid])
                    if m_info:
                        slot_key_modules[key] = [m_name, m_ord]
                    counts['pending'] += 1
                else:
                    entries_out.append([key, h, source, None])
                    counts['official_skipped_gap'] += 1

            for key, (h, text) in zh.items():
                if key not in en and text:
                    entries_out.append([key, h, text, None])
                    counts['official_extra'] += 1

            existing_slot_keys = set(en.keys()) | set(zh.keys())
            base_seq = len(en)
            for u_idx, (key, h, source) in enumerate(unlisted_by_slot.get(slot, ())):
                if key in existing_slot_keys:
                    continue
                existing_slot_keys.add(key)
                m_info = pak_mod_index.get(key)
                m_name, m_ord = (m_info[0], m_info[1]) if m_info else ('', None)
                sid = register_string(source, 'dlc', pak_name, '', key, slot=slot, seq=base_seq + u_idx, mod=m_name, mod_ord=m_ord)
                entries_out.append([key, h, None, sid])
                if m_info:
                    slot_key_modules[key] = [m_name, m_ord]
                counts['unlisted_recovered'] += 1
                counts['pending'] += 1

            if counts['stock_corrected'] and not counts['pending']:
                # A correction-only table must retain exactly the shipped Chinese key set.
                # Preserve English source as the 5th element so pack-time hard P1 checks stay active.
                entries_out = [
                    ([key, h, exact_fixes.get((slot, key), text), None, en[key][1]]
                     if key in en and en[key][1]
                     else [key, h, exact_fixes.get((slot, key), text), None])
                    for key, (h, text) in zh.items()
                ]
            if counts['pending'] > 0 or counts['stock_corrected'] or (
                audit_driven_mode and not exclude_zero_change_official and not is_unlocalized and counts['official_zh'] > 0
            ):
                tbl_obj = {'pak': pak_name, 'entries': entries_out}
                if is_overhaul:
                    tbl_obj['overhaul'] = True
                if slot_key_modules:
                    tbl_obj['key_modules'] = slot_key_modules
                dlc_tables_out[slot] = tbl_obj

            table_type = (
                'official_overhaul' if is_overhaul
                else 'unlocalized' if is_unlocalized
                else 'official_fix' if counts['fix_keys'] or counts['stock_corrected']
                else 'official_stale' if counts['pending'] > 0
                else 'official_ok'
            )
            dlc_report.append({
                'pak': pak_name,
                'locres_path': slot,
                'table_type': table_type,
                'source_keys': len(en),
                'official_zh': counts['official_zh'],
                'literal': counts['literal'],
                'fix_keys': counts['fix_keys'] + counts['stock_corrected'],
                'stock_corrected': counts['stock_corrected'],
                'skipped_gap': counts['official_skipped_gap'],
                'unlisted_recovered': counts['unlisted_recovered'],
                'pending': counts['pending'],
            })

    # Bind label exceptions to actual pending occurrences, never a global word.
    decisions = []
    if include_dlc:
        with args.key_decisions.open(encoding='utf-8-sig', newline='') as f:
            for row in csv.DictReader(f):
                slot, key = row['slot'], row['key']
                table = dlc_tables_out.get(slot, {})
                valid = any(
                    row_e[0] == key and row_e[1] == int(row['hash']) and row_e[3] and strings_map[row_e[3]]['s'] == row['source']
                    for row_e in table.get('entries', ()))
                if (row['action'] not in ('preserve','translate') or not row['zh'].strip()
                        or (row['action'] == 'preserve' and row['zh'] != row['source'])
                        or TOKEN.findall(row['source']) != TOKEN.findall(row['zh'])):
                    raise ValueError(f'Invalid label decision: {key}')
                applied = valid and table.get('pak') == row['pak'] and row['scope'] == 'dlc'
                if applied:
                    locks = table.setdefault('key_edits', {})
                    if key in locks:
                        raise ValueError(f'Duplicate label decision: {key}')
                    locks[key] = [int(row['hash']), row['source'], row['zh'], row['action']]
                decisions.append(['apply' if applied else 'review', *row.values()])
        dump_csv(reports/'key_decisions.csv', ['state','scope','pak','slot','key','hash','source','zh','action'], decisions)

    # 6. Process Mods (full or delta)
    mod_tables_out = {
        'core_path': CORE_PATH,
        'stock_core': [],
        'mods': {},
    }
    mod_report: list[dict] = []
    selected_mod_paks: list[Path] = []
    active_mod_names: list[str] = []
    prev_snapshot = {}
    if MOD_SNAPSHOT_PATH.is_file():
        try:
            prev_snapshot = json.loads(MOD_SNAPSHOT_PATH.read_text(encoding='utf-8'))
        except Exception:
            prev_snapshot = {}

    if include_mods:
        stock_zh = core_tables.get(CORE_PATH, {}).get('zh', {})
        mod_tables_out['stock_core'] = [[k, h, text] for k, (h, text) in stock_zh.items()]

        host_candidates = []
        for slot, tables in sorted(dlc_catalog.items()):
            if not slot.startswith('TS2Prototype/Plugins/DLC/'):
                continue
            if (args.trust_official or trusted_official_targets or audit_driven_mode) and slot in dlc_tables_out:
                continue
            if slot in overhaul_slots or slot in held_slots:
                continue
            is_unlocalized, fix_keys = slot_classification.get(slot, (True, set()))
            if is_unlocalized or fix_keys or any(s == slot for s, k in exact_fixes):
                continue
            en = select_locales(tables, LOCALES[:3])
            zh = select_locales(tables, LOCALES[3:])
            if not zh or not any(HAN.search(txt) for _, txt in zh.values()):
                continue
            if any(k in zh and zh[k][0] != h for k, (h, _) in en.items()):
                continue
            if any((k not in zh or zh[k][0] != h or not HAN.search(zh[k][1])) and is_translatable(src) for k, (h, src) in en.items()):
                continue
            host_candidates.append((len(zh), slot, zh))

        if host_candidates:
            def _is_base_training_center(slot_path: str) -> bool:
                low = slot_path.lower()
                return (
                    '/dlc/trainingcenter/' in low
                    or '/dlc/trainingcenter_' in low
                    or '/dlc/tswtrainingcenter/' in low
                )

            host_candidates.sort(key=lambda item: (0 if _is_base_training_center(item[1]) else 1, item[0], item[1]))
            host_cache_path = CACHE_DIR / 'mod_host_dlc.json'
            chosen_candidate = None
            if not include_dlc and host_cache_path.is_file():
                try:
                    cached_slot = json.loads(host_cache_path.read_text(encoding='utf-8')).get('slot')
                    chosen_candidate = next((c for c in host_candidates if c[1] == cached_slot), None)
                except Exception:
                    chosen_candidate = None
            if chosen_candidate and not _is_base_training_center(chosen_candidate[1]) and _is_base_training_center(host_candidates[0][1]):
                chosen_candidate = host_candidates[0]
            _, best_slot, best_zh = chosen_candidate or host_candidates[0]
            host_pak = sorted(dlc_owners[best_slot])[-1].removeprefix('TS2Prototype-WindowsNoEditor-')
            mod_tables_out['host_dlc'] = {
                'slot': best_slot,
                'pak': host_pak,
                'base_entries': [[k, h, text] for k, (h, text) in best_zh.items()],
            }
            if include_dlc or _is_base_training_center(best_slot):
                host_cache_path.write_text(json.dumps({'slot': best_slot, 'pak': host_pak}, ensure_ascii=False), encoding='utf-8')
            print(f'Selected Mod carrier DLC slot: {best_slot} (pak={host_pak}, preserved={len(best_zh)})', flush=True)

        genuine_mods: list[Path] = []
        skipped_loc_paks: list[str] = []
        for pak in mod_paks_all:
            if is_loc_patch_pak(pak, pak_paths_map[pak]):
                skipped_loc_paks.append(pak.name)
            else:
                genuine_mods.append(pak)
        active_mod_names = [p.stem for p in genuine_mods]

        if skipped_loc_paks:
            print(f'Skipped {len(skipped_loc_paks)} localization patch PAK(s) in UserContent: {", ".join(skipped_loc_paks)}', flush=True)

        if args.only_mods:
            needles = [m.lower() for m in args.only_mods]
            selected_mod_paks = [
                p for p in genuine_mods
                if any(n == p.stem.lower() or n in p.stem.lower() or n == p.name.lower() for n in needles)
            ]
            if not selected_mod_paks:
                raise ValueError(f'No Mod PAKs matched --only-mods {args.only_mods} in {mod_dir}')
        elif args.changed_mods:
            for p in genuine_mods:
                size, mtime_ns = pak_stat(p)
                prev = prev_snapshot.get(p.name)
                if not prev or prev.get('size') != size or prev.get('mtime_ns') != mtime_ns:
                    selected_mod_paks.append(p)
            removed_mod_files = sorted(set(prev_snapshot.keys()) - {p.name for p in genuine_mods})
            if not selected_mod_paks and not removed_mod_files:
                print('No new, modified, or removed Mod PAKs found since last snapshot. Nothing to extract.', flush=True)
                return
            if not selected_mod_paks and removed_mod_files:
                print(
                    f'Detected {len(removed_mod_files)} removed Mod PAK(s): {", ".join(removed_mod_files)} '
                    '(generating prune-only delta ZIP)',
                    flush=True,
                )
        else:
            selected_mod_paks = genuine_mods

        def extract_mod_pak(pak: Path):
            paths = pak_paths_map[pak]
            locres_wanted = locres_paths_from_list(paths, dlc_only=False)
            uexps = [
                p for p in paths
                if p.endswith('.uexp') and MOD_TEXT.search(p) and not EXCLUDE_ASSET.search(p)
            ]
            wanted = sorted(set(locres_wanted) | set(uexps))
            if not wanted:
                return pak, None, [], []
            root = unpack_selected(pak, 'user-mod', wanted, force=args.force_rescan)
            return pak, root, locres_wanted, uexps

        raw_mod_results = _run_cancellable_pool(extract_mod_pak, selected_mod_paks, max_workers=6)

        # Load historical mod key registry so cross-mod & intra-mod ambiguity checks work in mods_delta mode too
        mod_key_registry: dict[str, dict[str, list[str] | str]] = {}
        if not args.force_rescan and MOD_KEY_REGISTRY_PATH.is_file():
            try:
                mod_key_registry = json.loads(MOD_KEY_REGISTRY_PATH.read_text(encoding='utf-8'))
            except Exception:
                mod_key_registry = {}

        mod_native_catalog: dict[str, dict[str, dict]] = {}
        mod_uexp_assets: dict[str, list[tuple[str, str]]] = {}
        mod_locres_keys: dict[str, set[str]] = defaultdict(set)

        for pak, root, locres_wanted, uexps in raw_mod_results:
            mod_name = pak.stem
            if not root:
                mod_native_catalog[mod_name] = {}
                mod_uexp_assets[mod_name] = []
                mod_key_registry[mod_name] = {}
                continue

            slot_tables = defaultdict(dict)
            for rel_str in locres_wanted:
                rel = Path(rel_str)
                locale = rel.parent.name
                slot = (rel.parent.parent / 'zh' / rel.name).as_posix()
                entries = read(root / rel_str)
                mod_locres_keys[mod_name].update(entries.keys())
                slot_tables[slot].setdefault(locale, {}).update(entries)
            mod_native_catalog[mod_name] = slot_tables

            found_assets = []
            seen_k = set()
            reg_sets: dict[str, set[str]] = defaultdict(set)
            for rel_str in uexps:
                data = (root / rel_str).read_bytes()
                for key, source in sorted(set(asset_text(data))):
                    reg_sets[key].add(source)
                    if key not in seen_k:
                        seen_k.add(key)
                        found_assets.append((key, source))
            mod_uexp_assets[mod_name] = sorted(found_assets)
            mod_key_registry[mod_name] = {k: sorted(vals) for k, vals in reg_sets.items()}

        # Prune uninstalled mods from registry and build ambiguity set across ALL active mods
        active_set = set(active_mod_names)
        mod_key_registry = {m: kmap for m, kmap in mod_key_registry.items() if m in active_set}
        MOD_KEY_REGISTRY_PATH.write_text(json.dumps(mod_key_registry, ensure_ascii=False), encoding='utf-8')

        key_sources_across_mods: dict[str, set[str]] = defaultdict(set)
        for mname, kmap in mod_key_registry.items():
            for key, vals in kmap.items():
                if isinstance(vals, str):
                    key_sources_across_mods[key].add(vals)
                else:
                    key_sources_across_mods[key].update(vals)

        for pak in selected_mod_paks:
            mod_name = pak.stem
            native_out = {}
            core_additions = []
            counts = Counter()

            for slot, tables in sorted(mod_native_catalog.get(mod_name, {}).items()):
                en = select_locales(tables, LOCALES[:3])
                zh = select_locales(tables, LOCALES[3:])
                de_tbl = tables.get('de', {})
                rows = []
                pending_here = 0
                en_items = list(en.items())
                for seq_idx, (key, (h, source)) in enumerate(en_items):
                    oz = zh.get(key)
                    translatable = is_translatable(source, is_mod=True)
                    matched = oz is not None and oz[0] == h
                    bad_tags = []
                    if matched:
                        german_here = de_tbl[key][1] if key in de_tbl and de_tbl[key][0] == h else ''
                        role_here = infer_text_role(source, Path(slot).stem, _extract_ns(key, mod_name))
                        ev_here = {'role': role_here, 'de_ref': german_here, 'pak': mod_name, 'slot': slot, 'loc_key': key}
                        normalized = rules_engine.normalize_post(oz[1], mod_name, source=source)
                        for candidate in dict.fromkeys((oz[1], normalized)):
                            bad_tags.extend(rules_engine.fixed_review_tags(source, candidate, evidence=ev_here))
                            bad_tags.extend(rules_engine.check_p1_tags(source, candidate, stage='extract_official'))
                            bad_tags.extend(rules_engine.check_p1_tags(source, candidate, stage='pack_gate'))
                    if matched and not bad_tags and (HAN.search(oz[1]) or not translatable):
                        rows.append([key, h, oz[1], None, source])
                        counts['native_zh'] += 1
                    elif not translatable:
                        rows.append([key, h, source, None])
                        counts['literal'] += 1
                    else:
                        german = de_tbl[key][1] if key in de_tbl and de_tbl[key][0] == h else ''
                        sid = register_string(
                            source, 'mod', mod_name, german, key, slot=slot, seq=seq_idx,
                            neighbors=neighbors_at(en_items, seq_idx, source, is_mod=True),
                        )
                        rows.append([key, h, None, sid])
                        if bad_tags:
                            audit_force_pairs.add((mod_name, sid))
                            audit_force_meta.setdefault(f'{mod_name}::{sid}', {
                                'reason': f'Mod 原生中文需要复核: {"|".join(dict.fromkeys(bad_tags))}',
                                'prev_bad': oz[1],
                            })
                            counts['native_review'] += 1
                        pending_here += 1
                        counts['native_pending'] += 1
                for key, (h, text) in zh.items():
                    if key not in en and text:
                        rows.append([key, h, text, None])
                if pending_here > 0:
                    native_out[slot] = rows

            own_locres = mod_locres_keys[mod_name]
            for key, source in mod_uexp_assets.get(mod_name, ()):
                if key in official_keys or key in own_locres:
                    counts['shared_official'] += 1
                    continue
                if len(key_sources_across_mods[key]) != 1:
                    counts['ambiguous'] += 1
                    continue
                if not is_translatable(source, is_mod=True):
                    counts['literal'] += 1
                    continue
                sid = register_string(source, 'mod', mod_name, '', key)
                core_additions.append([key, native_hash(source), sid])
                counts['core_pending'] += 1

            mod_tables_out['mods'][mod_name] = {
                'native_tables': native_out,
                'core_additions': core_additions,
            }
            mod_report.append({
                'mod': mod_name,
                'native_tables': len(native_out),
                'native_pending': counts['native_pending'],
                'core_additions': len(core_additions),
                'shared_official': counts['shared_official'],
                'ambiguous': counts['ambiguous'],
                'literal': counts['literal'],
                'native_review': counts['native_review'],
            })

    # Finalize per-key German evidence on conflicted slots before serializing strings.json
    for rec in strings_map.values():
        for sc in (rec.get('slot_ctx') or {}).values():
            all_kd = sc.pop('_all_key_de', None)
            if isinstance(all_kd, dict):
                non_empty_de = {v for v in all_kd.values() if v}
                if len(non_empty_de) > 1:
                    sc['de'] = ''
                    sc['de_conflict'] = True
                    sc['key_de'] = all_kd
                elif len(non_empty_de) == 1 and not sc.get('de_conflict'):
                    sc['de'] = next(iter(non_empty_de))

    # 7. Write reports and content-addressed ZIP
    binary_patches: dict[str, bytes] = {}
    binary_sources = {}
    binary_patch_warnings: list[dict[str, str]] = []
    if include_dlc and not args.no_binary_patches:
        for asset_base, old_ascii, new_zh in DLC_BINARY_PATCH_SPECS:
            uasset_rel = f'{asset_base}.uasset'
            uexp_rel = f'{asset_base}.uexp'
            owner = next(
                (p for p in dlc_paks if uasset_rel in pak_paths_map[p] and uexp_rel in pak_paths_map[p]),
                None,
            )
            if owner is None:
                continue
            root = unpack_selected(owner, 'DLC', [uasset_rel, uexp_rel])
            try:
                new_uasset, new_uexp = patch_culture_invariant_ftext(
                    (root / uasset_rel).read_bytes(),
                    (root / uexp_rel).read_bytes(),
                    old_ascii,
                    new_zh,
                )
            except ValueError as err:
                print(f'[WARNING] Skipped binary patch {asset_base}: {err}', flush=True)
                binary_patch_warnings.append({'asset': asset_base, 'pak': owner.stem, 'error': str(err)})
                continue
            binary_patches[uasset_rel] = new_uasset
            binary_patches[uexp_rel] = new_uexp
            for rel in (uasset_rel, uexp_rel):
                binary_sources[rel] = dict(pak=owner.stem.removeprefix('TS2Prototype-WindowsNoEditor-'),
                                           original_sha256=hashlib.sha256((root / rel).read_bytes()).hexdigest())
            print(f'Prepared optional DLC binary patch: {asset_base} ({old_ascii!r} -> {new_zh!r})', flush=True)

    glossary = load_glossary()
    curated_overrides = load_curated_overrides()
    tiered_dictionaries = load_tiered_dictionaries()
    term_summary = build_terms(reports, strings_map, tiered_dictionaries, include_dlc)
    print('专业词典',term_summary,flush=True)
    diff_summary = None
    if args.diff_against and args.diff_against.is_file():
        with ZipFile(args.diff_against) as old_zf:
            old_dlc = json.loads(old_zf.read('dlc_tables.json'))
        old_slots, new_slots = set(old_dlc.keys()), set(dlc_tables_out.keys())
        diff_summary = {
            'against': args.diff_against.name,
            'kept_dlc_tables': len(old_slots & new_slots),
            'added_dlc_tables': sorted(new_slots - old_slots),
            'removed_dlc_tables': sorted(old_slots - new_slots),
        }

    kb_entries = active_kb.build_zip_snapshot_entries()
    kb_sha256 = active_kb.sha256

    routes = json.loads((DICTIONARIES_DIR / 'routes.json').read_text(encoding='utf8'))
    actual_output_overhaul_paks = sorted({str(tbl.get('pak') or '') for tbl in dlc_tables_out.values() if tbl.get('overhaul')})
    scanned_dlc_paks_low = {
        p.stem.removeprefix('TS2Prototype-WindowsNoEditor-').lower()
        for p in (dlc_paks if include_dlc else ())
    }
    candidate_exclusions: dict[str, str] = {}
    for pk in sorted(resolved_overhaul_paks - set(actual_output_overhaul_paks)):
        pk_low = pk.removeprefix('TS2Prototype-WindowsNoEditor-').lower()
        if pk_low in policy_hold_low:
            candidate_exclusions[pk] = 'held'
        elif pk_low not in scanned_dlc_paks_low:
            candidate_exclusions[pk] = 'not_found_in_dlc_dir'
        else:
            candidate_exclusions[pk] = 'no_overhaul_table_emitted'
    if not include_dlc:
        threshold_metrics = {}
        threshold_all_exceeded = []
    meta = {
        'routes': routes,
        'vehicle_aliases': vehicle_aliases,
        'official_donors': donors,
        'schema': 2,
        'slot_context_version': SLOT_CONTEXT_VERSION,
        'reference_v4': reference_summary,
        'dlc_selection': {
            'mode': 'trust_official' if args.trust_official else ('audit_driven' if audit_driven_mode else 'zero_trust'),
            'unlocalized_han_ratio_threshold': unlocalized_threshold,
            'overhaul_retranslate_rate_threshold': overhaul_rate_threshold,
            'reuse_official_as_tm': reuse_official_as_tm,
            'reuse_previous_drive_tm': reuse_previous_drive_tm,
            'output_overhaul_to_separate_pak': output_overhaul_separate,
            'exclude_zero_change_official_tables': exclude_zero_change_official,
            'kick_official_p1_failures_to_retranslate': kick_official_p1,
            'audit_source': dlc_selection_cfg.get('audit_source', '') if audit_driven_mode else '',
            'overhaul_paks': sorted(resolved_overhaul_paks),
            'overhaul_sources': {k: sorted(set(v)) for k, v in overhaul_sources.items()},
            'overhaul_comparison': {
                'force_list': sorted(set(overhaul_sources['force_list'])),
                'threshold_all_exceeded': sorted(set(threshold_all_exceeded)),
                'threshold_promoted': sorted(set(threshold_all_exceeded) - set(overhaul_sources['force_list'])),
                'threshold_metrics': threshold_metrics,
                'audit_json': sorted(set(overhaul_sources['audit_json'])),
                'cli': sorted(set(overhaul_sources['cli'])),
                'final_union': sorted(resolved_overhaul_paks),
                'actual_output_paks': actual_output_overhaul_paks,
                'candidate_exclusions': candidate_exclusions,
                'pak_reasons': {
                    pk: sorted(
                        src_name
                        for src_name, pks in overhaul_sources.items()
                        if pk in pks
                    )
                    for pk in sorted(resolved_overhaul_paks)
                },
                'diff_vs_force_list': {
                    'added_beyond_force_list': sorted(resolved_overhaul_paks - set(overhaul_sources['force_list'])),
                    'in_force_list_not_promoted_by_threshold': sorted(set(overhaul_sources['force_list']) - set(threshold_all_exceeded)),
                },
            },
            'hold_paks': policy_hold_paks,
            'held_slots': sorted(held_slots),
        },
        'kb': {
            'schema_version': 1,
            'sha256': kb_sha256,
            'files': len(kb_entries),
        },
        'binary_mode': 'separate' if binary_patches else 'none',
        'binary_sources': binary_sources,
        'binary_patch_warnings': binary_patch_warnings if include_dlc else [],
        'rail_terms': term_summary,
        'bundle_mode': bundle_mode,
        'dlc_scope': args.dlc_scope,
        'created_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'dlc_paks': len(dlc_paks) if include_dlc else 0,
        'mod_paks': len(selected_mod_paks) if include_mods else 0,
        'active_mod_paks': active_mod_names if include_mods else None,
        'stats': {
            **input_context_coverage(strings_map),
            'unique_strings': len(strings_map),
            'dlc_strings': sum('dlc' in r['scopes'] for r in strings_map.values()),
            'mod_strings': sum('mod' in r['scopes'] for r in strings_map.values()),
            'dlc_tables': len(dlc_tables_out),
            'dlc_unlocalized_tables': sum(1 for r in dlc_report if r['table_type'] == 'unlocalized' and r['pending'] > 0),
            'dlc_fix_tables': sum(1 for r in dlc_report if r['table_type'] == 'official_fix'),
            'dlc_fix_keys': sum(r['fix_keys'] for r in dlc_report),
            'mods_count': len(mod_tables_out['mods']),
            'official_memory': len(official_memory),
            'binary_patches': len(binary_patches),
            'binary_patch_warnings': len(binary_patch_warnings) if include_dlc else 0,
        },
    }
    if diff_summary is not None:
        meta['diff_summary'] = diff_summary
    if audit_force_pairs:
        meta['audit_force_items'] = [[p, s] for p, s in sorted(audit_force_pairs)]
    if audit_force_meta:
        meta['audit_force_meta'] = audit_force_meta

    with ZipFile(out_zip, 'w', compression=ZIP_DEFLATED) as archive:
        zip_write_json(archive, 'meta.json', meta)
        zip_write_json(archive, 'glossary.json', glossary)
        zip_write_json(archive, 'curated_overrides.json', curated_overrides)
        zip_write_json(archive, 'dictionaries.json', tiered_dictionaries)
        zip_write_json(archive, 'official_memory.json', official_memory)
        zip_write_json(archive, 'strings.json', strings_map)
        zip_write_json(archive, 'dlc_tables.json', dlc_tables_out)
        if include_dlc:
            zip_write_json(archive, 'stock_fixes.json', [row for row in fix_audit if row[0] == 'apply'])
        zip_write_json(archive, 'mod_tables.json', mod_tables_out)
        for rel_path, raw_bytes in sorted(binary_patches.items()):
            archive.writestr(ZipInfo(f'binary_patches/{rel_path}'), raw_bytes, compress_type=ZIP_DEFLATED)
        for rel_path, raw_bytes in kb_entries:
            archive.writestr(ZipInfo(rel_path), raw_bytes, compress_type=ZIP_DEFLATED)

    report_dir = out_zip.parent if args.reports else OUTPUT_DIR
    report_dir.mkdir(parents=True, exist_ok=True)
    if dlc_report:
        dump_csv(reports/'recovered.csv', ['pak','asset','slot','key','hash','source','state'], recovered)
        (reports/'DLC-report.csv').write_bytes(csv_bytes(list(dlc_report[0].keys()), dlc_report))
        (report_dir / 'DLC-report.csv').write_bytes(
            csv_bytes(list(dlc_report[0].keys()), dlc_report)
        )
    if mod_report:
        (report_dir / 'Mod-report.csv').write_bytes(
            csv_bytes(list(mod_report[0].keys()), mod_report)
        )

    if include_mods and not args.only_mods:
        snap = {}
        for p in mod_paks_all:
            if not is_loc_patch_pak(p, pak_paths_map[p]):
                size, mtime_ns = pak_stat(p)
                snap[p.name] = {'size': size, 'mtime_ns': mtime_ns}
        MOD_SNAPSHOT_PATH.write_text(json.dumps(snap, indent=2), encoding='utf-8')

    print(
        f'Done [{bundle_mode} | dlc_scope={args.dlc_scope}] -> {out_zip}\n'
        f'  DLC tables with pending text: {len(dlc_tables_out)} '
        f'(unlocalized={meta["stats"]["dlc_unlocalized_tables"]}, official_fix={meta["stats"]["dlc_fix_tables"]}, '
        f'fix_keys={meta["stats"]["dlc_fix_keys"]}) from {meta["dlc_paks"]} PAKs\n'
        f'  Mods scanned: {meta["mod_paks"]}, unique pending strings: {meta["stats"]["unique_strings"]:,} '
        f'(DLC={meta["stats"]["dlc_strings"]:,}, Mod={meta["stats"]["mod_strings"]:,})\n'
        f'  Official exact-text memory entries: {len(official_memory):,}',
        flush=True,
    )
    if diff_summary is not None:
        print(
            f'  Diff vs {diff_summary["against"]}: kept={diff_summary["kept_dlc_tables"]}, '
            f'added={len(diff_summary["added_dlc_tables"])}, removed={len(diff_summary["removed_dlc_tables"])}',
            flush=True,
        )


if __name__ == '__main__':
    main()
