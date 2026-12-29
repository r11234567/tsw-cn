"""Production workflow regression cases with offline models and real PAK round trips."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import tests.test_v10_refactor as fixtures
from tswloc.llm_client import OpenAICompatClient, ResponseProtocolError, aligned_response
from tswloc.locres import read
from tswloc.reviewer import _arbiter_verdict, run_polish_stage
from tswloc.storage import RunStorage
from tswloc.workflow import TranslationWorkflow


def ordinary(meta, raw, ids):
    meta['audit_force_items'] = []


def split_regions(meta, raw, ids):
    sid, = ids.values()
    strings = json.loads(raw['strings.json'])
    strings[sid]['paks'] = ['PakA', 'PakB']
    tables = json.loads(raw['dlc_tables.json'])
    slot, = tables
    tables[slot.replace('PakA', 'PakB')] = {**tables[slot], 'pak': 'PakB'}
    raw['strings.json'] = json.dumps(strings)
    raw['dlc_tables.json'] = json.dumps(tables)
    meta['routes'] = {'countries': {'PakA': 'uk', 'PakB': 'de'}}
    meta['audit_force_items'] = [['PakB', sid]]


class WorkflowClosure(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        fixture = fixtures.TestV10Round4ProductionHardening()
        self.make = fixture._make_wf
        self.mock = fixture._mock_cli

    def unpack(self, wf, result):
        pak, = result['built_paks']
        out = Path(tempfile.mkdtemp(dir=self.root))
        subprocess.run([str(wf.cfg.repak_bin), 'unpack', str(pak), '-o', str(out), '-q'], check=True)
        return {f.relative_to(out).as_posix(): read(f)['UI/1'][1] for f in out.rglob('*.locres')}

    def test_full_and_reverse_pilots_across_restart(self):
        translations = {'PakA': '请等候下班列车', 'PakB': '请等待下一班车'}
        rows = [('UI/1', 'Please wait for the next service', 'objective', '')]
        for order in (['PakA', 'PakB'], ['PakB', 'PakA']):
            wf, _ = self.make(self.root, order[0], rows=rows, mutate=split_regions, review_scope='all')
            expected = {m['pak']: wid for wid, m in wf.plan()['item_meta'].items()}
            self.assertEqual(len(set(expected.values())), 2)
            self.assertTrue(all(wid.startswith('reg:') for wid in expected.values()))
            for pk in order:
                wf.cfg.canary_paks = [pk]
                wf = TranslationWorkflow(wf.cfg)
                self.assertEqual(list(wf.plan()['item_meta']), [expected[pk]])
                wf.main_client = self.mock(lambda rows: [translations[r['pak']] for r in rows])
                wf.review_client = self.mock(lambda rows: {r['id']: ['OK'] for r in rows})
                result = wf.run()
                self.assertEqual(result['review']['reviewed'], 1)
                self.assertEqual(list(self.unpack(wf, result['pack']).values()), [translations[pk]])
            wf.cfg.canary_paks = []
            wf = TranslationWorkflow(wf.cfg)
            self.assertFalse(wf.plan()['individual_queue'])
            values = self.unpack(wf, wf.run_pack())
            self.assertEqual(len(values), 2)
            for slot, zh in values.items():
                self.assertEqual(zh, translations[next(pk for pk in translations if pk in slot)])

    def test_arbitration_survives_process_exit(self):
        wf, _ = self.make(self.root, 'restart', review_scope='all')
        # Stop the first interpreter after a real critic stage and a simulated timeout.
        code = """
import sys, json, requests
from pathlib import Path
from tswloc.workflow import TranslationWorkflow, WorkflowConfig
from tswloc.llm_client import OpenAICompatClient
wf = TranslationWorkflow(WorkflowConfig(input_zip=Path(sys.argv[1]), work_root=Path(sys.argv[2]),
                                         repak_bin=Path('tools/repak.exe'), run_tag='restart', review_scope='all'))
def offline(system, user, opts):
    if 'old' in json.loads(user)[0]:
        raise requests.ReadTimeout()
    return sys.argv[3] if 'cur' in json.loads(user)[0] else sys.argv[4]
cli = OpenAICompatClient('', 'mock', transport=offline)
plan = wf.run_translate(client=cli)['plan']
try:
    wf.run_review(plan, client=cli)
except requests.ReadTimeout:
    sys.exit(0)
