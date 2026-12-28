"""Step 1 production workflow gate tests:
- Module 1: One-way authoritative config (Drive dicts & curated_overrides cannot reverse-override ZIP/GitHub baseline by default)
- Module 2: Unified review writeback gate (strictly provable fixes only, Tier2 polish & Arbiter respect staging, order-swap conflict staging)
- Module 3: Merged mandatory audit ledger (mandatory_audit_state.json + cumulative ai_review_proposals.csv + pending_no_response + versioned ai_review_done.jsonl + Fail-Closed readiness gate)
"""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from test_v9_context_gpu import load_colab_engine


class TestProductionWorkflowStep1Gates(unittest.TestCase):
    # =========================================================================
    # Module 1: One-way authoritative config
    # =========================================================================
    def test_module1_drive_dictionaries_cannot_reverse_override_zip_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            self.assertFalse(bool(ns.get('ALLOW_DRIVE_DICT_OVERRIDE', False)))
            self.assertFalse(bool(ns.get('ALLOW_DRIVE_CURATED_OVERRIDE', False)))

            drive_dir = root / 'drive_dicts'
            drive_dir.mkdir(parents=True)
            (drive_dir / 'L1_global.json').write_text(
                json.dumps({'Signal': '旧云盘污染译名', 'ExtraDriveOnly': '旧云盘残留'}, ensure_ascii=False),
                encoding='utf-8',
            )
            zip_dicts = {
                'L1': {'Signal': '信号机'},
                'L2': {'uk': {'Guard': '列车长'}},
                'L3': {},
            }

            # Default: Drive stale snapshot is ignored
            merged = ns['load_tiered_dictionaries'](zip_dicts=zip_dicts, drive_dir=drive_dir)
            self.assertEqual(merged['L1'].get('Signal'), '信号机')
            self.assertNotIn('ExtraDriveOnly', merged['L1'])

            # Opt-in: allow_drive_override=True still merges Drive files
            merged_opt = ns['load_tiered_dictionaries'](
                zip_dicts=zip_dicts, drive_dir=drive_dir, allow_drive_override=True,
            )
            self.assertEqual(merged_opt['L1'].get('Signal'), '旧云盘污染译名')
            self.assertEqual(merged_opt['L1'].get('ExtraDriveOnly'), '旧云盘残留')

            # Fallback: when zip_dicts is empty (e.g. eval/score_golden.py), drive_dir is loaded
            merged_eval = ns['load_tiered_dictionaries'](zip_dicts={}, drive_dir=drive_dir)
            self.assertEqual(merged_eval['L1'].get('Signal'), '旧云盘污染译名')

    # =========================================================================
    # Module 2: Unified review writeback gate
    # =========================================================================
    def test_module2_strictly_provable_review_fix_blocks_airedale_counterexample(self):
        with tempfile.TemporaryDirectory() as tmp:
            ns = load_colab_engine(Path(tmp))
            fn = ns['is_strictly_provable_review_fix']

            # Counterexample from 14_工作流再审.md: AiredaleWharfedaleLines
            # Old text had wrong term AND model rewrote the action ("Press and hold" -> "连按两次")
            ok_bad, _ = fn(
                'Press and hold the Door Release buttons for 2 seconds',
                '按住开门解锁按钮 2 秒',
                '在 2 秒内连按两次车门解锁按钮',
                {'Door Release': '车门解锁'},
            )
            self.assertFalse(ok_bad, 'Broader semantic rewrite must NOT pass strictly provable fix gate')

            # Legitimate bounded term substitution with all surrounding text untouched
            ok_good, reason = fn(
                'Press and hold the Door Release buttons for 2 seconds',
                '按住开门解锁按钮 2 秒',
                '按住车门解锁按钮 2 秒',
                {'Door Release': '车门解锁'},
            )
            self.assertTrue(ok_good, 'Pure bounded term fix with identical surrounding text should pass')
            self.assertIn('term', reason)

            # Pure legacy sanitize fix should pass
            ok_san, reason_san = fn(
                'Welcome aboard.',
                '欢迎登车。【TSW】',
                ns['sanitize_legacy_zh']('欢迎登车。【TSW】'),
                {},
            )
            if ns['sanitize_legacy_zh']('欢迎登车。【TSW】').strip() != '欢迎登车。【TSW】':
                self.assertTrue(ok_san)
                self.assertEqual(reason_san, 'legacy_sanitize')

    def test_module2_long_prose_polish_stages_non_provable_rewrites_by_default(self):
        """Tier 2 long-prose polish must route through unified writeback gate (no direct AI_TM_PATH write on free rewrites)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            self.assertTrue(bool(ns.get('REVIEW_STAGE_PROPOSALS', True)))

            sid = 's_runcorn_long'
            src = (
                'Welcome to Runcorn Station on the West Coast Main Line where express trains '
                'cross the iconic bridge over the River Mersey toward Liverpool Lime Street.'
            )
            old_zh = '欢迎来到西海岸干线上的朗科恩站，快车将经由默西河上的标志性大桥驶向利物浦莱姆街站。'
            hallucinated_polish = '欢迎来到西海岸干线上的兰开斯特站，快车将经由默西河大桥驶向利物浦莱姆街站。'

            strings = {sid: {'s': src, 'role': 'lore', 'slot': 'briefing', 'ns': 'route'}}
            plan = {
                'selected_sids': [sid],
                'item_meta': {sid: (sid, 'WCMLS', 'uk', 'WCMLS', sid)},
                'resolved': {sid: old_zh},
                'resolved_scoped': {('WCMLS', sid): old_zh},
                'resolved_layers': {sid: 'ai'},
                'locked': set(),
                'title_aliases': {},
                'tiered_dicts': {'L0': {}, 'L1': {}, 'L2': {}, 'L3': {}},
                'match_terms_for': lambda _s, _r, _p: {},
                'scope_bundle_for': lambda _r, _p: ({}, {}, {}, {}),
                'rejected_by_key': {},
            }

            def _fake_batch(items, *_a, **_kw):
                return {it['id']: {'ok': False, 'zh': hallucinated_polish, 'note': '地名润色'} for it in items}

            ns['llm_review_batch'] = _fake_batch
            done_path = root / 'ai_polish_done.jsonl'
            ns['AI_POLISH_DONE_PATH'] = done_path

            res = ns['run_long_prose_polish'](
                strings, {}, {}, {}, {},
                endpoint_url='mock-endpoint',
                model_name='gemma4-31b',
                req_headers={},
                active_slots=1,
                reasoning_effort='off',
                prepared_polish=(plan, [sid]),
            )
            # Must NOT direct-write to AI_TM_PATH
            self.assertEqual(res['fixed'], 0)
            self.assertEqual(res['staged'], 1)
            tm_text = ns['AI_TM_PATH'].read_text(encoding='utf-8') if ns['AI_TM_PATH'].is_file() else ''
            self.assertEqual(tm_text.strip(), '')

            # Must be staged in ai_review_proposals.csv
            prop_csv = ns['OUTPUT_DIR'] / 'ai_review_proposals.csv'
            self.assertTrue(prop_csv.is_file())
            self.assertIn(hallucinated_polish, prop_csv.read_text(encoding='utf-8-sig'))

    def test_module2_arbiter_rewrite_respects_staging_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            self.assertTrue(bool(ns.get('REVIEW_STAGE_PROPOSALS', True)))

            sid = 's_arb_rew'
            src = 'Back Lead MW Rehab'
            strings = {sid: {'s': src, 'role': 'general', 'slot': '', 'ns': ''}}
            plan = {
                'item_meta': {sid: (sid, 'Morristown', 'us', 'Morristown', sid)},
                'match_terms_for': lambda _s, _r, _p: {},
            }
            changes = [{
                'wid': sid, 'sid': sid, 'ctx': 'Morristown', 'note': '重译',
                'source': src, 'old_zh': '后部主电机检修', 'new_zh': '后导线主电机翻修',
            }]

            def _fake_batch(items, *_a, **_kw):
                return {it['id']: {'ok': False, 'zh': '后部牵出线工务整修', 'note': 'REWRITE'} for it in items}

            ns['llm_review_batch'] = _fake_batch
            res = ns['run_review_arbiter'](
                plan, strings, changes,
                endpoint_url='mock-endpoint',
                model_name='gemma4-31b',
                req_headers={},
                active_slots=1,
                reasoning_effort='off',
            )
            self.assertEqual(res['staged'], 1)
            self.assertEqual(res['rewritten'], 0)
            # Proposal recorded, not committed as rewritten TM
            prop_csv = ns['OUTPUT_DIR'] / 'ai_review_proposals.csv'
            self.assertTrue(prop_csv.is_file())
            self.assertIn('后部牵出线工务整修', prop_csv.read_text(encoding='utf-8-sig'))
            tm_rows = [json.loads(l) for l in ns['AI_TM_PATH'].read_text(encoding='utf-8').splitlines() if l.strip()]
            self.assertTrue(all(r['zh'] != '后部牵出线工务整修' for r in tm_rows))

    def test_module2_polarity_order_swap_stages_conflict_instead_of_silent_ok(self):
        """Fixing a bad initial draft whose action polarity was swapped must stage as order_swap_conflict, not silent ok=True."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)

            sid = 's_polarity'
            src = 'Couple the front cars, then uncouple the rear locomotive.'
            # Bad initial draft had reversed action order ("先解挂...再连挂...")
            bad_old_zh = '先解挂后部机车，再连挂前部车厢。'
            fixed_zh = '先连挂前部车厢，再解挂后部机车。'

            strings = {sid: {'s': src, 'role': 'general', 'slot': '', 'ns': ''}}
            plan = {
                'selected_sids': [sid],
                'item_meta': {sid: (sid, 'TestPak', 'uk', 'TestPak', sid)},
                'resolved': {sid: bad_old_zh},
                'resolved_scoped': {('TestPak', sid): bad_old_zh},
                'resolved_layers': {sid: 'ai'},
                'locked': set(),
                'title_aliases': {},
                'tiered_dicts': {'L0': {}, 'L1': {}, 'L2': {}, 'L3': {}},
                'match_terms_for': lambda _s, _r, _p: {},
                'scope_bundle_for': lambda _r, _p: ({}, {}, {}, {}),
                'rejected_by_key': {},
            }

            def _fake_batch(items, *_a, **_kw):
                return {it['id']: {'ok': False, 'zh': fixed_zh, 'note': '修正动作先后顺序'} for it in items}

            ns['llm_review_batch'] = _fake_batch
            res = ns['run_ai_review'](
                strings, {}, {}, {}, {},
                endpoint_url='mock-endpoint',
                model_name='gemma4-31b',
                req_headers={},
                active_slots=1,
                reasoning_effort='off',
                prepared_review=(plan, [sid], {}, {}),
            )
            # Must be staged as conflict and recorded in mandatory_audit_state.json, NOT silently marked ok=True in done
            self.assertEqual(res['fixed'], 0)
            self.assertEqual(res['staged'], 1)
            self.assertEqual(res['unresolved'], 1)
            state_path = ns['OUTPUT_DIR'] / 'mandatory_audit_state.json'
            state = json.loads(state_path.read_text(encoding='utf-8'))
            self.assertEqual(state['unresolved_count'], 1)
            item = state['items'][f'TestPak::{sid}']
            self.assertEqual(item['status'], 'order_swap_conflict')
            self.assertEqual(item['proposed_zh'], fixed_zh)

    # =========================================================================
    # Module 3: Merged mandatory ledger, cumulative proposals, pending_no_response, versioned done
    # =========================================================================
    def test_module3_tier1_does_not_overwrite_tier0_unresolved_or_proposals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)

            # Tier 0 records 1 unresolved item + 1 proposal
            ns['persist_review_proposals']([{
                'wid': 'p0', 'sid': 's0', 'ctx': 'PakA', 'stage': 'ai_review',
                'note': 'tier0 prop', 'source': 'Src 0', 'old_zh': '旧0', 'proposed_zh': '新0',
                'cur_broken': True, 'run': 'r1', 'model': 'm', 'ts': '2026-01-01T00:00:00Z',
            }])
            ns['update_mandatory_audit_state'](
                upserts=[{
                    'key': 'PakA::s0', 'wid': 'p0', 'sid': 's0', 'ctx': 'PakA', 'tm_k': 's0',
                    'cur_zh_sha16': 'aaaa', 'audit_ver': 'v9.4-p1', 'stage': 'ai_review',
                    'status': 'broken_original_unrepaired', 'reason': 'broken_original_unrepaired',
                    'source': 'Src 0', 'cur_zh': '旧0', 'proposed_zh': '', 'run': 'r1', 'ts': '2026-01-01T00:00:00Z',
                }],
                resolved_keys=set(),
                run_tag='r1',
            )

            # Tier 1 finishes with 0 unresolved and 1 different proposal
            ns['persist_review_proposals']([{
                'wid': 'p1', 'sid': 's1', 'ctx': 'PakB', 'stage': 'ai_review',
                'note': 'tier1 prop', 'source': 'Src 1', 'old_zh': '旧1', 'proposed_zh': '新1',
                'cur_broken': False, 'run': 'r1', 'model': 'm', 'ts': '2026-01-01T00:01:00Z',
            }])
            state = ns['update_mandatory_audit_state'](
                upserts=[],
                resolved_keys={'PakB::s1'},
                run_tag='r1',
            )

            # Tier 0 unresolved MUST still be present in both mandatory_audit_state.json and ai_review_unresolved.json
            self.assertEqual(state['unresolved_count'], 1)
            self.assertIn('PakA::s0', state['items'])
            legacy = json.loads((ns['OUTPUT_DIR'] / 'ai_review_unresolved.json').read_text(encoding='utf-8'))
            self.assertEqual(len(legacy), 1)
            self.assertEqual(legacy[0]['key'], 'PakA::s0')

            # Both Tier 0 and Tier 1 proposals MUST be present in ai_review_proposals.csv
            with (ns['OUTPUT_DIR'] / 'ai_review_proposals.csv').open('r', encoding='utf-8-sig', newline='') as f:
                rows = list(csv.DictReader(f))
            sources = {r['source'] for r in rows}
            self.assertEqual(sources, {'Src 0', 'Src 1'})

    def test_module3_pending_no_response_recorded_in_mandatory_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)

            sid = 's_missing_resp'
            src = 'Apply emergency brake immediately.'
            old_zh = '立即施加紧急制动。'
            strings = {sid: {'s': src, 'role': 'general', 'slot': '', 'ns': ''}}
            plan = {
                'selected_sids': [sid],
                'item_meta': {sid: (sid, 'TestPak', 'uk', 'TestPak', sid)},
                'resolved': {sid: old_zh},
                'resolved_scoped': {('TestPak', sid): old_zh},
                'resolved_layers': {sid: 'ai'},
                'locked': set(),
                'title_aliases': {},
                'tiered_dicts': {'L0': {}, 'L1': {}, 'L2': {}, 'L3': {}},
                'match_terms_for': lambda _s, _r, _p: {},
                'scope_bundle_for': lambda _r, _p: ({}, {}, {}, {}),
                'rejected_by_key': {},
            }

            # Simulate LLM returning empty dict (timeout / bisect drop)
            ns['llm_review_batch'] = lambda *_a, **_kw: {}
            res = ns['run_ai_review'](
                strings, {}, {}, {}, {},
                endpoint_url='mock-endpoint',
                model_name='gemma4-31b',
                req_headers={},
                active_slots=1,
                reasoning_effort='off',
                prepared_review=(plan, [sid], {}, {}),
            )
            self.assertEqual(res['pending'], 1)
            state = json.loads((ns['OUTPUT_DIR'] / 'mandatory_audit_state.json').read_text(encoding='utf-8'))
            self.assertEqual(state['unresolved_count'], 1)
            self.assertEqual(state['items'][f'TestPak::{sid}']['status'], 'pending_no_response')

    def test_module3_forced_audit_item_not_skipped_by_unversioned_old_done_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)

            sid_short = 's_forced_short'
            src_short = 'Release the brakes.'
            cur_short = '缓解制动。'
            sid_long = 's_forced_long'
            src_long = (
                'Welcome aboard this regional express service calling at all intermediate '
                'stations along the coastal branch line through the valley.'
            )
            cur_long = '欢迎乘坐本趟区域快车，列车将停靠沿海支线沿途各中间站并穿过山谷。'

            strings = {
                sid_short: {'s': src_short, 'role': 'general', 'slot': '', 'ns': ''},
                sid_long: {'s': src_long, 'role': 'lore', 'slot': 'briefing', 'ns': 'route'},
            }
            plan = {
                'selected_sids': [sid_short, sid_long],
                'item_meta': {
                    sid_short: (sid_short, 'PakX', 'uk', 'PakX', sid_short),
                    sid_long: (sid_long, 'PakX', 'uk', 'PakX', sid_long),
                },
                'resolved': {sid_short: cur_short, sid_long: cur_long},
                'resolved_scoped': {('PakX', sid_short): cur_short, ('PakX', sid_long): cur_long},
                'resolved_layers': {sid_short: 'ai', sid_long: 'ai'},
                'locked': set(),
                'title_aliases': {},
                'audit_force_pairs': {('pakx', sid_short), ('pakx', sid_long)},
                'audit_force_meta': {
                    f'PakX::{sid_short}': {'reason': '新审计规则命中'},
                    f'PakX::{sid_long}': {'reason': '长段地名漂移复核'},
                },
            }

            # Write OLD unversioned done records (no 'av' / 'rf')
            rev_done = root / 'ai_review_done.jsonl'
            rev_done.write_text(
                json.dumps({'k': sid_short, 'h': ns['text_sha16'](cur_short), 'ok': True, 'run': 'old'}) + '\n',
                encoding='utf-8',
            )
            pol_done = root / 'ai_polish_done.jsonl'
            pol_done.write_text(
                json.dumps({'k': sid_long, 'h': ns['text_sha16'](cur_long), 'ok': True, 'run': 'old'}) + '\n',
                encoding='utf-8',
            )

            # Forced audit items MUST NOT be skipped by old unversioned done cache
            cands_rev, _, _ = ns['select_ai_review_candidates'](
                plan, strings, scope='all', skip_done=True, done_path=rev_done,
            )
            self.assertIn(sid_short, cands_rev)

            cands_pol = ns['select_long_prose_polish_candidates'](
                plan, strings, min_chars=80, min_words=12, skip_done=True, done_path=pol_done,
            )
            self.assertIn(sid_long, cands_pol)

            # Once versioned with current AUDIT_RULE_VERSION + matching rf, they ARE skipped
            av = str(ns.get('AUDIT_RULE_VERSION', 'v9.4-p1'))
            rf_short = ns['_audit_reason_hash']({'reason': '新审计规则命中'})
            rf_long = ns['_audit_reason_hash']({'reason': '长段地名漂移复核'})
            rev_done.write_text(
                json.dumps({'k': sid_short, 'h': ns['text_sha16'](cur_short), 'ok': True, 'run': 'new', 'av': av, 'rf': rf_short}) + '\n',
                encoding='utf-8',
            )
            pol_done.write_text(
                json.dumps({'k': sid_long, 'h': ns['text_sha16'](cur_long), 'ok': True, 'run': 'new', 'av': av, 'rf': rf_long}) + '\n',
                encoding='utf-8',
            )
            cands_rev_after, _, _ = ns['select_ai_review_candidates'](
                plan, strings, scope='all', skip_done=True, done_path=rev_done,
            )
            self.assertNotIn(sid_short, cands_rev_after)
            self.assertNotIn(
                sid_long,
                ns['select_long_prose_polish_candidates'](plan, strings, min_chars=80, min_words=12, skip_done=True, done_path=pol_done),
            )

    # =========================================================================
    # Module 4: Stage 1 3-tier station confidence, place atom hardening, unified P1 regex
    # =========================================================================
    def test_module4_offline_unverified_station_stays_medium_and_place_atoms_hardened(self):
        import text_ops

        # Offline unverified station (not in locked dict, not wiki-verified) MUST NOT auto-promote to 'high'
        conf, reasons = text_ops.assess_station_confidence('Runcorn', '朗科恩', wiki_checked=False, verified_by_wiki=False, in_locked_dict=False)
        self.assertEqual(conf, 'medium')
        self.assertIn('unverified_offline', reasons)

        # Locked dict or wiki-verified still scores 'high'
        self.assertEqual(text_ops.assess_station_confidence('Runcorn', '朗科恩', in_locked_dict=True), ('high', []))
        self.assertEqual(text_ops.assess_station_confidence('Runcorn', '朗科恩', wiki_checked=True, verified_by_wiki=True), ('high', []))

        # Imperative / unbalanced bracket strings must NOT be misclassified as track/service place atoms
        self.assertIsNone(text_ops.decompose_location_track('Stop at Platform 2'))
        self.assertIsNone(text_ops.decompose_location_track('Proceed to Track 1'))
        self.assertIsNone(text_ops.decompose_location_track('London (Euston Platform 3'))
        self.assertIsNotNone(text_ops.decompose_location_track('London Euston Platform 3'))
        self.assertIsNone(text_ops.decompose_service('1A23 London (Euston to Manchester'))

        # Unified P1 + Domain regex constants must match identically on stopped_short_of
        self.assertIn('p1_coupling_reversed', text_ops.check_hard_p1_issues('You stopped short of the coupling range.', '你已在连挂范围内。'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('You stopped short of the coupling range.', '你已在连挂范围内。'))

    # =========================================================================
    # Module 5: Dossier/Wiki strict verify_status allowlist, route_brief filtering, use_web_context offline gate
    # =========================================================================
    def test_module5_dossier_strict_verify_status_route_brief_filter_and_offline_gate(self):
        import reference_pass

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / 'dossiers'
            cache_dir.mkdir(parents=True)
            # 1) Legacy/unknown verify_status must NOT be trusted even when schema_version >= 2
            (cache_dir / 'PakUnknown.json').write_text(
                json.dumps({
                    'schema_version': reference_pass.DOSSIER_SCHEMA_VERSION,
                    'verify_status': 'unverified_legacy',
                    'pak': 'PakUnknown',
                    'region': 'uk',
                    'route_brief': 'Some unverified brief',
                    'wiki_notes': {'Runcorn': {'title': 'Runcorn', 'summary': 'Runcorn railway station.', 'verified': True}},
                }, ensure_ascii=False),
                encoding='utf-8',
            )
            dos_unk = reference_pass.build_pak_dossier(
                'PakUnknown', 'uk', ['Welcome to Runcorn'],
                cache_dir=cache_dir, online=False, use_web_context=True, save_cache=False,
            )
            self.assertEqual(dos_unk['wiki_notes'], {})
            self.assertEqual(dos_unk['route_brief'], '')

            # 2) Disambiguation / non-rail noise in cached route_brief must be filtered out
            (cache_dir / 'PakNoise.json').write_text(
                json.dumps({
                    'schema_version': reference_pass.DOSSIER_SCHEMA_VERSION,
                    'verify_status': 'ai_verified',
                    'pak': 'PakNoise',
                    'region': 'uk',
                    'route_brief': 'Foo may refer to:\nWest Coast Main Line is a major railway line in the UK.',
                    'wiki_notes': {'WCML': {'title': 'West Coast Main Line', 'summary': 'Major UK railway line.', 'verified': True}},
                }, ensure_ascii=False),
                encoding='utf-8',
            )
            dos_clean = reference_pass.build_pak_dossier(
                'PakNoise', 'uk', ['Welcome to West Coast Main Line'],
                cache_dir=cache_dir, online=False, use_web_context=True, save_cache=False,
            )
            self.assertNotIn('may refer to', dos_clean['route_brief'])
            self.assertIn('West Coast Main Line', dos_clean['route_brief'])

            # 3) use_web_context=False MUST block online HTTP fetches even if online=True
            fetch_calls = []
            def _boom_get(*_a, **_kw):
                fetch_calls.append(1)
                raise AssertionError('Should not perform HTTP fetch when use_web_context=False')

            dos_off = reference_pass.build_pak_dossier(
                'PakOffline', 'uk', ['Welcome to Runcorn Station'],
                cache_dir=cache_dir, online=True, use_web_context=False, save_cache=False,
                get=_boom_get,
            )
            self.assertEqual(fetch_calls, [])
            self.assertEqual(dos_off['wiki_notes'], {})
            self.assertEqual(dos_off['route_brief'], '')

    # =========================================================================
    # Module 6: CU cost guardrails (polish default False, CANARY_PAKS, Drive weight mirror)
    # =========================================================================
    def test_module6_polish_default_false_and_canary_paks_scoping(self):
        cfg_src = (ROOT / 'colab_runtime.py').read_text(encoding='utf-8').split('# %% config\n', 1)[1].split('# %% load', 1)[0]
        cfg_ns: dict = {}
        exec(cfg_src, cfg_ns)
        self.assertFalse(cfg_ns['LONG_PROSE_POLISH_ENABLED'])
        self.assertEqual(cfg_ns['CANARY_PAKS'], [])
        self.assertTrue(cfg_ns['CACHE_MODEL_ON_DRIVE'])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            ns['CANARY_PAKS'] = ['PakCanary']
            strings = {
                's1': {'s': 'Release brakes.', 'scopes': ['dlc'], 'paks': ['PakCanary'], 'regions': ['uk'], 'role': 'general', 'slot': '', 'ns': ''},
                's2': {'s': 'Apply power.', 'scopes': ['dlc'], 'paks': ['PakOther'], 'regions': ['uk'], 'role': 'general', 'slot': '', 'ns': ''},
            }
            dlc_tables = {
                'slot_a': {'pak': 'PakCanary', 'region': 'uk', 'entries': [('k1', '', '', 's1')]},
                'slot_b': {'pak': 'PakOther', 'region': 'uk', 'entries': [('k2', '', '', 's2')]},
            }
            plan = ns['compute_work_plan'](
                strings, dlc_tables, {'mods': {}}, {}, {},
                reuse_drive_tm=False, reuse_official_tm=False,
            )
            self.assertEqual(plan['selected_sids'], ['s1'])


if __name__ == '__main__':
    unittest.main()
