"""Exercise the same workflow on a fresh instance after interrupted model calls."""
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

import tests.test_v10_refactor as fixtures
from tests.test_v10_closure import split_regions
from tswloc.llm_client import _copy_model
from tswloc.reviewer import run_polish_stage
from tswloc.storage import RunStorage
from tswloc.translator import run_stage1_stations
from tswloc.workflow import TranslationWorkflow, resolve_input_zip


class CacheResume(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, TSW_CN_REUSE_TM='0')
        env.start()
        self.addCleanup(env.stop)
        fixture = fixtures.TestV10Round4ProductionHardening()
        self.make = fixture._make_wf
        self.mock = fixture._mock_cli

    def pair(self, **options):
        wf, _ = self.make(self.root, 'pair', mutate=split_regions, review_scope='all',
                          max_workers=1, review_max_workers=1, review_batch_rows=1, **options)
        wf.run_translate(client=self.mock(lambda rows: ['打开乘客车门' for _ in rows]))
        return wf

    def test_only_new_workspace_and_valid_input(self):
        wf, _ = self.make(self.root, 'sample')
        new = self.root / 'tsw-cn'
        with self.assertRaises(FileNotFoundError):
            resolve_input_zip(new)
        inputs = new / 'inputs'
        inputs.mkdir(parents=True)
        valid = inputs / 'renamed.zip'
        valid.write_bytes(wf.cfg.input_zip.read_bytes())
        (inputs / 'zzz.zip').write_bytes(b'incomplete')
        self.assertEqual(resolve_input_zip(new), valid)
        self.assertEqual(resolve_input_zip(new, valid.name), valid)
        with self.assertRaises(FileNotFoundError):
            resolve_input_zip(new, 'sample.zip')

    def test_switch_is_independent_of_resume_and_audit(self):
        wf = self.pair(arbiter_enabled=False)
        wf.run_review(client=self.mock(lambda rows: ['OK']))
        self.assertEqual(len(wf.storage.load_review_done()), 2)
        self.assertEqual(TranslationWorkflow(wf.cfg).plan_summary()['cache_hits'], {'resumed': 2, 'reused': 0})
        cfg = replace(wf.cfg, run_tag='second')
        self.assertEqual(len(TranslationWorkflow(cfg).plan()['individual_queue']), 2)
        os.environ['TSW_CN_REUSE_TM'] = '1'
        nxt = TranslationWorkflow(cfg)
        self.assertEqual(nxt.plan_summary()['cache_hits'], {'resumed': 0, 'reused': 2})
        self.assertFalse(nxt.storage.load_review_done())
        plan = nxt.run_translate(client=self.mock(lambda rows: self.fail('unnecessary translation')))['plan']
        self.assertTrue(plan['required_mandatory'])
        with self.assertRaises(RuntimeError):
            nxt.run_pack(plan)
        self.assertFalse(TranslationWorkflow(replace(cfg, reuse_drive_tm=False)).reuse_drive_tm)
        os.environ['TSW_CN_REUSE_TM'] = '0'
        self.assertEqual(TranslationWorkflow(cfg).plan_summary()['cache_hits']['resumed'], 2)
        os.environ['TSW_CN_REUSE_TM'] = 'typo'
        with self.assertRaisesRegex(ValueError, 'TSW_CN_REUSE_TM'):
            TranslationWorkflow(cfg)

    def test_current_edits_win_and_partial_tail_is_quarantined(self):
        def store(tag, sha='input1'):
            return RunStorage(self.root, run_tag=tag, input_sha=sha)
        current = store('this')
        current.append_ai_tm([{'k': 'one', 'zh': '本批'}])
        with current.ai_tm_path.open('ab') as f:
            f.write(b'{"k":')
        store('another').append_ai_tm([{'k': 'one', 'zh': '历史'}, {'k': 'two', 'zh': '历史'}])
        store('another', 'input2').append_ai_tm([{'k': 'three', 'zh': '其他输入'}])
        memory = current.load_ai_tm(reuse_all_runs=True)
        self.assertEqual({k: v['zh'] for k, v in memory.items()}, {'one': '本批', 'two': '历史'})
        self.assertTrue(current.ai_tm_path.with_suffix('.jsonl.corrupt').is_file())

    def test_station_interrupt(self):
        wf, _ = self.make(self.root, 'stations')
        calls = []
        def answer(rows):
            calls.append(rows[0]['id'])
            if len(calls) == 2:
                raise KeyboardInterrupt
            return ['车站']
        def run(instance):
            plan = {'station_queue': ['a', 'b'], 'station_texts': {'a': 'London', 'b': 'York'}}
            return run_stage1_stations(plan, kb=instance.kb, rules=instance.rules,
                                       storage=instance.storage, client=self.mock(answer), batch_rows=1)
        with self.assertRaises(KeyboardInterrupt):
            run(wf)
        self.assertEqual(set(run(TranslationWorkflow(wf.cfg))[0]), {'a', 'b'})
        self.assertEqual(calls, ['a', 'b', 'b'])

    def test_review_polish_and_arbitration_interrupts(self):
        for stage in ('critic', 'polish', 'arbiter'):
            with self.subTest(stage=stage):
                wf, _ = self.make(self.root, stage, mutate=split_regions, review_scope='all',
                                  max_workers=1, review_max_workers=1, review_batch_rows=1,
                                  stage_proposals=False, arbiter_enabled=stage == 'arbiter', arbiter_batch_rows=1)
                wf.run_translate(client=self.mock(lambda rows: ['打开乘客车门' for _ in rows]))
                calls = []
                def answer(rows):
                    if stage == 'arbiter' and 'old' not in rows[0]:
                        return [['开始作业', 'change']]
                    calls.append(rows[0]['id'])
                    if len(calls) == 2:
                        raise KeyboardInterrupt
                    return [{'verdict': 'KEEP_OLD'}] if stage == 'arbiter' else ['OK']
                def run(instance):
                    if stage == 'polish':
                        return run_polish_stage(instance.plan(), kb=instance.kb, rules=instance.rules,
                                                storage=instance.storage, client=self.mock(answer),
                                                general_min_chars=1, general_min_words=1, batch_rows=1)
                    return instance.run_review(client=self.mock(answer))
                with self.assertRaises(KeyboardInterrupt):
                    run(wf)
                self.assertEqual(len(calls), 2)
                self.assertFalse(wf.storage.load_review_done())
                run(TranslationWorkflow(wf.cfg))
                self.assertEqual(len(calls), 3)
                self.assertEqual(calls[1], calls[2])
                self.assertNotEqual(calls[0], calls[2])
                self.assertFalse(wf.storage.pending_arbitrations())
                self.assertFalse(list(wf.storage.run_output_dir.glob('*_checkpoint.jsonl')))
                run(TranslationWorkflow(wf.cfg))
                self.assertEqual(len(calls), 3)

    def test_parallel_translation_saves_success_before_sibling_fails(self):
        def separate_modules(meta, raw, ids):
            tables = json.loads(raw['dlc_tables.json'])
            table, = tables.values()
            table['key_modules'] = {'UI/1': ['Training:A', 0], 'UI/2': ['Training:B', 0]}
            raw['dlc_tables.json'] = json.dumps(tables)

        wf, _ = self.make(self.root, 'parallel', [
            ('UI/1', 'Proceed to the station', 'objective', 's'),
            ('UI/2', 'Wait on the platform', 'objective', 's'),
        ], batch_rows=1, max_workers=2, mutate=separate_modules)
        saved = Event()
        sibling = Event()
        append = wf.storage.append_ai_tm

        def commit(rows):
            append(rows)
            if rows:
                saved.set()

        def translate(rows):
            if 'Wait' in rows[0]['src']:
                sibling.set()
                self.assertTrue(saved.wait(3))
                raise TimeoutError('disconnected')
            self.assertTrue(sibling.wait(3))
            return ['前往车站']

        with patch.object(wf.storage, 'append_ai_tm', side_effect=commit):
            with self.assertRaises(TimeoutError):
                wf.run_translate(client=self.mock(translate))
        resumed = TranslationWorkflow(wf.cfg)
        self.assertEqual(resumed.plan_summary()['cache_hits']['resumed'], 1)
        calls = []
        def finish(rows):
            calls.extend(r['src'] for r in rows)
            return ['在站台等候']
        self.assertEqual(resumed.run_translate(client=self.mock(finish))['remaining'], 0)
        self.assertEqual(calls, ['Wait on the platform'])

    def test_changed_translation_invalidates_interrupted_review(self):
        wf = self.pair(arbiter_enabled=False)
        calls = []
        def review(rows):
            calls.append(rows[0]['id'])
            if len(calls) == 2:
                raise TimeoutError('disconnected')
            return ['OK']
        with self.assertRaises(TimeoutError):
            wf.run_review(client=self.mock(review))
        meta = wf.plan()['item_meta'][calls[0]]
        wf.storage.append_ai_tm([{'k': meta['tm_key'], 's': meta['source'], 'zh': '开启乘客车门'}])
        TranslationWorkflow(wf.cfg).run_review(client=self.mock(review))
        self.assertEqual(calls[:2], calls[2:])

    def test_interrupted_model_copy_never_becomes_a_cache_hit(self):
        src = self.root / 'source.gguf'
        target = self.root / 'target.gguf'
        src.write_bytes(b'complete')
        def interrupted(source, partial):
            partial.write_bytes(b'part')
            raise OSError('disconnected')
        with patch('tswloc.llm_client.shutil.copy2', side_effect=interrupted), self.assertRaises(OSError):
            _copy_model(src, target)
        self.assertFalse(target.exists())
        _copy_model(src, target)
        self.assertEqual(target.read_bytes(), src.read_bytes())
