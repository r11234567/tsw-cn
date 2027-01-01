"""Stage 1 (stations + assembly), read-only preview, and Stage 2 (context-first per-module) translator.

Layer 4 (L4): may import only L1-L3 (`kb_loader`, `text_utils`, `rules_engine`, `storage`, `dossier`, `llm_client`).
"""
from __future__ import annotations

from collections import Counter, deque
from typing import Any, Callable

from .dossier import format_dossier_block, load_dossier
from .kb_loader import KnowledgeBase
from .planner import (model_context, require_station_review, station_fallback_issues,
                      station_provenance, tm_provenance, valid_station)
from .llm_client import (OpenAICompatClient, StallWatchdog, TranslationBudget, estimate_tokens,
                         run_parallel_batches, translate_with_bisect)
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
    batch_rows: int = 16,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
    reuse_all_runs: bool = False,
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Translate unique station atoms (with optional concurrency & watchdog), audit confidence, persist CSV."""
    station_zh: dict[str, str] = {k: str(v) for k, v in (plan.get('station_tm') or {}).items() if v}
    locked_stations: dict[str, str] = {k: str(v) for k, v in (plan.get('locked_stations') or {}).items() if v}
    station_texts: dict[str, str] = plan.get('station_texts') or {}
    existing = storage.load_station_tm(reuse_all_runs=reuse_all_runs and 'station_tm' not in plan)
    for k, src in station_texts.items():
        if k in locked_stations:
            station_zh[k] = locked_stations[k]
            continue
        rec = existing.get(k, {'s': src, 'zh': station_zh.get(k)})
        if rec.get('source') != 'locked_dict' and valid_station(src, rec, rules):
            station_zh[k] = rec['zh']
        else:
            station_zh.pop(k, None)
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
    queue = [sk for sk in dict.fromkeys([*plan.get('station_queue', ()), *station_texts])
             if sk not in station_zh]
    audit_rows: list[dict[str, Any]] = []

    if queue:
        sys_prompt = kb.render_prompt('station')
        chunks = [queue[i:i + max(1, batch_rows)] for i in range(0, len(queue), max(1, batch_rows))]

        def _val(row: dict[str, Any], zh: str) -> list[str]:
            src = row['src']
            if 'examples' in row and any(c.isdigit() and c not in src for c in zh):
                return ['station_copied_number']
            for candidate in (zh, rules.normalize_post(zh.strip(), source=src)):
                if not valid_station(src, {'s': src, 'zh': candidate}, rules):
                    return rules.hard_rejection_reasons(src, candidate, mode='station') or ['invalid_station']
            return []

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
                zh_clean = rules.normalize_post(zh.strip(), source=station_texts[sk])
                station_zh[sk] = zh_clean
                to_save.append({'k': sk, 's': station_texts[sk], 'zh': zh_clean, 'region': station_regions.get(sk, 'global')})
            for f in failed:
                storage.append_failure_event('stage1_station', str(f.get('error') or f.get('defect') or 'failed'), {'id': f.get('id')})
            storage.append_station_tm(to_save)

        run_parallel_batches(chunks, _work, max_workers=max_workers, watchdog=watchdog, on_result=_persist)

        # Retry each missing atom with concrete route examples before expanding
        # a single station failure into potentially thousands of full rows.
        missing = set(queue).difference(station_zh)
        if missing:
            examples = {sk: [] for sk in missing}
            for meta in plan.get('item_meta', {}).values():
                for sk in meta.get('station_keys', {}).values():
                    if sk in examples and len(examples[sk]) < 3:
                        examples[sk].append(meta['source'])

            def _rescue(sk):
                row = {'id': sk, 'src': station_texts[sk], 'region': station_regions.get(sk, 'global'),
                       'paks': station_owners.get(sk, [])[:4], 'examples': examples[sk]}
                prompt = sys_prompt + '\nexamples 是包含该地点的班次或股道原文。仅返回 src 地点的中文名，勿复制班次或编号。'
                return translate_with_bisect(client, prompt, [row], validator=_val, max_depth=0)

            run_parallel_batches([sk for sk in queue if examples.get(sk)], _rescue,
                                 max_workers=max_workers, watchdog=watchdog, on_result=_persist)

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
        zh = rules.final_translation(src, zh, item_meta[sid]['pak'])
        out.append({'sid': sid, 'pak': item_meta[sid]['pak'], 'role': item_meta[sid]['role'], 'source': src, 'zh': zh})
    return out


def _blocked_station_fallbacks(module_groups, item_meta, resolved, stations, limit):
    """Count each unresolved service once per scoped endpoint, before dispatch."""
    counts = Counter()
    names = {}
    for ids in module_groups.values():
        for wid in ids:
            meta = item_meta[wid]
            svc, loc = meta.get('service_parts'), meta.get('track_parts')
            if wid in resolved or not (svc or loc):
                continue
            if meta.get('station_keys') is None:
                places = (svc['origin'], svc['destination']) if svc else loc.get('places', ())
                meta['station_keys'] = {name: text_sha16(f'{meta["region"]}::{name}') for name in places}
            for name, key in meta['station_keys'].items():
                if not stations.get(key):
                    names[key] = name
                    counts[key] += 1
    return {key: {'source': names[key], 'rows': count} for key, count in counts.items() if count > limit}


def run_stage2_translate(
    plan: dict[str, Any],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient,
    station_zh: dict[str, str] | None = None,
    station_fallback_limit: int = 50,
    dossiers: dict[str, dict[str, Any]] | None = None,
    dossier_enabled: bool = False,
    batch_rows: int = 24,
    max_batch_chars: int = 3800,
    rolling_window: int = 4,
    context_tokens: int = 8192,
    token_counter: Callable[[str], int] | None = None,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> dict[str, Any]:
    """Context-first per-module translation with serial role context, isolated work IDs & watchdog."""
    st_map = station_zh if station_zh is not None else plan.get('station_tm', {})
    dossiers_map = dict(dossiers or {})
    use_dossiers = dossier_enabled
    resolved = dict(plan.get('resolved_layers') or {})
    resolved_scoped: dict[tuple[str, str], str] = dict(plan.get('resolved_scoped') or {})
    resolved_slot_scoped: dict[tuple[str, str, str], str] = dict(plan.get('resolved_slot_scoped') or {})
    item_meta: dict[str, dict[str, Any]] = plan.get('item_meta') or {}
    module_groups = {k: list(ids) for k, ids in (plan.get('module_groups') or {}).items()}
    match_terms_for = plan.get('match_terms_for')
    blocked_stations = _blocked_station_fallbacks(module_groups, item_meta, resolved, st_map, station_fallback_limit)
    deferred = 0

    translated_count = 0
    failed_items: list[dict[str, Any]] = []
    assembled_count = 0
    # One serial stream per module. Advance it only after persisting the
    # previous reply. Independent modules occupy the other GPU slots.
    streams = []
    accepted_context = set()
    reviewed = storage.load_review_done() if rolling_window else {}
    # Restarts omit resolved work from module_groups. Restore only reviewed,
    # matching predecessors, in their original sequence, as read-only evidence.
    if reviewed:
        for wid, (layer, _) in resolved.items():
            m = item_meta.get(wid)
            if not m or layer != 'ai_tm' or m['tm_key'] not in reviewed or m.get('stations'):
                continue
            group = module_groups.get(f"{m['pak']}::{m['module']}")
            if group is not None and wid not in group:
                group.append(wid)
        for ids in module_groups.values():
            ids.sort(key=lambda w: (item_meta[w].get('seq') or 0, w))
    caps = {'cab_ui': 24, 'timetable': 24, 'objective': 12, 'dialogue': 10, 'lore': 6, 'general': 16}
    budget = TranslationBudget(context_tokens, max_batch_chars, token_counter or estimate_tokens)

    def _safe_history(wid, zh, terms):
        m = item_meta[wid]
        return (not m.get('low_station') and not m.get('context_ambiguous')
                and not rules.audit_translation(m['source'], zh, evidence=m.get('service_evidence'))
                and not rules.find_glossary_violations(m['source'], zh, terms)
                and not rules.is_high_risk_review_item(m['source']))

    def _stream(groups, dossier_block):
        for role, ids in groups.items():
            prompt = kb.render_role_system_prompt(role, dossier_block=dossier_block)
            base_prompt = kb.render_role_system_prompt(role) if dossier_block else prompt
            history = deque(maxlen=max(0, rolling_window))
            cap = min(max(1, batch_rows), caps.get(role, 16))
            pos = 0
            while pos < len(ids):
                batch, maps = [], {}
                limit = cap
                while pos < len(ids):
                    wid = ids[pos]
                    meta = item_meta[wid]
                    src = meta['source']
                    if wid in resolved:
                        if batch:
                            break
                        pos += 1
                        zh = resolved[wid][1]
                        done = reviewed.get(meta['tm_key'], {})
                        if (rolling_window and done.get('status') in ('OK', 'direct')
                                and done.get('zh_hash') == text_sha16(zh.strip(' '))
                                and _safe_history(wid, zh, model_context(meta, match_terms_for).get('terms'))):
                            history.append({'src': src[:120], 'zh': zh[:120]})
                        continue
                    if meta.get('is_audit_force'):
                        limit = min(limit, 8)
                    if len(batch) >= limit:
                        break
                    masked, saved = mask_protected(src)
                    row = {'id': wid, 'src': masked, **model_context(meta, match_terms_for)}
                    if history and not batch and not meta.get('context_ambiguous'):
                        row['recent_module_translations'] = list(history)
                    if not budget.fits(prompt, batch + [row]):
                        if batch:
                            break
                        # Isolate long rows. The client budgets singletons including retry evidence.
                        limit = 1
                    maps[wid] = saved
                    batch.append(row)
                    pos += 1
                if batch:
                    yield prompt, base_prompt, batch, maps
                    for row in batch:
                        wid = row['id']
                        if wid in accepted_context:
                            history.append({'src': item_meta[wid]['source'][:120], 'zh': resolved[wid][1][:120]})

    def _commit(wid, layer, zh):
        meta = item_meta[wid]
        sid = meta.get('sid', wid)
        resolved[wid] = (layer, zh)
        if meta.get('slot_stem'):
            resolved_slot_scoped[(meta['pak'], meta['slot_stem'], sid)] = zh
        else:
            for pk in meta.get('paks') or [meta['pak']]:
                resolved_scoped[(pk, sid)] = zh

    for gkey, ids in sorted(module_groups.items()):
        if not any(wid not in resolved for wid in ids):
            continue
        cur_pak = item_meta[ids[0]]['pak']
        groups = {}
        assembled = []
        for wid in ids:
            meta = item_meta[wid]
            src = meta['source']
            svc, loc = meta.get('service_parts'), meta.get('track_parts')
            if wid not in resolved and (svc or loc):
                keys = meta['station_keys']
                deps = {sk: st_map.get(sk) or None for sk in keys.values()}
                if not blocked_stations.keys().isdisjoint(deps):
                    deferred += 1
                    continue
                meta['station_dependencies'] = deps
                if not all(deps.values()):
                    meta.update(station_fallback=True, low_station=True)
                    require_station_review(meta, plan.setdefault('required_mandatory', {}))
                    groups.setdefault(meta['role'], []).append(wid)
                    continue
                places = {name: st_map[sk] for name, sk in keys.items()}
                raw = (assemble_service(src, svc, places[svc['origin']], places[svc['destination']])
                       if svc else assemble_location_track(src, loc, places))
                if raw:
                    zh = rules.final_translation(src, raw, meta['pak'])
                    if not rules.check_p1(src, zh, stage='translate_hard') and not rules.translation_blockers(src, zh):
                        layer = 'station_assembled' if svc else 'track_assembled'
                        _commit(wid, layer, zh)
                        assembled.append({'k': meta['tm_key'], 'sid': meta.get('sid', wid), 'wid': wid,
                                          's': src, 'zh': zh, 'layer': layer, 'pak': meta['pak'],
                                          **station_provenance(meta)})
                        assembled_count += 1
                        continue
            groups.setdefault(meta['role'], []).append(wid)
        if assembled:
            storage.append_ai_tm(assembled)
        if not groups:
            continue
        if use_dossiers and cur_pak not in dossiers_map:
            dossiers_map[cur_pak] = load_dossier(storage.dossiers_dir, cur_pak)
        dossier = dossiers_map.get(cur_pak) if use_dossiers else None
        block = format_dossier_block(dossier) if dossier and dossier.get('pak') == cur_pak else ''
        streams.append(_stream(groups, block))

    def _run_batch(job):
        stream, (prompt, base_prompt, batch, maps) = job
        retried = set()
        final = {}

        def validate(row, raw):
            wid = row['id']
            m = item_meta[wid]
            src = m['source']
            if 'retry_hint' in row or 'defect' in row:
                retried.add(wid)
            zh = _restore_candidate(src, raw, maps[wid])
            if zh is None:
                return ['marker_restore']
            before = restore_line_endings(src, normalize_zh_punctuation(src, zh))
            zh = rules.final_translation(src, before, m['pak'])
            if not zh or not zh.strip():
                return ['empty']
            final[wid] = (zh, before)
            bad = rules.translation_blockers(src, zh, row.get('terms'), evidence=m.get('service_evidence'))
            bad.extend(station_fallback_issues(m, zh))
            bad.extend(h.rule_id for h in rules.check_p1(src, zh, stage='translate_hard'))
            return list(dict.fromkeys(bad))

        accepted, failed = translate_with_bisect(client, prompt, batch, validator=validate,
                                                 budget=budget, base_prompt=base_prompt)
        saved, trusted = [], []
        for row in batch:
            wid = row['id']
            if wid not in accepted:
                continue
            m = item_meta[wid]
            zh, before = final[wid]
            record = {'k': m['tm_key'], 'sid': m.get('sid', wid), 'wid': wid, 's': m['source'],
                      'zh': zh, 'layer': 'ai_llm', 'pak': m['pak'], **tm_provenance(m, match_terms_for)}
            if before != zh:
                record['before_normalize'] = before
            saved.append(record)
            if (rolling_window and wid not in retried and not m.get('is_audit_force')
                    and _safe_history(wid, zh, row.get('terms'))):
                trusted.append(wid)
        return stream, saved, failed, trusted

    def _persist(result):
        nonlocal translated_count
        stream, saved, failed, trusted = result
        if saved:
            storage.append_ai_tm(saved)
        for row in saved:
            _commit(row['wid'], row['layer'], row['zh'])
        translated_count += len(saved)
        accepted_context.update(trusted)
        for failure in failed:
            failed_items.append(failure)
            storage.append_failure_event('stage2_translate', str(failure.get('error') or failure.get('defect') or 'failed'),
                                         {'id': failure.get('id'), 'pak': failure.get('pak')})
        schedule(stream)

    pending_streams = iter(streams)
    ready = []

    def schedule(stream=None):
        # run_parallel_batches consumes a live work list. Only its coordinator
        # calls this function, so a timed-out worker cannot advance or write TM.
        while True:
            if stream is None:
                stream = next(pending_streams, None)
            if stream is None:
                return
            job = next(stream, None)
            if job is not None:
                ready.append((stream, job))
                return
            stream = None

    for _ in range(max(1, max_workers)):
        schedule()
    run_parallel_batches(ready, _run_batch, max_workers=max_workers, watchdog=watchdog, on_result=_persist)

    plan['resolved_layers'] = resolved
    plan['resolved_scoped'] = resolved_scoped
    plan['resolved_slot_scoped'] = resolved_slot_scoped
    return {
        'translated': translated_count,
        'assembled': assembled_count,
        'blocked_stations': blocked_stations,
        'station_deferred': deferred,
        'failed': failed_items,
    }
