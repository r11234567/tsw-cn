"""Comprehensive test suite for TSW7 v10 refactor (DAG, kb_loader, rules_engine, storage, Phase 2 extract_pack, workflow E2E)."""
from __future__ import annotations

import ast
import copy
import csv
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import extract_pack
from tswloc.kb_loader import KnowledgeBase, load_kb
from tswloc.llm_client import OpenAICompatClient
from tswloc.locres import native_hash, save as save_locres
from tswloc.rules_engine import RulesEngine
from tswloc.storage import RunStorage
from tswloc.text_utils import text_sha16
from tswloc.workflow import WorkflowConfig, run_pipeline

ROOT = Path(__file__).resolve().parent.parent
REPAK = ROOT / 'tools' / 'repak.exe'


def _pack_dir(src_dir: Path, out_pak: Path) -> None:
    out_pak.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [str(REPAK), 'pack', '--version', 'V11', str(src_dir), str(out_pak)],
        check=True,
        capture_output=True,
        text=True,
    )


class TestV10ArchitectureAndKB(unittest.TestCase):
    def test_strict_5_layer_unidirectional_dag(self):
        layers = {
            'locres': 1,
            'text_utils': 1,
            'kb_loader': 1,
            'rules_engine': 2,
            'storage': 2,
            'planner': 3,
            'dossier': 3,
            'llm_client': 3,
            'translator': 4,
            'reviewer': 4,
            'packer': 4,
            'workflow': 5,
        }
        pkg_dir = ROOT / 'tswloc'
        found_mods = {p.stem for p in pkg_dir.glob('*.py') if p.stem != '__init__'}
        self.assertEqual(found_mods, set(layers.keys()))

        adj: dict[str, set[str]] = {}
        for mod, lvl in layers.items():
            src = (pkg_dir / f'{mod}.py').read_text(encoding='utf-8')
            tree = ast.parse(src, filename=f'{mod}.py')
            deps: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
                    dep = node.module.split('.')[0]
                    self.assertIn(dep, layers, f'{mod} imports unknown sibling {dep}')
                    self.assertLess(
                        layers[dep],
                        lvl,
                        f'DAG violation: {mod}(L{lvl}) must not import {dep}(L{layers[dep]})',
                    )
                    deps.add(dep)
                elif isinstance(node, ast.ImportFrom) and node.module and node.module.startswith('tswloc.'):
                    dep = node.module.split('.')[1]
                    self.assertIn(dep, layers)
                    self.assertLess(layers[dep], lvl)
                    deps.add(dep)
            adj[mod] = deps

        # Explicit DFS cycle check
        visiting: set[str] = set()
        visited: set[str] = set()

        def dfs(n: str) -> None:
            self.assertNotIn(n, visiting, f'Cycle detected at {n}')
            if n in visited:
                return
            visiting.add(n)
            for d in adj[n]:
                dfs(d)
            visiting.remove(n)
            visited.add(n)

        for m in layers:
            dfs(m)

    def test_kb_loader_local_zip_roundtrip_and_decision2(self):
        kb = load_kb(ROOT / 'kb')
        self.assertEqual(len(kb.prompts), 15)
        self.assertTrue(kb.sha256)

        # Locked Decision 2 terminology checks
        critic_checks = kb.render_prompt('critic_checks')
        self.assertIn('简介', critic_checks)
        core_rules = kb.render_prompt('core_rules')
        self.assertIn('停放制动', core_rules)
        self.assertIn('切入', core_rules)
        self.assertIn('第一部分', core_rules)

        # ZIP snapshot roundtrip SHA must match identically
        with tempfile.TemporaryDirectory() as td:
            zpath = Path(td) / 'kb_snap.zip'
            with ZipFile(zpath, 'w', compression=ZIP_DEFLATED) as zf:
                for zname, raw in kb.build_zip_snapshot_entries():
                    zf.writestr(zname, raw)
            with ZipFile(zpath) as zf:
                kb_zip = load_kb(zip_file=zf, zip_prefix='kb/')
            self.assertEqual(kb_zip.sha256, kb.sha256)
            self.assertEqual(set(kb_zip.prompts.keys()), set(kb.prompts.keys()))

        # Disabling an example dynamically removes it from rendered prompt
        kb_mod = copy.deepcopy(kb)
        self.assertTrue(kb_mod.examples.get('cab_ui'))
        first_src = kb_mod.examples['cab_ui'][0]['src']
        before = kb_mod.render_role_system_prompt('cab_ui')
        self.assertIn(first_src, before)
        kb_mod.examples['cab_ui'][0]['enabled'] = False
        after = kb_mod.render_role_system_prompt('cab_ui')
        self.assertNotIn(first_src, after)


