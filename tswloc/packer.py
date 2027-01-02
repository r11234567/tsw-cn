"""Full dual-gate packer: DLC + OfficialOverhaul + Mods (+ host_dlc / delta merge) + Assets + reports + archive.

Layer 4 (L4): may import only L1-L3 (`locres`, `text_utils`, `rules_engine`, `storage`).
"""
from __future__ import annotations

import hashlib
import io
import json
import platform
import shutil
import subprocess
import tarfile
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable

import requests

from .locres import build_locmeta_bytes, read as read_locres, save as save_locres
from .planner import station_fallback_issues, valid_station
from .rules_engine import RulesEngine
from .storage import RunStorage, can_prune_stale
from .text_utils import HAN, check_table_term_consistency, is_translatable, text_sha16

REPAK_LINUX_URL = 'https://github.com/trumank/repak/releases/download/v0.2.3/repak_cli-x86_64-unknown-linux-gnu.tar.xz'
REPAK_LINUX_SHA256 = '933bdb8e26f34e8fd70ea50201efca39df041de58aa83b1cd6eb83da124a2046'


def ensure_repak(
    cache_dir: Path | str,
    *,
    preferred: Path | str | None = None,
    http_get: Callable[..., Any] | None = None,
    expected_sha256: str = REPAK_LINUX_SHA256,
    machine: str | None = None,
) -> Path:
    """Locate or bootstrap `repak` CLI with strict SHA-256 verification and `--version` self-check."""
    if preferred:
        pref_p = Path(preferred)
        if pref_p.is_file():
            return pref_p
        if found_pref := shutil.which(str(preferred)):
            return Path(found_pref)
    if installed := shutil.which('repak'):
        return Path(installed)
    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    ready = cache_path / 'repak'
    if ready.is_file():
        return ready
    arch = (machine or platform.machine()).lower()
    if http_get is None and arch not in ('x86_64', 'amd64'):
        raise RuntimeError(f'自动下载 repak 需要 x86-64 Linux 环境，当前架构: {arch}')
    getter = http_get or requests.get
    resp = getter(REPAK_LINUX_URL, timeout=(10, 120))
    resp.raise_for_status()
    data = resp.content
    actual_sha = hashlib.sha256(data).hexdigest()
    if actual_sha != expected_sha256:
        raise ValueError(f'repak 下载校验失败: expected={expected_sha256[:12]} actual={actual_sha[:12]}')
    with tempfile.TemporaryDirectory(dir=cache_path) as tmp:
        target = Path(tmp) / 'repak'
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:xz') as tf:
            member = next(m for m in tf if m.isfile() and m.name.split('/')[-1] == 'repak')
            extracted = tf.extractfile(member)
            if extracted is None:
                raise RuntimeError('repak 压缩包缺少可执行文件')
            target.write_bytes(extracted.read())
        target.chmod(0o755)
        if http_get is None:
            subprocess.run([str(target), '--version'], check=True)
        target.replace(ready)
    return ready

MOD_PLUGIN_NAME = 'TSW7ZHMods'
MOD_LOCRES_ZH = f'TS2Prototype/Plugins/DLC/{MOD_PLUGIN_NAME}/Content/Localization/{MOD_PLUGIN_NAME}/zh/{MOD_PLUGIN_NAME}.locres'
MOD_LOCRES_EN = f'TS2Prototype/Plugins/DLC/{MOD_PLUGIN_NAME}/Content/Localization/{MOD_PLUGIN_NAME}/en/{MOD_PLUGIN_NAME}.locres'
MOD_LOCMETA = f'TS2Prototype/Plugins/DLC/{MOD_PLUGIN_NAME}/Content/Localization/{MOD_PLUGIN_NAME}/{MOD_PLUGIN_NAME}.locmeta'
MOD_UPLUGIN = f'TS2Prototype/Plugins/DLC/{MOD_PLUGIN_NAME}/{MOD_PLUGIN_NAME}.uplugin'
MOD_UPLUGINMANIFEST = f'TS2Prototype/Plugins/DLC/{MOD_PLUGIN_NAME}/{MOD_PLUGIN_NAME}.upluginmanifest'
MOD_UGC = f'TS2Prototype/Plugins/DLC/{MOD_PLUGIN_NAME}/Content/UGC/UGC_{MOD_PLUGIN_NAME}.uasset'