sys.exit(1)
"""
        subprocess.run([sys.executable, '-B', '-c', code, str(wf.cfg.input_zip), str(wf.cfg.work_root),
                        json.dumps([['开始作业', 'change']]), json.dumps(['打开乘客车门'])],
                       cwd=Path(__file__).resolve().parents[1], check=True)
        wf = TranslationWorkflow(wf.cfg)
        self.assertEqual(len(wf.storage.pending_arbitrations()), 1)
        self.assertFalse(wf.storage.load_review_done())
        with self.assertRaisesRegex(RuntimeError, 'arbitration'):
            wf.run_pack(allow_partial=True)
        def finish(rows):
            self.assertIn('old', rows[0])
            return [{'verdict': 'KEEP_OLD'}]
        self.assertEqual(wf.run_review(client=self.mock(finish))['arbiter']['reverted'], 1)
        self.assertFalse(wf.storage.pending_arbitrations())
        self.assertEqual(list(self.unpack(wf, wf.run_pack()).values()), ['打开乘客车门'])

    def test_two_region_arbiter_reorders_by_work_id(self):
        wf, _ = self.make(self.root, 'dual', mutate=split_regions, review_scope='all', stage_proposals=False)
        wf.main_client = self.mock(lambda rows: ['打开乘客车门' for r in rows])
        def judge(rows):
            if 'old' not in rows[0]:
                return {r['id']: ['开始作业', 'change'] for r in rows}
            self.assertEqual(len({r['id'] for r in rows}), 2)
            self.assertEqual({r['pak']: r['ctx'] for r in rows}, {'PakA': 'UK | PakA', 'PakB': 'DE-AT | PakB'})
            return [{'id': r['id'], 'verdict': 'KEEP_OLD' if r['pak'] == 'PakA' else 'REWRITE',
                     'zh': r['old'] if r['pak'] == 'PakA' else '开启乘客车门'} for r in reversed(rows)]
        wf.review_client = self.mock(judge)
        result = wf.run()
        self.assertEqual(result['review']['arbiter']['flagged'], 2)
        found = self.unpack(wf, result['pack'])
        self.assertEqual(len(found), 2)
        for slot, zh in found.items():
            self.assertEqual(zh, '打开乘客车门' if 'PakA' in slot else '开启乘客车门')

    def test_restart_after_tm_write_replays_durable_decision(self):
        wf, _ = self.make(self.root, 'interrupt', review_scope='all', stage_proposals=False)
        plan = wf.run_translate(client=self.mock(lambda rows: ['打开乘客车门']))['plan']
        def judge(rows):
            if 'old' in rows[0]:
                return [{'verdict': 'REWRITE', 'zh': '开启乘客车门'}]
            return [['开始作业', 'change']]
        with patch.object(wf.storage, 'append_arbiter_done', side_effect=OSError('interrupted')):
            with self.assertRaisesRegex(OSError, 'interrupted'):
                wf.run_review(plan, client=self.mock(judge))
        wf = TranslationWorkflow(wf.cfg)
        self.assertEqual(next(iter(wf.plan()['resolved_scoped'].values())), '开启乘客车门')
        wf.run_review(client=self.mock(lambda rows: self.fail('decision already persisted')))
        self.assertFalse(wf.storage.pending_arbitrations())
        self.assertEqual(list(self.unpack(wf, wf.run_pack()).values()), ['开启乘客车门'])

    def test_polish_rejects_mixed_ids_then_reorders(self):
        wf, _ = self.make(self.root, 'polish', mutate=split_regions)
        plan = wf.run_translate(client=self.mock(lambda rows: ['打开乘客车门' for r in rows]))['plan']
        def polish(fn):
            return run_polish_stage(plan, kb=wf.kb, rules=wf.rules, storage=wf.storage,
                                    client=self.mock(fn), general_min_chars=1, general_min_words=1,
                                    stage_proposals=False)
        with self.assertRaises(ResponseProtocolError):
            polish(lambda rows: [{'id': rows[0]['id'], 'ok': True}, {'ok': True}])
        self.assertFalse(wf.storage.load_polish_done())
        uk, = [wid for wid, m in plan['item_meta'].items() if m['pak'] == 'PakA']
        polish(lambda rows: [{'id': r['id'], 'zh': '开启乘客车门' if r['id'] == uk else '打开乘客车门'}
                             for r in reversed(rows)])
        self.assertEqual({pk: zh for (pk, _), zh in plan['resolved_scoped'].items()},
                         {'PakA': '开启乘客车门', 'PakB': '打开乘客车门'})

    def test_last_minute_key_edit_cannot_replace_reviewed_text(self):
        wf, _ = self.make(self.root, 'edited')
        plan = wf.run_translate(client=self.mock(lambda rows: ['打开乘客车门']))['plan']
        wf.run_review(plan, client=self.mock(lambda rows: ['OK']))
        slot, = wf.dlc_tables
        key, h, _, sid = wf.dlc_tables[slot]['entries'][0][:4]
        plan['key_edits'][slot, key] = {'edit': [h, wf.strings[sid]['s'], '另一条译文', '']}
        with self.assertRaisesRegex(RuntimeError, 'differs from reviewed'):
            wf.run_pack(plan)

    def test_partial_is_not_an_audit_waiver(self):
        wf, _ = self.make(self.root, 'diagnosis', review_enabled=False, require_audit_file=False)
        with self.assertRaises(RuntimeError):
            wf.run_pack(allow_partial=True)
        wf.cfg.allow_partial = True
        result = wf.run_pack()
        self.assertTrue(result['diagnostic_only'])
        pak, = result['built_paks']
        self.assertTrue(pak.name.startswith('DIAGNOSTIC-'))
        self.assertIn('diagnostics', pak.parts)
        self.assertFalse(list(wf.storage.releases_dir.rglob('*.pak')))
        self.assertFalse(list(wf.storage.output_dir.glob('*.pak')))

    def test_ordinary_fallback_after_real_attempts_only(self):
        wf, _ = self.make(self.root, 'ordinary', mutate=ordinary, stubborn_fallback_max=1)
        calls = []
        wf.main_client = self.mock(lambda rows: calls.append(rows) or ['untranslated'])
        wf.review_client = self.mock(lambda rows: self.fail('nothing translated'))
        result = wf.run_unattended()
        self.assertTrue(calls and result['confirmed_stubborn'])
        self.assertFalse(result['pack']['diagnostic_only'])
        self.assertEqual(list(self.unpack(wf, result['pack']).values()), ['Open the passenger doors'])
        with self.assertRaises(RuntimeError):
            wf.run_unattended(review_only=True)
        self.assertFalse(wf.confirmed_stubborn)

    def test_invalid_ids_and_empty_verdict(self):
        for raw in ('[{"id":"a"},{}]', '[{"id":"a"},{"id":"a"}]', '{"a":1,"a":1,"b":2}',
                    '{"a":{"id":"b"},"b":{}}', '[{"id":true},{"id":"b"}]', '{"rows":[]}'):
            with self.assertRaises(ResponseProtocolError, msg=raw):
                aligned_response(raw, ['a', 'b'])
        for bad in ({}, {'verdict': 'REWRITE', 'zh': '  '}, {'verdict': 'UNKNOWN'},
                    {'verdict': 'KEEP_OLD', 'zh': '改写'}, {'ok': True, 'zh': ''}):
            with self.assertRaises(ResponseProtocolError, msg=str(bad)):
                _arbiter_verdict(bad, '旧稿', '新稿')

    def test_commercial_ids_are_sent_and_checked(self):
        class Provider:
            def complete(self, payload, opts):
                rows = json.loads(payload['messages'][1]['content'])
                return json.dumps([{'id': r['id'], 'zh': str(r['id'])} for r in reversed(rows)])
        client = OpenAICompatClient('', 'mock', commercial_client=Provider())
        self.assertEqual(client.translate_batch('', [{'id': 'a'}, {'id': 'b'}]), ['0', '1'])

    def test_empty_final_translation_cannot_be_packed(self):
        wf, ids = self.make(self.root, 'empty', mutate=ordinary, require_audit_file=False, strict_p1_gate=False)
        plan = wf.plan()
        sid, = ids.values()
        plan['resolved_scoped']['PakA', sid] = '    '
        with self.assertRaisesRegex(RuntimeError, 'Empty translation'):
            wf.run_pack(plan)
        self.assertFalse(list(wf.storage.releases_dir.rglob('*.pak')))

    def test_compaction_keeps_other_inputs_and_runs(self):
        stores = [RunStorage(self.root, run_tag=tag, input_sha=sha)
                  for tag, sha in [('one', '12345678a'), ('one', '12345678b'), ('two', '12345678b')]]
        for store in stores:
            store.append_ai_tm([{'k': 'x', 'sid': 'x', 'zh': '旧'}, {'k': 'x', 'sid': 'x', 'zh': '新'}])
        stores[0].compact_and_purge_tm(set(), prune_stale=True)
        self.assertFalse(stores[0].load_ai_tm())
        for store in stores[1:]:
            self.assertEqual(store.load_ai_tm()['x']['zh'], '新')
        self.assertEqual(len({s.dossiers_dir for s in stores}), 3)