class TestV10RulesEngine(unittest.TestCase):
    def setUp(self):
        self.kb = load_kb(ROOT / 'kb')
        self.engine = RulesEngine(self.kb)

    def test_all_7_p1_operators_positive_and_negative(self):
        cases = [
            # 1. token_invariant
            ('p1_token_invariant', 'Press {Key} now', '请现在按下按钮', '请现在按下 {Key}'),
            # 2. tautology_override
            ('p1_tautology_override', 'Override control', '超控控制', '超控'),
            # 3. coupling_polarity
            ('p1_coupling_polarity', 'You stopped short of the train.', '已在连挂范围内', '你停在了列车前方，尚未进入连挂范围。'),
            # 4. circuit_breaker_open
            ('p1_circuit_breaker_open', 'Open the circuit breaker', '打开断路器', '断开断路器'),
            # 5. circuit_breaker_close
            ('p1_circuit_breaker_close', 'Close the circuit breaker', '关闭断路器', '合上断路器'),
            # 6. direction_consistency
            ('p1_direction_consistency', 'Open passenger doors right', '打开左侧客门', '打开右侧客门'),
            # 7. headcode_drift
            ('p1_headcode_drift', 'Service 204-10 to London', '240-10 次前往伦敦', '204-10 次前往伦敦'),
        ]
        for rule_id, src, bad_zh, good_zh in cases:
            bad_hits = [h.rule_id for h in self.engine.check_p1(src, bad_zh, stage='pack_gate')]
            good_hits = [h.rule_id for h in self.engine.check_p1(src, good_zh, stage='pack_gate')]
            self.assertIn(rule_id, bad_hits, f'Expected {rule_id} to catch {bad_zh!r}')
            self.assertNotIn(rule_id, good_hits, f'Unexpected {rule_id} false positive on {good_zh!r}')

    def test_dynamic_disable_and_custom_json_rule(self):
        kb_mod = copy.deepcopy(self.kb)
        # Disable headcode drift rule
        for r in kb_mod.rules['p1_blockers']['rules']:
            if r['id'] == 'p1_headcode_drift':
                r['enabled'] = False
        # Append a custom rule purely via JSON
        kb_mod.rules['hard_reject']['rules'].append({
            'id': 'custom_test_rule',
            'enabled': True,
            'stages': ['translate_hard'],
            'action': 'block',
            'src_regex': r'\bFooBarTest\b',
            'src_flags': 'I',
            'bad_zh_regex': '错误测试词',
            'bad_zh_flags': '',
            'message': '自定义测试规则命中',
        })
        eng = RulesEngine(kb_mod)
        self.assertEqual(eng.check_p1('Service 204-10', '240-10 次列车', stage='pack_gate'), [])
        hits = [h.rule_id for h in eng.check_hard_reject('FooBarTest action', '这是错误测试词', stage='translate_hard')]
        self.assertIn('custom_test_rule', hits)

    def test_writeback_guard_direct_vs_staged(self):
        # Provable direct: legacy sanitize
        dec, reason = self.engine.evaluate_writeback('Override', '超驰控制', '超控')
        self.assertEqual(dec, 'allow_direct')
        self.assertEqual(reason, 'wb_allow_legacy_sanitize')

        # Provable direct: token restore
        dec, reason = self.engine.evaluate_writeback('Press {Key}', '按下按键', '按下 {Key}按键')
        self.assertEqual(dec, 'allow_direct')
        self.assertEqual(reason, 'wb_allow_token_restore')

        # Provable direct: exact term replace
        dec, reason = self.engine.evaluate_writeback(
            'Release Parking Brake',
            '缓解 Parking Brake',
            '缓解停放制动',
            row_terms={'Parking Brake': '停放制动'},
        )
        self.assertEqual(dec, 'allow_direct')
        self.assertIn('exact_term', reason)

        # Blocked -> staged: polarity flip
        dec, reason = self.engine.evaluate_writeback('Open the door', '打开车门', '关闭车门')
        self.assertEqual(dec, 'stage_proposal')
        self.assertEqual(reason, 'wb_stage_polarity_flip')

        # Blocked -> staged: unit regressed
        dec, reason = self.engine.evaluate_writeback('Speed 60 mph', '限速 60 英里/小时', '限速 60 公里/小时')
        self.assertEqual(dec, 'stage_proposal')
        self.assertEqual(reason, 'wb_stage_unit_regressed')

        # Semantic rewrite defaults to staged proposal
        dec, reason = self.engine.evaluate_writeback(
            'Drive this train carefully to the depot.',
            '小心驾驶这趟列车前往机务段。',
            '请平稳操控本趟列车驶入车辆段。',
        )
        self.assertEqual(dec, 'stage_proposal')
        self.assertEqual(reason, 'semantic_rewrite_staged')

    def test_post_normalize_single_pass_and_inherit_filters(self):
        self.assertEqual(self.engine.normalize_post('超驰控制'), '超控')
        self.assertEqual(self.engine.normalize_post('超控控制'), '超控')
        self.assertEqual(self.engine.normalize_post('超驰'), '超控')
        self.assertEqual(self.engine.inherit_parent_region('ca'), 'us')
        filtered = self.engine.filter_inherited_dict('us', {'Amtrak': '美铁', 'Brake Pipe': '列车管'})
        self.assertNotIn('Amtrak', filtered)
        self.assertIn('Brake Pipe', filtered)


