"""Stage 1 (stations + assembly), read-only preview, and Stage 2 (context-first per-module) translator.

Layer 4 (L4): may import only L1-L3 (`kb_loader`, `text_utils`, `rules_engine`, `storage`, `dossier`, `llm_client`).
"""
from __future__ import annotations

from collections import deque
from typing import Any

from .dossier import format_dossier_block, load_dossier
from .kb_loader import KnowledgeBase
from .planner import model_context
from .llm_client import OpenAICompatClient, StallWatchdog, run_parallel_batches, translate_with_bisect
from .rules_engine import RulesEngine
from .storage import RunStorage
from .text_utils import (
    HAN,
    assemble_location_track,
    assemble_service,
    assess_station_confidence,
    mask_protected,
    normalize_zh_punctuation,
    restore_edge_tabs,
    restore_line_endings,
    text_sha16,
    unmask_protected,
)


def _restore_candidate(source, raw, saved):
    # A missing edge tab can be reconstructed exactly. Leave interior tabs,
    # placeholders and all other formatting under the normal strict check.
    value = unmask_protected(raw, saved)
    if value is None and '\t' in source and isinstance(raw, str):
        markers = list(saved)
        core = source.strip(' ')
        for pos, count in ((0, len(core) - len(core.lstrip('\t'))),
                           (-1, len(core) - len(core.rstrip('\t')))):
            for _ in range(count):
                if not markers or markers[pos][1] != '\t' or markers[pos][0] in raw:
                    break
                markers.pop(pos)
        value = unmask_protected(raw, markers)
    return restore_edge_tabs(source, value) if value is not None else None


