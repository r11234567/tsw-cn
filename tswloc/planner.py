"""Work planner for TSW7 v10 (no template compression, no cross-run TM reuse by default).

Layer 3 (L3): may import only L1-L2 (`text_utils`, `kb_loader`, `rules_engine`, `storage`).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .rules_engine import RulesEngine
from .storage import RunStorage
from .text_utils import (
    HAN,
    decompose_location_track,
    decompose_service,
    infer_pak_region_context,
    infer_text_role,
    is_translatable,
    load_routes_countries_from_dict,
    text_sha16,
    try_compose_formation,
)


def _lookup_dict_term(
    text: str,
    region: str,
    pak_name: str,
    tiered_dicts: dict[str, Any] | None,
    rules: RulesEngine | None,
) -> str | None:
    if not tiered_dicts:
        return None
    l3_map = tiered_dicts.get('L3') or {}
    if pak_name in l3_map and text in l3_map[pak_name]:
        return str(l3_map[pak_name][text])
    l2_map = tiered_dicts.get('L2') or {}
    if region in l2_map and text in l2_map[region]:
        return str(l2_map[region][text])
    if rules:
        parent = rules.inherit_parent_region(region)
        if parent and parent in l2_map:
            inherited = rules.filter_inherited_dict(parent, l2_map[parent])
            if text in inherited:
                return str(inherited[text])
    l1_map = tiered_dicts.get('L1') or {}
    if text in l1_map:
        return str(l1_map[text])
    return None


def _collect_selected_sids(
    strings: dict[str, dict[str, Any]],
    dlc_tables: dict[str, dict[str, Any]],
    mod_tables: dict[str, Any],
    *,
    scope: str = 'all',
    pilot_paks: list[str] | None = None,
) -> tuple[set[str], dict[str, set[str]]]:
    pilot_low = {p.strip().lower() for p in (pilot_paks or ()) if str(p).strip()}
    selected: set[str] = set()
    sid_paks: dict[str, set[str]] = defaultdict(set)

    if scope in ('all', 'dlc'):
        for slot, tbl in dlc_tables.items():
            pak = str(tbl.get('pak') or '')
            if pilot_low and pak.lower() not in pilot_low and slot.lower() not in pilot_low:
                continue
            for entry in tbl.get('entries') or ():
                sid = entry[3] if len(entry) >= 4 else None
                if sid and sid in strings:
                    selected.add(sid)
                    sid_paks[sid].add(pak)

    if scope in ('all', 'mods'):
        for mod_name, mobj in (mod_tables.get('mods') or {}).items():
            if pilot_low and mod_name.lower() not in pilot_low:
                continue
            for _slot, rows in (mobj.get('native_tables') or {}).items():
                for entry in rows:
                    sid = entry[3] if len(entry) >= 4 else None
                    if sid and sid in strings:
                        selected.add(sid)
                        sid_paks[sid].add(mod_name)
            for row in mobj.get('core_additions') or ():
                sid = row[2] if len(row) >= 3 else None
                if sid and sid in strings:
                    selected.add(sid)
                    sid_paks[sid].add(mod_name)

    return selected, sid_paks


def build_work_plan(
    strings: dict[str, dict[str, Any]],
    dlc_tables: dict[str, dict[str, Any]],
    mod_tables: dict[str, Any],
    official_mem: dict[str, str] | None = None,
    glossary: dict[str, str] | None = None,
    *,
    storage: RunStorage,
    rules: RulesEngine | None = None,
    tiered_dicts: dict[str, Any] | None = None,
    routes: dict[str, Any] | None = None,
    scope: str = 'all',
    pilot_paks: list[str] | None = None,
    reuse_all_runs: bool = False,
    reuse_official_tm: bool = False,
    audit_force_pairs: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Compute a deterministic work plan with station decomposition and module grouping."""
    routes_countries = load_routes_countries_from_dict(routes)
    selected_sids, sid_paks = _collect_selected_sids(
        strings, dlc_tables, mod_tables, scope=scope, pilot_paks=pilot_paks
    )
    ai_tm = storage.load_ai_tm(reuse_all_runs=reuse_all_runs)
    station_tm = storage.load_station_tm(reuse_all_runs=reuse_all_runs)
    off_mem = official_mem if reuse_official_tm and official_mem else {}
    force_set = audit_force_pairs or set()

    resolved_layers: dict[str, tuple[str, str]] = {}
    layer_counts: Counter[str] = Counter()
    station_texts: dict[str, str] = {}
    station_regions: dict[str, str] = {}
    station_queue: list[str] = []
    individual_queue: list[str] = []
    item_meta: dict[str, dict[str, Any]] = {}
    module_groups: dict[str, list[str]] = defaultdict(list)

    for sid in sorted(selected_sids):
        rec = strings[sid]
        src = str(rec.get('s') or '')
        paks = sorted(sid_paks.get(sid) or rec.get('paks') or ())
        pak_name = paks[0] if paks else 'unknown'
        ns = str(rec.get('ns') or '')
        slot_tag = str(rec.get('slot') or '')
        region, ctx_domain, ctx_label = infer_pak_region_context(paks, ns, routes_countries)
        role = str(rec.get('role') or infer_text_role(src, slot_tag, ns))
        mod_name = str(rec.get('mod') or slot_tag or 'default')
        seq = rec.get('seq', 0)
        is_forced = any((pk, sid) in force_set for pk in paks)

        item_meta[sid] = {
            'sid': sid,
            'pak': pak_name,
            'paks': paks,
            'region': region,
            'ctx_domain': ctx_domain,
            'ctx_label': ctx_label,
            'role': role,
            'module': mod_name,
            'seq': seq,
            'is_audit_force': is_forced,
            'source': src,
        }

        if not is_translatable(src, is_mod=('mod' in (rec.get('scopes') or ()))):
            resolved_layers[sid] = ('literal', src)
            layer_counts['literal'] += 1
            continue

        # Check current-run AI TM first
        if sid in ai_tm and ai_tm[sid].get('zh'):
            zh_cached = str(ai_tm[sid]['zh'])
            if rules is None or not rules.check_p1(src, zh_cached, stage='translate_hard'):
                resolved_layers[sid] = ('ai_tm', zh_cached)
                layer_counts['ai_tm'] += 1
                continue

        # Exact dictionary / glossary lookup (only when not forced for retranslation or allow clean hit)
        dict_hit = _lookup_dict_term(src, region, pak_name, tiered_dicts, rules)
        if dict_hit and HAN.search(dict_hit):
            resolved_layers[sid] = ('dict_exact', dict_hit)
            layer_counts['dict_exact'] += 1
            continue

        if glossary and src in glossary and HAN.search(str(glossary[src])):
            g_zh = str(glossary[src])
            if not is_forced:
                resolved_layers[sid] = ('glossary_exact', g_zh)
                layer_counts['glossary_exact'] += 1
                continue

        # Formation rule composition when unit exists in dictionary
        l1_map = (tiered_dicts or {}).get('L1') if isinstance(tiered_dicts, dict) else None
        composed_form = try_compose_formation(src, l1_map if isinstance(l1_map, dict) else None)
        if composed_form and not is_forced:
            resolved_layers[sid] = ('formation_rule', composed_form)
            layer_counts['formation_rule'] += 1
            continue

        # Official memory (permanently disabled in v10 default)
        if off_mem and sid in off_mem and not is_forced:
            resolved_layers[sid] = ('official_mem', str(off_mem[sid]))
            layer_counts['official_mem'] += 1
            continue

        # Stage 1 station decomposition (no numeric template compression)
        svc = decompose_service(src)
        if svc:
            for atom in (svc['origin'], svc['dest']):
                sk = text_sha16(f'{region}::{atom}')
                station_texts[sk] = atom
                station_regions[sk] = region
                if sk not in station_tm and sk not in station_queue:
                    station_queue.append(sk)
            item_meta[sid]['service_parts'] = svc
            individual_queue.append(sid)
            module_groups[f'{pak_name}::{mod_name}'].append(sid)
            continue

        loc = decompose_location_track(src)
        if loc:
            sk = text_sha16(f'{region}::{loc["place"]}')
            station_texts[sk] = loc['place']
            station_regions[sk] = region
            if sk not in station_tm and sk not in station_queue:
                station_queue.append(sk)
            item_meta[sid]['track_parts'] = loc
            individual_queue.append(sid)
            module_groups[f'{pak_name}::{mod_name}'].append(sid)
            continue

        individual_queue.append(sid)
        module_groups[f'{pak_name}::{mod_name}'].append(sid)

    # Sort items inside each module group by original sequence number
    for gkey in module_groups:
        module_groups[gkey].sort(key=lambda s: (item_meta[s].get('seq') or 0, s))

    return {
        'selected_sids': selected_sids,
        'resolved_layers': resolved_layers,
        'layer_counts': dict(layer_counts),
        'station_texts': station_texts,
        'station_regions': station_regions,
        'station_queue': station_queue,
        'individual_queue': individual_queue,
        'item_meta': item_meta,
        'module_groups': dict(module_groups),
        'isolated_extra_unresolved': set(),
    }