class TestV10Storage(unittest.TestCase):
    def test_atomic_corrupt_quarantine_run_isolation_and_audit_ledger(self):
        with tempfile.TemporaryDirectory() as td:
            st_a = RunStorage(td, run_tag='run-A')
            st_b = RunStorage(td, run_tag='run-B')

            st_a.append_ai_tm([{'k': 'k1', 's': 'Hello', 'zh': '你好'}])
            st_b.append_ai_tm([{'k': 'k2', 's': 'World', 'zh': '世界'}])
            self.assertEqual(list(st_a.load_ai_tm().keys()), ['k1'])
            self.assertEqual(list(st_b.load_ai_tm().keys()), ['k2'])

            # Inject corrupt line into ai_tm.jsonl and verify quarantine + .bak
            with st_a.ai_tm_path.open('ab') as f:
                f.write(b'{corrupt json line\n')
            loaded = st_a.load_ai_tm()
            self.assertEqual(list(loaded.keys()), ['k1'])
            self.assertTrue(st_a.ai_tm_path.with_suffix('.jsonl.bak').is_file())
            self.assertTrue(st_a.ai_tm_path.with_suffix('.jsonl.corrupt').is_file())

            # Idempotent mandatory audit ledger merge & Fail-Closed gate
            st_a.merge_mandatory_audit_state(
                upserts=[{'key': 'PakA::s1', 'ctx': 'PakA', 'sid': 's1', 'status': 'p1_blocked'}]
            )
            with self.assertRaises(RuntimeError):
                st_a.verify_mandatory_audit_gate(require_file=True)

            # Adding another item keeps previous unresolved item
            st_a.merge_mandatory_audit_state(
                upserts=[{'key': 'PakA::s2', 'ctx': 'PakA', 'sid': 's2', 'status': 'review_error'}]
            )
            state = json.loads(st_a.mandatory_audit_path.read_text(encoding='utf-8'))
            self.assertEqual(state['unresolved_count'], 2)

            # Resolving both unlocks gate
            st_a.merge_mandatory_audit_state(resolved_keys={'PakA::s1', 'PakA::s2'})
            st_a.verify_mandatory_audit_gate(require_file=True)

            # Corrupt mandatory ledger must Fail-Closed
            st_a.mandatory_audit_path.write_text('{broken', encoding='utf-8')
            with self.assertRaises(RuntimeError):
                st_a.verify_mandatory_audit_gate(require_file=True)


