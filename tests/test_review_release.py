"""Regression coverage for the final reviewed text, input context and expensive fallbacks."""
import json
import tempfile
import unittest
from pathlib import Path

from tests import test_v10_refactor as fixtures
from tests.test_context_integrity import ordinary
from tools.qa_check import unpack_locres_map
from tswloc.text_utils import input_context_coverage, text_sha16
from tswloc.workflow import TranslationWorkflow


class ReviewRelease(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        fixture = fixtures.TestV10Round4ProductionHardening()
        self.make, self.client = fixture._make_wf, fixture._mock_cli

    def title(self, name):
        src = 'Pains, Trains & Elf Ordeals'
        wf, ids = self.make(self.root, name, [('UI/1', src, 'general', '')])
        plan = wf.plan()
        sid = ids['UI/1']
        self.assertEqual(sid, '001109e1a8e35a1c')
        raw = '苦难, 火车与精灵的考验'
        plan['resolved_layers'][sid] = ('ai_llm', raw)
        plan['resolved_scoped']['PakA', sid] = raw
        return wf, plan, sid, raw

    def test_critic_ok_hash_describes_emitted_text_and_rejects_changes(self):
        wf, plan, sid, raw = self.title('ok')
        key = plan['item_meta'][sid]['tm_key']
        wf.storage.append_review_done([{'k': key, 'status': 'OK', 'zh_hash': text_sha16(raw)}])
        seen = []
        wf.run_review(plan, client=self.client(lambda rows: seen.extend(rows) or ['OK']))
        final = '苦难，火车与精灵的考验'
        self.assertEqual(seen[0]['cur'], final)
        self.assertEqual(wf.storage.load_review_done()[key]['zh_hash'], text_sha16(final))
        wf.run_review(plan, client=self.client(lambda _: self.fail('unchanged verdict')))
        pak, = wf.run_pack(plan)['built_paks']
        table, = unpack_locres_map(pak).values()
        self.assertEqual(table['UI/1'][1], final)
        plan['resolved_scoped']['PakA', sid] = '审后被替换的译文'
        with self.assertRaisesRegex(RuntimeError, '必审覆盖不完整'):
            wf.run_pack(plan)

    def test_keep_old_handles_raw_plan_and_explicit_shared_arbiter(self):
        wf, plan, sid, raw = self.title('keep')
        wf.cfg.arbiter_enabled = False
        wf.cfg.allow_shared_arbiter = True
        def judge(rows):
            if 'old' not in rows[0]:
                return [['与精灵一起乘车的艰辛', '改写']]
            self.assertEqual(rows[0]['old'], raw.replace(', ', '，'))
            return [{'verdict': 'KEEP_OLD'}]
        result = wf.run_review(plan, client=self.client(judge))
        self.assertEqual(result['arbiter']['client'], 'review')
        self.assertEqual(result['arbiter']['reverted'], 1)
        self.assertFalse(result['unresolved'])
        wf.run_pack(plan)

    def test_missing_hub_retries_without_whole_services_and_resumes(self):
        rows = [(f'UI/{i}', f'1A{i:02} Paddington to Bristol', 'timetable', '') for i in range(60)]
        rows.append(('UI/Other', 'Visit Chester', 'general', ''))
        wf, _ = self.make(self.root, 'hub', rows, mutate=ordinary, max_heal_rounds=2)
        calls = []
        def answer(batch):
            calls.extend(batch)
            return [{'Paddington': 'Paddington', 'Bristol': '布里斯托尔',
                     'Visit Chester': '前往切斯特'}[r['src']] for r in batch]
        result = wf.run_translate(client=self.client(answer))
        self.assertEqual(sum('examples' in r for r in calls), 2)
        self.assertFalse(result['confirmed_stubborn'])
        self.assertEqual(result['remaining'], 60)
        self.assertEqual(list(result['blocked_stations'].values()), [{'source': 'Paddington', 'rows': 60}])
        self.assertEqual(len(wf.storage.load_ai_tm()), 1)
        resumed = TranslationWorkflow(wf.cfg)
        result = resumed.run_translate(client=self.client(lambda rows: ['帕丁顿']))
        self.assertFalse(result['blocked_stations'])
        self.assertEqual(result['remaining'], 0)
        self.assertEqual(sum(r['layer'] == 'station_assembled' for r in resumed.storage.load_ai_tm().values()), 60)

    def test_station_limit_zero_prevents_automatic_partial_release(self):
        wf, _ = self.make(self.root, 'cost', [('UI/1', 'Paddington Platform 2', 'timetable', '')],
                          mutate=ordinary, station_fallback_limit=0, max_heal_rounds=2)
        calls = []
        wf.main_client = self.client(lambda rows: calls.extend(rows) or [r['src'] for r in rows])
        wf.review_client = self.client(lambda _: self.fail('no completed translations'))
        with self.assertRaisesRegex(RuntimeError, 'station_fallback_limit'):
            wf.run_unattended()
        self.assertEqual(sum('examples' in r for r in calls), 2)
        self.assertTrue(all(r['src'] == 'Paddington' for r in calls))
        self.assertFalse(list(wf.storage.releases_dir.rglob('*.pak')))

    def test_legacy_neighbors_are_scoped_and_repeated_controls_ignored(self):
        rows = [('UI/a', 'Cab Lights', 'cab_ui', ''), ('UI/b', 'On', 'cab_ui', ''),
                ('UI/c', 'Low', 'cab_ui', ''), ('UI/d', 'Low', 'cab_ui', '')]
        wf, ids = self.make(self.root, 'legacy', rows, mutate=ordinary)
        plan = wf.plan()
        self.assertEqual(plan['item_meta'][ids['UI/b']]['references']['neighbors'], ['Cab Lights', 'Low'])
        self.assertNotIn('neighbors', plan['item_meta'][ids['UI/c']]['references'])
        self.assertIn('notice', wf.plan_summary(plan)['context'])
        self.assertEqual(input_context_coverage({'a': {'slot_ctx': {
            'A::Panel': {'neighbors': ['Lights']}, 'B::Panel': {'neighbors': ['Brakes']}}}}),
            {'slot_strings': 1, 'neighbor_strings': 1})

    def test_scoped_neighbors_win_over_legacy_table_inference(self):
        def mutate(meta, raw, ids):
            meta['slot_context_version'] = 1
            strings = json.loads(raw['strings.json'])
            strings[ids['UI/b']]['slot_ctx'] = {'PakA::PakA': {'neighbors': ['Switch']}}
            raw['strings.json'] = json.dumps(strings)
        wf, ids = self.make(self.root, 'current', [('UI/a', 'Cab Lights', 'cab_ui', ''),
                                                   ('UI/b', 'On', 'cab_ui', '')], mutate=mutate)
        plan = wf.plan()
        self.assertEqual(plan['item_meta'][ids['UI/b']]['references']['neighbors'], ['Switch'])
        stats = wf.plan_summary(plan)['context']
        self.assertNotIn('notice', stats)
        self.assertEqual(stats['neighbor_strings'], 1)
