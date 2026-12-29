"""Regression cases for review escalation, language hints and verifiable wiki sources."""
import json
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from tests import test_v10_refactor as fixtures
from tools.qa_check import unpack_locres_map
from tswloc.dossier import build_dossier, format_dossier_block
from tswloc.reviewer import run_polish_stage, select_review_candidates
from tswloc.text_utils import is_valid_translation, text_sha16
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
        def mutate(meta, raw, ids):
            meta['routes'] = {'countries': {'PakA': 'uk'}}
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
            if 'zh' in rows[0]:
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