class TestV10Phase2ExtractPackAndWorkflow(unittest.TestCase):
    def test_scheme_b_extract_pack_and_workflow_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            core_dir = root / 'core'
            dlc_dir = root / 'dlc'
            mod_dir = root / 'mods'
            out_zip = root / 'TSW7-V10-Test.zip'
            mod_dir.mkdir(parents=True)

            # Build minimal core pak
            c_stage = root / '_c_stage'
            save_locres(
                c_stage / 'TS2Prototype/Content/Localization/CSXHeavyHaul/en/CSXHeavyHaul.locres',
                {'UI/CORE': (native_hash('Core Text'), 'Core Text')},
            )
            save_locres(
                c_stage / 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres',
                {'UI/CORE': (native_hash('Core Text'), '核心文本')},
            )
            _pack_dir(c_stage, core_dir / 'TS2Prototype-WindowsNoEditor.pak')

            # 1) Zero-change healthy official DLC (must be excluded from dlc_tables AND chosen as host_dlc)
            s_h1 = root / '_dlc_healthy'
            h_slot_en = 'TS2Prototype/Plugins/DLC/CleanOK/Content/Localization/CleanOK/en/CleanOK.locres'
            h_slot_zh = 'TS2Prototype/Plugins/DLC/CleanOK/Content/Localization/CleanOK/zh/CleanOK.locres'
            save_locres(s_h1 / h_slot_en, {
                'NS/K1': (native_hash('Brake Pipe'), 'Brake Pipe'),
                'NS/K2': (native_hash('Main Reservoir'), 'Main Reservoir'),
            })
            save_locres(s_h1 / h_slot_zh, {
                'NS/K1': (native_hash('Brake Pipe'), '列车管'),
                'NS/K2': (native_hash('Main Reservoir'), '总风缸'),
            })
            _pack_dir(s_h1, dlc_dir / 'TS2Prototype-WindowsNoEditor-CleanOK.pak')

            # 2) Healthy official DLC with one P1 defect + one pure token
            s_p1 = root / '_dlc_p1'
            p1_slot_en = 'TS2Prototype/Plugins/DLC/DefectP1/Content/Localization/DefectP1/en/DefectP1.locres'
            p1_slot_zh = 'TS2Prototype/Plugins/DLC/DefectP1/Content/Localization/DefectP1/zh/DefectP1.locres'
            save_locres(s_p1 / p1_slot_en, {
                'NS/OK': (native_hash('Good Label'), 'Good Label'),
                'NS/OK2': (native_hash('Second Good Label'), 'Second Good Label'),
                'NS/OK3': (native_hash('Third Good Label'), 'Third Good Label'),
                'NS/BAD': (native_hash('Open the circuit breaker'), 'Open the circuit breaker'),
                'NS/TOK': (native_hash('{Step}'), '{Step}'),
            })
            save_locres(s_p1 / p1_slot_zh, {
                'NS/OK': (native_hash('Good Label'), '正常标签'),
                'NS/OK2': (native_hash('Second Good Label'), '第二个正常标签'),
                'NS/OK3': (native_hash('Third Good Label'), '第三个正常标签'),
                'NS/BAD': (native_hash('Open the circuit breaker'), '打开断路器'),
                'NS/TOK': (native_hash('{Step}'), '{Step}'),
            })
            _pack_dir(s_p1, dlc_dir / 'TS2Prototype-WindowsNoEditor-DefectP1.pak')

            # 3) Overhaul official DLC (BPEAcela is in force_overhaul_paks)
            s_ov = root / '_dlc_ov'
            ov_slot_en = 'TS2Prototype/Plugins/DLC/BPEAcela/Content/Localization/BPEAcela/en/BPEAcela.locres'
            ov_slot_zh = 'TS2Prototype/Plugins/DLC/BPEAcela/Content/Localization/BPEAcela/zh/BPEAcela.locres'
            save_locres(s_ov / ov_slot_en, {
                'NS/OV1': (native_hash('Welcome aboard Acela'), 'Welcome aboard Acela'),
            })
            save_locres(s_ov / ov_slot_zh, {
                'NS/OV1': (native_hash('Welcome aboard Acela'), '旧官中译文'),
            })
            _pack_dir(s_ov, dlc_dir / 'TS2Prototype-WindowsNoEditor-BPEAcela.pak')

            # 4) Unlocalized DLC (<70% zh coverage) with a timetable service string
            s_un = root / '_dlc_unloc'
            un_slot_en = 'TS2Prototype/Plugins/DLC/NewRoute/Content/Localization/NewRoute/en/NewRoute.locres'
            save_locres(s_un / un_slot_en, {
                'TT/S1': (native_hash('Alpha to Beta'), 'Alpha to Beta'),
                'UI/U1': (native_hash('Open the passenger door'), 'Open the passenger door'),
            })
            _pack_dir(s_un, dlc_dir / 'TS2Prototype-WindowsNoEditor-NewRoute.pak')

            old_paths = (
                extract_pack.CACHE_DIR,
                extract_pack.INDEX_CACHE_PATH,
                extract_pack.MOD_SNAPSHOT_PATH,
                extract_pack.MOD_KEY_REGISTRY_PATH,
                extract_pack.OUTPUT_DIR,
            )
            try:
                extract_pack.CACHE_DIR = root / 'cache'
                extract_pack.INDEX_CACHE_PATH = extract_pack.CACHE_DIR / 'pak_index_cache.json'
                extract_pack.MOD_SNAPSHOT_PATH = extract_pack.CACHE_DIR / 'last_mod_snapshot.json'
                extract_pack.MOD_KEY_REGISTRY_PATH = extract_pack.CACHE_DIR / 'mod_key_registry.json'
                extract_pack.OUTPUT_DIR = root / 'ext_out'
                extract_pack.OUTPUT_DIR.mkdir()

                extract_pack.main([
                    '--mode', 'all',
                    '--no-fix-ref',
                    '--no-binary-patches',
                    '--no-stock-fixes',
                    '--core-dir', str(core_dir),
                    '--dlc-dir', str(dlc_dir),
                    '--mod-dir', str(mod_dir),
                    '--out', str(out_zip),
                ])
            finally:
                (
                    extract_pack.CACHE_DIR,
                    extract_pack.INDEX_CACHE_PATH,
                    extract_pack.MOD_SNAPSHOT_PATH,
                    extract_pack.MOD_KEY_REGISTRY_PATH,
                    extract_pack.OUTPUT_DIR,
                ) = old_paths

            kb_local = load_kb(ROOT / 'kb')
            with ZipFile(out_zip) as zf:
                meta = json.loads(zf.read('meta.json'))
                off_mem = json.loads(zf.read('official_memory.json'))
                dlc_tbls = json.loads(zf.read('dlc_tables.json'))
                mod_tbls = json.loads(zf.read('mod_tables.json'))
                strings = json.loads(zf.read('strings.json'))
                kb_embedded = load_kb(zip_file=zf, zip_prefix='kb/')

            # Assert Scheme B invariants
            self.assertEqual(meta['dlc_selection']['mode'], 'audit_driven')
            self.assertFalse(meta['dlc_selection']['reuse_official_as_tm'])
            self.assertEqual(off_mem, {})
            self.assertEqual(meta['kb']['sha256'], kb_local.sha256)
            self.assertEqual(kb_embedded.sha256, kb_local.sha256)

            # Zero-change CleanOK excluded from dlc_tables AND picked as host_dlc
            self.assertNotIn(h_slot_zh, dlc_tbls)
            self.assertEqual(mod_tbls['host_dlc']['pak'], 'CleanOK')

            # DefectP1 keeps good keys and kicks only NS/BAD
            p1_pending = [e for e in dlc_tbls[p1_slot_zh]['entries'] if e[3] is not None]
            self.assertEqual(len(p1_pending), 1)
            self.assertEqual(strings[p1_pending[0][3]]['s'], 'Open the circuit breaker')

            # BPEAcela marked as overhaul
            ov_slot_zh_key = 'TS2Prototype/Plugins/DLC/BPEAcela/Content/Localization/BPEAcela/zh/BPEAcela.locres'
            self.assertTrue(dlc_tbls[ov_slot_zh_key].get('overhaul'))

            # Now run tswloc.workflow end-to-end with mock LLM clients
            translations = {
                'Alpha': '阿尔法站',
                'Beta': '贝塔站',
                'Open the circuit breaker': '断开断路器',
                'Welcome aboard Acela': '欢迎搭乘阿塞拉高速列车',
                'Open the passenger door': '打开客室车门',
            }

            def _mock_main(sys_prompt: str, user_content: str, _opts: dict) -> str:
                rows = json.loads(user_content)
                return json.dumps([translations[r['src']] for r in rows], ensure_ascii=False)

            def _mock_review(sys_prompt: str, user_content: str, _opts: dict) -> str:
                rows = json.loads(user_content)
                out = []
                for r in rows:
                    if r['src'] == 'Open the passenger door':
                        # Semantic change -> must be staged to ai_review_proposals.csv, NOT silently written!
                        out.append({'zh': '请打开乘客车门', 'note': '风格调整'})
                    else:
                        out.append('OK')
                return json.dumps(out, ensure_ascii=False)

            cfg = WorkflowConfig(
                work_root=root / 'work',
                input_zip=out_zip,
                run_tag='v10-e2e-test',
                repak_bin=REPAK,
                review_scope='all',
                stage_proposals=True,
                release_prefix='v10-e2e',
            )
            res = run_pipeline(
                cfg,
                main_client=OpenAICompatClient('http://mock', 'mock-main', transport=_mock_main),
                review_client=OpenAICompatClient('http://mock', 'mock-review', transport=_mock_review),
            )
            self.assertEqual(res['pack']['remaining'], 0)
            self.assertEqual(res['review']['staged_proposals'], 1)
            pak_names = sorted(p.name for p in res['pack']['built_paks'])
            self.assertEqual(pak_names, ['TSW7-ZH-DLC.pak', 'TSW7-ZH-OfficialOverhaul.pak'])

            # Verify built PAK contents via repak list
            for pak_path in res['pack']['built_paks']:
                listed = subprocess.check_output([str(REPAK), 'list', str(pak_path)], text=True)
                self.assertIn('.locres', listed)

            # Verify release artifacts exist
            rdir = res['pack']['release_dir']
            self.assertTrue((rdir / 'RUN_SUMMARY.md').is_file())
            self.assertTrue((rdir / 'stage1_stations_review.csv').is_file())
            self.assertTrue((rdir / 'ai_review_proposals.csv').is_file())
            with (rdir / 'ai_review_proposals.csv').open(encoding='utf-8-sig', newline='') as f:
                props = list(csv.DictReader(f))
            self.assertEqual(len(props), 1)
            self.assertEqual(props[0]['proposed_zh'], '请打开乘客车门')

            # Verify zero-progress early stop when mock LLM always emits bad P1 translation
            def _mock_always_bad(sys_prompt: str, user_content: str, _opts: dict) -> str:
                rows = json.loads(user_content)
                return json.dumps(['打开断路器' for _ in rows], ensure_ascii=False)

            bad_cfg = WorkflowConfig(
                work_root=root / 'work_bad',
                input_zip=out_zip,
                run_tag='v10-early-stop',
                repak_bin=REPAK,
                pilot_paks=['DefectP1'],
                review_enabled=False,
                allow_partial=True,
                max_heal_rounds=4,
            )
            bad_res = run_pipeline(
                bad_cfg,
                main_client=OpenAICompatClient('http://mock', 'mock-bad', transport=_mock_always_bad),
            )
            self.assertTrue(bad_res['confirmed_stubborn'])
            self.assertTrue(any('early_stop' in ln for ln in bad_res['log']))


if __name__ == '__main__':
    unittest.main()
