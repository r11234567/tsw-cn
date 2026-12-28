"""Heterogeneous reviewer + arbiter with unified RulesEngine writeback gate & mandatory audit ledger.

Layer 4 (L4): may import only L1-L3 (`kb_loader`, `text_utils`, `rules_engine`, `storage`, `llm_client`).
"""
from __future__ import annotations

import json
from typing import Any

from .kb_loader import KnowledgeBase
from .llm_client import OpenAICompatClient
from .rules_engine import RulesEngine
from .storage import RunStorage
from .text_utils import safe_json_loads


def select_review_candidates(
    plan: dict[str, Any],
    *,
    rules: RulesEngine,
    storage: RunStorage,
    scope: str = 'risky',
    skip_done: bool = True,
    low_conf_stations: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Select review candidates using declarative kb/rules/review_selectors.json."""
    resolved: dict[str, tuple[str, str]] = plan.get('resolved_layers') or {}
    item_meta: dict[str, dict[str, Any]] = plan.get('item_meta') or {}
    done = storage.load_review_done() if skip_done else {}
    low_st = low_conf_stations or set()
    candidates: list[dict[str, Any]] = []

    for sid, meta in sorted(item_meta.items()):
        layer_pair = resolved.get(sid)
        if not layer_pair:
            continue
        layer, zh = layer_pair
        if layer == 'literal':
            continue
        is_forced = bool(meta.get('is_audit_force'))
        if sid in done and not is_forced:
            continue
        src = meta['source']
        if scope == 'all':
            reasons = ['scope_all']
        else:
            hits = rules.select_for_review(
                src,
                zh,
                is_audit_force=is_forced,
                low_confidence_station=(src in low_st),
            )
            reasons = [h.rule_id for h in hits]
        if reasons:
            candidates.append({
                'sid': sid,
                'pak': meta['pak'],
                'source': src,
                'zh': zh,
                'reasons': reasons,
                'is_mandatory': is_forced,
            })
    return candidates


def run_review_and_arbiter(
    plan: dict[str, Any],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient,
    scope: str = 'risky',
    fast_review: bool = True,
    stage_proposals: bool = True,
    batch_rows: int = 10,
    low_conf_stations: set[str] | None = None,
) -> dict[str, Any]:
    """Run critic review + optional arbiter, enforcing unified writeback gate and mandatory ledger."""
    candidates = select_review_candidates(
        plan,
        rules=rules,
        storage=storage,
        scope=scope,
        low_conf_stations=low_conf_stations,
    )
    resolved: dict[str, tuple[str, str]] = dict(plan.get('resolved_layers') or {})
    prompt_name = 'critic_fast' if fast_review else 'critic'
    sys_prompt = kb.render_prompt(prompt_name)

    direct_commits = 0
    staged_proposals = 0
    ok_count = 0
    upserts: list[dict[str, Any]] = []
    resolved_keys: set[str] = set()
    proposal_rows: list[dict[str, Any]] = []
    done_rows: list[dict[str, Any]] = []
    tm_updates: list[dict[str, Any]] = []

    for i in range(0, len(candidates), max(1, batch_rows)):
        chunk = candidates[i:i + max(1, batch_rows)]
        req_payload = [{'id': c['sid'], 'src': c['source'], 'zh': c['zh'], 'reasons': c['reasons']} for c in chunk]
        try:
            raw = client.complete(sys_prompt, json.dumps(req_payload, ensure_ascii=False), temperature=0.2)
            parsed = safe_json_loads(raw)
            if not isinstance(parsed, list) or len(parsed) != len(chunk):
                raise ValueError('review_response_length_mismatch')
        except Exception as exc:
            for c in chunk:
                if c['is_mandatory']:
                    upserts.append({
                        'key': f"{c['pak']}::{c['sid']}",
                        'ctx': c['pak'],
                        'sid': c['sid'],
                        'status': 'review_error',
                        'error': str(exc),
                    })
                storage.append_failure_event('review_batch', str(exc), {'sid': c['sid']})
            continue

        for c, item in zip(chunk, parsed):
            ledger_key = f"{c['pak']}::{c['sid']}"
            if item == 'OK' or (isinstance(item, dict) and item.get('status') == 'OK'):
                ok_count += 1
                done_rows.append({'k': c['sid'], 'pak': c['pak'], 'status': 'OK'})
                if c['is_mandatory']:
                    resolved_keys.add(ledger_key)
                continue

            new_zh = item.get('zh', '') if isinstance(item, dict) else str(item)
            note = str(item.get('note', '')) if isinstance(item, dict) else ''
            if not new_zh or new_zh.strip() == c['zh'].strip():
                ok_count += 1
                done_rows.append({'k': c['sid'], 'pak': c['pak'], 'status': 'OK'})
                if c['is_mandatory']:
                    resolved_keys.add(ledger_key)
                continue

            # Unified writeback gate: provable direct vs staged proposal
            decision, reason = rules.evaluate_writeback(
                c['source'],
                c['zh'],
                new_zh,
                pak_name=c['pak'],
                stage_semantic=stage_proposals,
            )
            if decision == 'allow_direct':
                zh_final = rules.normalize_post(new_zh.strip(), c['pak'])
                p1_bad = rules.check_p1(c['source'], zh_final, stage='pack_gate')
                if p1_bad:
                    upserts.append({
                        'key': ledger_key,
                        'ctx': c['pak'],
                        'sid': c['sid'],
                        'status': 'p1_blocked',
                        'issues': [h.rule_id for h in p1_bad],
                    })
                    continue
                resolved[c['sid']] = ('ai_review_direct', zh_final)
                tm_updates.append({'k': c['sid'], 's': c['source'], 'zh': zh_final, 'layer': 'ai_review_direct', 'pak': c['pak']})
                done_rows.append({'k': c['sid'], 'pak': c['pak'], 'status': 'direct', 'reason': reason})
                direct_commits += 1
                if c['is_mandatory']:
                    resolved_keys.add(ledger_key)
            else:
                proposal_rows.append({
                    'stage': 'critic',
                    'ctx': c['pak'],
                    'sid': c['sid'],
                    'reason': reason,
                    'source': c['source'],
                    'old_zh': c['zh'],
                    'proposed_zh': new_zh.strip(),
                    'note': note,
                })
                done_rows.append({'k': c['sid'], 'pak': c['pak'], 'status': 'staged', 'reason': reason})
                staged_proposals += 1
                if c['is_mandatory']:
                    resolved_keys.add(ledger_key)

    if tm_updates:
        storage.append_ai_tm(tm_updates)
    if proposal_rows:
        storage.append_proposals(proposal_rows)
    if done_rows:
        storage.append_review_done(done_rows)
    storage.merge_mandatory_audit_state(upserts=upserts, resolved_keys=resolved_keys)
    plan['resolved_layers'] = resolved

    return {
        'reviewed': len(candidates),
        'ok': ok_count,
        'direct_commits': direct_commits,
        'staged_proposals': staged_proposals,
        'unresolved': len(upserts),
    }
