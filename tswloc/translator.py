"""Stage 1 (stations + assembly) & Stage 2 (context-first per-module) translator.

Layer 4 (L4): may import only L1-L3 (`kb_loader`, `text_utils`, `rules_engine`, `storage`, `dossier`, `llm_client`).
"""
from __future__ import annotations

from typing import Any

from .dossier import format_dossier_block
from .kb_loader import KnowledgeBase
from .llm_client import OpenAICompatClient, translate_with_bisect
from .rules_engine import RulesEngine
from .storage import RunStorage
from .text_utils import (
    HAN,
    assemble_location_track,
    assemble_service,
    mask_protected,
    normalize_zh_punctuation,
    restore_line_endings,
    text_sha16,
    unmask_protected,
)


def _assess_station_confidence(source: str, zh: str) -> tuple[str, str]:
    if not zh or not HAN.search(zh):
        return 'low', 'missing_han'
    if len(zh) > max(12, len(source) * 2):
        return 'low', 'length_anomaly'
    if source.strip().lower() == zh.strip().lower():
        return 'low', 'untranslated'
    return 'high', 'ok'


def run_stage1_stations(
    plan: dict[str, Any],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient,
    batch_rows: int = 20,
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Translate unique station atoms, audit confidence, and persist station cache & CSV."""
    existing = storage.load_station_tm()
    station_zh: dict[str, str] = {k: str(v['zh']) for k, v in existing.items() if v.get('zh')}
    queue: list[str] = [sk for sk in plan.get('station_queue', ()) if sk not in station_zh]
    station_texts: dict[str, str] = plan.get('station_texts') or {}
    station_regions: dict[str, str] = plan.get('station_regions') or {}
    audit_rows: list[dict[str, Any]] = []

    if queue:
        sys_prompt = kb.render_prompt('station')

        def _val(row: dict[str, Any], zh: str) -> list[str]:
            if not zh or not HAN.search(zh):
                return ['missing_han']
            hits = rules.check_hard_reject(row['src'], zh, stage='translate_hard')
            return [h.rule_id for h in hits]

        for i in range(0, len(queue), max(1, batch_rows)):
            chunk = queue[i:i + max(1, batch_rows)]
            rows = [
                {'id': sk, 'src': station_texts[sk], 'region': station_regions.get(sk, 'global')}
                for sk in chunk
            ]
            accepted, failed = translate_with_bisect(client, sys_prompt, rows, validator=_val)
            to_save: list[dict[str, Any]] = []
            for sk, zh in accepted.items():
                zh_clean = rules.normalize_post(zh.strip())
                station_zh[sk] = zh_clean
                to_save.append({'k': sk, 's': station_texts[sk], 'zh': zh_clean, 'region': station_regions.get(sk, 'global')})
            if to_save:
                storage.append_station_tm(to_save)
            for f in failed:
                storage.append_failure_event('stage1_station', str(f.get('error') or f.get('defect') or 'failed'), {'id': f.get('id')})

    for sk, src in sorted(station_texts.items()):
        zh = station_zh.get(sk, '')
        conf, reason = _assess_station_confidence(src, zh)
        audit_rows.append({
            'key': sk,
            'source': src,
            'zh': zh,
            'confidence': conf,
            'region': station_regions.get(sk, 'global'),
            'reason': reason,
        })
    storage.write_stage1_stations_review(audit_rows)
    return station_zh, audit_rows


def run_stage2_translate(
    plan: dict[str, Any],
    *,
    kb: KnowledgeBase,
    rules: RulesEngine,
    storage: RunStorage,
    client: OpenAICompatClient,
    station_zh: dict[str, str] | None = None,
    dossiers: dict[str, dict[str, Any]] | None = None,
    batch_rows: int = 40,
    max_batch_chars: int = 3800,
) -> dict[str, Any]:
    """Context-first per-module translation with rolling intra-module context reset per module/pak."""
    st_map = station_zh or {}
    dossiers_map = dossiers or {}
    resolved = dict(plan.get('resolved_layers') or {})
    item_meta: dict[str, dict[str, Any]] = plan.get('item_meta') or {}
    module_groups: dict[str, list[str]] = plan.get('module_groups') or {}

    translated_count = 0
    failed_items: list[dict[str, Any]] = []
    assembled_count = 0

    for gkey in sorted(module_groups.keys()):
        sids = [s for s in module_groups[gkey] if s not in resolved]
        if not sids:
            continue

        # Assemble deterministic service/track strings from Stage 1 stations first
        pending_llm: list[str] = []
        assembled_to_save: list[dict[str, Any]] = []
        for sid in sids:
            meta = item_meta[sid]
            src = meta['source']
            svc = meta.get('service_parts')
            loc = meta.get('track_parts')
            if svc:
                ok = text_sha16(f'{meta["region"]}::{svc["origin"]}')
                dk = text_sha16(f'{meta["region"]}::{svc["dest"]}')
                if ok in st_map and dk in st_map:
                    zh = rules.normalize_post(assemble_service(svc, st_map[ok], st_map[dk]), meta['pak'])
                    if not rules.check_p1(src, zh, stage='translate_hard'):
                        resolved[sid] = ('station_assembled', zh)
                        assembled_to_save.append({'k': sid, 's': src, 'zh': zh, 'layer': 'station_assembled', 'pak': meta['pak']})
                        assembled_count += 1
                        continue
            elif loc:
                pk = text_sha16(f'{meta["region"]}::{loc["place"]}')
                if pk in st_map:
                    zh = rules.normalize_post(assemble_location_track(loc, st_map[pk]), meta['pak'])
                    if not rules.check_p1(src, zh, stage='translate_hard'):
                        resolved[sid] = ('station_assembled', zh)
                        assembled_to_save.append({'k': sid, 's': src, 'zh': zh, 'layer': 'station_assembled', 'pak': meta['pak']})
                        assembled_count += 1
                        continue
            pending_llm.append(sid)

        if assembled_to_save:
            storage.append_ai_tm(assembled_to_save)
        if not pending_llm:
            continue

        # Sub-group within module by role so each batch receives its dedicated kb/prompts/roles/<role>.md
        by_role: dict[str, list[str]] = {}
        for sid in pending_llm:
            by_role.setdefault(item_meta[sid]['role'], []).append(sid)

        for role, role_sids in by_role.items():
            pak_name = item_meta[role_sids[0]]['pak']
            dossier_block = format_dossier_block(dossiers_map.get(pak_name))
            sys_prompt = kb.render_role_system_prompt(role, dossier_block=dossier_block)

            # Build size-bounded batches
            batches: list[list[str]] = []
            cur: list[str] = []
            cur_chars = 0
            for sid in role_sids:
                s_len = len(item_meta[sid]['source'])
                if cur and (len(cur) >= batch_rows or cur_chars + s_len > max_batch_chars):
                    batches.append(cur)
                    cur = []
                    cur_chars = 0
                cur.append(sid)
                cur_chars += s_len
            if cur:
                batches.append(cur)

            for batch_sids in batches:
                token_maps: dict[str, list[str]] = {}
                rows: list[dict[str, Any]] = []
                for sid in batch_sids:
                    src = item_meta[sid]['source']
                    masked, toks = mask_protected(src)
                    token_maps[sid] = toks
                    rows.append({'id': sid, 'src': masked, 'pak': pak_name})

                def _validate(row: dict[str, Any], raw_zh: str) -> list[str]:
                    sid = str(row['id'])
                    src = item_meta[sid]['source']
                    zh = unmask_protected(raw_zh, token_maps.get(sid, []))
                    zh = restore_line_endings(src, normalize_zh_punctuation(src, zh))
                    zh = rules.normalize_post(zh, pak_name)
                    if not zh or not zh.strip():
                        return ['empty']
                    if not HAN.search(zh) and len(src.strip()) >= 6:
                        return ['missing_han']
                    hits = rules.check_hard_reject(src, zh, stage='translate_hard')
                    return [h.rule_id for h in hits]

                accepted, failed = translate_with_bisect(client, sys_prompt, rows, validator=_validate)
                to_save: list[dict[str, Any]] = []
                for sid, raw_zh in accepted.items():
                    src = item_meta[sid]['source']
                    zh = unmask_protected(raw_zh, token_maps.get(sid, []))
                    zh = restore_line_endings(src, normalize_zh_punctuation(src, zh))
                    zh = rules.normalize_post(zh, pak_name)
                    resolved[sid] = ('ai_llm', zh)
                    to_save.append({
                        'k': sid,
                        's': src,
                        'zh': zh,
                        'layer': 'ai_llm',
                        'pak': pak_name,
                        'role': role,
                        'mod': item_meta[sid]['module'],
                    })
                    translated_count += 1
                if to_save:
                    storage.append_ai_tm(to_save)
                for f in failed:
                    failed_items.append(f)
                    storage.append_failure_event('stage2_translate', str(f.get('error') or f.get('defect') or 'failed'), {'id': f.get('id'), 'pak': pak_name})

    plan['resolved_layers'] = resolved
    return {
        'translated': translated_count,
        'assembled': assembled_count,
        'failed': failed_items,
    }
