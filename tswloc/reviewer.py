"""Tiered heterogeneous reviewer + independent Stage-A/B arbiter + optional Pass-2b long-prose polish.

Layer 4 (L4): may import only L1-L3 (`kb_loader`, `text_utils`, `rules_engine`, `storage`, `llm_client`).
"""
from __future__ import annotations

import json
import re
from typing import Any

from .kb_loader import KnowledgeBase
from .llm_client import OpenAICompatClient, StallWatchdog, is_backend_service_error, is_budget_stop_error, run_parallel_batches
from .rules_engine import RulesEngine
from .storage import RunStorage
from .text_utils import (
    decompose_service,
    is_boilerplate_drive_service_desc,
    safe_json_loads,
    text_sha16,
)


def _strip_json_fences(raw: str) -> str:
    txt = (raw or '').strip()
    if txt.startswith('```'):
        txt = re.sub(r'^```(?:json)?\s*', '', txt, flags=re.I)
        txt = re.sub(r'\s*```$', '', txt)
    return txt.strip()


def _loads_no_dup_keys(raw: str) -> Any:
    cleaned = _strip_json_fences(raw)

    def _no_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f'duplicate_json_key:{k}')
            obj[k] = v
        return obj

    try:
        return json.loads(cleaned, object_pairs_hook=_no_dup_pairs)
    except json.JSONDecodeError:
        # Fallback extraction of outermost JSON object/array with duplicate-key check
        start_obj, end_obj = cleaned.find('{'), cleaned.rfind('}')
        start_arr, end_arr = cleaned.find('['), cleaned.rfind(']')
        cands = []
        if start_obj != -1 and end_obj > start_obj:
            cands.append((start_obj, cleaned[start_obj:end_obj + 1]))
        if start_arr != -1 and end_arr > start_arr:
            cands.append((start_arr, cleaned[start_arr:end_arr + 1]))
        cands.sort(key=lambda x: x[0])
        for _pos, frag in cands:
            try:
                return json.loads(frag, object_pairs_hook=_no_dup_pairs)
            except json.JSONDecodeError:
                continue
        raise ValueError('review_invalid_json')


def _parse_single_review_item(item: Any) -> tuple[str, str, str]:
    """Strictly parse one review verdict; NEVER treat `{}` or missing fields as OK."""
    if item == 'OK':
        return ('OK', '', '')
    if isinstance(item, list):
        if not item:
            raise ValueError('empty_review_item_list')
        first = item[0]
        if first == 'OK':
            note = str(item[1]) if len(item) >= 2 and item[1] is not None else ''
            return ('OK', '', note)
        if isinstance(first, str) and first.strip():
            note = str(item[1]) if len(item) >= 2 and item[1] is not None else ''
            return ('EDIT', first.strip(), note)
        raise ValueError('invalid_review_item_list')
    if isinstance(item, dict):
        if item.get('ok') is True or str(item.get('status', '')).upper() == 'OK':
            return ('OK', '', str(item.get('note', '') or ''))
        zh = item.get('zh')
        if isinstance(zh, str) and zh.strip():
            return ('EDIT', zh.strip(), str(item.get('note', '') or ''))
        raise ValueError('empty_or_invalid_review_item')
    if isinstance(item, str) and item.strip():
        return ('EDIT', item.strip(), '')
    raise ValueError('invalid_review_item')