def _build_mod_uplugin_bytes() -> bytes:
    payload = {
        'FileVersion': 3,
        'Version': 1,
        'VersionName': '1.0',
        'FriendlyName': MOD_PLUGIN_NAME,
        'Description': 'TSW7 ZH Mod Localization Fallback Container',
        'Category': 'Localization',
        'EnabledByDefault': True,
        'CanContainContent': True,
        'LocalizationTargets': [{'Name': MOD_PLUGIN_NAME, 'LoadingPolicy': 'Always'}],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8')


def _build_mod_upluginmanifest_bytes() -> bytes:
    return json.dumps({'Contents': []}, indent=2).encode('utf-8')


def _build_mod_ugc_bytes() -> bytes:
    return b'TSW7ZHMODS_UGC_FALLBACK'


def _build_verified_pak(
    name: str,
    resources: dict[str, dict[str, tuple[int, str]]],
    repak_bin: Path,
    out_dir: Path,
    *,
    extra_files: dict[str, bytes] | None = None,
) -> Path:
    """Serialize .locres files, pack V11 .pak, and run repak list + unpack round-trip verification."""
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        stage_dir = tmp_path / 'stage'
        for rel_str, entries in resources.items():
            rel = PurePosixPath(rel_str)
            save_locres(stage_dir.joinpath(*rel.parts), entries, version=2)
        for rel_str, raw_bytes in (extra_files or {}).items():
            rel = PurePosixPath(rel_str)
            if rel.is_absolute() or '..' in rel.parts:
                raise ValueError(f'非法附加资源路径: {rel_str}')
            target = stage_dir.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw_bytes)
        pak_tmp = tmp_path / name
        proc = subprocess.run(
            [str(repak_bin), 'pack', str(stage_dir), str(pak_tmp), '--version', 'V11', '--compression', 'Zlib', '-q'],
            capture_output=True, text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f'repak pack failed ({name}): {proc.stderr or proc.stdout}')
        listed = set(subprocess.check_output([str(repak_bin), 'list', str(pak_tmp)], text=True, encoding='utf-8').splitlines())
        expected_paths = set(resources.keys()) | set((extra_files or {}).keys())
        if listed != expected_paths:
            raise RuntimeError(f'{name} 内部路径校验失败: expected={len(expected_paths)} actual={len(listed)}')
        verify_dir = tmp_path / 'verify'
        subprocess.run([str(repak_bin), 'unpack', str(pak_tmp), '-o', str(verify_dir), '-q'], check=True)
        for rel_str, expected in resources.items():
            if read_locres(verify_dir.joinpath(*PurePosixPath(rel_str).parts)) != expected:
                raise RuntimeError(f'{name} round-trip 校验失败: {rel_str}')
        for rel_str, expected in (extra_files or {}).items():
            if verify_dir.joinpath(*PurePosixPath(rel_str).parts).read_bytes() != expected:
                raise RuntimeError(f'{name} 附件回读不符: {rel_str}')
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / name
        tmp_copy = dest.with_suffix('.tmp')
        shutil.copyfile(pak_tmp, tmp_copy)
        tmp_copy.replace(dest)
        return dest


def _matches_set(pak_name: str, slot: str, target_set: set[str]) -> bool:
    if not target_set:
        return False
    pn = (pak_name or '').lower()
    pn_short = pn.removeprefix('ts2prototype-windowsnoeditor-')
    sl = (slot or '').lower()
    return pn in target_set or pn_short in target_set or (sl and sl in target_set)


