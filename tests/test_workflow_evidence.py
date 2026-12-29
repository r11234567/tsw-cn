"""Regression cases for review escalation, language hints and verifiable wiki sources."""
import json
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from tests import test_v10_refactor as fixtures
from tests.test_v10_closure import split_regions
from tools.qa_check import unpack_locres_map
from tswloc.dossier import build_dossier, format_dossier_block
from tswloc.llm_client import OpenAICompatClient
from tswloc.reviewer import run_polish_stage, select_review_candidates
from tswloc.text_utils import infer_text_role, is_valid_translation, match_term_spans, text_sha16
from tswloc.workflow import TranslationWorkflow


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fixture = fixtures.TestV10Round4ProductionHardening()
        self.make = fixture._make_wf
        self.mock = fixture._mock_cli

    def retention(self, name, suffix='', **cfg):
        source = 'Press the Service Retention button' + suffix
        wf, _ = self.make(self.root, name, [('UI/1', source, 'objective', '')], **cfg)
        wf.main_client = self.mock(lambda rows: ['按下保持制动按钮' + ('⟦T0⟧' if suffix else '')])
        wf.review_client = self.mock(lambda rows: [['按下服务保持按钮', '术语']])
        return wf

    def test_mandatory_proposal_needs_independent_verdict(self):
        wf = self.retention('disabled', arbiter_enabled=False)
        plan = wf.run_translate()['plan']
        result = wf.run_review(plan)
        self.assertEqual(result['unresolved'], 1)
        self.assertFalse(wf.storage.load_review_done())
        self.assertTrue(wf.storage.proposals_csv_path.is_file())
        with self.assertRaises(RuntimeError):
            wf.run_pack(plan, allow_partial=True)
        wf = TranslationWorkflow(wf.cfg)
        with self.assertRaises(RuntimeError):
            wf.run_pack()
        self.assertFalse(list(wf.storage.releases_dir.rglob('*.pak')))

    def test_old_staged_record_is_not_clearance(self):
        wf = self.retention('old')
        plan = wf.run_translate()['plan']
        meta, = plan['item_meta'].values()
        wf.storage.append_review_done([{'k': meta['tm_key'], 'status': 'staged',
                                        'zh_hash': text_sha16('按下保持制动按钮')}])
        wf.storage.merge_mandatory_audit_state(upserts=[])
        with self.assertRaises(RuntimeError):
            wf.run_pack(plan)
        self.assertEqual(len(select_review_candidates(plan, rules=wf.rules, storage=wf.storage)), 1)

    def test_approved_repair_reaches_real_pak_and_preserves_trailing_tab(self):
        for name, suffix in [('plain', ''), ('tab', '\t')]:
            with self.subTest(name=name):
                wf = self.retention(name, suffix)
                wf.arbiter_client = self.mock(lambda rows: [{'verdict': 'ACCEPT_NEW'}])
                result = wf.run()
                self.assertEqual(result['review']['arbiter']['accepted'], 1)
                self.assertEqual(result['review']['unresolved'], 0)
                pak, = result['pack']['built_paks']
                table, = unpack_locres_map(pak).values()
                self.assertEqual(table['UI/1'][1], '按下服务保持按钮' + suffix)
                self.assertEqual(next(iter(TranslationWorkflow(wf.cfg).plan()['resolved_scoped'].values())),
                                 '按下服务保持按钮' + suffix)
        self.assertFalse(is_valid_translation('Open\t{value}', '打开{value}'))
        self.assertFalse(is_valid_translation('Open {value}\t', '打开\t'))

    def test_missing_edge_tab_restored_without_forgiving_interior_tokens(self):
        from tswloc.translator import _restore_candidate
        from tswloc.text_utils import mask_protected
        source = 'Open {door}\t'
        _, tokens = mask_protected(source)
        self.assertEqual(_restore_candidate(source, '打开⟦T0⟧', tokens), '打开{door}\t')
        self.assertIsNone(_restore_candidate(source, '打开', tokens))
        source = 'Open\tDoor\t'
        _, tokens = mask_protected(source)
        self.assertIsNone(_restore_candidate(source, '打开门', tokens))

    def test_station_endpoint_and_cached_review(self):
        src = '1A01 Paddington to Bristol'
        wf, _ = self.make(self.root, 'station', [('UI/1', src, 'timetable', '')],
                          mutate=lambda m, *_: m.update(audit_force_items=[]))
        plan = wf.plan()
        wid, = plan['item_meta']
        plan['resolved_layers'][wid] = ('station_assembled', '1A01 帕丁顿—布里斯托尔')
        for atom in ('Paddington', 'Bristol', 'Pad'):
            picks = select_review_candidates(plan, rules=wf.rules, storage=wf.storage, low_conf_stations={atom})
            self.assertEqual(any('sel_low_confidence_station' in r['reasons'] for r in picks), atom != 'Pad')
        wf.main_client = self.mock(lambda rows: ['帕' if r['src'] == 'Paddington' else '布里斯托尔' for r in rows])
        tr = wf.run_translate()
        self.assertEqual(tr['remaining'], 0)
        wf = TranslationWorkflow(wf.cfg)
        calls = []
        wf.run_review(client=self.mock(lambda rows: calls.extend(rows) or ['OK']))
        self.assertIn('sel_low_confidence_station', calls[0]['reasons'])

    def test_references_reach_all_passes(self):
        history = {'reason': '核对操作对象', 'prev_bad': '打开车门'}
        def mutate(meta, raw, ids):
            meta['routes'] = {'countries': {'PakA': 'uk'}}
            meta['audit_force_meta'] = {'PakA::' + ids['UI/1']: history}
            raw['dictionaries.json'] = json.dumps({'L1': {'DSD button': 'DSD 按钮'}})
            strings = json.loads(raw['strings.json'])
            for row in strings.values():
                row['de'] = 'DSD prüfen'
            raw['strings.json'] = json.dumps(strings)
        wf, _ = self.make(self.root, 'refs', [('UI/1', 'Check the DSD button', 'objective', '')], mutate=mutate)
        calls = []
        def invoke(rows):
            calls.append(rows[0])
            if 'old' in rows[0]:
                return [{'verdict': 'KEEP_OLD'}]
            if 'cur' in rows[0]:
                return [['开始作业', '修改']] if 'reasons' in rows[0] else ['OK']
            return ['检查 DSD 按钮']
        cli = self.mock(invoke)
        wf.preview(client=cli)
        plan = wf.run_translate(client=cli)['plan']
        wf.run_review(plan, client=cli)
        run_polish_stage(plan, kb=wf.kb, rules=wf.rules, storage=wf.storage, client=cli,
                         general_min_chars=1, general_min_words=1)
        self.assertEqual(len(calls), 5)
        for row in calls:
            self.assertEqual(row['ref'], 'DSD prüfen')
            self.assertIn('DSD', row['rail_ref'])
            self.assertEqual(row['pak'], 'PakA')
            self.assertEqual(row['ctx'], 'UK | PakA')
            self.assertEqual(row['role'], 'objective')
            self.assertEqual(row['terms']['DSD button'], 'DSD 按钮')
            self.assertEqual(row['audit_force_meta'], history)
        self.assertIn('hint', calls[2])
        self.assertIn('audit_force', calls[2]['reasons'])
        self.assertEqual(calls[2]['cur'], '检查 DSD 按钮')
        self.assertEqual(calls[3]['prev_note'], '修改')
        self.assertEqual(calls[4]['cur'], calls[2]['cur'])
        self.assertNotIn('zh', calls[4])

    def test_audit_history_scoped_even_for_same_region_and_retries(self):
        history = {'reason': '先后次序错误', 'prev_bad': '先关门'}
        def mutate(meta, raw, ids):
            split_regions(meta, raw, ids)
            meta['routes']['countries']['PakB'] = 'uk'
            meta['audit_force_meta'] = {'PakB::' + ids['UI/1']: history}
        wf, _ = self.make(self.root, 'audit-context', mutate=mutate)
        plan = wf.plan()
        rows = {m['pak']: m for m in plan['item_meta'].values()}
        self.assertEqual(set(rows), {'PakA', 'PakB'})
        self.assertNotIn('audit_force_meta', rows['PakA']['references'])
        wf = TranslationWorkflow(replace(wf.cfg, canary_paks=['PakB']))
        only, = wf.plan()['item_meta'].values()
        self.assertEqual(only['tm_key'], rows['PakB']['tm_key'])
        calls = []
        def respond(batch):
            calls.extend(batch)
            return ['Open the passenger doors' if len(calls) == 1 else '打开乘客车门']
        wf.run_translate(client=self.mock(respond))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]['prev_bad'], 'Open the passenger doors')
        for row in calls:
            self.assertEqual(row['audit_force_meta'], history)

    def test_neighbor_slot_scope_and_mod_extraction(self):
        from extract_pack import _neighbors_at
        table = [(i, (0, s)) for i, s in enumerate(['Doors', 'Light', 'On', 'Light', 'Off', 'Brake'])]
        neighbors = _neighbors_at(table, 2, 'On', is_mod=True)
        self.assertEqual(neighbors, ['Doors', 'Light', 'Off'])
        self.assertFalse(_neighbors_at(table, 0, 'Read the briefing'))
        def mutate(meta, raw, ids):
            split_regions(meta, raw, ids)
            strings = json.loads(raw['strings.json'])
            strings[ids['UI/1']].update(de='Ein', slot_ctx={
                'PakA::Panel': {'de': 'Ein', 'neighbors': []},
                'PakA::Lights': {'de': 'Ein', 'neighbors': neighbors},
                'PakB::Other': {'de': '', 'neighbors': ['Engine']},
            })
            raw['strings.json'] = json.dumps(strings)
        wf, _ = self.make(self.root, 'neighbors', [('UI/1', 'On', 'cab_ui', '')], mutate=mutate)
        calls = []
        cli = self.mock(lambda rows: calls.extend(rows) or ['开启' for _ in rows])
        plan = wf.run_translate(client=cli)['plan']
        wf.run_review(plan, client=self.mock(lambda rows: calls.extend(rows) or ['OK' for _ in rows]))
        self.assertTrue(any('cur' in row for row in calls))
        for row in calls:
            self.assertEqual(row['neighbors'], neighbors if row['pak'] == 'PakA' else ['Engine'])
            self.assertEqual(row.get('ref'), 'Ein' if row['pak'] == 'PakA' else None)

    def test_legacy_role_and_rail_term_boundaries(self):
        src = ('AWS has forced a penalty brake, reset AWS and wait until penalty duration '
               'times out to begin taking power again.')
        self.assertEqual(infer_text_role(src), 'objective')
        self.assertEqual(infer_text_role('The penalty brake was introduced in 1980. It was widely used.'), 'lore')
        wf, _ = self.make(self.root, 'old-role', [('UI/1', src, 'lore', '')])
        meta, = wf.plan()['item_meta'].values()
        self.assertEqual(meta['role'], 'objective')
        prompt = wf.kb.render_role_system_prompt(meta['role'])
        self.assertIn('任务目标', prompt)
        self.assertIn('recent_module_translations', prompt)
        self.assertNotIn('<recent_module_translations>', prompt)
        self.assertNotIn('"id":0', prompt)
        terms = {'GBRF66': 'GBRF66', 'Branded FCA': '涂装 FCA', 'FCA': 'FCA', 'Class 70': 'Class 70'}
        spans = match_term_spans('GBRF66_Branded FCAx28_Extra', terms)
        self.assertEqual({sp.term for sp in spans}, {'GBRF66', 'Branded FCA'})
        self.assertFalse(match_term_spans('XGBRF66_FCAx28A_Class 700_Class 70/1', terms))

    def test_shared_station_does_not_claim_one_package(self):
        def mutate(meta, raw, ids):
            split_regions(meta, raw, ids)
            meta['routes']['countries']['PakB'] = 'uk'
            meta['audit_force_items'] = []
        src = '1A01 Paddington to Bristol'
        wf, _ = self.make(self.root, 'shared-station', [('UI/1', src, 'timetable', '')], mutate=mutate)
        calls = []
        def translate(rows):
            calls.extend(rows)
            return ['帕丁顿' if r['src'] == 'Paddington' else '布里斯托尔' for r in rows]
        wf.run_translate(client=self.mock(translate))
        self.assertEqual(len(calls), 2)
        for row in calls:
            self.assertEqual(row['paks'], ['PakA', 'PakB'])
            self.assertNotIn('pak', row)
            self.assertEqual(row['ctx'], 'uk | PakA | PakB')

    def test_verified_dossier_isolated_during_review(self):
        from tswloc.dossier import SCHEMA
        wf, _ = self.make(self.root, 'wiki-review', mutate=split_regions,
                          dossier_enabled=True, review_scope='all')
        wf.dossiers['PakA'] = {
            'schema_version': SCHEMA, 'pak': 'PakA', 'verified': True, 'terms': {'Route': '线路甲'},
            'sources': {'Route': {'extract': 'Verified route', 'url': 'https://en.wikipedia.org/?curid=1'}},
        }
        plan = wf.run_translate(client=self.mock(lambda rows: ['打开乘客车门' for _ in rows]))['plan']
        seen = {}
        def transport(system, body, _):
            rows = json.loads(body)
            for r in rows:
                seen[r['pak']] = '线路甲' in system
            return json.dumps({r['id']: ['OK'] for r in rows})
        wf.run_review(plan, client=OpenAICompatClient('', 'mock', transport=transport))
        self.assertEqual(seen, {'PakA': True, 'PakB': False})

    def dossier(self, wf, judge):
        def model(prompt, payload):
            if prompt == wf.kb.render_prompt('dossier_plan'):
                return json.dumps({'route_queries': ['Great Western Main Line']})
            return json.dumps(judge(json.loads(payload)))
        return build_dossier('GWE', ['Paddington'], kb=wf.kb, dossier_dir=wf.storage.dossiers_dir, llm_call=model)

    def test_no_http_evidence_or_old_cache_never_injected(self):
        wf, _ = self.make(self.root, 'no-wiki')
        wf.storage.dossiers_dir.mkdir(parents=True, exist_ok=True)
        old = {'schema_version': 2, 'pak': 'GWE', 'verified': True, 'summary': 'invented'}
        (wf.storage.dossiers_dir / 'GWE.json').write_text(json.dumps(old), encoding='utf8')
        self.assertFalse(format_dossier_block(old))
        with patch('tswloc.dossier.requests.get', side_effect=requests.Timeout()) as get:
            for _ in range(2):
                d = self.dossier(wf, lambda _: self.fail('no evidence was fetched'))
                self.assertFalse(d['verified'])
                self.assertFalse(format_dossier_block(d))
            self.assertEqual(get.call_count, 2)

    def test_evidence_query_scope_cache_and_rejection(self):
        title = 'Great Western Main Line'
        page = {'title': title, 'pageid': 42, 'extract': 'Line from Paddington to Bristol.'}
        response = Mock()
        response.json.return_value = {'query': {'pages': [page]}}
        def verify(payload):
            self.assertEqual(payload['candidates'][title]['extract'], page['extract'])
            return {'route_brief': '大西部干线', 'verified_notes': {
                title: {'usable': True, 'summary': '大西部干线'}, 'fake': {'usable': True, 'summary': '虚构'}}}
        with patch('tswloc.dossier.requests.get', return_value=response) as get:
            wf, _ = self.make(self.root, 'wiki')
            d = self.dossier(wf, verify)
            self.assertTrue(d['verified'])
            self.assertEqual(set(d['terms']), {title})
            self.assertIn('curid=42', d['sources'][title]['url'])
            self.assertEqual(self.dossier(wf, verify), d)
            get.assert_called_once()
            self.assertEqual(get.call_args.kwargs['params']['titles'], title)
            self.assertNotIn('Paddington', str(get.call_args))
            w2, _ = self.make(self.root, 'other')
            rejected = self.dossier(w2, lambda _: {'route_brief': 'invented', 'verified_notes': {}})
            self.assertFalse(rejected['verified'])
            self.assertFalse(format_dossier_block(rejected))
            approved = self.dossier(w2, verify)
            self.assertTrue(approved['verified'])
            self.assertEqual(get.call_count, 3)

    def test_same_work_root_rebuilds_dossier_from_new_sources(self):
        old, _ = self.make(self.root, 'shared', dossier_enabled=True, reuse_drive_tm=False)
        new = TranslationWorkflow(replace(old.cfg, run_tag='next'))
        def generate(wf, title):
            def llm(prompt, body):
                if prompt == wf.kb.render_prompt('dossier_plan'):
                    return json.dumps({'route_queries': [title]})
                self.assertEqual(list(json.loads(body)['candidates']), [title])
                return json.dumps({'route_brief': title, 'verified_notes': {
                    title: {'usable': True, 'summary': title}}})
            return wf.prepare_dossiers(llm_call=llm)['PakA']
        def wiki(url, **kwargs):
            title = kwargs['params']['titles']
            result = Mock()
            result.json.return_value = {'query': {'pages': [
                {'title': title, 'pageid': 1 if title == 'OLD' else 2, 'extract': title}]}}
            return result
        with patch('tswloc.dossier.requests.get', side_effect=wiki) as get:
            self.assertEqual(generate(old, 'OLD')['summary'], 'OLD')
            self.assertEqual(generate(new, 'NEW')['summary'], 'NEW')
            self.assertEqual(get.call_count, 2)
