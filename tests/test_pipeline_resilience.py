"""End-to-end checks for budget, review, re-extraction and station recovery boundaries."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import requests

from tests import test_v10_refactor as fixtures
from tests.test_context_integrity import ordinary
from tools.qa_check import unpack_locres_map
from tswloc.llm_client import OpenAICompatClient, TranslationBudget, translate_with_bisect
from tswloc.workflow import TranslationWorkflow


class PipelineResilience(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fixture = fixtures.TestV10Round4ProductionHardening()
        self.make, self.client = fixture._make_wf, fixture._mock_cli

    def reextract(self, wf, **changes):
        dst = self.root / 'reextracted.zip'
        with ZipFile(wf.cfg.input_zip) as src, ZipFile(dst, 'w') as out:
            for name in src.namelist():
                out.writestr(name, src.read(name))
            out.writestr('extra.txt', 'new snapshot')
        return TranslationWorkflow(replace(wf.cfg, input_zip=dst, **changes))

    def test_long_lore_keeps_markers_and_retry_uses_same_budget(self):
        src = 'Travel through the countryside. ' * 16 + '{Player}'
        wf, _ = self.make(self.root, 'lore', [('UI/1', src, 'lore', '')],
                          mutate=ordinary, dossier_enabled=True, token_counter=len)
        wf.dossiers = {'PakA': {'pak': 'PakA'}}
        calls = []

        def answer(system, user, opts):
            self.assertLessEqual(len(system) + len(user) + opts['max_tokens'] + 256, 8192)
            row, = json.loads(user)
            calls.append(row)
            return json.dumps(['错误' * 4000 if len(calls) == 1 else '乘坐列车穿过乡间。' * 16 + '⟦T0⟧'])

        with patch('tswloc.translator.format_dossier_block', return_value='背景档案' * 2000):
            result = wf.run_translate(client=OpenAICompatClient('', 'mock', transport=answer))
        self.assertEqual(result['remaining'], 0)
        self.assertEqual(len(calls), 2)
        self.assertIn('retry_hint', calls[1])
        self.assertNotIn('prev_bad', calls[1])
        self.assertEqual(calls[0]['src'], src.replace('{Player}', '⟦T0⟧'))
        self.assertIn('{Player}', next(iter(wf.storage.load_ai_tm().values()))['zh'])

    def test_irreducible_row_does_not_lose_siblings_or_authorize_partial(self):
        rows = [('UI/1', 'Travel through green hills. ' * 100, 'lore', ''),
                ('UI/2', 'Visit Chester', 'lore', '')]
        wf, _ = self.make(self.root, 'overflow', rows, mutate=ordinary, token_counter=len, context_tokens=5100)
        seen = []
        result = wf.run_translate(client=self.client(lambda batch: seen.extend(batch) or ['前往切斯特']))
        self.assertEqual([r['src'] for r in seen], ['Visit Chester'])
        self.assertEqual(len(result['budget_blocked']), 1)
        self.assertFalse(result['confirmed_stubborn'])
        self.assertEqual(len(wf.storage.load_ai_tm()), 1)
        wf.main_client = self.client(lambda _: self.fail('unexpected translation'))
        wf.review_client = self.client(lambda batch: ['OK' for _ in batch])
        with self.assertRaisesRegex(RuntimeError, 'context_tokens'):
            wf.run_unattended()
        self.assertFalse(list(wf.storage.releases_dir.rglob('*.pak')))

    def test_backend_size_error_splits_and_trims_but_unauthorized_bubbles(self):
        rows = [{'id': i, 'src': 'Visit Leeds', 'ref': 'Leeds besuchen'} for i in ('a', 'b')]

        def answer(batch):
            if 'ref' in batch[0]:
                resp = requests.Response()
                resp.status_code = status
                resp._content = b'context_length_exceeded'
                resp.raise_for_status()
            return ['前往利兹']

        status = 400
        args = self.client(answer), 'prompt', rows
        budget = TranslationBudget(8192, 3800)
        self.assertEqual(translate_with_bisect(*args, budget=budget), ({'a': '前往利兹', 'b': '前往利兹'}, []))
        status = 401
        with self.assertRaises(requests.HTTPError):
            translate_with_bisect(*args, budget=budget)

    def test_mandatory_only_arbitration_resumes_and_requires_explicit_decision(self):
        wf, _ = self.make(self.root, 'mandatory', arbiter_enabled=False, stage_proposals=True)
        plan = wf.run_translate(client=self.client(lambda _: ['打开乘客车门']))['plan']
        with patch.object(wf.rules, 'detect_suspicious_review_changes', side_effect=AssertionError):
            result = wf.run_review(plan, client=self.client(lambda rows: [
                self.fail('unexpected shared judge') if 'old' in r else ['请开启乘客车门', '语义调整'] for r in rows]))
        self.assertEqual(result['arbiter']['deferred'], 1)
        self.assertEqual(result['arbiter']['client'], 'unconfigured')
        self.assertEqual(result['unresolved'], 1)
        self.assertTrue(wf.storage.pending_arbitrations())
        with self.assertRaises(RuntimeError):
            wf.run_pack(plan, allow_partial=True)
        resumed = TranslationWorkflow(wf.cfg)
        calls = []
        result = resumed.run_review(client=self.client(lambda _: self.fail('unexpected critic request')),
                                    arbiter_client=self.client(lambda batch: calls.extend(batch) or [{'verdict': 'ACCEPT_NEW'}]))
        self.assertEqual(result['unresolved'], 0)
        self.assertEqual(len(calls), 1)
        self.assertIn('old', calls[0])
        pak, = resumed.run_pack()['built_paks']
        table, = unpack_locres_map(pak).values()
        self.assertEqual(table['UI/1'][1], '请开启乘客车门')

    def test_cross_input_is_opt_in_scoped_and_does_not_import_review(self):
        wf, _ = self.make(self.root, 'source', mutate=ordinary)
        wf.run_translate(client=self.client(lambda _: ['打开乘客车门']))
        wf.run_review(client=self.client(lambda _: ['OK']))
        for tag in (wf.cfg.run_tag, 'new'):
            fresh = self.reextract(wf, run_tag=tag, reuse_drive_tm=False)
            self.assertEqual(len(fresh.plan()['individual_queue']), 1)
            fresh = TranslationWorkflow(replace(fresh.cfg, reuse_drive_tm=True))
            self.assertEqual(fresh.plan()['cache_hits'], {'resumed': 0, 'reused': 1})
            self.assertFalse(fresh.storage.load_review_done())
            self.assertFalse(fresh.storage.mandatory_audit_path.exists())
        rec, = fresh.strings.values()
        rec['de'] = 'Neue Bedeutung'
        self.assertEqual(len(fresh.plan()['individual_queue']), 1)
        rec.pop('de')
        fresh.tiered_dicts = {'L1': {'passenger doors': '乘客门'}}
        self.assertEqual(len(fresh.plan()['individual_queue']), 1)
        fresh.tiered_dicts = {}
        fresh.glossary = {rec['s']: '新词典译文'}
        self.assertIn(('glossary_exact', '新词典译文'), fresh.plan()['resolved_layers'].values())
        fresh.glossary.clear()
        fresh.run_translate(client=self.client(lambda _: self.fail('unexpected model call')))
        adopted, = fresh.storage.load_ai_tm().values()
        self.assertEqual(adopted['reused_input_sha'], wf.input_sha)
        self.assertEqual(adopted['input_sha'], fresh.input_sha)
        self.assertEqual(TranslationWorkflow(replace(fresh.cfg, reuse_drive_tm=False)).plan()['cache_hits']['resumed'], 1)

    def test_cross_input_station_must_match_scope_source_and_region(self):
        wf, _ = self.make(self.root, 'scope', [('UI/1', 'Paddington Platform 2', 'timetable', '')],
                          mutate=ordinary)
        wf.run_translate(client=self.client(lambda _: ['帕丁顿']))
        rec, = wf.storage.load_station_tm().values()
        fresh = self.reextract(wf, reuse_drive_tm=True)
        self.assertFalse(fresh.storage.load_station_tm(reuse_all_runs=True))
        self.assertFalse(fresh.plan()['station_queue'])
        for bad in ({'region': 'wrong'}, {'s': 'Crewe'}, {'zh': 'Paddington'}, {'source': 'locked_dict'}):
            wf.storage.append_station_tm([{**rec, **bad}])
            self.assertEqual(fresh.plan()['station_queue'], [rec['k']])

    def test_ordinary_proposal_does_not_activate_disabled_arbiter(self):
        wf, _ = self.make(self.root, 'optional', mutate=ordinary, review_scope='all', arbiter_enabled=False)
        wf.run_translate(client=self.client(lambda _: ['打开乘客车门']))
        result = wf.run_review(client=self.client(lambda _: [['请开启乘客车门', '语义调整']]),
                               arbiter_client=self.client(lambda _: self.fail('unexpected arbitration')))
        self.assertEqual(result['staged_proposals'], 1)
        self.assertFalse(wf.storage.pending_arbitrations())

    def test_import_rechecks_bad_data_and_does_not_bypass_forced_items(self):
        for forced in (False, True):
            wf, _ = self.make(self.root, str(forced), mutate=None if forced else ordinary)
            wf.run_translate(client=self.client(lambda _: ['打开乘客车门']))
            rec, = wf.storage.load_ai_tm().values()
            if not forced:
                wf.storage.append_ai_tm([{**rec, 'zh': rec['s']}])
            fresh = self.reextract(wf, reuse_drive_tm=True)
            self.assertEqual(len(fresh.plan()['individual_queue']), 1)

    def test_station_rescue_once_for_sixty_services_then_import_and_reassemble(self):
        rows = [(f'UI/{i}', f'1A{i:02} Paddington to Bristol', 'timetable', '') for i in range(60)]
        wf, _ = self.make(self.root, 'hub', rows, mutate=ordinary)
        calls = []

        def answer(batch):
            calls.extend(batch)
            return ['布里斯托尔' if r['src'] == 'Bristol' else
                    '帕丁顿' if 'examples' in r else r['src'] for r in batch]

        self.assertEqual(wf.run_translate(client=self.client(answer))['remaining'], 0)
        self.assertEqual(sum('examples' in r for r in calls), 1)
        self.assertTrue(all(r['src'] in ('Paddington', 'Bristol') for r in calls))
        fresh = self.reextract(wf, reuse_drive_tm=True)
        self.assertFalse(fresh.plan()['station_queue'])
        result = fresh.run_translate(client=self.client(lambda _: self.fail('unnecessary station request')))
        self.assertEqual(result['remaining'], 0)
        self.assertEqual(len(fresh.storage.load_station_tm()), 2)
        self.assertTrue(all(r['layer'] == 'station_assembled' for r in fresh.storage.load_ai_tm().values()))

    def test_missing_station_full_row_requires_review_and_expires_on_correction(self):
        rows = [('UI/1', '1A01 Paddington to Bristol', 'timetable', ''),
                ('UI/2', 'Paddington Platform 2', 'timetable', '')]
        wf, _ = self.make(self.root, 'missing', rows, mutate=ordinary)

        def answer(batch):
            translations = {'Bristol': '布里斯托尔', 'Paddington': 'Paddington',
                            rows[0][1]: '1A01 帕丁屯—布里斯托尔', rows[1][1]: '帕丁屯 2 号站台'}
            for row in batch:
                if row['src'] == rows[0][1]:
                    self.assertEqual(row['station_terms'], {'Bristol': '布里斯托尔'})
                    self.assertEqual(row['unresolved_stations'], ['Paddington'])
            return [translations[r['src']] for r in batch]

        result = wf.run_translate(client=self.client(answer))
        self.assertEqual(result['remaining'], 0)
        plan = TranslationWorkflow(wf.cfg).plan()
        self.assertEqual(len(plan['required_mandatory']), 2)
        with self.assertRaises(RuntimeError):
            wf.run_pack(plan)
        wf.run_review(plan, client=self.client(lambda rows: ['OK' for _ in rows]))
        wf.run_pack(plan)
        key = next(iter(plan['item_meta'].values()))['station_keys']['Paddington']
        wf.storage.append_station_tm([{'s': 'Paddington', 'k': key, 'zh': '帕丁顿'}])
        with self.assertRaisesRegex(RuntimeError, 'Stale station'):
            wf.run_pack(plan)
        new = wf.run_translate(client=self.client(lambda _: self.fail('should assemble')))['plan']
        self.assertTrue(all('帕丁顿' in zh for _, zh in new['resolved_layers'].values()))
