import json
import tempfile
import unittest
from pathlib import Path

from tools import text_ops
from archive_legacy.recover_colab import recover_colab
from tests.test_studio import load_colab_engine


def line(k, zh='正常译文', run='run-1'):
    return json.dumps(dict(k=k, run=run, zh=zh, sess='sess-1'), ensure_ascii=False).encode() + b'\n'


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ns = ns = load_colab_engine(Path(tmp.name))
        self.path = ns['AI_TM_PATH']
        ns.update(STRINGS={}, DLC_TABLES={}, MOD_TABLES={}, OFFICIAL_MEM={}, GLOSSARY={})

    def test_saved_traceback_restores_only_missing_results(self):
        ns = self.ns
        src = 'Please proceed to your next stop.'
        sid = text_ops.text_sha16(src)
        ns['STRINGS'][sid] = dict(s=src, de='', scopes=['dlc'], paks=['Sample'])
        ns['translate_with_bisect'] = lambda *a, **kw: {sid: '请前往下一站。'}
        ns['run_parallel_batches'] = lambda batches, worker, *a, **kw: [worker(b) for b in batches]
        original = ns['compute_work_plan']
        corrupted = line(sid, '旧译', 'other') + b'{"zh":"\x8f"}\n' + line('end')

        def fail_on_readback(*args, **kwargs):
            if self.path.exists():
                self.path.write_bytes(corrupted)
                corrupted.decode()
            return original(*args, **kwargs)

        ns['compute_work_plan'] = fail_on_readback
        try:
            ns['execute_translation_plan'](ns['STRINGS'], {}, {}, {}, {}, endpoint_url='',
                                           model_name='mock', req_headers={})
        except UnicodeDecodeError as exc:
            ns['_tsw_saved_tb'] = exc.__traceback__
        else:
            self.fail('Expected readback failure')
        ns['compute_work_plan'] = original
        exec((Path(__file__).resolve().parents[1] / 'archive_legacy/recover_colab.py').read_text('utf8'), ns)
        result = ns['tsw_recovery']
        self.assertEqual((result['backup'] / self.path.name).read_bytes(), corrupted)
        self.assertEqual(result['remaining'], 0)
        clean = self.path.read_bytes()
        self.assertEqual([rec['zh'] for rec in map(json.loads, clean.splitlines())],
                         ['旧译', '正常译文', '请前往下一站。'])
        recover_colab(ns)
        self.assertEqual(self.path.read_bytes(), clean)

    def test_files_only(self):
        ns = self.ns
        self.path.write_bytes(line('a') + b'\x8f\n' + line('b').rstrip())
        recover_colab(ns)
        self.assertEqual(self.path.read_bytes(), line('a') + line('b'))
        self.path.write_bytes(b'\x8f\n')
        with self.assertRaises(ValueError):
            recover_colab(ns)
        self.assertEqual(self.path.read_bytes(), b'\x8f\n')

    def test_read_compact_and_prune_keep_other_runs_and_exact_backups(self):
        ns, p = self.ns, self.path
        raw = (line('a', '旧译文', 'other') + b'\x8f\n' + line('a', '当前译文')
               + b'[]\n{"k": "broken", "zh":"\\ud800"}\n' + line('b') + b'{"k":')
        p.write_bytes(raw)
        hist, run, sess = ns['load_jsonl_tm'](p, 'run-1', 'sess-1')
        self.assertEqual(hist, {'a': '当前译文', 'b': '正常译文'})
        self.assertEqual(run, sess)
        self.assertEqual(p.read_bytes(), raw)
        self.assertEqual(ns['compact_and_purge_tm']({})['ai_tm'], 4)
        self.assertEqual(p.with_suffix('.jsonl.bak').read_bytes(), raw)
        self.assertEqual(ns['load_jsonl_tm'](p, 'other', 's')[1], {'a': '旧译文'})
        dirty = p.read_bytes() + b'\x8f\n'
        p.write_bytes(dirty)
        self.assertEqual(ns['prune_library_to_current']({'a': {}}), 2)
        self.assertEqual(p.with_suffix('.jsonl.bak').read_bytes(), dirty)
        self.assertEqual([r['zh'] for r in map(json.loads, p.read_bytes().splitlines())],
                         ['旧译文', '当前译文'])

    def test_review_checkpoint_and_local_tail(self):
        ns = self.ns
        p = ns['AI_REVIEW_DONE_PATH']
        p.write_bytes(b'{"run":"r","k":"a","h":"abc"}\n\x8f')
        ns['append_review_done']([dict(run='r', k='b', h='def'), dict(run='s', k='x', h='z')])
        self.assertEqual(ns['load_review_done'](run_tag='r'), {('a', 'abc'), ('b', 'def')})

    def test_bad_drive_spool_and_truncated_tail(self):
        ns, p = self.ns, self.path
        ns['_is_drive_fuse_path'] = lambda _: True
        p.write_bytes(line('a').rstrip())
        spool = ns['_tm_spool_path'](p)
        bad = line('b') + b'\x8f'
        spool.with_suffix('.jsonl.flushing').write_bytes(bad)
        spool.write_bytes(b'{"partial": ')
        ns['append_jsonl_tm'](p, [dict(k='c', zh='恢复', run='run-1')])
        self.assertEqual(set(ns['load_jsonl_tm'](p, 'run-1', 's')[0]), {'a', 'b', 'c'})
        self.assertIn(bad, [f.read_bytes() for f in p.parent.glob('*.spool.bak')])
        self.assertEqual(len(p.read_text(encoding='utf8').splitlines()), 3)

    def test_stage_replays_only_lost_drive_rows_and_stops_if_still_missing(self):
        ns, p = self.ns, self.path
        ns['_is_drive_fuse_path'] = lambda _: True
        ns['TM_SYNC_BATCH_LINES'] = 1
        writes = ns['_StageWrites'](p)
        writes.append([json.loads(line('a')), json.loads(line('b'))])
        p.write_bytes(line('a') + b'\x8f')
        writes.finish()
        self.assertEqual(ns['load_jsonl_tm'](p, 'run-1', '')[1], {'a': '正常译文', 'b': '正常译文'})
        self.assertEqual(p.read_bytes().count(line('a')), 1)
        real = ns['_append_tm_bytes']
        ns['_append_tm_bytes'] = lambda dest, buf: None if dest == p else real(dest, buf)
        writes.append([json.loads(line('c'))])
        with self.assertRaises(IOError):
            writes.finish()
        self.assertEqual(ns['_tm_spool_path'](p).read_bytes(), line('c'))
        ns['_append_tm_bytes'] = real
        self.assertIn('c', ns['load_jsonl_tm'](p, 'run-1', '')[1])
