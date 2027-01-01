"""Tiered heterogeneous reviewer + independent Stage-A/B arbiter + optional Pass-2b long-prose polish.

Layer 4 (L4): may import only L1-L3 (`kb_loader`, `text_utils`, `rules_engine`, `storage`, `llm_client`).
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable

import requests

from .kb_loader import KnowledgeBase
from .llm_client import (
    OpenAICompatClient, ResponseProtocolError, StallWatchdog, aligned_response,
    TranslationBudget, is_context_overflow, run_parallel_batches,
)
from .planner import model_context, station_fallback_issues, tm_provenance
from .rules_engine import RulesEngine, get_default_rules_engine
from .storage import RunStorage
from .text_utils import (
    decompose_service,
    is_boilerplate_drive_service_desc,
    restore_edge_tabs,
    is_valid_translation,
    text_sha16,
)


_DEFAULT_BUDGET = TranslationBudget(8192, 3800)


def _editor_batches(plan, items, size, prompt, budget, make_row):
    """Measure the actual wire rows, including the per-package system block."""
    blocks = plan.get('review_dossiers', {})
    groups: dict[str, list[dict]] = {}
    for item in items:
        pak = plan['item_meta'][item['wid']]['pak']
        groups.setdefault(blocks.get(pak, ''), []).append(item)
    size = max(1, size)
    for block, group in groups.items():
        system = prompt + '\n\n' + block if block else prompt
        chunk, payload = [], []
        for item in group:
            row = make_row(item)
            if chunk and (len(chunk) >= size or not budget.fits(system, payload + [row])):
                yield system, chunk, payload
                chunk, payload = [], []
            chunk.append(item)
            payload.append(row)
        if chunk:
            yield system, chunk, payload


def _run_editor_batches(plan, items, size, prompt, *, budget: TranslationBudget,
                        make_row: Callable, execute: Callable, persist: Callable,
                        stage: str, storage: RunStorage, client: OpenAICompatClient,
                        max_workers: int, watchdog: StallWatchdog | None):
    """Split on confirmed overflow only. Persist each parsed child on the coordinator."""
    jobs = list(_editor_batches(plan, items, size, prompt, budget, make_row))
    skipped = []

    def work(job):
        system, chunk, payload = job
        if len(chunk) == 1:
            fitted = budget.fit_single(system, prompt, payload[0])
            if fitted is None:
                return job, None
            system, row = fitted
            payload = [row]
        try:
            return job, execute(system, chunk, payload)
        except requests.HTTPError as exc:
            if getattr(client, '_commercial', None) is not None or not is_context_overflow(exc):
                raise
            return (system, chunk, payload), None

    def on_result(pair):
        (system, chunk, payload), result = pair
        if result is not None:
            persist(result)
            return
        # The same live-list scheduler as Stage 2. No worker mutates the queue
        # or writes a checkpoint after an interrupt or watchdog timeout.
        if len(chunk) > 1:
            mid = len(chunk) // 2
            jobs.extend(((system, chunk[:mid], payload[:mid]), (system, chunk[mid:], payload[mid:])))
            return
        minimal = budget.after_overflow(system, prompt, payload[0])
        if minimal is not None:
            lean_prompt, lean_row = minimal
            jobs.append((lean_prompt, chunk, [lean_row]))
            return
        skipped.append(chunk[0])
        storage.append_failure_event(stage, 'context_budget_exceeded', {'wid': chunk[0]['wid']})

    pairs = run_parallel_batches(jobs, work, max_workers=max_workers, watchdog=watchdog, on_result=on_result)
    return [result for _, result in pairs if result is not None], skipped


def _budget_failures(skipped):
    return [{'key': key, 'wid': item['wid'], 'sid': item['sid'], 'status': 'context_budget_exceeded'}
            for item in skipped for key in item['mandatory_keys']]


class _ReviewCheckpoint:
    """Replay only identical model requests. A reply never grants audit approval."""

    def __init__(self, storage: RunStorage, stage: str, client: OpenAICompatClient):
        self.storage, self.stage, self.client = storage, stage, client
        self.cached = storage.load_replies(stage)
        self.completed: set[str] = set()

    def request(self, prompt: str, payload: list[dict], temperature: float):
        body = json.dumps(payload, ensure_ascii=False)
        identity = json.dumps([getattr(self.client, 'model', ''), temperature, prompt, body], ensure_ascii=False)
        key = hashlib.sha256(identity.encode('utf-8')).hexdigest()
        if key in self.cached:
            return self.cached[key], (key, None)
        raw = self.client.complete(prompt, body, temperature=temperature)
        return raw, (key, raw)

    def persist(self, result):
        # Called by the coordinator only after the parser validated the batch.
        checkpoint = result[-1]
        if checkpoint is not None:
            key, raw = checkpoint
            if raw is not None:
                self.storage.save_reply(self.stage, key, raw)
            self.completed.add(key)

    def finish(self):
        if self.completed:
            self.storage.clear_replies(self.stage, self.completed)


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
    ids = [c['wid'] for c in chunk]
    return dict(zip(ids, map(_parse_single_review_item, aligned_response(raw, ids))))


def _arbiter_verdict(answer: Any, old: str, proposed: str) -> tuple[str, str, str]:
    if answer == 'OK':
        return 'ACCEPT_NEW', proposed, ''
    if not isinstance(answer, dict):
        raise ResponseProtocolError('invalid arbiter reply')
    verdict = str(answer.get('verdict', '')).strip().upper()
    candidate = answer.get('zh')
    if 'zh' in answer and (not isinstance(candidate, str) or not candidate.strip()):
        raise ResponseProtocolError('empty arbiter translation')
    if 'ok' in answer and not isinstance(answer['ok'], bool):
        raise ResponseProtocolError('invalid arbiter ok flag')
    if verdict and 'ok' in answer and answer['ok'] != (verdict == 'ACCEPT_NEW'):
        raise ResponseProtocolError('conflicting arbiter verdict and ok flag')
    if not verdict:
        if answer.get('ok') is True:
            verdict = 'ACCEPT_NEW'
        elif answer.get('ok') is False and candidate:
            verdict = 'KEEP_OLD' if candidate.strip() == old.strip() else 'REWRITE'
    if verdict not in {'KEEP_OLD', 'ACCEPT_NEW', 'REWRITE'}:
        raise ResponseProtocolError('missing or invalid arbiter verdict')
    if verdict == 'REWRITE' and not candidate:
        raise ResponseProtocolError('missing arbiter rewrite')
    target = {'KEEP_OLD': old, 'ACCEPT_NEW': proposed, 'REWRITE': candidate}[verdict]
    if not target.strip() or (candidate and candidate.strip() != target.strip()):
        raise ResponseProtocolError('inconsistent arbiter decision')
    return verdict, target, str(answer.get('note') or '')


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
    pending = storage.pending_arbitrations()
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
        src = meta['source']
        zh = rules.final_translation(src, zh, meta['pak'])
        cur_zh_hash = text_sha16(zh.strip(' '))
        stations = meta.get('stations')
        if stations is None:
            service = decompose_service(src)
            stations = (service['origin'], service['destination']) if service else ()
        keys = meta.get('station_keys')
        low_station = meta.get('low_station', False) or src in low_st or any(
            name in low_st or (keys[name] if keys is not None else text_sha16(f"{meta.get('region', '')}::{name}")) in low_st
            for name in stations
        )
        if tm_key in pending:
            continue
        done_rec = done.get(tm_key)
        if (
            skip_done
            and done_rec is not None
            and (done_rec.get('status') in ('OK', 'direct') or (not is_forced and done_rec.get('status') == 'staged'))
            and done_rec.get('zh_hash') == cur_zh_hash
        ):
            continue
        context = model_context(meta, match_terms_for)
        terms = context.get('terms', {})
        if scope == 'all':
            reasons = ['scope_all']
        elif scope == 'prose':
            reasons = ['prose'] if len(src) >= 55 and len(re.findall(r'[A-Za-z]{2,}', src)) >= 8 else []
        else:
            hits = rules.select_for_review(
                src, zh, terms=terms,
                is_audit_force=is_forced,
                low_confidence_station=low_station,
                has_de_ref=bool(meta.get('references', {}).get('ref')),
            )
            reasons = [h.rule_id for h in hits]
        if scope == 'prose' and low_station:
            reasons.append('sel_low_confidence_station')
        hints = rules.audit_translation(src, zh, evidence=meta.get('service_evidence'))
        if scope == 'risky' and any(h in ('check_regulator_not_throttle', 'check_head_shunt') for h in hints):
            reasons.append('context_sensitive_term')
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
                'context': context, 'terms': terms, 'references': meta.get('references', {}),
                'hint': hints,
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
    budget: TranslationBudget = _DEFAULT_BUDGET,
    queue_arbitration: bool = False,
    tier1_min_chars: int = 80,
    tier1_min_words: int = 12,
    low_conf_stations: set[str] | None = None,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> dict[str, Any]:
    # An interrupted proposal for an old station spelling is now preserved
    # in the rebuilt candidate as station_draft. Re-review against the new names.
    pending = storage.pending_arbitrations()
    if pending:
        obsolete = []
        for wid, meta in plan['item_meta'].items():
            proposal = pending.get(meta['tm_key'])
            if (proposal and meta.get('station_draft') and meta.get('station_dependencies')
                    and wid in plan['resolved_layers'] and proposal.get('new_zh') == meta['station_draft']
                    and proposal.get('old_zh') != plan['resolved_layers'][wid][1]):
                obsolete.append(meta['tm_key'])
        if obsolete:
            storage.update_arbitrations(completed=obsolete)
    candidates = select_review_candidates(
        plan, rules=rules, storage=storage, scope=scope, low_conf_stations=low_conf_stations,
    )
    resolved: dict[str, tuple[str, str]] = dict(plan.get('resolved_layers') or {})
    resolved_scoped: dict[tuple[str, str], str] = dict(plan.get('resolved_scoped') or {})
    resolved_slot_scoped: dict[tuple[str, str, str], str] = dict(plan.get('resolved_slot_scoped') or {})
    item_meta: dict[str, dict[str, Any]] = plan.get('item_meta') or {}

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

    replies = _ReviewCheckpoint(storage, 'critic', client)
    budget_blocked = []
    for tier_name, prompt_name, tier_items in batches_by_tier:
        if not tier_items:
            continue
        sys_prompt = kb.render_prompt(prompt_name)

        def _row(c):
            return {'id': c['wid'], 'src': c['source'], 'cur': c['zh'], 'reasons': c['reasons'],
                    'hint': c['hint'], **c['context']}

        def _work(prompt, chunk, req_payload):
            raw, checkpoint = replies.request(prompt, req_payload, 0.2)
            try:
                return chunk, _parse_review_response(raw, chunk), None, checkpoint
            except ResponseProtocolError:
                raise
            except ValueError as exc:
                # Keep invalid mandatory verdicts visible in the unresolved ledger.
                if not any(c['is_mandatory'] for c in chunk):
                    raise ResponseProtocolError(str(exc)) from exc
                return chunk, None, exc, None

        results, skipped = _run_editor_batches(
            plan, tier_items, batch_rows, sys_prompt, budget=budget, make_row=_row, execute=_work,
            persist=replies.persist, stage=prompt_name, storage=storage, client=client,
            max_workers=max_workers, watchdog=watchdog)
        budget_blocked.extend(c['wid'] for c in skipped)
        upserts.extend(_budget_failures(skipped))
        for chunk, parsed_map, exc, _ in results:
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
                new_zh = restore_edge_tabs(c['source'], new_zh)
                if kind == 'OK' or (not new_zh or new_zh.strip(' ') == c['zh'].strip(' ')):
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
                    evidence=item_meta.get(wid, {}).get('service_evidence'),
                )
                fallback_issues = station_fallback_issues(item_meta[wid], new_zh)
                if fallback_issues:
                    decision, reason = 'reject', '|'.join(fallback_issues)
                if decision == 'allow_direct':
                    zh_final = rules.final_translation(c['source'], new_zh.strip(' '), c['pak'])
                    if not zh_final.strip() or not is_valid_translation(c['source'], zh_final):
                        raise ResponseProtocolError('empty normalized review translation')
                    p1_bad = rules.check_p1(c['source'], zh_final, stage='pack_gate')
                    if p1_bad:
                        for mk in mandatory_keys:
                            upserts.append({'key': mk, 'ctx': mk.split('::', 1)[0], 'sid': raw_sid, 'wid': wid, 'status': 'p1_blocked', 'issues': [h.rule_id for h in p1_bad]})
                        continue
                    resolved[wid] = ('ai_review_direct', zh_final)
                    slot_stem = item_meta.get(wid, {}).get('slot_stem', '')
                    if slot_stem:
                        resolved_slot_scoped[(c['pak'], slot_stem, raw_sid)] = zh_final
                    else:
                        for pk in target_paks:
                            resolved_scoped[(pk, raw_sid)] = zh_final
                    tm_updates.append({'k': tm_key, 'sid': raw_sid, 'wid': wid, 's': c['source'], 'zh': zh_final, 'layer': 'ai_review_direct', 'pak': c['pak']})
                    change_rows.append({
                        'wid': wid, 'tm_key': tm_key, 'sid': raw_sid, 'ctx': c['pak'], 'paks': target_paks,
                        'mandatory_keys': mandatory_keys, 'tier': tier_name, 'status': 'direct',
                        'source': c['source'], 'old_zh': c['zh'], 'new_zh': zh_final, 'note': note,
                    })
                    done_rows.append({'k': tm_key, 'wid': wid, 'sid': raw_sid, 'pak': c['pak'], 'tier': tier_name, 'status': 'direct', 'reason': reason, 'zh_hash': text_sha16(zh_final.strip(' '))})
                    direct_commits += 1
                    if c['is_mandatory']:
                        resolved_keys.update(mandatory_keys)
                else:
                    proposal_rows.append({
                        'stage': f'critic_{tier_name}', 'ctx': c['pak'], 'sid': raw_sid, 'wid': wid,
                        'reason': reason, 'source': c['source'], 'old_zh': c['zh'], 'proposed_zh': new_zh.strip(' '), 'note': note,
                    })
                    change_rows.append({
                        'wid': wid, 'tm_key': tm_key, 'sid': raw_sid, 'ctx': c['pak'], 'paks': target_paks,
                        'mandatory_keys': mandatory_keys, 'tier': tier_name, 'status': 'staged',
                        'source': c['source'], 'old_zh': c['zh'], 'new_zh': new_zh.strip(' '), 'note': note,
                    })
                    staged_proposals += 1
                    if c['is_mandatory']:
                        upserts.extend({'key': mk, 'wid': wid, 'sid': raw_sid, 'status': 'proposal_pending',
                                        'reason': reason} for mk in mandatory_keys)
                    else:
                        done_rows.append({'k': tm_key, 'wid': wid, 'sid': raw_sid, 'pak': c['pak'], 'tier': tier_name, 'status': 'staged', 'reason': reason, 'zh_hash': c['zh_hash']})

    # Write ahead of review completion. A flagged direct edit remains a draft
    # until the independent arbiter commits it, including after process restart.
    flagged = rules.detect_suspicious_review_changes(change_rows) if queue_arbitration else []
    # Screening ordinary edits is optional. A mandatory proposal always
    # needs a durable consumer, even with discretionary screening disabled.
    screened = {row['tm_key'] for row in flagged}
    flagged.extend({**row, 'flags': ['mandatory_proposal']} for row in change_rows
                   if row['mandatory_keys'] and row['status'] == 'staged' and row['tm_key'] not in screened)
    if flagged:
        storage.update_arbitrations(pending=flagged)
        waiting = {f['tm_key'] for f in flagged}
        tm_updates = [r for r in tm_updates if r['k'] not in waiting]
        done_rows = [r for r in done_rows if r['k'] not in waiting]
        for f in flagged:
            if f['status'] == 'direct':
                direct_commits -= 1
                resolved[f['wid']] = plan['resolved_layers'][f['wid']]
                slot_stem = item_meta.get(f['wid'], {}).get('slot_stem', '')
                if slot_stem:
                    resolved_slot_scoped[(f['ctx'], slot_stem, f['sid'])] = f['old_zh']
                else:
                    for pk in f['paks']:
                        resolved_scoped[(pk, f['sid'])] = f['old_zh']

    if tm_updates:
        for row in tm_updates:
            row.update(tm_provenance(plan['item_meta'][row['wid']], plan.get('match_terms_for')))
        storage.append_ai_tm(tm_updates)
    if proposal_rows:
        storage.append_proposals(proposal_rows)
    if change_rows:
        storage.write_review_changes_csv(change_rows)
    if done_rows:
        storage.append_review_done(done_rows)
    storage.merge_mandatory_audit_state(upserts=upserts, resolved_keys=resolved_keys)
    replies.finish()
    plan['resolved_layers'] = resolved
    plan['resolved_scoped'] = resolved_scoped
    plan['resolved_slot_scoped'] = resolved_slot_scoped

    return {
        'reviewed': len(candidates) - len(budget_blocked),
        'budget_blocked': budget_blocked,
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
    changes: list[dict[str, Any]] | None = None,
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient | None,
    stage_proposals: bool = True,
    batch_rows: int = 4,
    budget: TranslationBudget = _DEFAULT_BUDGET,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> dict[str, Any]:
    pending = storage.pending_arbitrations()
    if changes:
        # Direct callers can submit changes. The workflow has queued its
        # screened edits before committing any critic completion records.
        additions = [c for c in rules.detect_suspicious_review_changes(changes) if c['tm_key'] not in pending]
        if additions:
            storage.update_arbitrations(pending=additions)
            pending = storage.pending_arbitrations()
    resolved = dict(plan.get('resolved_layers') or {})
    resolved_scoped = dict(plan.get('resolved_scoped') or {})
    resolved_slot_scoped = dict(plan.get('resolved_slot_scoped') or {})
    flagged = []
    for wid, meta in plan['item_meta'].items():
        f = pending.get(meta['tm_key'])
        if not f:
            continue
        current = rules.final_translation(meta['source'], resolved[wid][1], meta['pak']) if wid in resolved else None
        old = rules.final_translation(f['source'], f['old_zh'], f['ctx'])
        if current is None or current not in (old, f.get('final_zh')) or f['source'] != meta['source']:
            raise RuntimeError(f'仲裁待办与当前译文不一致，拒绝覆盖: {wid}')
        flagged.append({**f, 'old_zh': old, 'wid': wid, 'paks': meta['paks']})
    if not flagged:
        return {'flagged': 0, 'accepted': 0, 'reverted': 0, 'rewritten': 0, 'staged': 0, 'budget_blocked': []}

    sys_prompt = kb.render_prompt('arbiter')
    contexts = {f['wid']: model_context(plan['item_meta'][f['wid']], plan.get('match_terms_for'))
                for f in flagged}
    counts = {'ACCEPT_NEW': 0, 'KEEP_OLD': 0, 'REWRITE': 0, 'STAGED': 0}
    records: list[dict[str, Any]] = []
    proposal_rows: list[dict[str, Any]] = []
    tm_updates: list[dict[str, Any]] = []
    done_rows: list[dict[str, Any]] = []
    review_done_sync: list[dict[str, Any]] = []
    resolved_keys = set()
    blocked = []

    todo = [f for f in flagged if 'decision' not in f]
    # Previously journaled decisions remain replayable without a live judge.
    deferred = len(todo) if client is None else 0

    def _row(f):
        return {'id': f['wid'], 'src': f['source'], 'old': f['old_zh'], 'cur': f['new_zh'],
                'prev_note': f.get('note', ''), 'flags': f.get('flags', []), **contexts[f['wid']]}

    def _work(prompt, chunk, payload):
        raw = client.complete(prompt, json.dumps(payload, ensure_ascii=False), temperature=0.15)
        answers = aligned_response(raw, [f['wid'] for f in chunk])
        decisions, invalid = [], []
        for f, ans in zip(chunk, answers):
            try:
                if f['mandatory_keys'] and ans == 'OK':
                    raise ResponseProtocolError('mandatory arbitration requires an explicit decision')
                decisions.append((f, _arbiter_verdict(ans, f['old_zh'], f['new_zh'])))
            except ResponseProtocolError as exc:
                if not f['mandatory_keys']:
                    raise
                invalid.append((f, str(exc)))
        return decisions, invalid

    def _persist(result):
        decisions, invalid = result
        storage.update_arbitrations(pending=[{**f, 'decision': list(d)} for f, d in decisions])
        for f, reason in invalid:
            storage.append_failure_event('arbiter_verdict', reason, {'wid': f['wid']})
            blocked.extend({'key': mk, 'wid': f['wid'], 'sid': f['sid'], 'status': 'invalid_verdict',
                            'reason': reason} for mk in f['mandatory_keys'])

    results, skipped = [], []
    if client is not None:
        results, skipped = _run_editor_batches(
            plan, todo, batch_rows, sys_prompt, budget=budget, make_row=_row, execute=_work,
            persist=_persist, stage='arbiter', storage=storage, client=client,
            max_workers=max_workers, watchdog=watchdog)
    blocked.extend(_budget_failures(skipped))
    batches = [decisions for decisions, _ in results]
    replay = []
    for f in flagged:
        if 'decision' in f:
            verdict, zh, note = f['decision']
            answer = {'verdict': verdict, 'zh': zh, 'note': note}
            replay.append((f, _arbiter_verdict(answer, f['old_zh'], f['new_zh'])))
    batches.append(replay)
    for batch in batches:
        for f, (verdict, target_zh, note) in batch:
            f['decision'] = [verdict, target_zh, note]
            sid, wid, ctx = f['sid'], f['wid'], f['ctx']
            tm_key, target_paks = f['tm_key'], f['paks']
            old_zh, new_zh = f['old_zh'], f['new_zh']
            target_zh = restore_edge_tabs(f['source'], target_zh)
            final_zh = old_zh
            if verdict == 'KEEP_OLD':
                counts['KEEP_OLD'] += 1
                review_done_sync.append({'k': tm_key, 'wid': wid, 'sid': sid, 'pak': ctx, 'tier': 'arbiter', 'status': 'OK', 'zh_hash': text_sha16(final_zh.strip(' '))})
            else:
                dec, reason = rules.evaluate_writeback(
                    f['source'], old_zh, target_zh, row_terms=contexts[wid].get('terms', {}),
                    pak_name=ctx, stage_semantic=stage_proposals and not f['mandatory_keys'],
                    evidence=plan['item_meta'].get(wid, {}).get('service_evidence'),
                )
                fallback_issues = station_fallback_issues(plan['item_meta'][wid], target_zh)
                if fallback_issues:
                    dec, reason = 'reject', '|'.join(fallback_issues)
                if dec == 'allow_direct' and not rules.check_p1(f['source'], target_zh, stage='pack_gate'):
                    final_zh = rules.final_translation(f['source'], target_zh.strip(' '), ctx)
                    if not final_zh.strip() or not is_valid_translation(f['source'], final_zh):
                        raise ResponseProtocolError('empty normalized arbiter translation')
                    resolved[wid] = ('ai_review_arbiter', final_zh)
                    slot_stem = plan['item_meta'].get(wid, {}).get('slot_stem', '')
                    if slot_stem:
                        resolved_slot_scoped[(ctx, slot_stem, sid)] = final_zh
                    else:
                        for pk in target_paks:
                            resolved_scoped[(pk, sid)] = final_zh
                    tm_updates.append({'k': tm_key, 'sid': sid, 'wid': wid, 's': f['source'], 'zh': final_zh, 'layer': 'ai_review_arbiter', 'pak': ctx})
                    review_done_sync.append({'k': tm_key, 'wid': wid, 'sid': sid, 'pak': ctx, 'tier': 'arbiter', 'status': 'direct', 'zh_hash': text_sha16(final_zh.strip(' '))})
                    counts['ACCEPT_NEW' if verdict == 'ACCEPT_NEW' else 'REWRITE'] += 1
                else:
                    verdict = 'STAGED'
                    final_zh = old_zh
                    counts['STAGED'] += 1
                    proposal_rows.append({
                        'stage': 'arbiter', 'ctx': ctx, 'sid': sid, 'wid': wid,
                        'reason': reason, 'source': f['source'], 'old_zh': old_zh, 'proposed_zh': target_zh.strip(' '), 'note': note,
                    })
                    if f['mandatory_keys']:
                        blocked.extend({'key': mk, 'wid': wid, 'sid': sid, 'status': 'arbiter_blocked',
                                        'reason': reason} for mk in f['mandatory_keys'])
                    else:
                        review_done_sync.append({'k': tm_key, 'wid': wid, 'sid': sid, 'pak': ctx, 'tier': 'arbiter', 'status': 'staged', 'zh_hash': text_sha16(final_zh.strip(' '))})
            if verdict != 'STAGED':
                resolved_keys.update(f['mandatory_keys'])

            f['final_zh'] = final_zh
            records.append({
                'sid': sid, 'ctx': ctx, 'flags': '|'.join(f.get('flags') or ()),
                'verdict': verdict, 'source': f['source'], 'old_zh': old_zh,
                'tier_new_zh': new_zh, 'final_zh': final_zh, 'note': note,
            })
            done_rows.append({'k': f'{wid}::{text_sha16(new_zh)}', 'sid': sid, 'wid': wid, 'verdict': verdict})

    # Journal the accepted decision first. A restart between the TM and
    # completion writes can replay it without asking the model a second time.
    # Invalid verdicts have no decision and stay queued for the next review.
    decided = [f for f in flagged if 'decision' in f]
    storage.update_arbitrations(pending=decided)
    if tm_updates:
        for row in tm_updates:
            row.update(tm_provenance(plan['item_meta'][row['wid']], plan.get('match_terms_for')))
        storage.append_ai_tm(tm_updates)
    if proposal_rows:
        storage.append_proposals(proposal_rows)
    if done_rows:
        storage.append_arbiter_done(done_rows)
    if review_done_sync:
        storage.append_review_done(review_done_sync)
    storage.merge_mandatory_audit_state(upserts=blocked, resolved_keys=resolved_keys)
    storage.write_arbiter_csv(records)
    storage.update_arbitrations(completed=[f['tm_key'] for f in decided])
    plan['resolved_layers'] = resolved
    plan['resolved_scoped'] = resolved_scoped
    plan['resolved_slot_scoped'] = resolved_slot_scoped
    return {
        'flagged': len(flagged),
        'deferred': deferred,
        'budget_blocked': [f['wid'] for f in skipped],
        'accepted': counts['ACCEPT_NEW'],
        'reverted': counts['KEEP_OLD'],
        'rewritten': counts['REWRITE'],
        'staged': counts['STAGED'],
    }


def select_long_prose_polish_candidates(
    plan: dict[str, Any],
    *,
    storage: RunStorage,
    rules: RulesEngine | None = None,
    min_chars: int = 80,
    min_words: int = 12,
    general_min_chars: int = 140,
    general_min_words: int = 22,
    skip_done: bool = True,
) -> list[dict[str, Any]]:
    resolved: dict[str, tuple[str, str]] = plan.get('resolved_layers') or {}
    item_meta: dict[str, dict[str, Any]] = plan.get('item_meta') or {}
    rules = rules or get_default_rules_engine()
    done = storage.load_polish_done() if skip_done else {}
    pending = storage.pending_arbitrations()
    out: list[dict[str, Any]] = []
    for sid, meta in sorted(item_meta.items()):
        pair = resolved.get(sid)
        if not pair:
            continue
        layer, zh = pair
        if layer in ('literal', 'manual_override', 'curated_override', 'dict_exact', 'track_assembled', 'formation_composed'):
            continue
        zh = rules.final_translation(meta['source'], zh, meta['pak'])
        prior = done.get(meta['tm_key'])
        if meta['tm_key'] in pending or (prior and prior.get('zh_hash') == text_sha16(zh.strip(' '))):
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
                'role': role, 'source': src, 'zh': zh, 'references': meta.get('references', {}),
                'context': model_context(meta, plan.get('match_terms_for')),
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
    budget: TranslationBudget = _DEFAULT_BUDGET,
    skip_ids: frozenset[str] = frozenset(),
    min_chars: int = 80,
    min_words: int = 12,
    general_min_chars: int = 140,
    general_min_words: int = 22,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> dict[str, Any]:
    candidates = select_long_prose_polish_candidates(
        plan, storage=storage, rules=rules,
        min_chars=min_chars, min_words=min_words,
        general_min_chars=general_min_chars, general_min_words=general_min_words,
    )
    candidates = [c for c in candidates if c['wid'] not in skip_ids]
    if not candidates:
        return {'polished': 0, 'direct': 0, 'staged': 0, 'budget_blocked': []}

    sys_prompt = kb.render_prompt('polish')
    resolved = dict(plan.get('resolved_layers') or {})
    resolved_scoped = dict(plan.get('resolved_scoped') or {})
    resolved_slot_scoped = dict(plan.get('resolved_slot_scoped') or {})
    records: list[dict[str, Any]] = []
    proposal_rows: list[dict[str, Any]] = []
    tm_updates: list[dict[str, Any]] = []
    done_rows: list[dict[str, Any]] = []
    review_done_sync: list[dict[str, Any]] = []
    direct = 0
    staged = 0

    replies = _ReviewCheckpoint(storage, 'polish', client)

    def _row(c):
        return {'id': c['wid'], 'src': c['source'], 'cur': c['zh'], **c['context']}

    def _work(prompt, chunk, payload):
        raw, checkpoint = replies.request(prompt, payload, 0.35)
        items = aligned_response(raw, [c['wid'] for c in chunk])
        return [(c, _parse_single_review_item(item)) for c, item in zip(chunk, items)], checkpoint

    results, skipped = _run_editor_batches(
        plan, candidates, batch_rows, sys_prompt, budget=budget, make_row=_row, execute=_work,
        persist=replies.persist, stage='polish', storage=storage, client=client,
        max_workers=max_workers, watchdog=watchdog)
    for batch, _ in results:
        for c, (kind, new_zh, note) in batch:
            new_zh = restore_edge_tabs(c['source'], new_zh)
            if kind == 'OK' or new_zh.strip(' ') == c['zh'].strip(' '):
                done_rows.append({'k': c['tm_key'], 'status': 'OK', 'zh_hash': text_sha16(c['zh'].strip(' '))})
                continue
            dec, reason = rules.evaluate_writeback(
                c['source'], c['zh'], new_zh, row_terms=c['context'].get('terms', {}),
                pak_name=c['pak'], stage_semantic=stage_proposals,
                evidence=plan['item_meta'].get(c['wid'], {}).get('service_evidence'),
            )
            if dec == 'allow_direct' and not rules.check_p1(c['source'], new_zh, stage='pack_gate'):
                zh_final = rules.final_translation(c['source'], new_zh.strip(' '), c['pak'])
                if not zh_final.strip() or not is_valid_translation(c['source'], zh_final):
                    raise ResponseProtocolError('empty normalized polish translation')
                wid = c['wid']
                raw_sid = c['sid']
                resolved[wid] = ('long_prose_polish', zh_final)
                slot_stem = plan['item_meta'].get(wid, {}).get('slot_stem', '')
                if slot_stem:
                    resolved_slot_scoped[(c['pak'], slot_stem, raw_sid)] = zh_final
                else:
                    for pk in c['paks']:
                        resolved_scoped[(pk, raw_sid)] = zh_final
                tm_updates.append({'k': c['tm_key'], 'sid': raw_sid, 'wid': wid, 's': c['source'], 'zh': zh_final, 'layer': 'long_prose_polish', 'pak': c['pak']})
                review_done_sync.append({'k': c['tm_key'], 'wid': wid, 'sid': raw_sid, 'pak': c['pak'], 'tier': 'polish', 'status': 'direct', 'zh_hash': text_sha16(zh_final.strip(' '))})
                records.append({'sid': raw_sid, 'ctx': c['pak'], 'status': 'direct', 'source': c['source'], 'old_zh': c['zh'], 'new_zh': zh_final, 'note': note})
                done_rows.append({'k': c['tm_key'], 'status': 'direct', 'zh_hash': text_sha16(zh_final.strip(' '))})
                direct += 1
            else:
                proposal_rows.append({
                    'stage': 'polish', 'ctx': c['pak'], 'sid': c['sid'], 'wid': c['wid'],
                    'reason': reason, 'source': c['source'], 'old_zh': c['zh'], 'proposed_zh': new_zh.strip(' '), 'note': note,
                })
                records.append({'sid': c['sid'], 'ctx': c['pak'], 'status': 'staged', 'source': c['source'], 'old_zh': c['zh'], 'new_zh': new_zh.strip(' '), 'note': note})
                done_rows.append({'k': c['tm_key'], 'status': 'staged', 'zh_hash': text_sha16(c['zh'].strip(' '))})
                staged += 1

    if tm_updates:
        for row in tm_updates:
            row.update(tm_provenance(plan['item_meta'][row['wid']], plan.get('match_terms_for')))
        storage.append_ai_tm(tm_updates)
    if proposal_rows:
        storage.append_proposals(proposal_rows)
    if records:
        storage.write_polish_changes_csv(records)
    if done_rows:
        if review_done_sync:
            storage.append_review_done(review_done_sync)
        storage.append_polish_done(done_rows)
    replies.finish()
    plan['resolved_layers'] = resolved
    plan['resolved_scoped'] = resolved_scoped
    plan['resolved_slot_scoped'] = resolved_slot_scoped
    return {'polished': len(records), 'direct': direct, 'staged': staged,
            'budget_blocked': [c['wid'] for c in skipped]}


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
    allow_shared_arbiter: bool | None = None,
    polish_enabled: bool = False,
    stage_proposals: bool = True,
    batch_rows: int = 10,
    arbiter_batch_rows: int = 4,
    polish_batch_rows: int = 4,
    budget: TranslationBudget = _DEFAULT_BUDGET,
    low_conf_stations: set[str] | None = None,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
) -> dict[str, Any]:
    rev = run_review_stage(
        plan, kb=kb, rules=rules, storage=storage, client=client,
        scope=scope, tiered=tiered, fast_review=fast_review, queue_arbitration=arbiter_enabled,
        stage_proposals=stage_proposals, batch_rows=batch_rows, budget=budget,
        low_conf_stations=low_conf_stations,
        max_workers=max_workers, watchdog=watchdog,
    )
    shared = arbiter_enabled if allow_shared_arbiter is None else allow_shared_arbiter
    judge = arbiter_client if arbiter_client is not client else None
    if judge is None and shared:
        judge = client
    arb = {'flagged': 0, 'accepted': 0, 'reverted': 0, 'rewritten': 0, 'staged': 0}
    if arbiter_enabled or storage.pending_arbitrations():
        arb = run_arbiter_stage(
            plan, kb=kb, rules=rules, storage=storage,
            client=judge,
            stage_proposals=stage_proposals, batch_rows=arbiter_batch_rows, budget=budget,
            max_workers=max_workers, watchdog=watchdog,
        )
    arb['client'] = 'unconfigured' if judge is None else 'review' if judge is client else 'dedicated'
    arb.setdefault('deferred', 0)
    pol = {'polished': 0, 'direct': 0, 'staged': 0}
    if polish_enabled:
        pol = run_polish_stage(
            plan, kb=kb, rules=rules, storage=storage,
            client=polish_client or arbiter_client or client,
            stage_proposals=stage_proposals, batch_rows=polish_batch_rows, budget=budget,
            skip_ids=frozenset(rev['budget_blocked']),
            max_workers=max_workers, watchdog=watchdog,
        )
    return {
        'reviewed': rev['reviewed'],
        'budget_blocked': sorted({wid for stage in (rev, arb, pol) for wid in stage.get('budget_blocked', ())}),
        'ok': rev['ok'],
        'direct_commits': rev['direct_commits'],
        'staged_proposals': rev['staged_proposals'] + arb['staged'] + pol['staged'],
        'unresolved': storage.unresolved_mandatory_count(),
        'arbiter': arb,
        'polish': pol,
    }
