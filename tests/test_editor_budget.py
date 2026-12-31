"""Stage 3 request limits, split recovery, and mandatory review safety."""
import json
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

import requests

from tests import test_v10_refactor as fixtures
from tswloc.llm_client import OpenAICompatClient
from tswloc.workflow import TranslationWorkflow


def http_error(code, message):
    response = requests.Response()
    response.status_code = code
    response._content = message.encode()
    response.raise_for_status()


class EditorBudgetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        fixture = fixtures.TestV10Round4ProductionHardening()
        self.make, self.client = fixture._make_wf, fixture._mock_cli

    def prepared(self, name, n=4):
        rows = [(f'UI/{i}', 'The passenger doors on this historic train were rebuilt in the early days '
                 f'of the railway to {town}.', 'lore', '')
                for i, town in enumerate(['York', 'Leeds', 'Cardiff', 'Chester'][:n])]
        wf, _ = self.make(self.root, name, rows, review_scope='all', polish_enabled=True,
                          review_max_workers=1)
        result = wf.run_translate(client=self.client(lambda rows: [
            '这列老式列车的乘客车门在铁路开通初期经过改造。' for _ in rows]))
        self.assertEqual(result['remaining'], 0)
        return wf

    def test_budget_counts_system_and_exact_wire_payload_for_all_three_stages(self):
        for mode in ('chars', 'tokens'):
            wf = self.prepared(mode)
            plan = wf.plan()
            for meta in plan['item_meta'].values():
                meta['references']['ref'] = 'Fahrgäste ' * 23
            wf.cfg.max_batch_chars = 680 if mode == 'chars' else 3800
            wf.cfg.context_tokens = 7000
            wf.cfg.token_counter = lambda s: 3500 * s.count('"src":') if s.startswith('[') else 800
            seen = defaultdict(list)

            def answer(system, body, opts):
                batch = json.loads(body)
                stage = 'arbiter' if 'old' in batch[0] else 'critic' if 'reasons' in batch[0] else 'polish'
                self.assertIn('ref', batch[0])
                self.assertEqual(len(batch), 1)
                if mode == 'chars':
                    self.assertLessEqual(len(body), wf.cfg.max_batch_chars)
                else:
                    self.assertLessEqual(wf.cfg.token_counter(system) + wf.cfg.token_counter(body)
                                         + opts['max_tokens'] + 256, wf.cfg.context_tokens)
                seen[stage].append(batch[0]['id'])
                return json.dumps([{'critic': ['请打开客门，等候乘客全部上车后再继续行驶。', '调整'],
                                    'arbiter': {'verdict': 'KEEP_OLD'}, 'polish': 'OK'}[stage]])

            if mode == 'chars':
                wf.cfg.token_counter = len
            result = wf.run_review(plan, client=OpenAICompatClient('', 'mock', transport=answer))
            self.assertEqual(result['unresolved'], 0)
            self.assertEqual(set(seen), {'critic', 'arbiter', 'polish'})
            for ids in seen.values():
                self.assertCountEqual(ids, plan['item_meta'])

    def test_backend_overflow_bisects_all_stages_and_preserves_ids(self):
        wf = self.prepared('split')
        wf.cfg.review_max_workers = wf.active_review_max_workers = 2
        plan = wf.plan()
        for meta in plan['item_meta'].values():
            meta['references']['ref'] = 'Türen öffnen'
        completed, splits = defaultdict(list), set()

        def answer(batch):
            row = batch[0]
            stage = 'arbiter' if 'old' in row else 'critic' if 'reasons' in row else 'polish'
            if len(batch) > 1:
                splits.add(stage)
                if stage == 'arbiter':
                    http_error(413, 'Request Entity Too Large')
                http_error(400, 'exceed_context_size_error')
            if 'ref' in row:
                http_error(400, 'context_length_exceeded')
            self.assertEqual(row['src'], plan['item_meta'][row['id']]['source'])
            self.assertTrue(row['cur'])
            completed[stage].append(row['id'])
            if stage == 'arbiter':
                self.assertTrue(row['old'])
                return [{'verdict': 'KEEP_OLD'}]
            if stage == 'critic':
                return [['请打开客门，等候乘客全部上车后再继续行驶。', '调整']]
            return ['OK']

        result = wf.run_review(plan, client=self.client(answer))
        self.assertEqual(result['unresolved'], 0)
        self.assertEqual(splits, {'critic', 'arbiter', 'polish'})
        for stage in splits:
            self.assertCountEqual(completed[stage], plan['item_meta'])
        self.assertEqual(len(wf.storage.load_polish_done()), 4)
        self.assertFalse(wf.storage.pending_arbitrations())
        wf.run_pack(plan)

    def test_split_child_is_checkpointed_before_sibling_disconnects(self):
        wf = self.prepared('interrupted', 2)
        wf.cfg.polish_enabled = False
        seen = []

        def answer(batch):
            if len(batch) > 1:
                http_error(400, 'context window exceeded')
            seen.append(batch[0]['id'])
            if len(seen) == 2:
                raise requests.ReadTimeout()
            return ['OK']

        with self.assertRaises(requests.ReadTimeout):
            wf.run_review(client=self.client(answer))
        self.assertEqual(len(wf.storage.load_replies('critic')), 1)
        self.assertFalse(wf.storage.load_review_done())
        resumed = TranslationWorkflow(wf.cfg)
        self.assertEqual(resumed.run_review(client=self.client(answer))['reviewed'], 2)
        self.assertEqual(seen[1], seen[2])
        self.assertNotEqual(seen[0], seen[2])
        self.assertFalse(wf.storage.load_replies('critic'))

    def test_oversize_critic_item_cannot_be_cleared_by_polish(self):
        wf = self.prepared('blocked', 2)
        plan = wf.plan()
        wid, good = plan['item_meta']
        wf.cfg.token_counter = lambda s: 9999 if wid in s else len(s)
        seen = []
        result = wf.run_review(plan, client=self.client(lambda batch: seen.extend(batch) or ['OK']))
        self.assertEqual(result['budget_blocked'], [wid])
        self.assertEqual(result['unresolved'], 1)
        self.assertEqual(result['reviewed'], 1)
        self.assertEqual([r['id'] for r in seen], [good, good])
        self.assertNotIn(plan['item_meta'][wid]['tm_key'], wf.storage.load_review_done())
        with self.assertRaises(RuntimeError):
            wf.run_pack(plan, allow_partial=True)
        wf.cfg.token_counter = len
        self.assertEqual(wf.run_review(plan, client=self.client(lambda _: ['OK']))['unresolved'], 0)
        wf.run_pack(plan)

    def test_arbiter_keeps_pending_and_polish_never_records_oversize_as_done(self):
        wf = self.prepared('blocked-edit', 1)
        wf.cfg.token_counter = lambda s: 9999 if '"old":' in s else len(s)
        first = wf.run_review(client=self.client(lambda _: [['请打开客门，等候乘客全部上车后再继续行驶。', '调整']]))
        self.assertEqual(first['unresolved'], 1)
        self.assertEqual(len(wf.storage.pending_arbitrations()), 1)
        self.assertFalse(wf.storage.load_review_done())
        wf.cfg.token_counter = len
        def respond(batch):
            if 'old' in batch[0]:
                return [{'verdict': 'KEEP_OLD'}]
            http_error(413, 'payload too large')
        second = wf.run_review(client=self.client(respond))
        self.assertFalse(wf.storage.pending_arbitrations())
        self.assertEqual(second['unresolved'], 0)
        self.assertEqual(len(second['polish']['budget_blocked']), 1)
        self.assertFalse(wf.storage.load_polish_done())

    def test_dossier_is_optional_but_source_terminology_and_draft_are_preserved(self):
        wf = self.prepared('dossier', 1)
        wf.cfg.dossier_enabled = True
        wf.cfg.polish_enabled = False
        wf.dossiers = {'PakA': {'pak': 'PakA'}}
        plan = wf.plan()
        plan['match_terms_for'] = lambda *_: {'passenger doors': '乘客车门'}
        def answer(system, body, _opts):
            self.assertNotIn('oversize', system)
            row, = json.loads(body)
            self.assertEqual(row['terms'], {'passenger doors': '乘客车门'})
            self.assertEqual(row['cur'], plan['resolved_layers'][row['id']][1])
            return '["OK"]'
        with patch('tswloc.workflow.format_dossier_block', return_value='oversize' * 2500):
            result = wf.run_review(plan, client=OpenAICompatClient('', 'mock', transport=answer))
        self.assertEqual(result['reviewed'], 1)

    def test_non_context_http_errors_are_not_retried(self):
        wf = self.prepared('schema', 2)
        for status in (400, 401, 429, 503):
            calls = []
            with self.assertRaises(requests.HTTPError):
                wf.run_review(client=self.client(lambda batch: calls.append(batch) or http_error(status, 'invalid model')))
            self.assertEqual(len(calls), 1)
            self.assertFalse(wf.storage.load_review_done())