def _parse_review_response(raw: str, chunk: list[dict[str, Any]]) -> dict[str, tuple[str, str, str]]:
    """Parse critic_fast `{id: ["OK"]}` or critic `[{"id":...}]` / `{"rows":[...]}` strictly aligned to chunk IDs."""
    parsed = _loads_no_dup_keys(raw)
    expected_ids = [str(c['wid']) for c in chunk]
    expected_set = set(expected_ids)
    out: dict[str, tuple[str, str, str]] = {}

    if isinstance(parsed, dict) and 'rows' in parsed and isinstance(parsed['rows'], list) and len(parsed) == 1:
        items = parsed['rows']
    elif isinstance(parsed, dict):
        if set(parsed.keys()) != expected_set:
            raise ValueError(f'review_response_id_mismatch:got={sorted(parsed.keys())[:4]}')
        for wid in expected_ids:
            out[wid] = _parse_single_review_item(parsed[wid])
        return out
    elif isinstance(parsed, list):
        items = parsed
    else:
        raise ValueError('review_response_invalid_type')

    if len(items) != len(chunk):
        raise ValueError('review_response_length_mismatch')

    has_ids = all(isinstance(it, dict) and 'id' in it for it in items)
    if has_ids:
        seen_ids: set[str] = set()
        for it in items:
            rid = str(it['id'])
            if rid in seen_ids:
                raise ValueError(f'review_response_duplicate_id:{rid}')
            if rid not in expected_set:
                raise ValueError(f'review_response_unknown_id:{rid}')
            seen_ids.add(rid)
            out[rid] = _parse_single_review_item(it)
        if seen_ids != expected_set:
            raise ValueError('review_response_missing_id')
        return out

    if any(isinstance(it, dict) and 'id' in it for it in items):
        raise ValueError('review_response_partial_ids')

    for c, it in zip(chunk, items):
        out[str(c['wid'])] = _parse_single_review_item(it)
    return out


def select_review_candidates(
    plan: dict[str, Any],
    *,
    rules: RulesEngine,
    storage: RunStorage,
    scope: str = 'risky',
    skip_done: bool = True,
    low_conf_stations: set[str] | None = None,
) -> list[dict[str, Any]]:
    resolved: dict[str, tuple[str, str]] = plan.get('resolved_layers') or {}
    item_meta: dict[str, dict[str, Any]] = plan.get('item_meta') or {}
    done = storage.load_review_done() if skip_done else {}
    low_st = low_conf_stations or set()
    match_terms_for = plan.get('match_terms_for')
    candidates: list[dict[str, Any]] = []

    for wid, meta in sorted(item_meta.items()):
        layer_pair = resolved.get(wid)
        if not layer_pair:
            continue
        layer, zh = layer_pair
        if layer in ('literal', 'manual_override'):
            continue
        raw_sid = meta.get('sid', wid)
        tm_key = str(meta.get('tm_key') or wid)
        target_paks = list(meta.get('paks') or [meta['pak']])
        is_forced = bool(meta.get('is_audit_force'))
        mandatory_keys = list(meta.get('mandatory_keys') or ([f"{pk}::{raw_sid}" for pk in target_paks] if is_forced else []))
        cur_zh_hash = text_sha16(str(zh).strip())
        done_rec = done.get(tm_key)
        if (
            skip_done
            and done_rec is not None
            and done_rec.get('status') in ('OK', 'direct', 'staged')
            and done_rec.get('zh_hash') == cur_zh_hash
        ):
            continue
        src = meta['source']
        terms = match_terms_for(src, meta.get('region', ''), meta['pak']) if callable(match_terms_for) else {}
        if scope == 'all':
            reasons = ['scope_all']
        elif scope == 'prose':
            reasons = ['prose'] if len(src) >= 55 and len(re.findall(r'[A-Za-z]{2,}', src)) >= 8 else []
        else:
            hits = rules.select_for_review(
                src, zh, terms=terms,
                is_audit_force=is_forced,
                low_confidence_station=(src in low_st),
            )
            reasons = [h.rule_id for h in hits]
        if is_forced and 'audit_force' not in reasons:
            reasons.append('audit_force')
        if reasons:
            candidates.append({
                'wid': wid,
                'sid': raw_sid,
                'tm_key': tm_key,
                'pak': meta['pak'],
                'paks': target_paks,
                'mandatory_keys': mandatory_keys,
                'zh_hash': cur_zh_hash,
                'region': meta.get('region', ''),
                'role': meta.get('role', 'general'),
                'source': src,
                'zh': zh,
                'terms': terms,
                'reasons': reasons,
                'is_mandatory': is_forced,
            })
    return candidates