def pack_and_archive(
    plan: dict[str, Any],
    strings: dict[str, dict[str, Any]],
    dlc_tables: dict[str, dict[str, Any]],
    mod_tables: dict[str, Any],
    *,
    rules: RulesEngine,
    storage: RunStorage,
    repak_bin: Path,
    bundle_mode: str = 'full',
    scope: str = 'all',
    active_mod_paks: list[str] | None = None,
    merge_previous_mods: bool = True,
    exclude_dlc_paks: list[str] | None = None,
    exclude_mod_paks: list[str] | None = None,
    canary_paks: list[str] | None = None,
    pilot_paks: list[str] | None = None,
    dlc_binary_patches: dict[str, bytes] | None = None,
    binary_sources: dict[str, Any] | None = None,
    include_binary_patches: bool = True,
    separate_assets: bool = False,
    separate_overhaul_pak: bool = True,
    prune_library: bool = False,
    allow_partial: bool = False,
    diagnostic_only: bool = False,
    strict_p1_gate: bool = True,
    release_prefix: str = 'v10-run',
    require_audit_file: bool = True,
    extra_log: list[str] | None = None,
) -> dict[str, Any]:
    """Enforce dual gates (completeness + mandatory audit coverage + unified P1 across DLC & Mods), pack & archive."""
    resolved: dict[str, tuple[str, str]] = plan.get('resolved_layers') or {}
    resolved_scoped: dict[tuple[str, str], str] = plan.get('resolved_scoped') or {}
    resolved_slot_scoped: dict[tuple[str, str, str], str] = plan.get('resolved_slot_scoped') or {}
    isolated_sids: set[str] = set(plan.get('isolated_sids') or ())
    key_edits: dict[tuple[str, str], dict[str, Any]] = plan.get('key_edits') or {}
    excl_dlc = {p.strip().lower() for p in (exclude_dlc_paks or ()) if str(p).strip()}
    excl_mod = {p.strip().lower() for p in (exclude_mod_paks or ()) if str(p).strip()}
    effective_filter = canary_paks if canary_paks else pilot_paks
    allow_set = {p.strip().lower() for p in (effective_filter or ()) if str(p).strip()}

    expected_mandatory: dict[str, dict[str, str]] = {}
    for lkey, info in (plan.get('required_mandatory') or {}).items():
        pk = str(info.get('pak') or '')
        slot_stem_req = str(info.get('slot_stem') or '')
        zh_cur = resolved_slot_scoped.get((pk, slot_stem_req, info['sid'])) if slot_stem_req else None
        if zh_cur is None:
            zh_cur = resolved_scoped.get((pk, info['sid']))
        if zh_cur is None and info['wid'] in resolved:
            zh_cur = resolved[info['wid']][1]
        src = strings[info['sid']]['s']
        zh_hash = (text_sha16(rules.final_translation(src, zh_cur, pk).strip(' '))
                   if zh_cur is not None else '__UNTRANSLATED__')
        expected_mandatory[lkey] = {'tm_key': str(info['tm_key']), 'zh_hash': zh_hash}

    # The plan already applied scope and slot filters. Partial fallback can
    # cover ordinary text only. Diagnostics never enter the release tree.
    if not diagnostic_only:
        # An in-memory plan may predate a station correction or a damaged
        # checkpoint. Never ship assemblies that no longer match the library.
        stations = storage.load_station_tm(reuse_all_runs=plan.get('reuse_all_runs', False))
        locks = plan.get('locked_stations', {})
        checked = {}
        for wid, meta in plan['item_meta'].items():
            if wid not in resolved:
                continue
            if 'station_dependencies' not in meta:
                if resolved[wid][0] in ('station_assembled', 'track_assembled') and meta.get('station_keys'):
                    raise RuntimeError(f'Missing station dependencies: {wid}')
                continue
            # A full-row fallback is valid only while exactly those stations
            # are still absent and its mandatory verdict covers the final text.
            provisional = (meta.get('station_fallback') and meta.get('mandatory_keys')
                           and all(k in expected_mandatory for k in meta['mandatory_keys']))
            issues = station_fallback_issues(meta, resolved[wid][1])
            if issues:
                raise RuntimeError(f'Invalid station fallback: {wid} / {issues}')
            for name, sk in meta['station_keys'].items():
                if sk not in checked:
                    rec = stations.get(sk, {})
                    checked[sk] = locks.get(sk) or (
                        rec['zh'] if rec.get('source') != 'locked_dict' and valid_station(name, rec, rules) else None
                    )
                if (sk not in meta['station_dependencies'] or meta['station_dependencies'][sk] != checked[sk]
                        or (not checked[sk] and not provisional)):
                    raise RuntimeError(f'Stale station dependency: {wid} / {name}，请重新运行翻译以更新拼装结果')
        pending = storage.pending_arbitrations()
        waiting = [wid for wid, meta in plan['item_meta'].items() if meta['tm_key'] in pending]
        if waiting:
            raise RuntimeError(f'Pending arbitration blocks release: {waiting[:3]}')
        storage.verify_mandatory_audit_gate(
            require_file=require_audit_file or bool(expected_mandatory),
            expected_mandatory=expected_mandatory,
        )
        if prune_library and can_prune_stale(bundle_mode, scope):
            storage.compact_and_purge_tm(set(strings.keys()), prune_stale=True)

    p1_blockers: list[dict[str, Any]] = []
    release_blocked = False
    review_rows: list[dict[str, Any]] = []
    normalization_rows = []

    def normalize(value, source, pak, slot, key, *, translated=False):
        trace = []
        result = (rules.final_translation(source, value, pak, trace=trace) if translated
                  else rules.normalize_post(value, pak, source=source, trace=trace))
        if trace:
            normalization_rows.append({'pak': pak, 'slot': slot, 'key': key, 'source': source,
                                       'before': value, 'after': result, 'rules': '|'.join(trace)})
        return result
    missing_rows: list[dict[str, Any]] = []
    qa_counts: Counter[str] = Counter()
    table_qa_rows: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)

    meta_by_slot_sid: dict[tuple[str, str, str], dict[str, Any]] = {}
    meta_by_pak_sid: dict[tuple[str, str], dict[str, Any]] = {}
    for _m in (plan.get('item_meta') or {}).values():
        _sid = _m.get('sid', '')
        _stem = _m.get('slot_stem', '')
        if _stem:
            meta_by_slot_sid[(_m.get('pak', ''), _stem, _sid)] = _m
        else:
            for _pk in (_m.get('paks') or [_m.get('pak', '')]):
                meta_by_pak_sid[(_pk, _sid)] = _m

    def _fixed_evidence(pak_name: str, slot: str, key: str, src: str) -> dict[str, Any] | None:
        if not src:
            return None
        sid = text_sha16(src)
        rec = strings.get(sid) or {}
        stem = Path(slot).stem if slot else ''
        sc = ((rec.get('slot_ctx') or {}).get(f'{pak_name}::{stem}') or {}) if stem else {}
        de_val = ''
        if isinstance(sc.get('key_de'), dict) and key in sc['key_de']:
            de_val = str(sc['key_de'][key] or '')
        elif sc.get('de'):
            de_val = str(sc['de'])
        return {'pak': pak_name, 'slot': slot, 'loc_key': key, 'de_ref': de_val}

    def _record_p1(pak_name: str, slot: str, key: str, src: str, zh: str, *,
                   fixed: bool = False, raw: str | None = None,
                   evidence: dict[str, Any] | None = None) -> list[str]:
        nonlocal release_blocked
        if src and is_translatable(src) and not zh.strip():
            raise RuntimeError(f'Empty translation: {pak_name}/{slot}/{key}')
        hits = rules.check_p1_tags(src, zh, stage='pack_gate')
        extra = []
        if fixed and src:
            # A legacy snapshot may still contain an unreviewed fixed value
            # that current extraction would route to mandatory review.
            extra = rules.fixed_review_tags(src, zh, evidence=_fixed_evidence(pak_name, slot, key, src))
        elif src:
            for candidate in dict.fromkeys((raw if raw is not None else zh, zh)):
                terms = None
                if not HAN.search(candidate):
                    matcher = plan.get('match_terms_for')
                    region = regions.get(pak_name, '')
                    terms = matcher(src, region, pak_name) if matcher and region else None
                extra.extend(rules.translation_blockers(src, candidate, terms, evidence=evidence))
            extra = list(dict.fromkeys(extra))
        if extra:
            release_blocked = True
            hits = list(dict.fromkeys(hits + extra))
            if len(review_rows) < 5000:
                review_rows.append({'pak': pak_name, 'slot': slot, 'key': key, 'issues': '|'.join(extra), 'source': src, 'zh': raw if raw is not None else zh})
        if hits:
            for tag in hits:
                qa_counts[tag] += 1
            p1_blockers.append({'pak': pak_name, 'slot': slot, 'key': key, 'issues': '|'.join(hits), 'source': src, 'zh': raw if raw is not None else zh})
        if src and is_translatable(src):
            table_qa_rows[(pak_name, slot)].append((key, src, zh))
        return hits

    def _record_qa(pak_name: str, slot: str, key: str, src: str, zh: str, raw: str | None,
                   evidence: dict[str, Any] | None = None) -> None:
        recorded = _record_p1(pak_name, slot, key, src, zh, raw=raw, evidence=evidence)
        issues = [tag for tag in rules.audit_translation(src, zh, evidence=evidence) if tag not in recorded]
        if issues:
            for tag in issues:
                qa_counts[tag] += 1
            if len(review_rows) < 5000:
                review_rows.append({'pak': pak_name, 'slot': slot, 'key': key, 'issues': '|'.join(issues), 'source': src, 'zh': zh})

    def _pick_entry(kind: str, pak_name: str, slot: str, entry: list) -> tuple[str, int, str, str]:
        key, h, literal_zh, sid = entry[0], int(entry[1]), entry[2], entry[3]
        fixed_src = str(entry[4]) if len(entry) >= 5 and entry[4] else ''
        if sid is None:
            zh = normalize(str(literal_zh if literal_zh is not None else fixed_src), fixed_src, pak_name, slot, key)
            _record_p1(pak_name, slot, key, fixed_src, zh, fixed=True)
            return key, h, fixed_src, zh
        src = str(strings[sid]['s'])
        slot_stem = Path(slot).stem if slot else ''
        expected = (expected_mandatory.get(f'{pak_name}@{slot_stem}::{sid}') if slot_stem else None) or expected_mandatory.get(f'{pak_name}::{sid}')
        # Per-key label decision lock
        ke = key_edits.get((slot, key))
        raw = None
        preserve = False
        if ke and isinstance(ke.get('edit'), list) and len(ke['edit']) >= 4 and int(ke['edit'][0]) == h and ke['edit'][1] == src:
            zh = str(ke['edit'][2] or '')
            preserve = ke['edit'][3] == 'preserve' and zh == src
        else:
            cand = resolved_slot_scoped.get((pak_name, slot_stem, sid)) if slot_stem else None
            if cand is None:
                cand = resolved_scoped.get((pak_name, sid))
            if cand is None and sid not in isolated_sids and sid in resolved:
                cand = resolved[sid][1]
            raw = None if cand is None else str(cand)
            zh = None if raw is None else normalize(raw, src, pak_name, slot, key, translated=True)
        if expected and not diagnostic_only and (zh is None or text_sha16(zh.strip(' ')) != expected['zh_hash']):
            raise RuntimeError(f'Final translation differs from reviewed text: {pak_name}/{slot}/{key}')
        if zh is not None:
            if preserve:
                _record_p1(pak_name, slot, key, src, zh, fixed=True)
            else:
                m_here = meta_by_slot_sid.get((pak_name, slot_stem, sid)) or meta_by_pak_sid.get((pak_name, sid))
                base_ev = (m_here or {}).get('service_evidence')
                ev_here = {**base_ev, 'slot': slot, 'loc_key': key} if isinstance(base_ev, dict) else None
                _record_qa(pak_name, slot, key, src, zh, raw, evidence=ev_here)
            return key, h, src, zh
        missing_rows.append({'scope': kind, 'pak': pak_name, 'slot': slot, 'key': key, 'hash': h, 'source': src, 'zh': ''})
        qa_counts['untranslated'] += 1
        if len(review_rows) < 5000:
            review_rows.append({'pak': pak_name, 'slot': slot, 'key': key, 'issues': 'untranslated', 'source': src, 'zh': ''})
        return key, h, src, src

    regions = {pk: m.get('region', '') for m in (plan.get('item_meta') or {}).values()
               for pk in (m.get('paks') or [m.get('pak')])}

    # 1. Collect DLC + OfficialOverhaul resources
    dlc_resources: dict[str, dict[str, tuple[int, str]]] = {}
    overhaul_resources: dict[str, dict[str, tuple[int, str]]] = {}
    dlc_extra: dict[str, bytes] = {}
    has_dlc_stage = False
    if scope in ('all', 'dlc') and bundle_mode in ('full', 'dlc') and dlc_tables:
        has_dlc_stage = True
        for slot, tbl in sorted(dlc_tables.items()):
            pak_name = str(tbl.get('pak') or '')
            if _matches_set(pak_name, slot, excl_dlc):
                continue
            if allow_set and not _matches_set(pak_name, slot, allow_set):
                continue
            entries: dict[str, tuple[int, str]] = {}
            for entry_row in tbl.get('entries') or ():
                k, h, _src, zh = _pick_entry('dlc', pak_name, slot, entry_row)
                entries[k] = (h, zh)
            if tbl.get('overhaul') and separate_overhaul_pak:
                overhaul_resources[slot] = entries
            else:
                dlc_resources[slot] = entries

        if include_binary_patches and dlc_binary_patches:
            bs = binary_sources or {}
            for rel_path, raw_bytes in sorted(dlc_binary_patches.items()):
                owner = str((bs.get(rel_path) or {}).get('pak') or '')
                if owner and (_matches_set(owner, '', excl_dlc) or (allow_set and not _matches_set(owner, '', allow_set))):
                    continue
                dlc_extra[rel_path] = raw_bytes

    # 2. Collect Mods resources (native_tables + core_additions + host_dlc carrier + delta merge)
    mod_resources: dict[str, dict[str, tuple[int, str]]] = {}
    mod_extra_files: dict[str, bytes] | None = None
    state_mods: dict[str, Any] = {}
    has_mod_stage = False
    if scope in ('all', 'mods') and bundle_mode in ('full', 'mods', 'mods_delta') and (
        mod_tables.get('mods') or mod_tables.get('stock_core') or storage.mod_state_path.is_file()
    ):
        has_mod_stage = True
        if bundle_mode == 'mods_delta' and merge_previous_mods and storage.mod_state_path.is_file():
            try:
                old_state = storage.load_mod_state()
                state_mods = dict(old_state.get('mods') or {})
            except Exception:
                state_mods = {}
            if active_mod_paks is not None:
                active_set = set(active_mod_paks)
                state_mods = {m: d for m, d in state_mods.items() if m in active_set}

        core_path = str(mod_tables.get('core_path') or 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres')
        for mod_name, mod_data in (mod_tables.get('mods') or {}).items():
            if _matches_set(mod_name, '', excl_mod):
                continue
            if allow_set and not _matches_set(mod_name, '', allow_set):
                continue
            native_built: dict[str, list] = {}
            for slot, rows in (mod_data.get('native_tables') or {}).items():
                built_rows = []
                for er in rows:
                    k, h, src, zh = _pick_entry('mod', mod_name, slot, er)
                    built_rows.append([k, h, er[3], src, zh])
                native_built[slot] = built_rows
            core_built = []
            for cr in mod_data.get('core_additions') or ():
                ck, ch, csid = cr[0], int(cr[1]), cr[2]
                _k, _h, src, zh = _pick_entry('mod', mod_name, core_path, [ck, ch, None, csid])
                core_built.append([ck, ch, csid, src, zh])
            state_mods[mod_name] = {'native_tables': native_built, 'core_additions': core_built}

        state_mods = {
            m: d for m, d in state_mods.items()
            if not _matches_set(m, '', excl_mod) and (not allow_set or _matches_set(m, '', allow_set))
        }

        stock_core_keys = {r[0] for r in (mod_tables.get('stock_core') or ())}
        mod_zh_entries: dict[str, tuple[int, str]] = {}
        mod_en_entries: dict[str, tuple[int, str]] = {}
        for _mname, mstate in sorted(state_mods.items()):
            carried = _mname not in (mod_tables.get('mods') or {})
            for slot, rows in (mstate.get('native_tables') or {}).items():
                table = mod_resources.setdefault(slot, {})
                for row in rows:
                    if carried and len(row) >= 5 and row[3]:
                        _record_p1(_mname, slot, row[0], str(row[3]), str(row[-1] or ''), fixed=row[2] is None)
                    if len(row) >= 5 and row[3] and is_translatable(str(row[3]), is_mod=True) and not str(row[-1] or '').strip():
                        raise RuntimeError(f'Empty translation: {_mname}/{slot}/{row[0]}')
                    table[row[0]] = (int(row[1]), str(row[-1]))
            for r in mstate.get('core_additions') or ():
                k, h = r[0], int(r[1])
                zh_text = str(r[-1])
                src_text = str(r[3]) if len(r) >= 5 and r[3] else zh_text
                if k not in stock_core_keys:
                    if carried and len(r) >= 5 and r[3]:
                        _record_p1(_mname, core_path, k, src_text, zh_text, fixed=r[2] is None)
                    if is_translatable(src_text, is_mod=True) and not str(r[-1] or '').strip():
                        raise RuntimeError(f'Empty translation: {_mname}/{core_path}/{k}')
                    mod_zh_entries[k] = (h, zh_text)
                    mod_en_entries[k] = (h, src_text)

        host_dlc = mod_tables.get('host_dlc') or {}
        host_slot = str(host_dlc.get('slot') or '')
        if host_slot and mod_zh_entries:
            host_entries = dict(mod_zh_entries)
            host_pak = str(host_dlc.get('pak') or '')
            for item in host_dlc.get('base_entries') or ():
                host_entries[item[0]] = (int(item[1]), normalize(str(item[2]), '', host_pak, '', item[0]))
            mod_resources[host_slot] = host_entries
        elif mod_zh_entries:
            mod_resources[MOD_LOCRES_ZH] = mod_zh_entries
            mod_resources[MOD_LOCRES_EN] = mod_en_entries
            mod_extra_files = {
                MOD_UPLUGIN: _build_mod_uplugin_bytes(),
                MOD_UPLUGINMANIFEST: _build_mod_upluginmanifest_bytes(),
                MOD_UGC: _build_mod_ugc_bytes(),
                MOD_LOCMETA: build_locmeta_bytes(MOD_PLUGIN_NAME, 'en'),
            }

    # 3. Completeness Gate
    if missing_rows:
        storage.write_fallback_csv(missing_rows)
        if not allow_partial:
            raise RuntimeError(f'仍有 {len(missing_rows)} 条待译未完成，拒绝出包！（详见 fallback.csv）')

    # 4. Unified table consistency & hard P1 QA Gate across BOTH DLC & Mods
    consistency_warnings: list[dict[str, Any]] = []
    for (t_pak, t_slot), t_rows in table_qa_rows.items():
        for warn in check_table_term_consistency(t_slot, t_rows):
            qa_counts['table_term_split'] += 1
            consistency_warnings.append({'pak': t_pak, **warn})
            if len(review_rows) < 5000:
                review_rows.append({'pak': t_pak, **warn})
    storage.write_review_report_csv(review_rows)
    storage.write_normalization_report(normalization_rows)

    if p1_blockers:
        storage.write_p1_blockers_csv(p1_blockers)
        if strict_p1_gate or (release_blocked and not diagnostic_only):
            raise RuntimeError(f'P1 硬 QA 门禁拦截：检出 {len(p1_blockers)} 条待处理项（详见 p1_blockers.csv）。'
                               '请修订被拦译文。旧输入中的固定译文需重新提取并完成复核。')

    # 5. Build & round-trip verify .pak artifacts
    ts = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    if diagnostic_only:
        release_dir = storage.run_output_dir / 'diagnostics' / ts
        output_dir = release_dir
        prefix = 'DIAGNOSTIC-'
    else:
        release_dir = storage.releases_dir / f'{release_prefix}-{ts}'
        output_dir = storage.output_dir
        prefix = ''
    built_paks: list[Path] = []
    if has_dlc_stage:
        if dlc_resources or (dlc_extra and not separate_assets):
            built_paks.append(_build_verified_pak(
                prefix + 'TSW7-ZH-DLC.pak', dlc_resources, repak_bin, output_dir,
                extra_files=(None if separate_assets else (dlc_extra or None)),
            ))
        if overhaul_resources:
            built_paks.append(_build_verified_pak(
                prefix + 'TSW7-ZH-OfficialOverhaul.pak', overhaul_resources, repak_bin, output_dir,
            ))
        if separate_assets and dlc_extra:
            built_paks.append(_build_verified_pak(
                prefix + 'TSW7-ZH-Assets.pak', {}, repak_bin, output_dir, extra_files=dlc_extra,
            ))

    if has_mod_stage and mod_resources:
        built_paks.append(_build_verified_pak(
            prefix + 'TSW7-ZH-Mods.pak', mod_resources, repak_bin, output_dir, extra_files=mod_extra_files,
        ))
        if not diagnostic_only:
            storage.save_mod_state({'version': 2, 'run': storage.run_tag, 'mods': state_mods})

    # 6. Archive release artifacts & RUN_SUMMARY.md
    release_dir.mkdir(parents=True, exist_ok=True)
    archived: list[str] = []
    for p in built_paks:
        dst = release_dir / p.name
        if p != dst:
            shutil.copy2(p, dst)
        archived.append(dst.name)

    for aux in (
        storage.proposals_csv_path,
        storage.proposals_jsonl_path,
        storage.review_changes_csv_path,
        storage.arbiter_csv_path,
        storage.polish_changes_csv_path,
        storage.mandatory_audit_path,
        storage.unresolved_legacy_path,
        storage.stage1_stations_csv_path,
        storage.review_report_csv_path,
        storage.p1_blockers_csv_path,
        storage.fallback_csv_path,
        storage.failure_events_path,
    ):
        if aux.is_file():
            dst = release_dir / aux.name
            shutil.copy2(aux, dst)
            archived.append(dst.name)

    summary_lines = [
        f'# TSW7 v10 构建报告 ({ts} UTC)',
        '',
        f'- **RUN_TAG**: `{storage.run_tag}`',
        f'- **总词条**: {len(plan.get("selected_sids", ())):,}',
        f'- **剩余未译**: {len(missing_rows):,} (allow_partial={allow_partial})',
        f'- **P1 硬错误**: {len(p1_blockers)}',
        f'- **表内一致性告警**: {len(consistency_warnings)}',
        f'- **QA 计数**: `{dict(qa_counts)}`',
        '',
        '## 归档文件',
        *[f'- `{name}`' for name in archived],
        '',
    ]
    if diagnostic_only:
        summary_lines.insert(0, '# DIAGNOSTIC ONLY - DO NOT RELEASE')
    if extra_log:
        summary_lines.extend(['## 事件日志', *[f'- {line}' for line in extra_log], ''])
    summary_path = release_dir / 'RUN_SUMMARY.md'
    summary_path.write_text('\n'.join(summary_lines), encoding='utf-8')

    return {
        'diagnostic_only': diagnostic_only,
        'built_paks': built_paks,
        'release_dir': release_dir,
        'summary_path': summary_path,
        'archived': archived,
        'remaining': len(missing_rows),
        'qa_counts': dict(qa_counts),
        'consistency_warnings': consistency_warnings,
    }
