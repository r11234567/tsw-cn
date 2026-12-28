"""Unified work planner for TSW7 v10 (overrides, key_edits, cab_ui isolation, canary/pilot/exclude, stations).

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
    is_polysemous_ctx_term,
    is_translatable,
    load_routes_countries_from_dict,
    needs_context_isolated_tm,
    text_sha16,
    try_compose_formation,
)


def _lookup_dict_map(
    region: str,
    pak_name: str,
    tiered_dicts: dict[str, Any] | None,
    rules: RulesEngine | None,
) -> dict[str, str]:
    merged: dict[str, str] = {}
    if not tiered_dicts:
        return merged
    l1 = tiered_dicts.get('L1') or {}
    if isinstance(l1, dict):
        merged.update({str(k): str(v) for k, v in l1.items() if k and v})
    l2_all = tiered_dicts.get('L2') or {}
    if isinstance(l2_all, dict):
        if rules:
            parent = rules.inherit_parent_region(region)
            if parent and isinstance(l2_all.get(parent), dict):
                merged.update(rules.filter_inherited_dict(parent, l2_all[parent]))
        if isinstance(l2_all.get(region), dict):
            merged.update({str(k): str(v) for k, v in l2_all[region].items() if k and v})
    l3_all = tiered_dicts.get('L3') or {}
    if isinstance(l3_all, dict) and isinstance(l3_all.get(pak_name), dict):
        merged.update({str(k): str(v) for k, v in l3_all[pak_name].items() if k and v})
    return merged


def _lookup_curated(
    source: str,
    region: str,
    pak_name: str,
    curated: dict[str, Any] | None,
) -> str | None:
    if not curated or not isinstance(curated, dict):
        return None
    if source in curated and isinstance(curated[source], str):
        return curated[source]
    scoped = curated.get('by_pak', {}).get(pak_name) if isinstance(curated.get('by_pak'), dict) else None
    if isinstance(scoped, dict) and source in scoped:
        return str(scoped[source])
    reg_map = curated.get('by_region', {}).get(region) if isinstance(curated.get('by_region'), dict) else None
    if isinstance(reg_map, dict) and source in reg_map:
        return str(reg_map[source])
    return None


def _matches_pak_filter(pak_name: str, slot: str, target_set: set[str]) -> bool:
    if not target_set:
        return False
    pn = (pak_name or '').lower()
    pn_short = pn.removeprefix('ts2prototype-windowsnoeditor-')
    sl = (slot or '').lower()
    return pn in target_set or pn_short in target_set or (sl and sl in target_set)


def _collect_selected_sids(
    strings: dict[str, dict[str, Any]],
    dlc_tables: dict[str, dict[str, Any]],
    mod_tables: dict[str, Any],
    *,
    scope: str = 'all',
    canary_paks: list[str] | None = None,
    pilot_paks: list[str] | None = None,
    exclude_dlc_paks: list[str] | None = None,
    exclude_mod_paks: list[str] | None = None,
) -> tuple[set[str], dict[str, set[str]], dict[tuple[str, str], dict[str, Any]]]:
    effective_filter = canary_paks if canary_paks else pilot_paks
    allow_set = {p.strip().lower() for p in (effective_filter or ()) if str(p).strip()}
    excl_dlc = {p.strip().lower() for p in (exclude_dlc_paks or ()) if str(p).strip()}
    excl_mod = {p.strip().lower() for p in (exclude_mod_paks or ()) if str(p).strip()}

    selected: set[str] = set()
    sid_paks: dict[str, set[str]] = defaultdict(set)
    key_edits: dict[tuple[str, str], dict[str, Any]] = {}

    if scope in ('all', 'dlc'):
        for slot, tbl in dlc_tables.items():
            pak = str(tbl.get('pak') or '')
            if _matches_pak_filter(pak, slot, excl_dlc):
                continue
            if allow_set and not _matches_pak_filter(pak, slot, allow_set):
                continue
            if isinstance(tbl.get('key_edits'), dict):
                for key, val in tbl['key_edits'].items():
                    key_edits[(slot, key)] = {'pak': pak, 'edit': val}
            for entry in tbl.get('entries') or ():
                sid = entry[3] if len(entry) >= 4 else None
                if sid and sid in strings:
                    selected.add(sid)
                    sid_paks[sid].add(pak)

    if scope in ('all', 'mods'):
        for mod_name, mobj in (mod_tables.get('mods') or {}).items():
            if _matches_pak_filter(mod_name, '', excl_mod):
                continue
            if allow_set and not _matches_pak_filter(mod_name, '', allow_set):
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

    return selected, sid_paks, key_edits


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
    curated_overrides: dict[str, Any] | None = None,
    term_overrides: dict[str, str] | None = None,
    routes: dict[str, Any] | None = None,
    scope: str = 'all',
    canary_paks: list[str] | None = None,
    pilot_paks: list[str] | None = None,
    exclude_dlc_paks: list[str] | None = None,
    exclude_mod_paks: list[str] | None = None,
    force_retranslate_paks: list[str] | None = None,
    reuse_all_runs: bool = False,
    reuse_official_tm: bool = False,
    use_glossary_exact: bool = True,
    audit_force_pairs: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Compute a deterministic work plan with overrides, cab_ui scoping, station decomposition, and module grouping."""
    routes_countries = load_routes_countries_from_dict(routes)
    selected_sids, sid_paks, key_edits = _collect_selected_sids(
        strings,
        dlc_tables,
        mod_tables,
        scope=scope,
        canary_paks=canary_paks,
        pilot_paks=pilot_paks,
        exclude_dlc_paks=exclude_dlc_paks,
        exclude_mod_paks=exclude_mod_paks,
    )
    ai_tm = storage.load_ai_tm(reuse_all_runs=reuse_all_runs)
    station_tm = storage.load_station_tm(reuse_all_runs=reuse_all_runs)
    manual_map = storage.load_manual_overrides()
    extra_overrides = dict(term_overrides or {})
    off_mem = official_mem if reuse_official_tm and official_mem else {}
    force_set = audit_force_pairs or set()
    force_paks_low = {str(p).strip().lower() for p in (force_retranslate_paks or ()) if str(p).strip()}
    force_all = 'all' in force_paks_low

    resolved_layers: dict[str, tuple[str, str]] = {}
    resolved_scoped: dict[tuple[str, str], str] = {}
    layer_counts: Counter[str] = Counter()
    station_texts: dict[str, str] = {}
    station_regions: dict[str, str] = {}
    station_queue: list[str] = []
    individual_queue: list[str] = []
    item_meta: dict[str, dict[str, Any]] = {}
    module_groups: dict[str, list[str]] = defaultdict(list)
    dict_cache: dict[tuple[str, str], dict[str, str]] = {}

    def match_terms_for(source: str, region: str, pak_name: str) -> dict[str, str]:
        dkey = (region, pak_name)
        if dkey not in dict_cache:
            dict_cache[dkey] = _lookup_dict_map(region, pak_name, tiered_dicts, rules)
        dmap = dict_cache[dkey]
        src_low = source.lower()
        hits: dict[str, str] = {}
        for k, v in dmap.items():
            if len(k) >= 3 and k.lower() in src_low:
                if rules and k.lower() in rules.prompt_stopwords:
                    continue
                hits[k] = v
        return hits

    source_bytes = 0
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
        is_forced = force_all or any((pk, sid) in force_set or pk.lower() in force_paks_low for pk in paks)
        isolate_tm = role == 'cab_ui' or needs_context_isolated_tm(src) or (is_polysemous_ctx_term(src) and len(src.split()) <= 2)
        tm_key = f'{pak_name}::{sid}' if isolate_tm else sid

        item_meta[sid] = {
            'sid': sid,
            'tm_key': tm_key,
            'isolate_tm': isolate_tm,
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

        # 1. Manual overrides (CSV / CLI term_overrides) always win
        if src in extra_overrides:
            zh_val = str(extra_overrides[src])
            resolved_layers[sid] = ('manual_override', zh_val)
            resolved_scoped[(pak_name, sid)] = zh_val
            layer_counts['manual_override'] += 1
            continue
        if src in manual_map:
            zh_val = manual_map[src]
            resolved_layers[sid] = ('manual_override', zh_val)
            resolved_scoped[(pak_name, sid)] = zh_val
            layer_counts['manual_override'] += 1
            continue

        # 2. Curated overrides
        cur_hit = _lookup_curated(src, region, pak_name, curated_overrides)
        if cur_hit and HAN.search(cur_hit):
            resolved_layers[sid] = ('curated_override', cur_hit)
            resolved_scoped[(pak_name, sid)] = cur_hit
            layer_counts['curated_override'] += 1
            continue

        # 3. Current-run AI TM (scoped key first, global fallback only when not isolated)
        tm_rec = ai_tm.get(tm_key) or (None if isolate_tm else ai_tm.get(sid))
        if tm_rec and tm_rec.get('zh'):
            zh_cached = str(tm_rec['zh'])
            if rules is None or not rules.check_p1(src, zh_cached, stage='translate_hard'):
                resolved_layers[sid] = ('ai_tm', zh_cached)
                resolved_scoped[(pak_name, sid)] = zh_cached
                layer_counts['ai_tm'] += 1
                continue

        # 4. Exact tiered dictionary lookup
        dkey = (region, pak_name)
        if dkey not in dict_cache:
            dict_cache[dkey] = _lookup_dict_map(region, pak_name, tiered_dicts, rules)
        dict_hit = dict_cache[dkey].get(src)
        if dict_hit and HAN.search(dict_hit):
            resolved_layers[sid] = ('dict_exact', dict_hit)
            resolved_scoped[(pak_name, sid)] = dict_hit
            layer_counts['dict_exact'] += 1
            continue

        # 5. Glossary exact match (respects use_glossary_exact)
        if use_glossary_exact and glossary and src in glossary and HAN.search(str(glossary[src])) and not is_forced:
            g_zh = str(glossary[src])
            resolved_layers[sid] = ('glossary_exact', g_zh)
            resolved_scoped[(pak_name, sid)] = g_zh
            layer_counts['glossary_exact'] += 1
            continue

        # 6. Formation rule composition
        composed_form = try_compose_formation(src, dict_cache[dkey])
        if composed_form and not is_forced:
            resolved_layers[sid] = ('formation_composed', composed_form)
            resolved_scoped[(pak_name, sid)] = composed_form
            layer_counts['formation_composed'] += 1
            continue

        # 7. Official memory (permanently disabled by default in v10)
        if off_mem and sid in off_mem and not is_forced:
            o_zh = str(off_mem[sid])
            resolved_layers[sid] = ('official_mem', o_zh)
            resolved_scoped[(pak_name, sid)] = o_zh
            layer_counts['official_mem'] += 1
            continue

        # 8. Pending LLM queue (Stage 1 station decomposition without numeric template compression)
        source_bytes += len(src.encode('utf-8'))
        svc = decompose_service(src)
        if svc:
            for atom in (svc['origin'], svc['destination']):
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
            for pl in loc.get('places', ()):
                sk = text_sha16(f'{region}::{pl}')
                station_texts[sk] = pl
                station_regions[sk] = region
                if sk not in station_tm and sk not in station_queue:
                    station_queue.append(sk)
            item_meta[sid]['track_parts'] = loc
            individual_queue.append(sid)
            module_groups[f'{pak_name}::{mod_name}'].append(sid)
            continue

        individual_queue.append(sid)
        module_groups[f'{pak_name}::{mod_name}'].append(sid)

    for gkey in module_groups:
        module_groups[gkey].sort(key=lambda s: (item_meta[s].get('seq') or 0, s))

    source_bytes += sum(len(station_texts[k].encode('utf-8')) for k in station_queue)

    return {
        'selected_sids': selected_sids,
        'resolved_layers': resolved_layers,
        'resolved_scoped': resolved_scoped,
        'layer_counts': dict(layer_counts),
        'key_edits': key_edits,
        'manual_map': manual_map,
        'station_texts': station_texts,
        'station_regions': station_regions,
        'station_queue': station_queue,
        'individual_queue': individual_queue,
        'item_meta': item_meta,
        'module_groups': dict(module_groups),
        'source_bytes': source_bytes,
        'match_terms_for': match_terms_for,
        'isolated_extra_unresolved': set(),
    }