def partition_review_tiers(
    candidates: list[dict[str, Any]],
    *,
    min_chars: int = 80,
    min_words: int = 12,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tier0: list[dict[str, Any]] = []
    tier1: list[dict[str, Any]] = []
    for c in candidates:
        src = c.get('source', '')
        if len(src) >= min_chars and len(re.findall(r'[A-Za-z]{2,}', src)) >= min_words:
            tier1.append(c)
        else:
            tier0.append(c)
    return tier0, tier1


def run_review_stage(
    plan: dict[str, Any],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient,
    scope: str = 'risky',
    tiered: bool = True,
    fast_review: bool = True,
    stage_proposals: bool = True,
    batch_rows: int = 10,
    tier1_min_chars: int = 80,
    tier1_min_words: int = 12,
    low_conf_stations: set[str] | None = None,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> dict[str, Any]:
    candidates = select_review_candidates(
        plan, rules=rules, storage=storage, scope=scope, low_conf_stations=low_conf_stations,
    )
    resolved: dict[str, tuple[str, str]] = dict(plan.get('resolved_layers') or {})
    resolved_scoped: dict[tuple[str, str], str] = dict(plan.get('resolved_scoped') or {})

    tier0, tier1 = partition_review_tiers(candidates, min_chars=tier1_min_chars, min_words=tier1_min_words) if tiered else (candidates, [])
    batches_by_tier = [('tier0', 'critic_fast' if fast_review else 'critic', tier0), ('tier1', 'critic', tier1)]

    direct_commits = 0
    staged_proposals = 0
    ok_count = 0
    upserts: list[dict[str, Any]] = []
    resolved_keys: set[str] = set()
    proposal_rows: list[dict[str, Any]] = []
    change_rows: list[dict[str, Any]] = []
    done_rows: list[dict[str, Any]] = []
    tm_updates: list[dict[str, Any]] = []

    for tier_name, prompt_name, tier_items in batches_by_tier:
        if not tier_items:
            continue
        sys_prompt = kb.render_prompt(prompt_name)
        chunks = [tier_items[i:i + max(1, batch_rows)] for i in range(0, len(tier_items), max(1, batch_rows))]

        def _work(chunk: list[dict[str, Any]]):
            req_payload = [{'id': c['wid'], 'src': c['source'], 'zh': c['zh'], 'reasons': c['reasons'], 'terms': c.get('terms') or {}} for c in chunk]
            try:
                raw = client.complete(sys_prompt, json.dumps(req_payload, ensure_ascii=False), temperature=0.2)
                parsed_map = _parse_review_response(raw, chunk)
                return chunk, parsed_map, None
            except Exception as exc:
                if is_budget_stop_error(exc) or is_backend_service_error(exc):
                    raise
                return chunk, None, exc

        for chunk, parsed_map, exc in run_parallel_batches(chunks, _work, max_workers=max_workers, watchdog=watchdog):
            if exc is not None:
                for c in chunk:
                    if c['is_mandatory']:
                        for mk in c['mandatory_keys']:
                            upserts.append({'key': mk, 'ctx': mk.split('::', 1)[0], 'sid': c['sid'], 'wid': c['wid'], 'status': 'review_error', 'error': str(exc)})
                    storage.append_failure_event('review_batch', str(exc), {'wid': c['wid'], 'sid': c['sid'], 'tier': tier_name})
                continue

            for c in chunk:
                wid = c['wid']
                raw_sid = c['sid']
                tm_key = c['tm_key']
                target_paks = c['paks']
                mandatory_keys = c['mandatory_keys']
                kind, new_zh, note = parsed_map[wid]
                if kind == 'OK' or (not new_zh or new_zh.strip() == c['zh'].strip()):
                    ok_count += 1
                    done_rows.append({'k': tm_key, 'wid': wid, 'sid': raw_sid, 'pak': c['pak'], 'tier': tier_name, 'status': 'OK', 'zh_hash': c['zh_hash']})
                    if c['is_mandatory']:
                        resolved_keys.update(mandatory_keys)
                    continue

                decision, reason = rules.evaluate_writeback(
                    c['source'], c['zh'], new_zh,
                    row_terms=c.get('terms') or {},
                    pak_name=c['pak'],
                    stage_semantic=stage_proposals,
                )
                if decision == 'allow_direct':
                    zh_final = rules.normalize_post(new_zh.strip(), c['pak'])
                    p1_bad = rules.check_p1(c['source'], zh_final, stage='pack_gate')
                    if p1_bad:
                        for mk in mandatory_keys:
                            upserts.append({'key': mk, 'ctx': mk.split('::', 1)[0], 'sid': raw_sid, 'wid': wid, 'status': 'p1_blocked', 'issues': [h.rule_id for h in p1_bad]})
                        continue
                    resolved[wid] = ('ai_review_direct', zh_final)
                    for pk in target_paks:
                        resolved_scoped[(pk, raw_sid)] = zh_final
                    tm_updates.append({'k': tm_key, 'sid': raw_sid, 'wid': wid, 's': c['source'], 'zh': zh_final, 'layer': 'ai_review_direct', 'pak': c['pak']})
                    change_rows.append({
                        'wid': wid, 'tm_key': tm_key, 'sid': raw_sid, 'ctx': c['pak'], 'paks': target_paks,
                        'mandatory_keys': mandatory_keys, 'tier': tier_name, 'status': 'direct',
                        'source': c['source'], 'old_zh': c['zh'], 'new_zh': zh_final, 'note': note,
                    })
                    done_rows.append({'k': tm_key, 'wid': wid, 'sid': raw_sid, 'pak': c['pak'], 'tier': tier_name, 'status': 'direct', 'reason': reason, 'zh_hash': text_sha16(zh_final.strip())})
                    direct_commits += 1
                    if c['is_mandatory']:
                        resolved_keys.update(mandatory_keys)
                else:
                    proposal_rows.append({
                        'stage': f'critic_{tier_name}', 'ctx': c['pak'], 'sid': raw_sid, 'wid': wid,
                        'reason': reason, 'source': c['source'], 'old_zh': c['zh'], 'proposed_zh': new_zh.strip(), 'note': note,
                    })
                    change_rows.append({
                        'wid': wid, 'tm_key': tm_key, 'sid': raw_sid, 'ctx': c['pak'], 'paks': target_paks,
                        'mandatory_keys': mandatory_keys, 'tier': tier_name, 'status': 'staged',
                        'source': c['source'], 'old_zh': c['zh'], 'new_zh': new_zh.strip(), 'note': note,
                    })
                    done_rows.append({'k': tm_key, 'wid': wid, 'sid': raw_sid, 'pak': c['pak'], 'tier': tier_name, 'status': 'staged', 'reason': reason, 'zh_hash': c['zh_hash']})
                    staged_proposals += 1
                    if c['is_mandatory']:
                        resolved_keys.update(mandatory_keys)

    if tm_updates:
        storage.append_ai_tm(tm_updates)
    if proposal_rows:
        storage.append_proposals(proposal_rows)
    if change_rows:
        storage.write_review_changes_csv(change_rows)
    if done_rows:
        storage.append_review_done(done_rows)
    storage.merge_mandatory_audit_state(upserts=upserts, resolved_keys=resolved_keys)
    plan['resolved_layers'] = resolved
    plan['resolved_scoped'] = resolved_scoped

    return {
        'reviewed': len(candidates),
        'tier0': len(tier0),
        'tier1': len(tier1),
        'ok': ok_count,
        'direct_commits': direct_commits,
        'staged_proposals': staged_proposals,
        'unresolved': len(upserts),
        'changes': change_rows,
    }


def run_arbiter_stage(
    plan: dict[str, Any],
    changes: list[dict[str, Any]],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient,
    stage_proposals: bool = True,
    batch_rows: int = 4,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> dict[str, Any]:
    flagged = rules.detect_suspicious_review_changes(changes)
    if not flagged:
        storage.write_arbiter_csv([])
        return {'flagged': 0, 'accepted': 0, 'reverted': 0, 'rewritten': 0, 'staged': 0}

    sys_prompt = kb.render_prompt('arbiter')
    resolved: dict[str, tuple[str, str]] = dict(plan.get('resolved_layers') or {})
    resolved_scoped: dict[tuple[str, str], str] = dict(plan.get('resolved_scoped') or {})
    item_meta: dict[str, dict[str, Any]] = plan.get('item_meta') or {}
    arb_done = storage.load_arbiter_done()

    counts = {'ACCEPT_NEW': 0, 'KEEP_OLD': 0, 'REWRITE': 0, 'STAGED': 0}
    records: list[dict[str, Any]] = []
    proposal_rows: list[dict[str, Any]] = []
    tm_updates: list[dict[str, Any]] = []
    done_rows: list[dict[str, Any]] = []
    review_done_sync: list[dict[str, Any]] = []

    todo = [f for f in flagged if f"{f.get('wid') or f['sid']}::{text_sha16(str(f.get('new_zh') or ''))}" not in arb_done]
    chunks = [todo[i:i + max(1, batch_rows)] for i in range(0, len(todo), max(1, batch_rows))]

    def _work(chunk: list[dict[str, Any]]):
        payload = [
            {'id': f['sid'], 'ctx': f.get('ctx', ''), 'src': f['source'], 'old': f['old_zh'], 'cur': f['new_zh'], 'flags': f.get('flags', [])}
            for f in chunk
        ]
        try:
            raw = client.complete(sys_prompt, json.dumps(payload, ensure_ascii=False), temperature=0.15)
            parsed = safe_json_loads(raw)
            if isinstance(parsed, dict) and isinstance(parsed.get('rows'), list):
                parsed = parsed['rows']
            if not isinstance(parsed, list) or len(parsed) != len(chunk):
                raise ValueError('arbiter_response_length_mismatch')
            return chunk, parsed, None
        except Exception as exc:
            if is_budget_stop_error(exc) or is_backend_service_error(exc):
                raise
            return chunk, None, exc

    for chunk, parsed, exc in run_parallel_batches(chunks, _work, max_workers=max_workers, watchdog=watchdog):
        if exc is not None:
            for f in chunk:
                storage.append_failure_event('arbiter_batch', str(exc), {'sid': f['sid']})
            continue

        for f, ans in zip(chunk, parsed):
            sid = str(f['sid'])
            ctx = str(f.get('ctx') or '')
            old_zh = str(f.get('old_zh') or '')
            new_zh = str(f.get('new_zh') or '')
            note = str(ans.get('note', '')) if isinstance(ans, dict) else ''
            verdict = str(ans.get('verdict', '')).upper() if isinstance(ans, dict) else ''
            cand_zh = str(ans.get('zh', '')) if isinstance(ans, dict) else str(ans)
            if not verdict:
                if ans == 'OK' or (isinstance(ans, dict) and ans.get('ok') is True):
                    verdict = 'ACCEPT_NEW'
                elif cand_zh.strip() == old_zh.strip():
                    verdict = 'KEEP_OLD'
                elif cand_zh.strip() == new_zh.strip():
                    verdict = 'ACCEPT_NEW'
                else:
                    verdict = 'REWRITE'

            final_zh = old_zh
            wid = str(f.get('wid') or sid)
            meta = item_meta.get(wid) or {}
            target_paks = list(meta.get('paks') or f.get('paks') or [ctx])
            tm_key = str(meta.get('tm_key') or f.get('tm_key') or wid)
            if verdict == 'KEEP_OLD':
                counts['KEEP_OLD'] += 1
                review_done_sync.append({'k': tm_key, 'wid': wid, 'sid': sid, 'pak': ctx, 'tier': 'arbiter', 'status': 'OK', 'zh_hash': text_sha16(final_zh.strip())})
            else:
                target_zh = new_zh if verdict == 'ACCEPT_NEW' else cand_zh
                dec, reason = rules.evaluate_writeback(f['source'], old_zh, target_zh, pak_name=ctx, stage_semantic=stage_proposals)
                if dec == 'allow_direct' and not rules.check_p1(f['source'], target_zh, stage='pack_gate'):
                    final_zh = rules.normalize_post(target_zh.strip(), ctx)
                    resolved[wid] = ('ai_review_arbiter', final_zh)
                    for pk in target_paks:
                        resolved_scoped[(pk, sid)] = final_zh
                    tm_updates.append({'k': tm_key, 'sid': sid, 'wid': wid, 's': f['source'], 'zh': final_zh, 'layer': 'ai_review_arbiter', 'pak': ctx})
                    review_done_sync.append({'k': tm_key, 'wid': wid, 'sid': sid, 'pak': ctx, 'tier': 'arbiter', 'status': 'direct', 'zh_hash': text_sha16(final_zh.strip())})
                    counts['ACCEPT_NEW' if verdict == 'ACCEPT_NEW' else 'REWRITE'] += 1
                else:
                    verdict = 'STAGED'
                    final_zh = old_zh
                    counts['STAGED'] += 1
                    proposal_rows.append({
                        'stage': 'arbiter', 'ctx': ctx, 'sid': sid, 'wid': wid,
                        'reason': reason, 'source': f['source'], 'old_zh': old_zh, 'proposed_zh': target_zh.strip(), 'note': note,
                    })
                    review_done_sync.append({'k': tm_key, 'wid': wid, 'sid': sid, 'pak': ctx, 'tier': 'arbiter', 'status': 'staged', 'zh_hash': text_sha16(final_zh.strip())})

            records.append({
                'sid': sid, 'ctx': ctx, 'flags': '|'.join(f.get('flags') or ()),
                'verdict': verdict, 'source': f['source'], 'old_zh': old_zh,
                'tier_new_zh': new_zh, 'final_zh': final_zh, 'note': note,
            })
            done_rows.append({'k': f'{wid}::{text_sha16(new_zh)}', 'sid': sid, 'wid': wid, 'verdict': verdict})

    if tm_updates:
        storage.append_ai_tm(tm_updates)
    if proposal_rows:
        storage.append_proposals(proposal_rows)
    if done_rows:
        storage.append_arbiter_done(done_rows)
    if review_done_sync:
        storage.append_review_done(review_done_sync)
    storage.write_arbiter_csv(records)
    plan['resolved_layers'] = resolved
    plan['resolved_scoped'] = resolved_scoped
    return {
        'flagged': len(flagged),
        'accepted': counts['ACCEPT_NEW'],
        'reverted': counts['KEEP_OLD'],
        'rewritten': counts['REWRITE'],
        'staged': counts['STAGED'],
    }


def select_long_prose_polish_candidates(
    plan: dict[str, Any],
    *,
    storage: RunStorage,
    min_chars: int = 80,
    min_words: int = 12,
    general_min_chars: int = 140,
    general_min_words: int = 22,
    skip_done: bool = True,
) -> list[dict[str, Any]]:
    resolved: dict[str, tuple[str, str]] = plan.get('resolved_layers') or {}
    item_meta: dict[str, dict[str, Any]] = plan.get('item_meta') or {}
    done = storage.load_polish_done() if skip_done else {}
    out: list[dict[str, Any]] = []
    for sid, meta in sorted(item_meta.items()):
        pair = resolved.get(sid)
        if not pair:
            continue
        layer, zh = pair
        if layer in ('literal', 'manual_override', 'curated_override', 'track_assembled', 'formation_composed'):
            continue
        if skip_done and sid in done:
            continue
        role = meta.get('role', 'general')
        if role in ('cab_ui', 'timetable'):
            continue
        src = meta['source']
        if decompose_service(src) is not None or is_boilerplate_drive_service_desc(src):
            continue
        req_c = min_chars if role in ('lore', 'dialogue') else general_min_chars
        req_w = min_words if role in ('lore', 'dialogue') else general_min_words
        if len(src) >= req_c and len(re.findall(r'[A-Za-z]{2,}', src)) >= req_w:
            out.append({
                'wid': sid, 'sid': meta.get('sid', sid), 'tm_key': meta.get('tm_key', sid),
                'pak': meta['pak'], 'paks': list(meta.get('paks') or [meta['pak']]),
                'role': role, 'source': src, 'zh': zh,
            })
    return out


def run_polish_stage(
    plan: dict[str, Any],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient,
    stage_proposals: bool = True,
    batch_rows: int = 4,
    min_chars: int = 80,
    min_words: int = 12,
    general_min_chars: int = 140,
    general_min_words: int = 22,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> dict[str, Any]:
    candidates = select_long_prose_polish_candidates(
        plan, storage=storage,
        min_chars=min_chars, min_words=min_words,
        general_min_chars=general_min_chars, general_min_words=general_min_words,
    )
    if not candidates:
        return {'polished': 0, 'direct': 0, 'staged': 0}

    sys_prompt = kb.render_prompt('polish')
    resolved = dict(plan.get('resolved_layers') or {})
    resolved_scoped = dict(plan.get('resolved_scoped') or {})
    records: list[dict[str, Any]] = []
    proposal_rows: list[dict[str, Any]] = []
    tm_updates: list[dict[str, Any]] = []
    done_rows: list[dict[str, Any]] = []
    review_done_sync: list[dict[str, Any]] = []
    direct = 0
    staged = 0

    chunks = [candidates[i:i + max(1, batch_rows)] for i in range(0, len(candidates), max(1, batch_rows))]

    def _work(chunk: list[dict[str, Any]]):
        payload = [{'id': c['sid'], 'role': c['role'], 'src': c['source'], 'zh': c['zh']} for c in chunk]
        try:
            raw = client.complete(sys_prompt, json.dumps(payload, ensure_ascii=False), temperature=0.35)
            parsed = safe_json_loads(raw)
            if isinstance(parsed, dict) and isinstance(parsed.get('rows'), list):
                parsed = parsed['rows']
            if not isinstance(parsed, list) or len(parsed) != len(chunk):
                raise ValueError('polish_response_length_mismatch')
            return chunk, parsed, None
        except Exception as exc:
            if is_budget_stop_error(exc) or is_backend_service_error(exc):
                raise
            return chunk, None, exc

    for chunk, parsed, exc in run_parallel_batches(chunks, _work, max_workers=max_workers, watchdog=watchdog):
        if exc is not None:
            for c in chunk:
                storage.append_failure_event('polish_batch', str(exc), {'sid': c['sid']})
            continue

        for c, item in zip(chunk, parsed):
            new_zh = item.get('zh', '') if isinstance(item, dict) else ('' if item == 'OK' else str(item))
            note = str(item.get('note', '')) if isinstance(item, dict) else ''
            if not new_zh or new_zh.strip() == c['zh'].strip():
                done_rows.append({'k': c['sid'], 'status': 'OK'})
                continue
            dec, reason = rules.evaluate_writeback(c['source'], c['zh'], new_zh, pak_name=c['pak'], stage_semantic=stage_proposals)
            if dec == 'allow_direct' and not rules.check_p1(c['source'], new_zh, stage='pack_gate'):
                zh_final = rules.normalize_post(new_zh.strip(), c['pak'])
                wid = c['wid']
                raw_sid = c['sid']
                resolved[wid] = ('long_prose_polish', zh_final)
                for pk in c['paks']:
                    resolved_scoped[(pk, raw_sid)] = zh_final
                tm_updates.append({'k': c['tm_key'], 'sid': raw_sid, 'wid': wid, 's': c['source'], 'zh': zh_final, 'layer': 'long_prose_polish', 'pak': c['pak']})
                review_done_sync.append({'k': c['tm_key'], 'wid': wid, 'sid': raw_sid, 'pak': c['pak'], 'tier': 'polish', 'status': 'direct', 'zh_hash': text_sha16(zh_final.strip())})
                records.append({'sid': raw_sid, 'ctx': c['pak'], 'status': 'direct', 'source': c['source'], 'old_zh': c['zh'], 'new_zh': zh_final, 'note': note})
                done_rows.append({'k': wid, 'status': 'direct'})
                direct += 1
            else:
                proposal_rows.append({
                    'stage': 'polish', 'ctx': c['pak'], 'sid': c['sid'], 'wid': c['wid'],
                    'reason': reason, 'source': c['source'], 'old_zh': c['zh'], 'proposed_zh': new_zh.strip(), 'note': note,
                })
                records.append({'sid': c['sid'], 'ctx': c['pak'], 'status': 'staged', 'source': c['source'], 'old_zh': c['zh'], 'new_zh': new_zh.strip(), 'note': note})
                done_rows.append({'k': c['wid'], 'status': 'staged'})
                staged += 1

    if tm_updates:
        storage.append_ai_tm(tm_updates)
    if proposal_rows:
        storage.append_proposals(proposal_rows)
    if records:
        storage.write_polish_changes_csv(records)
    if done_rows:
        storage.append_polish_done(done_rows)
    if review_done_sync:
        storage.append_review_done(review_done_sync)
    plan['resolved_layers'] = resolved
    plan['resolved_scoped'] = resolved_scoped
    return {'polished': len(records), 'direct': direct, 'staged': staged}


def run_review_and_arbiter(
    plan: dict[str, Any],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient,
    arbiter_client: OpenAICompatClient | None = None,
    polish_client: OpenAICompatClient | None = None,
    scope: str = 'risky',
    tiered: bool = True,
    fast_review: bool = True,
    arbiter_enabled: bool = True,
    polish_enabled: bool = False,
    stage_proposals: bool = True,
    batch_rows: int = 10,
    arbiter_batch_rows: int = 4,
    polish_batch_rows: int = 4,
    low_conf_stations: set[str] | None = None,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> dict[str, Any]:
    rev = run_review_stage(
        plan, kb=kb, rules=rules, storage=storage, client=client,
        scope=scope, tiered=tiered, fast_review=fast_review,
        stage_proposals=stage_proposals, batch_rows=batch_rows,
        low_conf_stations=low_conf_stations,
        max_workers=max_workers, watchdog=watchdog,
    )
    arb = {'flagged': 0, 'accepted': 0, 'reverted': 0, 'rewritten': 0, 'staged': 0}
    if arbiter_enabled and rev.get('changes'):
        arb = run_arbiter_stage(
            plan, rev['changes'], kb=kb, rules=rules, storage=storage,
            client=arbiter_client or client,
            stage_proposals=stage_proposals, batch_rows=arbiter_batch_rows,
            max_workers=max_workers, watchdog=watchdog,
        )
    pol = {'polished': 0, 'direct': 0, 'staged': 0}
    if polish_enabled:
        pol = run_polish_stage(
            plan, kb=kb, rules=rules, storage=storage,
            client=polish_client or arbiter_client or client,
            stage_proposals=stage_proposals, batch_rows=polish_batch_rows,
            max_workers=max_workers, watchdog=watchdog,
        )
    return {
        'reviewed': rev['reviewed'],
        'ok': rev['ok'],
        'direct_commits': rev['direct_commits'],
        'staged_proposals': rev['staged_proposals'] + arb['staged'] + pol['staged'],
        'unresolved': rev['unresolved'],
        'arbiter': arb,
        'polish': pol,
    }
