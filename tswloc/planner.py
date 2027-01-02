"""Unified work planner for TSW7 v10 (overrides, key_edits, cab_ui isolation, canary/pilot/exclude, stations).

Layer 3 (L3): may import only L1-L2 (`text_utils`, `kb_loader`, `rules_engine`, `storage`).
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from typing import Any

from .rules_engine import RulesEngine
from .storage import RunStorage
from .text_utils import (
    HAN,
    assess_station_confidence,
    compile_term_matcher,
    decompose_location_track,
    decompose_service,
    infer_pak_region_context,
    infer_text_role,
    is_ambiguous_short_control,
    is_polysemous_ctx_term,
    is_translatable,
    is_valid_translation,
    load_routes_countries_from_dict,
    match_compiled_term_spans,
    needs_context_isolated_tm,
    nearby_sources,
    restore_edge_tabs,
    text_sha16,
    try_compose_formation,
)


def _lookup_dict_map_tiered(
    region: str,
    pak_name: str,
    tiered_dicts: dict[str, Any] | None,
    rules: RulesEngine | None,
) -> tuple[dict[str, str], list[tuple[str, str, int]], dict[str, str]]:
    merged: dict[str, str] = {}
    tiered_entries: list[tuple[str, str, int]] = []
    l3_map: dict[str, str] = {}
    if not tiered_dicts:
        return merged, tiered_entries, l3_map
    l1 = tiered_dicts.get('L1') or {}
    if isinstance(l1, dict):
        for k, v in l1.items():
            if k and v:
                ks, vs = str(k), str(v)
                merged[ks] = vs
                tiered_entries.append((ks, vs, 1))
    l2_all = tiered_dicts.get('L2') or {}
    if isinstance(l2_all, dict):
        if rules:
            parent = rules.inherit_parent_region(region)
            if parent and isinstance(l2_all.get(parent), dict):
                for k, v in rules.filter_inherited_dict(parent, l2_all[parent]).items():
                    if k and v:
                        ks, vs = str(k), str(v)
                        merged[ks] = vs
                        tiered_entries.append((ks, vs, 2))
        if isinstance(l2_all.get(region), dict):
            for k, v in l2_all[region].items():
                if k and v:
                    ks, vs = str(k), str(v)
                    merged[ks] = vs
                    tiered_entries.append((ks, vs, 2))
    l3_all = tiered_dicts.get('L3') or {}
    if isinstance(l3_all, dict) and isinstance(l3_all.get(pak_name), dict):
        for k, v in l3_all[pak_name].items():
            if k and v:
                ks, vs = str(k), str(v)
                merged[ks] = vs
                l3_map[ks] = vs
                tiered_entries.append((ks, vs, 3))
    # Deduplicate tiered_entries keeping the highest tier value per exact key
    dedup: dict[str, tuple[str, int]] = {}
    for k, v, t in tiered_entries:
        dedup[k] = (v, t)
    return merged, [(k, v, t) for k, (v, t) in dedup.items()], l3_map


def _lookup_dict_map(
    region: str,
    pak_name: str,
    tiered_dicts: dict[str, Any] | None,
    rules: RulesEngine | None,
) -> dict[str, str]:
    return _lookup_dict_map_tiered(region, pak_name, tiered_dicts, rules)[0]


def _lookup_curated(
    source: str,
    region: str,
    pak_name: str,
    curated: dict[str, Any] | None,
    *,
    tiered_dicts: dict[str, Any] | None = None,
    rules: RulesEngine | None = None,
    allow_global: bool = True,
) -> tuple[str | None, str]:
    """Return (zh_or_None, scope_kind) with scoped precedence: by_pak > by_region > flat-scoped > L1-global."""
    if not curated or not isinstance(curated, dict):
        return None, ''
    by_pak = curated.get('by_pak')
    if isinstance(by_pak, dict) and isinstance(by_pak.get(pak_name), dict) and source in by_pak[pak_name]:
        return str(by_pak[pak_name][source]), 'by_pak'
    by_region = curated.get('by_region')
    if isinstance(by_region, dict) and isinstance(by_region.get(region), dict) and source in by_region[region]:
        return str(by_region[region][source]), 'by_region'
    if source in curated and isinstance(curated[source], str):
        val = curated[source]
        # Scope flat curated_overrides entries against tiered_dicts so regional entries cannot leak cross-region.
        if tiered_dicts:
            l1 = tiered_dicts.get('L1') or {}
            l2_all = tiered_dicts.get('L2') or {}
            l3_all = tiered_dicts.get('L3') or {}
            in_l1 = source in l1
            in_l3 = isinstance(l3_all.get(pak_name), dict) and source in l3_all[pak_name]
            in_l2_self = isinstance(l2_all.get(region), dict) and source in l2_all[region]
            in_l2_parent = False
            if rules:
                parent = rules.inherit_parent_region(region)
                if parent and isinstance(l2_all.get(parent), dict):
                    in_l2_parent = source in rules.filter_inherited_dict(parent, l2_all[parent])
            if in_l3:
                return val, 'flat_l3'
            if in_l2_self or in_l2_parent:
                return val, 'flat_l2'
            if in_l1:
                return (val, 'flat_l1') if allow_global else (None, '')
            # Exists in some OTHER region/pak L2 or L3 -> block cross-region leak!
            in_other = any(
                isinstance(mp, dict) and source in mp
                for mp in (*l2_all.values(), *l3_all.values())
            )
            if in_other:
                return None, ''
        return (val, 'global') if allow_global else (None, '')
    return None, ''


def _station_region_matches(atom: str, region: str, station_countries: dict[str, str]) -> bool:
    raw = str(station_countries.get(atom) or '').strip().lower()
    if not raw:
        return False
    norm = 'de_at' if raw in ('de', 'at', 'de_at') else raw
    if norm == region:
        return True
    # Allow explicit cross-border stations between DE/AT and CH (e.g. Lindau Hbf, St. Margrethen).
    if {norm, region} == {'de_at', 'ch'}:
        return True
    return False


def _lookup_verified_station(
    atom: str,
    region: str,
    pak_name: str,
    tiered_dicts: dict[str, Any] | None,
    curated_overrides: dict[str, Any] | None,
    rules: RulesEngine | None,
) -> str | None:
    if not atom or not tiered_dicts:
        return None
    l3_all = tiered_dicts.get('L3') or {}
    if isinstance(l3_all.get(pak_name), dict) and atom in l3_all[pak_name]:
        zh = str(l3_all[pak_name][atom]).strip()
        if zh and HAN.search(zh):
            return zh
    cur_zh, cur_scope = _lookup_curated(
        atom, region, pak_name, curated_overrides,
        tiered_dicts=tiered_dicts, rules=rules, allow_global=False,
    )
    if cur_zh and cur_scope in ('by_pak', 'by_region', 'flat_l3', 'flat_l2') and HAN.search(cur_zh):
        return cur_zh.strip()
    l2_all = tiered_dicts.get('L2') or {}
    if isinstance(l2_all.get(region), dict) and atom in l2_all[region]:
        zh = str(l2_all[region][atom]).strip()
        if zh and HAN.search(zh):
            return zh
    if rules:
        parent = rules.inherit_parent_region(region)
        if parent and isinstance(l2_all.get(parent), dict):
            filt = rules.filter_inherited_dict(parent, l2_all[parent])
            if atom in filt:
                zh = str(filt[atom]).strip()
                if zh and HAN.search(zh):
                    return zh
    stations = tiered_dicts.get('stations') or {}
    st_countries = tiered_dicts.get('station_countries') or {}
    if isinstance(stations, dict) and atom in stations and _station_region_matches(atom, region, st_countries):
        zh = str(stations[atom]).strip()
        if zh and HAN.search(zh):
            return zh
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


def _rail_hints(storage, references):
    """Keep reviewed regional meanings separate from locked translations."""
    hints = {}
    conflicts = set()
    for region, terms in references.items():
        for term, entry in terms.items():
            hints[region, term.casefold()] = (term, entry['meaning'])
    overrides = storage.lib_dir / 'reviewed_terms.csv'
    if overrides.is_file():
        with overrides.open(encoding='utf-8-sig', newline='') as stream:
            for row in csv.DictReader(stream):
                term, meaning = (str(row.get(k) or '').strip() for k in ('term', 'zh'))
                if (row.get('approved') != 'yes' or not str(row.get('url') or '').startswith('https://')
                        or not term or len(term) > 80 or not HAN.search(meaning) or len(meaning) > 80):
                    continue
                key = (row.get('region'), term.casefold())
                if key in hints and hints[key][1] != meaning:
                    conflicts.add(key)
                hints[key] = term, meaning
    by_region = defaultdict(list)
    for key, (term, meaning) in hints.items():
        if key not in conflicts:
            by_region[key[0]].append((re.compile(r'(?<!\w)' + re.escape(term) + r'(?!\w)', re.I), meaning))
    return by_region


def _occurrence_index(dlc_tables, mod_tables, selected, strings, stopwords):
    """Recover local grouping/order even from older, SID-deduplicated ZIPs."""
    index = defaultdict(dict)

    def add(pak, slot, entries, modules, *, is_mod=False):
        stem = PurePosixPath(slot.replace('\\', '/')).stem

        def source_at(pos):
            row = entries[pos]
            if len(row) < 4:
                return ''
            # Never pass a fixed Chinese translation off as source evidence.
            if row[3] is None:
                return row[4] if len(row) > 4 else ''
            return strings.get(row[3], {}).get('s', '')

        for pos, row in enumerate(entries):
            if len(row) < 4 or row[3] not in selected:
                continue
            key, sid = row[0], row[3]
            slots = index[pak, sid]
            if stem in slots:
                # Repeated controls in one file can have unrelated neighbors.
                slots[stem].pop('neighbors', None)
            else:
                slots[stem] = {'seq': pos, 'modules': {}}
                rec = strings.get(sid, {})
                if not rec.get('slot_ctx') and is_ambiguous_short_control(rec.get('s', ''), stopwords):
                    slots[stem]['neighbors'] = nearby_sources(
                        rec['s'], pos, len(entries), source_at, is_mod=is_mod)
            here = slots[stem]
            info = modules.get(key)
            if info and len(info) >= 2 and info[0]:
                here['modules'].setdefault(info[0], info[1])

    for slot, table in dlc_tables.items():
        add(table.get('pak', ''), slot, table.get('entries', ()), table.get('key_modules') or {})
    for pak, obj in (mod_tables.get('mods') or {}).items():
        for slot, rows in (obj.get('native_tables') or {}).items():
            add(pak, slot, rows, {}, is_mod=True)
    return index


def valid_station(source: str, record: dict, rules: RulesEngine | None) -> bool:
    """Use identical admission criteria for checkpoints, imports and new stations."""
    zh = record.get('zh')
    if (not source or record.get('s') != source or not isinstance(zh, str)
            or not HAN.search(zh) or not is_valid_translation(source, zh)):
        return False
    return not rules or not (
        rules.hard_rejection_reasons(source, zh, mode='station')
        or rules.fixed_review_tags(source, zh)
        or rules.check_p1(source, zh, stage='translate_hard')
        or rules.check_p1(source, zh, stage='pack_gate')
    )


def station_provenance(meta: dict) -> dict:
    if 'station_dependencies' not in meta:
        return {}
    return {key: meta[key] for key in ('station_keys', 'station_dependencies', 'station_draft', 'station_fallback')
            if key in meta}


def require_station_review(meta: dict, required: dict) -> None:
    """A provisional endpoint or a superseded editorial draft needs a fresh verdict."""
    stem, sid = meta.get('slot_stem'), meta['sid']
    keys = []
    for pak in meta.get('paks') or [meta['pak']]:
        key = f'{pak}@{stem}::{sid}' if stem else f'{pak}::{sid}'
        keys.append(key)
        required[key] = {'pak': pak, 'slot_stem': stem or '', 'sid': sid, 'source': meta['source'],
                         'wid': meta['wid'], 'tm_key': meta['tm_key']}
    meta.update(is_audit_force=True, mandatory_keys=keys)


def station_fallback_issues(meta: dict, zh: str) -> list[str]:
    """Apply the same constraints to provisional rows at generation, resume and release."""
    if not meta.get('station_fallback'):
        return []
    issues = []
    if any(name and name not in zh for name in meta['station_dependencies'].values()):
        issues.append('known_station_missing')
    service = meta.get('service_parts') or decompose_service(meta['source'])
    if service and service['prefix'].strip() not in zh:
        issues.append('service_prefix_missing')
    return issues


def tm_provenance(meta: dict, match_terms_for) -> dict:
    """Bind imports to local translation evidence, independent of ZIP layout and unrelated terms."""
    context = model_context(meta, match_terms_for)
    identity = [meta.get('region'), meta.get('slot_stem'), meta.get('isolation_scope'), meta.get('is_audit_force'),
                meta.get('context_ambiguous'), context]
    return {**station_provenance(meta), 'role': meta.get('role'), 'mod': meta.get('module'),
            'context_hash': text_sha16(json.dumps(identity, sort_keys=True, ensure_ascii=False))}


def _compatible_import(record: dict, meta: dict, match_terms_for) -> bool:
    if record.get('pak') != meta['pak'] or meta['is_audit_force'] or meta.get('stations'):
        return False
    if record.get('context_hash'):
        return record['context_hash'] == tm_provenance(meta, match_terms_for)['context_hash']
    # Pre-fingerprint checkpoints only recorded module and role for model output.
    # Do not infer missing context for isolated controls, audited text or edits.
    return (record.get('layer') == 'ai_llm' and record.get('role') == meta['role']
            and record.get('mod') == meta['module'] and not meta['isolate_tm']
            and not meta['context_ambiguous'] and not meta['references']
            and not match_terms_for(meta['source'], meta['region'], meta['pak']))


def model_context(meta: dict[str, Any], match_terms_for=None) -> dict[str, Any]:
    """Keep preview, translation and editorial passes on the same scoped evidence."""
    pak, region = meta['pak'], meta.get('region', '')
    context = {
        **meta.get('references', {}),
        'pak': pak, 'ctx': meta.get('ctx_label') or ' | '.join(filter(None, (region, pak))),
        'role': meta.get('role', 'general'),
    }
    if callable(match_terms_for):
        terms = match_terms_for(meta['source'], region, pak)
        if terms:
            context['terms'] = terms
    if meta.get('station_dependencies'):
        context['station_terms'] = {atom: meta['station_dependencies'][key]
                                    for atom, key in meta['station_keys'].items() if meta['station_dependencies'][key]}
    if meta.get('station_fallback'):
        context['region'] = region
        context['unresolved_stations'] = [name for name, key in meta['station_keys'].items()
                                          if not meta['station_dependencies'][key]]
    if meta.get('station_draft'):
        context['station_draft'] = meta['station_draft']
    if meta.get('module') and meta['module'] != 'default':
        context['module'] = meta['module']
    return context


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
    audit_force_meta: dict[str, dict[str, str]] | None = None,
    rail_references: dict | None = None,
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
    # Work identity is a property of the complete input, not the current pilot.
    all_owners = sid_paks
    if scope != 'all' or canary_paks or pilot_paks or exclude_dlc_paks or exclude_mod_paks:
        _, all_owners, _ = _collect_selected_sids(strings, dlc_tables, mod_tables, scope='all')
    ai_tm, station_tm = storage.load_tm_candidates(reuse_all_runs=reuse_all_runs)
    pending_edits = storage.pending_arbitrations()
    # Recompute dictionary locks from the current input. A saved lock is
    # not an independent human/model translation and might now be out of scope.
    station_tm = {k: v for k, v in station_tm.items() if v.get('source') != 'locked_dict'}
    manual_map = storage.load_manual_overrides()
    rail_hints = _rail_hints(storage, rail_references or {})
    extra_overrides = dict(term_overrides or {})
    off_mem = official_mem if reuse_official_tm and official_mem else {}
    force_set = audit_force_pairs or set()
    audit_hints = {}
    if isinstance(audit_force_meta, dict):
        for pk, sid in force_set:
            info = audit_force_meta.get(f'{pk}::{sid}')
            if isinstance(info, dict):
                hint = {k: info[k].strip()[:256] for k in ('reason', 'prev_bad')
                        if isinstance(info.get(k), str) and info[k].strip()}
                if hint:
                    audit_hints[pk, sid] = hint
    force_paks_low = {str(p).strip().lower() for p in (force_retranslate_paks or ()) if str(p).strip()}
    force_all = 'all' in force_paks_low

    resolved_layers: dict[str, tuple[str, str]] = {}
    resolved_scoped: dict[tuple[str, str], str] = {}
    resolved_slot_scoped: dict[tuple[str, str, str], str] = {}
    layer_counts: Counter[str] = Counter()
    cache_hits = {'resumed': 0, 'reused': 0}
    reused = {}
    reused_stations = {}
    locked_stations: dict[str, str] = {}
    checked_stations: set[str] = set()
    station_texts: dict[str, str] = {}
    station_regions: dict[str, str] = {}
    station_queue: list[str] = []
    station_paks: dict[str, str] = {}
    station_owners: dict[str, set[str]] = defaultdict(set)
    package_terms: dict[str, set[str]] = defaultdict(set)
    for layer in ((tiered_dicts or {}).get('L3'), (curated_overrides or {}).get('by_pak')):
        for pk, mapping in (layer or {}).items():
            if isinstance(mapping, dict):
                package_terms[pk].update(mapping)
    scoped_atoms = {term for terms in package_terms.values() for term in terms}

    def _station_key(atom: str, reg: str, pk: str, forced: bool) -> str:
        # A pre-fix region-only key for a package-specific name may already
        # contain a different package's lock. Never reuse it, even for a miss.
        if forced or atom in scoped_atoms:
            owner = pk if atom in package_terms.get(pk, ()) else ''
            namespace = 'audit' if forced else 'scoped'
            return text_sha16(f'{namespace}::{reg}::{owner}::{atom}')
        return text_sha16(f'{reg}::{atom}')

    individual_queue: list[str] = []
    item_meta: dict[str, dict[str, Any]] = {}
    module_groups: dict[str, list[str]] = defaultdict(list)
    dict_cache: dict[tuple[str, str], dict[str, str]] = {}
    l3_cache: dict[tuple[str, str], dict[str, str]] = {}
    matcher_cache: dict[tuple[str, str], list] = {}
    isolated_sids: set[str] = set()
    required_mandatory: dict[str, dict[str, str]] = {}
    stopwords = rules.prompt_stopwords if rules else None

    def _ensure_dict_cache(region: str, pak_name: str) -> None:
        dkey = (region, pak_name)
        if dkey not in dict_cache:
            dmap, tiered_entries, l3_map = _lookup_dict_map_tiered(region, pak_name, tiered_dicts, rules)
            dict_cache[dkey] = dmap
            l3_cache[dkey] = l3_map
            matcher_cache[dkey] = compile_term_matcher(tiered_entries, stopwords=stopwords)

    def match_terms_for(source: str, region: str, pak_name: str) -> dict[str, str]:
        _ensure_dict_cache(region, pak_name)
        spans = match_compiled_term_spans(source, matcher_cache[(region, pak_name)])
        return {sp.term: sp.zh for sp in spans}

    def _is_valid_dict_value(source: str, val: str) -> bool:
        if not val:
            return False
        if HAN.search(val):
            return True
        return bool(rules and rules.is_valid_non_han_override(source, val))

    occurrences = _occurrence_index(dlc_tables, mod_tables, selected_sids, strings, stopwords)
    source_bytes = 0
    for sid in sorted(selected_sids):
        rec = strings[sid]
        src = str(rec.get('s') or '')
        paks = sorted(sid_paks.get(sid) or rec.get('paks') or ()) or ['unknown']
        ns = str(rec.get('ns') or '')
        slot_tag = str(rec.get('slot') or '')
        role = str(rec.get('role') or infer_text_role(src, slot_tag, ns))
        # Older snapshots classified some safety instructions as narrative.
        if role == 'lore' and infer_text_role(src, slot_tag, ns) == 'objective':
            role = 'objective'
        mod_name = str(rec.get('mod') or slot_tag or 'default')
        seq = rec.get('seq', 0)
        is_ambig_short = is_ambiguous_short_control(src, stopwords)
        isolate_pak = role == 'cab_ui' or is_ambig_short or needs_context_isolated_tm(src) or (is_polysemous_ctx_term(src) and len(src.split()) <= 2)
        slot_ctx_all = rec.get('slot_ctx') if isinstance(rec.get('slot_ctx'), dict) else {}
        owners = all_owners.get(sid) or set(paks)
        by_pak = defaultdict(dict)
        for key, data in slot_ctx_all.items():
            if isinstance(data, dict) and '::' in key:
                pk, stem = key.split('::', 1)
                by_pak[pk][stem] = data
        if len({v.get('de') for slots in by_pak.values() for v in slots.values() if v.get('de')}) > 1:
            isolate_pak = True
        if len({v.get('role') for slots in by_pak.values() for v in slots.values() if v.get('role')}) > 1:
            isolate_pak = True
        vehicles = {mod for pk in owners for occ in occurrences.get((pk, sid), {}).values()
                    for mod in occ['modules'] if mod.startswith('Vehicle:')}
        if len(vehicles) > 1 and not isolate_pak:
            isolate_pak = True

        def _expand_slot_specs(pk: str, base_wid: str, base_tm_key: str, base_paks: list[str], scope_kind: str) -> list[tuple[str, str, list[str], str, str, dict[str, Any]]]:
            if not slot_ctx_all:
                return [(base_wid, base_tm_key, base_paks, scope_kind, '', {})]
            pk_slots = by_pak[pk]
            distinct_de = {str(v.get('de') or '').strip() for v in pk_slots.values() if str(v.get('de') or '').strip()}
            if len(distinct_de) >= 2 or len({v.get('role') for v in pk_slots.values()}) > 1:
                out_specs = []
                for s_stem in sorted(pk_slots):
                    out_specs.append((f'{pk}@{s_stem}::{sid}', f'{pk}@{s_stem}::{sid}', [pk], 'slot', s_stem, pk_slots[s_stem]))
                return out_specs
            if len(pk_slots) == 1:
                only_stem, only_ctx = next(iter(pk_slots.items()))
                return [(base_wid, base_tm_key, base_paks, scope_kind, '', only_ctx)]
            # Prefer a single occurrence with both clues. Never splice slots.
            indexed = occurrences.get((pk, sid), {})
            best = max(pk_slots, key=lambda k: (bool(indexed.get(k, {}).get('modules')),
                                                bool(pk_slots[k].get('de')), bool(pk_slots[k].get('neighbors'))),
                       default='')
            hint_ctx = pk_slots.get(best, {})
            return [(base_wid, base_tm_key, base_paks, scope_kind, '', hint_ctx)]

        svc = decompose_service(src)
        loc = None if svc else decompose_location_track(src)
        stations = (svc['origin'], svc['destination']) if svc else tuple((loc or {}).get('places', ()))

        def _forced(pk: str) -> bool:
            return force_all or (pk, sid) in force_set or pk.lower() in force_paks_low

        work_specs: list[tuple[str, str, list[str], str, str, dict[str, Any]]] = []
        if isolate_pak:
            isolated_sids.add(sid)
            if len(owners) == 1:
                work_specs.extend(_expand_slot_specs(paks[0], sid, f'{paks[0]}::{sid}', paks, 'pak'))
            else:
                for pk in paks:
                    work_specs.extend(_expand_slot_specs(pk, f'{pk}::{sid}', f'{pk}::{sid}', [pk], 'pak'))
        else:
            reg_groups: dict[str, list[str]] = defaultdict(list)
            for pk in sorted(owners):
                region_key = infer_pak_region_context([pk], ns, routes_countries)[0]
                reg_groups[region_key].append(pk)
            # Determine identity from *all* owners before applying pilot,
            # canary, exclusion or scope filters. Only scheduling is filtered.
            for reg, members in sorted(reg_groups.items()):
                selected = [pk for pk in members if pk in paks]
                if not selected:
                    continue
                # A package's historical bad translation is not evidence for its peers.
                split = len(members) > 1 and any((pk, sid) in audit_hints for pk in members)
                if not split and len(members) > 1 and any(pk in package_terms for pk in members):
                    signatures = {
                        (tuple(sorted(match_terms_for(src, reg, pk).items())),
                         pk if src in package_terms.get(pk, ()) else '',
                         tuple(_station_key(atom, reg, pk, _forced(pk)) for atom in stations))
                        for pk in members
                    }
                    split = len(signatures) > 1
                elif not split and stations:
                    split = len({_forced(pk) for pk in members}) > 1
                if split:
                    isolated_sids.add(sid)
                    for pk in selected:
                        key = f'{pk}::{sid}'
                        work_specs.append((key, key, [pk], 'pak', '', {}))
                elif len(reg_groups) > 1:
                    isolated_sids.add(sid)
                    key = f'reg:{reg}::{sid}'
                    work_specs.append((key, key, selected, 'region', '', {}))
                else:
                    work_specs.append((sid, sid, selected, 'global', '', {}))

        is_mod_item = 'mod' in (rec.get('scopes') or ())
        for wid, tm_key, target_paks, scope_kind, slot_stem_scope, extra_slot_ctx in work_specs:
            pak_name = target_paks[0]
            slots = occurrences.get((pak_name, sid), {})
            stem = slot_stem_scope or next((k for k, v in by_pak[pak_name].items()
                                            if v is extra_slot_ctx and k in slots), '')
            if not stem and slots:
                stem = min(slots, key=lambda k: (not slots[k]['modules'], k))
            occ = slots.get(stem, {})
            local = extra_slot_ctx or by_pak[pak_name].get(stem, {})
            modules = occ.get('modules', {})
            fallback_mod = mod_name if len(owners) == 1 else 'default'
            module = next(iter(modules), (stem if len(owners) > 1 and stem else fallback_mod))
            order = modules.get(module, local.get('seq') if local.get('seq') is not None else occ.get('seq', seq))
            local_ns = local.get('ns', ns if len(owners) == 1 else '')
            role_here = local.get('role') or role
            if role_here == 'lore' and role == 'objective':
                role_here = 'objective'
            region, ctx_domain, ctx_label = infer_pak_region_context(target_paks, local_ns, routes_countries)
            mandatory_keys = sorted(
                (f'{pk}@{slot_stem_scope}::{sid}' if slot_stem_scope else f'{pk}::{sid}')
                for pk in target_paks
                if _forced(pk)
            )
            is_forced = bool(mandatory_keys)
            isolate_tm = scope_kind != 'global'

            refs: dict[str, Any] = {}
            if (pak_name, sid) in audit_hints:
                # Keep extraction evidence distinct from a failed model retry's prev_bad.
                refs['audit_force_meta'] = audit_hints[pak_name, sid]
            german = str(local.get('de') or '').strip()
            if not german and not slot_ctx_all:
                german = str(rec.get('de') or '').strip()
                if german and len(owners) > 1:
                    refs['ref_scope'] = 'shared'
            if german and german != src.strip():
                refs['ref'] = german
            neighbors = local.get('neighbors')
            if not slot_ctx_all and len(owners) == 1:
                neighbors = rec.get('neighbors')
            if not neighbors and not slot_ctx_all and len(slots) == 1:
                neighbors = occ.get('neighbors')
            if isinstance(neighbors, list):
                clean = [v.strip() for v in neighbors if isinstance(v, str)
                         and 0 < len(v.strip()) <= 40 and v.strip() != src.strip()]
                if clean:
                    refs['neighbors'] = list(dict.fromkeys(clean))[:4]
            meanings = {m.group(): meaning for pat, meaning in rail_hints[region] if (m := pat.search(src))}
            if isinstance(rec.get('rail_ref'), dict):
                meanings.update({k: v for k, v in rec['rail_ref'].items() if isinstance(v, str) and v.strip()})
            if meanings:
                refs['rail_ref'] = meanings
            # Retain the endpoints even when an assembled service is read back from TM.
            station_keys = {atom: _station_key(atom, region, pak_name, is_forced) for atom in stations}
            low_station = False
            for station, station_key in station_keys.items():
                record = station_tm.get(station_key)
                if station_key not in checked_stations:
                    checked_stations.add(station_key)
                    verified = None if is_forced else _lookup_verified_station(
                        station, region, pak_name, tiered_dicts, curated_overrides, rules,
                    )
                    if verified and valid_station(station, {'s': station, 'zh': verified}, rules):
                        locked_stations[station_key] = verified
                    skip_import = record and storage.is_cross_input(record) and (
                        is_forced or record.get('region') != region)
                    if station_key in locked_stations or skip_import or (record and not valid_station(station, record, rules)):
                        station_tm.pop(station_key, None)
                        record = None
                    elif record and not storage.is_current_tm(record):
                        reused_stations[station_key] = {
                            'k': station_key, 's': station, 'zh': record['zh'], 'region': region, 'reused_from': record['run'],
                            'reused_input_sha': record.get('input_sha'),
                        }
                if record and assess_station_confidence(station, record.get('zh', ''))[0] == 'low':
                    low_station = True
            key_de: dict[str, str] = {}
            if isinstance(local.get('key_de'), dict):
                key_de.update({str(k): str(v) for k, v in local['key_de'].items()})
            elif not slot_stem_scope and len(by_pak[pak_name]) > 1:
                slot_des = {str(sc.get('de') or '').strip() for sc in by_pak[pak_name].values() if str(sc.get('de') or '').strip()}
                if any(isinstance(sc.get('key_de'), dict) for sc in by_pak[pak_name].values()) or len(slot_des) > 1:
                    for _st, _sc in sorted(by_pak[pak_name].items()):
                        if isinstance(_sc.get('key_de'), dict):
                            key_de.update({str(k): str(v) for k, v in _sc['key_de'].items()})
                        elif _sc.get('de'):
                            key_de[f'{_st}:default'] = str(_sc['de'])
            if key_de:
                distinct_key_de = list(dict.fromkeys(
                    v.strip() for v in key_de.values()
                    if isinstance(v, str) and v.strip() and v.strip() != src.strip()
                ))
                if len(distinct_key_de) > 1:
                    refs['key_ref'] = [v[:240] for v in distinct_key_de[:8]]
                elif len(distinct_key_de) == 1 and 'ref' not in refs:
                    refs['ref'] = distinct_key_de[0]
            service_evidence = None
            service_ctx = 'not_applicable'
            service_conflict = False
            if rules:
                svc_ev = {
                    'role': role_here,
                    'pak': pak_name,
                    'slot_stem': slot_stem_scope,
                    'de_ref': '' if refs.get('ref_scope') == 'shared' else refs.get('ref', ''),
                    'ref_scope': refs.get('ref_scope', ''),
                    'key_de': key_de,
                }
                service_ctx = rules.classify_service_context(src, svc_ev)
                if service_ctx != 'not_applicable':
                    service_evidence = svc_ev
                    if service_ctx in ('brake', 'conflict') and isinstance(refs.get('audit_force_meta'), dict) and '指服务/班次而非制动' in refs['audit_force_meta'].get('reason', ''):
                        refs.pop('audit_force_meta', None)
                    if service_ctx == 'conflict':
                        service_conflict = True
                        if not is_forced:
                            mandatory_keys = sorted(
                                (f'{pk}@{slot_stem_scope}::{sid}' if slot_stem_scope else f'{pk}::{sid}')
                                for pk in target_paks
                            )
                            is_forced = True
            item_meta[wid] = {
                'references': refs, 'stations': stations, 'station_keys': station_keys, 'low_station': low_station,
                'wid': wid,
                'sid': sid,
                'tm_key': tm_key,
                'isolate_tm': isolate_tm,
                'isolation_scope': scope_kind,
                'slot_stem': slot_stem_scope,
                'pak': pak_name,
                'paks': target_paks,
                'region': region,
                'ctx_domain': ctx_domain,
                'ctx_label': ctx_label,
                'role': role_here,
                'module': module,
                'context_ambiguous': (len(modules) > 1 or bool(local.get('de_conflict'))
                                      or (not modules and bool(slot_stem_scope))
                                      or (len(slots) > 1 and not slot_stem_scope)),
                'seq': order,
                'is_audit_force': is_forced,
                'mandatory_keys': mandatory_keys,
                'source': src,
            }
            if service_evidence is not None:
                item_meta[wid]['service_evidence'] = service_evidence
                item_meta[wid]['service_context'] = service_ctx
            if service_conflict:
                item_meta[wid]['service_conflict'] = True

            def _record_resolved(layer_name: str, zh_val: str) -> None:
                zh_val = restore_edge_tabs(src, zh_val)
                # Review the same final form the packer will emit, including
                # cached translations with legacy half-width punctuation.
                if is_forced and rules and layer_name not in ('literal', 'manual_override'):
                    zh_val = rules.final_translation(src, zh_val, pak_name)
                resolved_layers[wid] = (layer_name, zh_val)
                if slot_stem_scope:
                    resolved_slot_scoped[(pak_name, slot_stem_scope, sid)] = zh_val
                else:
                    for pk in target_paks:
                        resolved_scoped[(pk, sid)] = zh_val
                layer_counts[layer_name] += 1
                if is_forced and layer_name not in ('literal', 'manual_override'):
                    for mk in mandatory_keys:
                        required_mandatory[mk] = {
                            'wid': wid, 'tm_key': tm_key,
                            'pak': mk.split('::', 1)[0].split('@', 1)[0],
                            'slot_stem': slot_stem_scope,
                            'sid': sid, 'source': src,
                        }

            if not is_translatable(src, is_mod=is_mod_item):
                resolved_layers[wid] = ('literal', src)
                layer_counts['literal'] += 1
                continue

            # 1. Manual overrides (CSV / CLI term_overrides) always win
            if src in extra_overrides:
                _record_resolved('manual_override', str(extra_overrides[src]))
                continue
            if src in manual_map:
                _record_resolved('manual_override', manual_map[src])
                continue

            # 2. Current-run AI TM (preserves critic/arbiter revisions across plan()/pack() restarts)
            tm_rec = ai_tm.get(tm_key) or (None if isolate_tm else ai_tm.get(sid))
            cross_input = bool(tm_rec and storage.is_cross_input(tm_rec))
            if cross_input and not _compatible_import(tm_rec, item_meta[wid], match_terms_for):
                tm_rec = None
            if (tm_rec and tm_rec.get('layer') == 'ai_llm'
                    and (tm_rec.get('role', role_here) != role_here
                         or (tm_rec.get('pak') == pak_name and tm_rec.get('mod', module) != module))):
                # Old unreviewed completions may have been conditioned on another
                # vehicle or role. Do not discard reviewed edits or manual overrides.
                if tm_key not in pending_edits:
                    tm_rec = None
            if tm_rec and (tm_rec.get('layer') in ('station_assembled', 'track_assembled')
                           or 'station_dependencies' in tm_rec
                           or (stations and tm_rec.get('layer') in ('ai_review_direct', 'ai_review_arbiter', 'long_prose_polish'))
                           or (stations and tm_rec.get('layer') == 'ai_tm' and tm_rec.get('reused_from'))):
                deps = {sk: locked_stations.get(sk) or station_tm.get(sk, {}).get('zh')
                        for sk in station_keys.values()}
                provisional = bool(tm_rec.get('station_fallback') and not all(deps.values())
                                   and storage.is_current_tm(tm_rec))
                stale = (tm_rec.get('station_keys') != station_keys or (not provisional and not all(deps.values()))
                         or tm_rec.get('station_dependencies') != deps)
                draft = tm_rec.get('station_draft')
                if stale and tm_rec.get('layer') in ('ai_review_direct', 'ai_review_arbiter', 'long_prose_polish'):
                    draft = tm_rec.get('zh')
                if stale and tm_key in pending_edits:
                    draft = pending_edits[tm_key].get('new_zh') or draft
                if draft or (provisional and not stale):
                    # A human override already won above. Keep an editorial revision
                    # as evidence and require review of the newly assembled candidate.
                    is_forced = True
                    require_station_review(item_meta[wid], required_mandatory)
                    mandatory_keys = item_meta[wid]['mandatory_keys']
                    if draft:
                        item_meta[wid]['station_draft'] = draft
                if stale:
                    tm_rec = None
                else:
                    item_meta[wid]['station_dependencies'] = deps
                    if provisional:
                        item_meta[wid].update(station_fallback=True, low_station=True)
            is_historical_tm = bool(tm_rec and not storage.is_current_tm(tm_rec))
            if tm_rec:
                zh_cached = tm_rec.get('zh')
                if (tm_rec.get('s', None if is_historical_tm else src) != src
                        or not is_valid_translation(src, zh_cached)
                        or station_fallback_issues(item_meta[wid], zh_cached)
                        or (is_historical_tm and (force_all or any(pk.lower() in force_paks_low for pk in target_paks)))):
                    tm_rec = None
                elif rules:
                    # Reject stale data before normalization can hide a bad
                    # mapping. Check the emitted form as well, just as pack does.
                    final = rules.final_translation(src, zh_cached, pak_name)
                    terms = match_terms_for(src, region, pak_name) if not HAN.search(zh_cached) else None
                    if any(rules.translation_blockers(src, candidate, terms, evidence=item_meta[wid].get('service_evidence'))
                           or rules.check_p1(src, candidate, stage='translate_hard')
                           or rules.check_p1(src, candidate, stage='pack_gate')
                           for candidate in dict.fromkeys((zh_cached, final))):
                        tm_rec = None
            if tm_rec and not is_historical_tm:
                cache_hits['resumed'] += 1
                _record_resolved('ai_tm', zh_cached)
                continue

            # 3. Scoped curated overrides (by_pak > by_region > flat L3/L2 > L1)
            _ensure_dict_cache(region, pak_name)
            cur_hit, cur_scope = _lookup_curated(
                src, region, pak_name, curated_overrides,
                tiered_dicts=tiered_dicts, rules=rules, allow_global=not is_ambig_short,
            )
            cur_allowed = bool(
                cur_hit
                and _is_valid_dict_value(src, cur_hit)
                and not service_conflict
                and (not is_ambig_short or cur_scope in ('by_pak', 'flat_l3'))
                and (not (is_forced and refs.get('ref')) or cur_scope in ('by_pak', 'flat_l3'))
            )
            if cur_allowed and not item_meta[wid].get('station_draft'):
                _record_resolved('curated_override', cur_hit)
                continue

            # 4. Exact tiered dictionary lookup (L3 > L2 > L1; approved dict_exact beats same-input other-run TM)
            dict_hit = dict_cache[(region, pak_name)].get(src)
            in_l3 = src in l3_cache[(region, pak_name)]
            dict_allowed = bool(
                dict_hit
                and _is_valid_dict_value(src, dict_hit)
                and not service_conflict
                and (in_l3 or not is_ambig_short)
                and (in_l3 or not (is_forced and refs.get('ref')))
            )
            if dict_allowed and not item_meta[wid].get('station_draft'):
                _record_resolved('dict_exact', dict_hit)
                continue

            def _adopt_history():
                cache_hits['reused'] += 1
                reused[tm_key] = {'k': tm_key, 'sid': sid, 'wid': wid, 's': src, 'zh': zh_cached,
                                  'pak': pak_name, 'layer': tm_rec.get('layer') or 'ai_tm',
                                  **tm_provenance(item_meta[wid], match_terms_for), 'reused_from': tm_rec['run'],
                                  'reused_input_sha': tm_rec.get('input_sha')}
                _record_resolved('ai_tm', zh_cached)

            # 5. Same-input history retains reviewed revisions when no approved dict_exact matched.
            # Imports from a different ZIP must first yield to all current deterministic layers.
            if tm_rec and not cross_input:
                _adopt_history()
                continue

            # 6. Glossary exact match (respects use_glossary_exact, excludes forced & ambiguous short controls)
            if (
                use_glossary_exact
                and glossary
                and src in glossary
                and _is_valid_dict_value(src, str(glossary[src]))
                and not is_forced
                and not is_ambig_short
            ):
                _record_resolved('glossary_exact', str(glossary[src]))
                continue

            # 7. Formation rule composition
            composed_form = try_compose_formation(src, dict_cache[(region, pak_name)])
            if composed_form and not is_forced:
                _record_resolved('formation_composed', composed_form)
                continue

            if tm_rec:
                _adopt_history()
                continue

            # 8. Official memory (permanently disabled by default in v10)
            if off_mem and sid in off_mem and not is_forced:
                _record_resolved('official_mem', str(off_mem[sid]))
                continue

            # 9. Pending LLM queue (Stage 1 station decomposition with verified regional station seeding)
            if is_forced:
                for mk in mandatory_keys:
                    required_mandatory[mk] = {
                        'wid': wid, 'tm_key': tm_key,
                        'pak': mk.split('::', 1)[0].split('@', 1)[0],
                        'slot_stem': slot_stem_scope,
                        'sid': sid, 'source': src,
                    }
            source_bytes += len(src.encode('utf-8'))
            if svc or loc:
                item_meta[wid]['service_parts' if svc else 'track_parts'] = svc or loc
                for atom, sk in station_keys.items():
                    station_owners[sk].update(target_paks)
                    if sk in station_texts:
                        continue
                    station_texts[sk] = atom
                    station_regions[sk] = region
                    if atom in package_terms.get(pak_name, ()):
                        station_paks[sk] = pak_name
                    if sk not in locked_stations and sk not in station_tm:
                        station_queue.append(sk)
            individual_queue.append(wid)
            module_groups[f'{pak_name}::{module}'].append(wid)

    for gkey in module_groups:
        module_groups[gkey].sort(key=lambda s: (item_meta[s].get('seq') or 0, s))

    source_bytes += sum(len(station_texts[k].encode('utf-8')) for k in station_queue)

    merged_station_tm = {k: v['zh'] for k, v in station_tm.items() if k in checked_stations}
    merged_station_tm.update(locked_stations)

    return {
        'selected_sids': selected_sids,
        'isolated_sids': isolated_sids,
        'required_mandatory': required_mandatory,
        'resolved_layers': resolved_layers,
        'resolved_scoped': resolved_scoped,
        'resolved_slot_scoped': resolved_slot_scoped,
        'layer_counts': dict(layer_counts),
        'cache_hits': cache_hits,
        'reused_tm': list(reused.values()),
        'reused_stations': list(reused_stations.values()),
        'key_edits': key_edits,
        'manual_map': manual_map,
        'station_tm': merged_station_tm,
        'reuse_all_runs': reuse_all_runs,
        'locked_stations': locked_stations,
        'station_texts': station_texts,
        'station_regions': station_regions,
        'station_paks': station_paks,
        'station_owners': {sk: sorted(pks) for sk, pks in station_owners.items()},
        'station_queue': station_queue,
        'individual_queue': individual_queue,
        'item_meta': item_meta,
        'module_groups': dict(module_groups),
        'source_bytes': source_bytes,
        'match_terms_for': match_terms_for,
        'isolated_extra_unresolved': set(),
    }