def run_stage1_stations(
    plan: dict[str, Any],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient,
    batch_rows: int = 20,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
    reuse_all_runs: bool = False,
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Translate unique station atoms (with optional concurrency & watchdog), audit confidence, persist CSV."""
    station_zh: dict[str, str] = {k: str(v) for k, v in (plan.get('station_tm') or {}).items() if v}
    locked_stations: dict[str, str] = {k: str(v) for k, v in (plan.get('locked_stations') or {}).items() if v}
    # The planner already screened historical stations. Only refresh new
    # current-run checkpoints here when repeating a previously built plan.
    existing = storage.load_station_tm(reuse_all_runs=reuse_all_runs and 'station_tm' not in plan)
    for k, v in existing.items():
        if v.get('zh') and k not in locked_stations and v.get('source') != 'locked_dict':
            station_zh[k] = str(v['zh'])
    station_texts: dict[str, str] = plan.get('station_texts') or {}
    station_regions: dict[str, str] = plan.get('station_regions') or {}
    station_paks: dict[str, str] = plan.get('station_paks') or {}
    station_owners = plan.get('station_owners') or {}
    match_terms_for = plan.get('match_terms_for')
    locked_to_save = [
        {'k': sk, 's': station_texts[sk], 'zh': zh, 'region': station_regions.get(sk, 'global'), 'source': 'locked_dict'}
        for sk, zh in locked_stations.items()
        if sk in station_texts and sk not in existing
    ]
    if locked_to_save:
        storage.append_station_tm(locked_to_save)
    queue: list[str] = [sk for sk in plan.get('station_queue', ()) if sk not in station_zh]
    audit_rows: list[dict[str, Any]] = []

    if queue:
        sys_prompt = kb.render_prompt('station')
        chunks = [queue[i:i + max(1, batch_rows)] for i in range(0, len(queue), max(1, batch_rows))]

        def _val(row: dict[str, Any], zh: str) -> list[str]:
            if not zh or not HAN.search(zh):
                return ['missing_han']
            bad = rules.hard_rejection_reasons(row['src'], zh, mode='station')
            p1 = [h.rule_id for h in rules.check_p1(row['src'], zh, stage='translate_hard')]
            return list(dict.fromkeys(bad + p1))

        def _work(chunk: list[str]):
            rows = []
            for sk in chunk:
                reg = station_regions.get(sk, 'global')
                row_obj: dict[str, Any] = {'id': sk, 'src': station_texts[sk], 'region': reg}
                owners = station_owners.get(sk) or ([station_paks[sk]] if sk in station_paks else [])
                if len(owners) == 1:
                    row_obj['pak'] = owners[0]
                elif owners:
                    row_obj['paks'] = owners[:4]
                row_obj['ctx'] = ' | '.join([reg, *owners[:4]])
                if callable(match_terms_for):
                    terms = match_terms_for(station_texts[sk], reg, station_paks.get(sk, ''))
                    # An exact lock may have been explicitly bypassed for audit.
                    terms = {k: v for k, v in terms.items() if k != station_texts[sk]}
                    if terms:
                        row_obj['terms'] = terms
                rows.append(row_obj)
            return translate_with_bisect(client, sys_prompt, rows, validator=_val)

        def _persist(result):
            accepted, failed = result
            to_save = []
            for sk, zh in accepted.items():
                zh_clean = rules.normalize_post(zh.strip())
                station_zh[sk] = zh_clean
                to_save.append({'k': sk, 's': station_texts[sk], 'zh': zh_clean, 'region': station_regions.get(sk, 'global')})
            for f in failed:
                storage.append_failure_event('stage1_station', str(f.get('error') or f.get('defect') or 'failed'), {'id': f.get('id')})
            storage.append_station_tm(to_save)

        run_parallel_batches(chunks, _work, max_workers=max_workers, watchdog=watchdog, on_result=_persist)

    for sk, src in sorted(station_texts.items()):
        zh = station_zh.get(sk, '')
        conf, reasons = assess_station_confidence(src, zh, in_locked_dict=(sk in locked_stations))
        audit_rows.append({
            'key': sk,
            'source': src,
            'zh': zh,
            'confidence': conf,
            'region': station_regions.get(sk, 'global'),
            'reason': '|'.join(reasons) if reasons else 'ok',
        })
    storage.write_stage1_stations_review(audit_rows)
    return station_zh, audit_rows


def run_preview(
    plan: dict[str, Any],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    client: OpenAICompatClient,
    max_rows: int = 12,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> list[dict[str, str]]:
    """Read-only preview translation (never persists to storage)."""
    item_meta: dict[str, dict[str, Any]] = plan.get('item_meta') or {}
    resolved = plan.get('resolved_layers') or {}
    sample_sids = [sid for sid in plan.get('individual_queue', ()) if sid not in resolved][:max(1, max_rows)]
    if not sample_sids:
        return []
    by_role: dict[str, list[str]] = {}
    for sid in sample_sids:
        by_role.setdefault(item_meta[sid]['role'], []).append(sid)

    batches = list(by_role.items())
    saved_maps: dict[str, list[tuple[str, str]]] = {}
    match_terms_for = plan.get('match_terms_for')

    def _work(role_pair: tuple[str, list[str]]) -> dict[str, str]:
        role, sids = role_pair
        sys_prompt = kb.render_role_system_prompt(role)
        rows = []
        local_maps: dict[str, list[tuple[str, str]]] = {}
        for sid in sids:
            meta = item_meta[sid]
            src = meta['source']
            masked, saved = mask_protected(src)
            local_maps[sid] = saved
            row_obj = {'id': sid, 'src': masked, **model_context(meta, match_terms_for)}
            rows.append(row_obj)
        accepted, _failed = translate_with_bisect(client, sys_prompt, rows, max_depth=1)
        saved_maps.update(local_maps)
        return accepted

    merged_acc: dict[str, str] = {}
    for acc in run_parallel_batches(batches, _work, max_workers=max_workers, watchdog=watchdog):
        merged_acc.update(acc)

    out: list[dict[str, str]] = []
    for sid in sample_sids:
        src = item_meta[sid]['source']
        raw = merged_acc.get(sid, '')
        zh = _restore_candidate(src, raw, saved_maps.get(sid, [])) or raw
        zh = rules.normalize_post(restore_line_endings(src, normalize_zh_punctuation(src, zh)), item_meta[sid]['pak'])
        out.append({'sid': sid, 'pak': item_meta[sid]['pak'], 'role': item_meta[sid]['role'], 'source': src, 'zh': zh})
    return out


def run_stage2_translate(
    plan: dict[str, Any],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient,
    station_zh: dict[str, str] | None = None,
    dossiers: dict[str, dict[str, Any]] | None = None,
    dossier_enabled: bool = False,
    batch_rows: int = 40,
    max_batch_chars: int = 3800,
    rolling_window: int = 6,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> dict[str, Any]:
    """Context-first per-module translation with wave-based rolling context, isolated work IDs & watchdog."""
    st_map = station_zh or {}
    dossiers_map = dict(dossiers or {})
    use_dossiers = dossier_enabled
    resolved = dict(plan.get('resolved_layers') or {})
    resolved_scoped: dict[tuple[str, str], str] = dict(plan.get('resolved_scoped') or {})
    resolved_slot_scoped: dict[tuple[str, str, str], str] = dict(plan.get('resolved_slot_scoped') or {})
    item_meta: dict[str, dict[str, Any]] = plan.get('item_meta') or {}
    module_groups: dict[str, list[str]] = plan.get('module_groups') or {}
    match_terms_for = plan.get('match_terms_for')

    translated_count = 0
    failed_items: list[dict[str, Any]] = []
    assembled_count = 0
    last_pak = ''

    for gkey in sorted(module_groups.keys()):
        wids = [w for w in module_groups[gkey] if w not in resolved]
        if not wids:
            continue

        cur_pak = item_meta[wids[0]]['pak']
        if use_dossiers and cur_pak != last_pak:
            last_pak = cur_pak
            if cur_pak not in dossiers_map:
                disk_dossier = load_dossier(storage.dossiers_dir, cur_pak)
                if disk_dossier:
                    dossiers_map[cur_pak] = disk_dossier

        recent_ctx: deque[dict[str, str]] = deque(maxlen=max(0, rolling_window))
        pending_llm: list[str] = []
        assembled_to_save: list[dict[str, Any]] = []

        for wid in wids:
            meta = item_meta[wid]
            raw_sid = meta.get('sid', wid)
            target_paks = meta.get('paks') or [meta['pak']]
            src = meta['source']
            svc = meta.get('service_parts')
            loc = meta.get('track_parts')
            keys = meta.get('station_keys')
            if keys is None:  # Older in-memory plans only carried region and names.
                names = (svc['origin'], svc['destination']) if svc else (loc or {}).get('places', ())
                keys = {name: text_sha16(f'{meta["region"]}::{name}') for name in names}
            if svc:
                ok, dk = keys[svc['origin']], keys[svc['destination']]
                if ok in st_map and dk in st_map:
                    zh_raw = assemble_service(src, svc, st_map[ok], st_map[dk])
                    if zh_raw:
                        zh = rules.normalize_post(zh_raw, meta['pak'])
                        if not rules.check_p1(src, zh, stage='translate_hard') and not rules.translation_blockers(src, zh):
                            resolved[wid] = ('station_assembled', zh)
                            for pk in target_paks:
                                resolved_scoped[(pk, raw_sid)] = zh
                            assembled_to_save.append({'k': meta['tm_key'], 'sid': raw_sid, 'wid': wid, 's': src, 'zh': zh, 'layer': 'station_assembled', 'pak': meta['pak'], 'station_keys': keys})
                            assembled_count += 1
                            continue
            elif loc:
                places = loc.get('places', ())
                pmap = {pl: st_map[keys[pl]] for pl in places if keys[pl] in st_map}
                if len(pmap) == len(places):
                    zh_raw = assemble_location_track(src, loc, pmap)
                    if zh_raw:
                        zh = rules.normalize_post(zh_raw, meta['pak'])
                        if not rules.check_p1(src, zh, stage='translate_hard') and not rules.translation_blockers(src, zh):
                            resolved[wid] = ('track_assembled', zh)
                            for pk in target_paks:
                                resolved_scoped[(pk, raw_sid)] = zh
                            assembled_to_save.append({'k': meta['tm_key'], 'sid': raw_sid, 'wid': wid, 's': src, 'zh': zh, 'layer': 'track_assembled', 'pak': meta['pak'], 'station_keys': keys})
                            assembled_count += 1
                            continue
            pending_llm.append(wid)

        if assembled_to_save:
            storage.append_ai_tm(assembled_to_save)
        if not pending_llm:
            continue

        by_role: dict[str, list[str]] = {}
        for wid in pending_llm:
            by_role.setdefault(item_meta[wid]['role'], []).append(wid)

        dossier = dossiers_map.get(cur_pak) if use_dossiers else None
        dossier_block = format_dossier_block(dossier) if dossier and dossier.get('pak') == cur_pak else ''
        for role, role_wids in by_role.items():
            sys_prompt = kb.render_role_system_prompt(role, dossier_block=dossier_block)

            batches: list[list[str]] = []
            cur: list[str] = []
            cur_chars = 0
            for wid in role_wids:
                meta = item_meta[wid]
                refs = meta.get('references', {})
                s_len = (len(meta['source']) + sum(map(len, refs.get('neighbors', ())))
                         + sum(map(len, refs.get('audit_force_meta', {}).values())))
                if cur and (len(cur) >= batch_rows or cur_chars + s_len > max_batch_chars):
                    batches.append(cur)
                    cur = []
                    cur_chars = 0
                cur.append(wid)
                cur_chars += s_len
            if cur:
                batches.append(cur)

            def _run_batch(batch_wids: list[str]):
                token_maps: dict[str, list[tuple[str, str]]] = {}
                rows: list[dict[str, Any]] = []
                recent_snapshot = list(recent_ctx) if rolling_window > 0 else []
                for wid in batch_wids:
                    meta = item_meta[wid]
                    src = meta['source']
                    masked, saved = mask_protected(src)
                    token_maps[wid] = saved
                    row_obj = {'id': wid, 'src': masked, **model_context(meta, match_terms_for)}
                    if recent_snapshot and wid == batch_wids[0]:
                        row_obj['recent_module_translations'] = recent_snapshot
                    rows.append(row_obj)

                def _validate(row: dict[str, Any], raw_zh: str) -> list[str]:
                    wid = str(row['id'])
                    src = item_meta[wid]['source']
                    zh = _restore_candidate(src, raw_zh, token_maps.get(wid, []))
                    if zh is None:
                        return ['marker_restore']
                    zh = restore_line_endings(src, normalize_zh_punctuation(src, zh))
                    zh = rules.normalize_post(zh, item_meta[wid]['pak'])
                    if not zh or not zh.strip():
                        return ['empty']
                    bad = rules.translation_blockers(src, zh, row.get('terms'))
                    p1 = [h.rule_id for h in rules.check_p1(src, zh, stage='translate_hard')]
                    return list(dict.fromkeys(bad + p1))

                accepted, failed = translate_with_bisect(client, sys_prompt, rows, validator=_validate)
                to_save = []
                for wid, raw_zh in accepted.items():
                    meta = item_meta[wid]
                    raw_sid = meta.get('sid', wid)
                    src = meta['source']
                    zh = _restore_candidate(src, raw_zh, token_maps.get(wid, []))
                    if zh is None:
                        continue
                    zh = restore_line_endings(src, normalize_zh_punctuation(src, zh))
                    zh = rules.normalize_post(zh, meta['pak'])
                    to_save.append({
                        'k': meta['tm_key'],
                        'sid': raw_sid,
                        'wid': wid,
                        's': src,
                        'zh': zh,
                        'layer': 'ai_llm',
                        'pak': meta['pak'],
                        'role': role,
                        'mod': meta['module'],
                    })
                return to_save, failed

            def _persist(result):
                storage.append_ai_tm(result[0])

            # Wave-based execution: concurrent inside each wave, rolling context updated between waves
            wave_size = max(1, int(max_workers or 1))
            for wave_start in range(0, len(batches), wave_size):
                wave = batches[wave_start:wave_start + wave_size]
                batch_results = run_parallel_batches(
                    wave, _run_batch, max_workers=wave_size, watchdog=watchdog, on_result=_persist,
                )
                # Update context in request order, regardless of completion order.
                for saved, failed in batch_results:
                    for row in saved:
                        wid, raw_sid, src, zh = row['wid'], row['sid'], row['s'], row['zh']
                        meta = item_meta[wid]
                        resolved[wid] = ('ai_llm', zh)
                        if meta.get('slot_stem'):
                            resolved_slot_scoped[(meta['pak'], meta['slot_stem'], raw_sid)] = zh
                        else:
                            for pk in meta.get('paks') or [meta['pak']]:
                                resolved_scoped[(pk, raw_sid)] = zh
                        recent_ctx.append({'src': src[:120], 'zh': zh[:120]})
                        translated_count += 1
                    for f in failed:
                        failed_items.append(f)
                        storage.append_failure_event('stage2_translate', str(f.get('error') or f.get('defect') or 'failed'), {'id': f.get('id'), 'pak': cur_pak})

    plan['resolved_layers'] = resolved
    plan['resolved_scoped'] = resolved_scoped
    plan['resolved_slot_scoped'] = resolved_slot_scoped
    return {
        'translated': translated_count,
        'assembled': assembled_count,
        'failed': failed_items,
    }
