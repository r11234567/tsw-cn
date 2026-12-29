"""Regression probes for station dependency invalidation and module-local prompts."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from tests import test_v10_refactor as fixtures
from tests.test_v10_closure import split_regions
from tools.qa_check import unpack_locres_map
from tswloc.translator import run_stage1_stations
from tswloc.workflow import TranslationWorkflow


def ordinary(meta, *_):
    meta['audit_force_items'] = []


class ContextIntegrity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fixture = fixtures.TestV10Round4ProductionHardening()
        self.make, self.client = fixture._make_wf, fixture._mock_cli

    def station_fixture(self):
        rows = [('UI/1', '1A01 Paddington to Bristol', 'timetable', ''),
                ('UI/2', 'Paddington Platform 2', 'timetable', ''),
                ('UI/3', 'Bristol Platform 3', 'timetable', '')]
        wf, _ = self.make(self.root, 'stations', rows, mutate=ordinary)
        old = wf.run_translate(client=self.client(lambda batch: [
            '帕丁屯' if r['src'] == 'Paddington' else '布里斯托尔' for r in batch]))['plan']
        rec = next(v for v in wf.storage.load_station_tm().values() if v['s'] == 'Paddington')
        return wf, old, rec

    def test_resume_rebuilds_only_affected_rows_and_checks_real_pak(self):
        wf, old, rec = self.station_fixture()
        wf.storage.append_station_tm([{**rec, 'zh': '帕丁顿'}])
        wf = TranslationWorkflow(wf.cfg)
        with self.assertRaisesRegex(RuntimeError, 'Stale station'):
            wf.run_pack(old, allow_partial=True)
        self.assertEqual(wf.plan()['cache_hits']['resumed'], 1)
        plan = wf.run_translate(client=self.client(lambda _: self.fail('unexpected model call')))['plan']
        self.assertEqual(plan['cache_hits']['resumed'], 3)
        wf.run_review(plan, client=self.client(lambda rows: ['OK' for _ in rows]))
        pak, = wf.run_pack(plan)['built_paks']
        table, = unpack_locres_map(pak).values()
        self.assertEqual(table['UI/1'][1], '1A01 帕丁顿—布里斯托尔')
        self.assertEqual(table['UI/2'][1], '帕丁顿 2 号站台')
        self.assertEqual(table['UI/3'][1], '布里斯托尔 3 号站台')

    def test_bad_current_station_is_not_resurrected_by_stage_one(self):
        wf, old, rec = self.station_fixture()
        for bad in ({'zh': 'Paddington'}, {'s': 'Crewe'}, {'zh': '帕丁顿 {x}'}):
            wf.storage.append_station_tm([{**rec, **bad}])
            plan = wf.plan()
            self.assertEqual(plan['station_queue'], [rec['k']])
            self.assertNotIn(rec['k'], plan['station_tm'])
            self.assertEqual(plan['cache_hits']['resumed'], 1)
        calls = []
        restored, _ = run_stage1_stations(plan, kb=wf.kb, rules=wf.rules, storage=wf.storage,
            client=self.client(lambda rows: calls.extend(rows) or ['帕丁顿']))
        self.assertEqual(restored[rec['k']], '帕丁顿')
        self.assertEqual([r['src'] for r in calls], ['Paddington'])

    def test_legacy_and_adopted_station_dependencies(self):
        wf, _, rec = self.station_fixture()
        row = next(v for v in wf.storage.load_ai_tm().values() if v['layer'] == 'station_assembled')
        row.pop('station_dependencies')
        wf.storage.append_ai_tm([row])
        self.assertEqual(wf.plan()['cache_hits']['resumed'], 2)
        adopt = TranslationWorkflow(replace(wf.cfg, run_tag='adopt', reuse_drive_tm=True))
        adopt.run_translate(client=self.client(lambda _: self.fail('must assemble locally')))
        saved = adopt.storage.load_ai_tm()
        self.assertTrue(all(v['layer'].endswith('_assembled') and 'station_dependencies' in v
                            for v in saved.values()))
        self.assertEqual(len(saved), 3)
        adopt.storage.append_station_tm([{'k': rec['k'], 's': 'Paddington', 'zh': '帕丁顿'}])
        self.assertEqual(adopt.plan()['cache_hits']['resumed'], 1)

    def test_editorial_draft_survives_station_correction(self):
        wf, _, rec = self.station_fixture()
        row = next(v for v in wf.storage.load_ai_tm().values() if v['layer'] == 'station_assembled')
        draft = '1A01 帕丁屯至布里斯托尔'
        wf.storage.append_ai_tm([{**row, 'zh': draft, 'layer': 'ai_review_direct'}])
        wf.storage.append_station_tm([{**rec, 'zh': '帕丁顿'}])
        plan = wf.run_translate(client=self.client(lambda _: self.fail()))['plan']
        self.assertTrue(plan['required_mandatory'])
        calls = []
        wf.run_review(plan, client=self.client(lambda rows: calls.extend(rows) or ['OK' for _ in rows]))
        updated = next(r for r in calls if r['src'] == row['s'])
        self.assertEqual(updated['station_draft'], draft)
        self.assertEqual(updated['station_terms']['Paddington'], '帕丁顿')
        self.assertIn('帕丁顿', updated['cur'])

    def test_module_and_reference_are_local_to_each_package(self):
        def mutate(meta, raw, ids):
            split_regions(meta, raw, ids)
            strings = json.loads(raw['strings.json'])
            s, = strings.values()
            s.update(mod='Vehicle:Wrong', seq=999, de='Wrong', slot_ctx={
                'PakA::PakA': {'de': 'Licht A'}, 'PakB::PakB': {'de': 'Licht B'}})
            tables = json.loads(raw['dlc_tables.json'])
            for t in tables.values():
                t['key_modules'] = {'UI/1': ['Vehicle:' + t['pak'], 7]}
            raw['dlc_tables.json'] = json.dumps(tables)
            raw['strings.json'] = json.dumps(strings)
        wf, _ = self.make(self.root, 'vehicles', [('UI/1', 'Light Controls', 'cab_ui', '')], mutate=mutate)
        for m in wf.plan()['item_meta'].values():
            self.assertEqual(m['module'], 'Vehicle:' + m['pak'])
            self.assertEqual(m['seq'], 7)
            self.assertEqual(m['references']['ref'], 'Licht ' + m['pak'][-1])

    def test_context_resets_for_roles_and_skips_forced_items(self):
        rows = [('UI/1', 'Open the passenger doors', 'objective', ''),
                ('UI/2', 'Close the passenger doors', 'objective', ''),
                ('UI/3', 'Wait for passengers', 'objective', ''),
                ('UI/4', 'Cab Heater', 'cab_ui', '')]
        def mutate(meta, raw, ids):
            meta['audit_force_items'] = [['PakA', ids['UI/2']]]
        wf, _ = self.make(self.root, 'roles', rows, mutate=mutate, batch_rows=1, max_workers=4)
        calls = []
        wf.run_translate(client=self.client(lambda batch: calls.extend(batch) or ['请操作车门']))
        self.assertEqual(len(calls), 4)
        self.assertNotIn('recent_module_translations', calls[3])
        self.assertEqual([r['src'] for r in calls[2]['recent_module_translations']], [rows[0][1]])

    def test_source_aware_normalization(self):
        wf, _ = self.make(self.root, 'normalization')
        cases = [('Throttle', '节流阀', '牵引手柄'), ('Open the Regulator', '打开节流阀', '打开节流阀'),
                 ('Junction box', '接线盒', '接线盒'), ('Junction', '接线盒', '道岔'),
                 ('Change Ends', '更换目的地', '换端'), ('Change destination', '更换目的地', '更换目的地'),
                 ('Head Shunt', '转轨', '转轨'), ('Shunt', '转轨', '调车')]
        for src, before, after in cases:
            self.assertEqual(wf.rules.normalize_post(before, source=src), after, src)
        mixed = 'The Regulator acts like the Throttle for steam locomotives.'
        zh = '蒸汽机车节流阀的作用就像内燃机车的动力阀一样。'
        self.assertEqual(wf.rules.normalize_post(zh, source=mixed), zh)
        self.assertFalse(wf.rules.translation_blockers(mixed, zh))
        self.assertTrue(wf.rules.translation_blockers('Throttle', '节流阀'))

    def test_confirmed_context_resumes_only_before_next_item(self):
        from tswloc.text_utils import text_sha16
        rows = [('UI/1', 'Open the passenger doors', 'objective', ''),
                ('UI/2', 'Wait for passengers', 'objective', ''),
                ('UI/3', 'Close the passenger doors', 'objective', '')]
        wf, ids = self.make(self.root, 'resume-window', rows, mutate=ordinary, batch_rows=1)
        keys = {m['sid']: m['tm_key'] for m in wf.plan()['item_meta'].values()}
        for key, src, _, _ in (rows[0], rows[2]):
            wf.storage.append_ai_tm([{'k': keys[ids[key]], 's': src, 'zh': '操作客门', 'layer': 'ai_llm'}])
            wf.storage.append_review_done([{'k': keys[ids[key]], 'zh_hash': text_sha16('操作客门'), 'status': 'OK'}])
        calls = []
        wf.run_translate(client=self.client(lambda batch: calls.extend(batch) or ['等候乘客']))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['recent_module_translations'], [{'src': rows[0][1], 'zh': '操作客门'}])

    def test_full_json_budget_and_role_limits(self):
        rows = [('UI/' + word, 'Visit ' + word, 'lore', '') for word in (
            'York', 'Crewe', 'Bristol', 'London', 'Cardiff', 'Leeds', 'Chester', 'Reading')]
        def mutate(meta, raw, ids):
            ordinary(meta)
            strings = json.loads(raw['strings.json'])
            for rec in strings.values():
                rec['de'] = 'Besuchen ' * 18
            raw['strings.json'] = json.dumps(strings)
        for name, limit, expected in [('cap', 3800, 6), ('body', 450, 1)]:
            wf, _ = self.make(self.root, name, rows, mutate=mutate, max_batch_chars=limit, rolling_window=0)
            calls = []
            wf.run_translate(client=self.client(lambda batch: calls.append(batch) or ['前往车站' for _ in batch]))
            self.assertEqual(max(map(len, calls)), expected)
            self.assertTrue(all(len(json.dumps(batch, ensure_ascii=False)) <= limit for batch in calls))

    def test_retried_translation_never_seeds_next_request(self):
        rows = [('UI/1', 'Open the passenger doors', 'objective', ''),
                ('UI/2', 'Close the passenger doors', 'objective', '')]
        wf, _ = self.make(self.root, 'retry', rows, mutate=ordinary, batch_rows=1)
        calls = []
        def answer(batch):
            calls.extend(batch)
            return ['Open the passenger doors' if len(calls) == 1 else '操作客门']
        wf.run_translate(client=self.client(answer))
        self.assertEqual(len(calls), 3)
        self.assertIn('retry_hint', calls[1])
        self.assertNotIn('recent_module_translations', calls[2])

    def test_unresolved_station_does_not_create_independent_service_translation(self):
        wf, _ = self.make(self.root, 'invalid', [('UI/1', '1A01 Paddington to Bristol', 'timetable', '')],
                          mutate=ordinary)
        calls = []
        def answer(batch):
            calls.extend(batch)
            return [r['src'] for r in batch]
        result = wf.run_translate(client=self.client(answer))
        self.assertEqual(result['remaining'], 1)
        self.assertTrue(all('region' in r for r in calls))
        self.assertFalse(wf.storage.load_ai_tm())
