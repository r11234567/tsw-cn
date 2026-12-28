#!/usr/bin/env python3
"""
TSW7 简体中文本地化【先核对、再修补】脚本 (audit_repair.py)

模式 1（本机零 GPU 离线核对已生成的 .pak）:
    python audit_repair.py --input output/TSW7-Clean-Input.zip --dlc-pak "zhcn/TSW7-ZH-DLC_P (1).pak" --mods-pak "zhcn/TSW7-ZH-Mods_P (1).pak" --out output/audit_report.csv

模式 2（Colab / 本地已启动 llama-server 时，自动核对 Drive 缓存 + 定向返修 + 清坏缓存 + 复核重打 PAK）:
    python audit_repair.py --repair --work-root /content/drive/MyDrive/TSW7-LocStudio --input TSW7-Clean-Input.zip --endpoint http://127.0.0.1:8080 --prune
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import subprocess
import tempfile
import threading
import uuid
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

import requests

from tswloc import locres
import qa_check
import text_ops

ROOT = Path(__file__).resolve().parent
REPAK = ROOT / 'tools' / 'repak.exe'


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


def _load_colab_namespace(
    work_root: Path,
    input_zip_name: str,
    run_tag: str,
    scope: str = 'all',
    reuse_drive_tm: bool = True,
    prune_stale: bool = False,
    ai_review: bool = False,
    ai_review_scope: str = 'risky',
    ai_review_min_chars: int = 55,
) -> dict:
    # Legacy-compat fixture loader retained solely for historical tests.
    src = (ROOT / 'archive_legacy' / 'colab_runtime.py').read_text(encoding='utf-8')
    sections = {}
    for part in src.split('# %% ')[1:]:
        name, body = part.split('\n', 1)
        sections[name.strip()] = body

    local_cache = Path('/content/tsw7-studio') if Path('/content').is_dir() else (work_root / 'cache')
    local_cache.mkdir(parents=True, exist_ok=True)
    for d in ('inputs', 'imports', 'library', 'outputs'):
        (work_root / d).mkdir(parents=True, exist_ok=True)

    ns = {
        '__builtins__': __builtins__,
        'csv': csv,
        'hashlib': __import__('hashlib'),
        'io': io,
        'json': json,
        'os': os,
        'platform': __import__('platform'),
        're': __import__('re'),
        'shutil': __import__('shutil'),
        'socket': __import__('socket'),
        'subprocess': subprocess,
        'tarfile': __import__('tarfile'),
        'tempfile': tempfile,
        'threading': threading,
        'time': __import__('time'),
        'Counter': Counter,
        'defaultdict': defaultdict,
        'ThreadPoolExecutor': ThreadPoolExecutor,
        'as_completed': as_completed,
        'datetime': dt.datetime,
        'timezone': dt.timezone,
        'Path': Path,
        'PurePosixPath': PurePosixPath,
        'requests': requests,
        'read': locres.read,
        'save': locres.save,
        'native_hash': locres.native_hash,
        'LOCMETA_MAGIC': locres.LOCMETA_MAGIC,
        'build_locmeta_bytes': locres.build_locmeta_bytes,
        'save_locmeta': locres.save_locmeta,
        'HAN': text_ops.HAN,
        'TOKEN': text_ops.TOKEN,
        'text_sha16': text_ops.text_sha16,
        'is_translatable': text_ops.is_translatable,
        'is_valid_translation': text_ops.is_valid_translation,
        'hard_rejection_reasons': text_ops.hard_rejection_reasons,
        'is_acceptable_translation': text_ops.is_acceptable_translation,
        'describe_defects': text_ops.describe_defects,
        'decompose_service': text_ops.decompose_service,
        'assemble_service': text_ops.assemble_service,
        'mask_protected': text_ops.mask_protected,
        'unmask_protected': text_ops.unmask_protected,
        'make_template': text_ops.make_template,
        'restore_template': text_ops.restore_template,
        'has_model_artifact': text_ops.has_model_artifact,
        'audit_translation': text_ops.audit_translation,
        'check_sentence_drop': text_ops.check_sentence_drop,
        'find_station_consistency_issues': text_ops.find_station_consistency_issues,
        'is_verbatim_exempt_vehicle_code': text_ops.is_verbatim_exempt_vehicle_code,
        'normalize_zh_punctuation': text_ops.normalize_zh_punctuation,
        'is_boilerplate_drive_service_desc': text_ops.is_boilerplate_drive_service_desc,
        'is_prefixed_non_service_title': text_ops.is_prefixed_non_service_title,
        'is_natural_prose_for_review': text_ops.is_natural_prose_for_review,
        'RAIL_CODE_RE': text_ops.RAIL_CODE_RE,
        'MASK_TOKEN_RE': text_ops.MASK_TOKEN_RE,
        'decompose_location_track': text_ops.decompose_location_track,
        'assemble_location_track': text_ops.assemble_location_track,
        'try_compose_formation': text_ops.try_compose_formation,
        'infer_pak_region_context': text_ops.infer_pak_region_context,
        'needs_context_isolated_tm': text_ops.needs_context_isolated_tm,
        'is_polysemous_ctx_term': text_ops.is_polysemous_ctx_term,
        'clustering_stem_key': text_ops.clustering_stem_key,
        'is_high_risk_review_item': text_ops.is_high_risk_review_item,
        'is_tutorial_or_scenario_title': text_ops.is_tutorial_or_scenario_title,
        'fold_diacritics': text_ops.fold_diacritics,
        'is_vehicle_card': text_ops.is_vehicle_card,
        'is_passenger_vehicle_card': text_ops.is_passenger_vehicle_card,
        'TEXT_ROLE_LABELS': text_ops.TEXT_ROLE_LABELS,
        'infer_text_role': text_ops.infer_text_role,
        'find_glossary_violations': text_ops.find_glossary_violations,
        'review_regression_reasons': text_ops.review_regression_reasons,
        'audit_intra_route_consistency': text_ops.audit_intra_route_consistency,
        'normalize_service_emdash': text_ops.normalize_service_emdash,
        'restore_line_endings': text_ops.restore_line_endings,
        'strip_operator_suffix': text_ops.strip_operator_suffix,
        'sanitize_legacy_zh': text_ops.sanitize_legacy_zh,
        'IN_COLAB': False,
        'ZIP_CURATED_OVERRIDES': {},
        'ZIP_DICTIONARIES': {},
        'CURATED_OVERRIDES_PATH': work_root / 'library' / 'curated_overrides.json',
        'DICTIONARIES_DIR': work_root / 'library' / 'dictionaries',
        'SCOPE': scope,
        'BUNDLE_MODE': 'full',
        'INPUT_ZIP': input_zip_name,
        'REUSE_DRIVE_TM': reuse_drive_tm,
        'AUTO_HEAL_DRIVE_TM': True,
        'REUSE_OFFICIAL_TM': True,
        'USE_GLOSSARY_EXACT': True,
        'USE_IMPORTED_PAKS': False,
        'FORCE_RETRANSLATE_PAKS': [],
        'EXCLUDE_DLC_PAKS': [],
        'EXCLUDE_MOD_PAKS': [],
        'INCLUDE_BINARY_PATCHES': True,
        'DLC_BINARY_PATCHES': {},
        'PRUNE_LIBRARY_TO_CURRENT': prune_stale,
        'RESUME_CURRENT_RUN': True,
        'RUN_TAG': run_tag,
        'SESSION_ID': uuid.uuid4().hex[:12],
        'ACTIVE_MOD_PAKS': None,
        'MERGE_PREVIOUS_MODS': True,
        'ALLOW_PARTIAL_PACK': True,
        'BATCH_ROWS': 10,
        'STATION_BATCH_ROWS': 20,
        'MAX_BATCH_CHARS': 1200,
        'USE_TEMPLATE_COMPRESSION': False,
        'USE_GERMAN_REF': False,
        'AI_REVIEW_ENABLED': ai_review,
        'AI_REVIEW_MODEL': 'same',
        'AI_REVIEW_SCOPE': ai_review_scope,
        'AI_REVIEW_MIN_CHARS': ai_review_min_chars,
        'AI_REVIEW_MIN_WORDS': 8,
        'AI_REVIEW_BATCH_ROWS': 4,
        'AI_REVIEW_REASONING_EFFORT': 'low',
        'AI_REVIEW_REASONING_BUDGET': 512,
        'AI_REVIEW_TEMPERATURE': 0.6,
        'AI_REVIEW_TOP_P': 0.95,
        'AI_REVIEW_SKIP_DONE': True,
        'RESPONSE_FORMAT_MODE': 'llama.cpp',
        'TERM_OVERRIDES': {},
        'LOCAL_CACHE': local_cache,
        'WORK_ROOT': work_root,
        'INPUT_DIR': work_root / 'inputs',
        'IMPORT_DIR': work_root / 'imports',
        'LIB_DIR': work_root / 'library',
        'OUTPUT_DIR': work_root / 'outputs',
        'MANUAL_CSV': work_root / 'library' / 'manual_overrides.csv',
        'AI_TM_PATH': work_root / 'library' / 'ai_tm.jsonl',
        'STATION_TM_PATH': work_root / 'library' / 'station_tm.jsonl',
        'TEMPLATE_TM_PATH': work_root / 'library' / 'template_tm.jsonl',
        'MOD_STATE_PATH': work_root / 'library' / 'mod_state.json',
        'AI_REVIEW_DONE_PATH': work_root / 'library' / 'ai_review_done.jsonl',
    }
    exec(sections['engine'], ns)
    exec(sections['pack_lib'], ns)
    return ns


def audit_and_repair_workspace(
    work_root: Path,
    input_zip: Path,
    *,
    endpoint_url: str | None = None,
    model_name: str = 'qwen4',
    slots: int = 2,
    run_tag: str = 'repair-auto',
    scope: str = 'all',
    prune_stale: bool = False,
    ai_review: bool = False,
    ai_review_scope: str = 'risky',
    ai_review_min_chars: int = 55,
    pack: bool = True,
    repak_bin: Path | None = None,
) -> dict:
    """Audit Drive/workspace TM, repair defective/missing items if endpoint_url is given, purge bad TM lines, and optionally repack."""
    ns = _load_colab_namespace(
        work_root, input_zip.name, run_tag, scope=scope, prune_stale=prune_stale,
        ai_review=ai_review, ai_review_scope=ai_review_scope, ai_review_min_chars=ai_review_min_chars,
    )
    with ZipFile(input_zip) as zf:
        zip_names = set(zf.namelist())
        meta = json.loads(zf.read('meta.json'))
        glossary = json.loads(zf.read('glossary.json'))
        if 'curated_overrides.json' in zip_names:
            zip_curated = json.loads(zf.read('curated_overrides.json'))
        elif (ROOT / 'curated_overrides.json').is_file():
            zip_curated = json.loads((ROOT / 'curated_overrides.json').read_text(encoding='utf-8'))
        else:
            zip_curated = {}
        if 'dictionaries.json' in zip_names:
            zip_dictionaries = json.loads(zf.read('dictionaries.json'))
        else:
            zip_dictionaries = {}
        official_mem = json.loads(zf.read('official_memory.json'))
        strings = json.loads(zf.read('strings.json'))
        dlc_tables = json.loads(zf.read('dlc_tables.json'))
        mod_tables = json.loads(zf.read('mod_tables.json'))
        dlc_binary_patches = {
            name[len('binary_patches/'):]: zf.read(name)
            for name in zip_names
            if name.startswith('binary_patches/') and not name.endswith('/')
        }

    ns['ZIP_CURATED_OVERRIDES'] = zip_curated
    ns['META'] = meta
    with ZipFile(input_zip) as z:
        ns['BASELINE'] = json.loads(z.read('baseline.json')) if 'baseline.json' in z.namelist() else []
    ns['SEPARATE_ASSETS'] = meta.get('binary_mode') == 'separate'
    ns['ZIP_DICTIONARIES'] = zip_dictionaries
    ns['DLC_BINARY_PATCHES'] = dlc_binary_patches
    ns['BUILTIN_TERM_OVERRIDES'] = ns['load_curated_overrides']()
    ns['TIERED_DICTIONARIES'] = ns['load_tiered_dictionaries']()

    bundle_mode = meta.get('bundle_mode', 'full')
    active_mods = meta.get('active_mod_paks')

    if endpoint_url:
        res = ns['run_audit_and_repair'](
            strings, dlc_tables, mod_tables, official_mem, glossary,
            endpoint_url=endpoint_url.rstrip('/'),
            model_name=model_name,
            req_headers={},
            active_slots=slots,
            bundle_mode=bundle_mode,
            scope=scope,
            prune_stale=prune_stale,
            repak_bin=repak_bin,
        )
        if ai_review:
            res['ai_review'] = ns['run_ai_review'](
                strings, dlc_tables, mod_tables, official_mem, glossary,
                endpoint_url=endpoint_url.rstrip('/'),
                model_name=model_name,
                req_headers={},
                active_slots=slots,
                scope=scope,
                review_scope=ai_review_scope,
                min_chars=ai_review_min_chars,
                repak_bin=repak_bin,
            )
    else:
        before = ns['audit_current_state'](
            strings, dlc_tables, mod_tables, official_mem, glossary,
            scope=scope,
            csv_out=ns['OUTPUT_DIR'] / 'audit_before_repair.csv',
            repak_bin=repak_bin,
        )
        res = {'before': before, 'after': before, 'compacted': {}}

    built = []
    if pack:
        built = ns['pack_outputs'](
            strings, dlc_tables, mod_tables, official_mem, glossary,
            bundle_mode=bundle_mode,
            scope=scope,
            allow_partial=True,
            active_mod_paks=active_mods,
            prune_library=prune_stale,
            dlc_binary_patches=dlc_binary_patches,
            repak_bin=repak_bin,
        )
    res['built_paks'] = built
    return res


def main(argv=None):
    parser = argparse.ArgumentParser(description='TSW7 本地/Colab 先核对后修补工具')
    parser.add_argument('--repair', action='store_true', help='启用修补模式（核对 Drive TM -> 定向返修 -> 清理坏条 -> 重打 PAK）')
    parser.add_argument('--input', required=True, type=Path, help='extract_pack.py 生成的输入 ZIP 路径或文件名')
    parser.add_argument('--dlc-pak', type=Path, help='离线核对模式下的 DLC .pak 路径')
    parser.add_argument('--mods-pak', type=Path, help='离线核对模式下的 Mods .pak 路径')
    parser.add_argument('--out', type=Path, default=ROOT / 'output' / 'audit_report.csv', help='核对报告 CSV 输出路径')
    parser.add_argument('--work-root', type=Path, default=Path('.'), help='--repair 模式下的工作根目录（含 library/outputs）')
    parser.add_argument('--endpoint', default=None, help='已启动的 llama-server/OpenAI 兼容接口地址，如 http://127.0.0.1:8080')
    parser.add_argument('--model', default='qwen4', help='模型别名（默认 qwen4）')
    parser.add_argument('--slots', type=int, default=2, help='并发请求槽位数（默认 2，L4 稳态最佳）')
    parser.add_argument('--run-tag', default='repair-20261213', help='本次返修记录的 RUN_TAG')
    parser.add_argument('--scope', default='all', choices=['all', 'dlc', 'mods'], help='核对/修补范围')
    parser.add_argument('--prune', action='store_true', help='修补后清理失效旧条目与坏缓存条目')
    parser.add_argument('--ai-review', action='store_true', help='可选开启 AI 二审校对（需配合 --endpoint，查漏译/语境错译/地名漂移）')
    parser.add_argument('--ai-review-scope', default='risky', choices=['risky', 'prose', 'flagged', 'all'], help='AI 二审范围（默认 risky）')
    parser.add_argument('--ai-review-min-chars', type=int, default=55, help='prose 模式下进入 AI 二审的最短英文字符数（默认 55）')
    parser.add_argument('--no-pack', action='store_true', help='仅核对修补 TM，不重打 .pak')
    args = parser.parse_args(argv)

    if not args.repair:
        report = audit_paks(args.input, dlc_pak=args.dlc_pak, mods_pak=args.mods_pak, out_csv=args.out)
        print(
            f"核对完成: 共检查 {report['checked_entries']:,} 条 | "
            f"结构错误={report['struct_counts']} | "
            f"硬伤缺陷={report['hard_unique_count']} 条唯一文本 {report['hard_counts']} | "
            f"一般QA提醒={report['soft_counts']}"
        )
        print(f"详细报告已写入: {args.out}")
        for row in report['hard_rows'][:20]:
            print(f"  [{row['issues']}][{row['kind']}:{row['pak']}] {row['source']!r} => {row['zh']!r}")
        return

    input_zip = args.input if args.input.is_file() else (args.work_root / 'inputs' / args.input)
    res = audit_and_repair_workspace(
        args.work_root,
        input_zip,
        endpoint_url=args.endpoint,
        model_name=args.model,
        slots=args.slots,
        run_tag=args.run_tag,
        scope=args.scope,
        prune_stale=args.prune,
        ai_review=args.ai_review,
        ai_review_scope=args.ai_review_scope,
        ai_review_min_chars=args.ai_review_min_chars,
        pack=not args.no_pack,
    )
    print(f"输出文件: {[str(p) for p in res['built_paks']]}")


if __name__ == '__main__':
    main()
