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
                'Alpha to Beta': '阿尔法站—贝塔站',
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


class TestV10ArchitectureAcceptance(unittest.TestCase):
    def test_zero_colab_runtime_in_production_and_notebooks_self_contained(self):
        # 1. Production entrypoints + all tswloc modules must have ZERO reference to colab_runtime or archive_legacy
        prod_files = [
            ROOT / 'build_notebook.py',
            ROOT / 'build_unattended_notebook.py',
            ROOT / 'studio.py',
            ROOT / 'extract_pack.py',
            *sorted((ROOT / 'tswloc').glob('*.py')),
        ]
        for p in prod_files:
            txt = p.read_text(encoding='utf-8')
            self.assertNotIn('colab_runtime', txt, f'Legacy colab_runtime leaked into {p.name}')
            self.assertNotIn('archive_legacy', txt, f'archive_legacy leaked into {p.name}')

        # 2. Root colab_runtime.py is retired into archive_legacy/
        self.assertFalse((ROOT / 'colab_runtime.py').is_file())
        self.assertTrue((ROOT / 'archive_legacy' / 'colab_runtime.py').is_file())

        # 3. Root locres.py and text_ops.py are thin facades with zero duplicated rule tables
        self.assertLess(len((ROOT / 'locres.py').read_text(encoding='utf-8').splitlines()), 40)
        text_ops_src = (ROOT / 'text_ops.py').read_text(encoding='utf-8')
        self.assertLess(len(text_ops_src.splitlines()), 150)
        self.assertNotIn('_DOMAIN_BAD_RULES', text_ops_src)

        # 4. Both generated notebooks compile, invoke TranslationWorkflow, and exclude legacy runtime
        for nb_name in ('TSW7-Colab-L4-Studio.ipynb', 'TSW7-Colab-Unattended-Full.ipynb'):
            nb_path = ROOT / nb_name
            nb = json.loads(nb_path.read_text(encoding='utf-8'))
            joined_code = '\n'.join(''.join(c['source']) for c in nb['cells'] if c['cell_type'] == 'code')
            self.assertNotIn('colab_runtime', joined_code, f'{nb_name} references legacy colab_runtime')
            self.assertIn('TranslationWorkflow', joined_code, f'{nb_name} missing TranslationWorkflow')
            self.assertIn('_install_tswloc_bundle', joined_code, f'{nb_name} missing self-contained tswloc bundle')
            for c in nb['cells']:
                if c['cell_type'] == 'code':
                    compile(''.join(c['source']), f"{nb_name}:{c['id']}", 'exec')

        # 5. Execute the bundled tswloc bootstrap cell from TSW7-Colab-L4-Studio.ipynb in an isolated subprocess
        #    with repo root stripped from sys.path to prove single-file Colab self-containment.
        nb_studio = json.loads((ROOT / 'TSW7-Colab-L4-Studio.ipynb').read_text(encoding='utf-8'))
        bundle_cell = next(
            ''.join(c['source'])
            for c in nb_studio['cells']
            if c['cell_type'] == 'code' and '_install_tswloc_bundle' in ''.join(c['source'])
        )
        prefix = bundle_cell.split('import shutil\nfrom pathlib import Path', 1)[0]
        with tempfile.TemporaryDirectory() as td:
            probe_script = Path(td) / 'probe.py'
            probe_script.write_text(
                "import sys\n"
                f"repo = {str(ROOT)!r}\n"
                "sys.path = [p for p in sys.path if repo.lower() not in (p or '').lower()]\n"
                + prefix
                + "\nimport tswloc, tswloc.workflow, tswloc.packer, tswloc.reviewer\n"
                "assert hasattr(tswloc.workflow.TranslationWorkflow, 'run_unattended')\n"
                "print('BUNDLE_ISOLATED_OK')\n",
                encoding='utf-8',
            )
            proc = subprocess.run([__import__('sys').executable, str(probe_script)], capture_output=True, text=True, check=True)
            self.assertIn('BUNDLE_ISOLATED_OK', proc.stdout)

    def test_every_kb_prompt_has_a_real_tswloc_consumer(self):
        kb = load_kb(ROOT / 'kb')
        tswloc_corpus = '\n'.join(p.read_text(encoding='utf-8') for p in (ROOT / 'tswloc').glob('*.py'))
        for prompt_name in sorted(kb.prompts.keys()):
            if prompt_name.startswith('roles/') or prompt_name == 'core_rules':
                # Consumed via kb.render_role_system_prompt(role)
                self.assertIn('render_role_system_prompt', tswloc_corpus)
            elif prompt_name == 'critic_checks':
                # Nested slot inside critic.md and critic_fast.md
                self.assertIn('{{critic_checks}}', kb.prompts['critic'])
                self.assertIn('{{critic_checks}}', kb.prompts['critic_fast'])
            else:
                self.assertIn(f"'{prompt_name}'", tswloc_corpus, f'Prompt {prompt_name!r} has no consumer in tswloc/')

    def test_extract_pack_consumes_threshold_hold_paks_and_rate_promotion(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            core_dir, dlc_dir, mod_dir = root / 'core', root / 'dlc', root / 'mods'
            mod_dir.mkdir(parents=True)
            out_zip = root / 'policy_test.zip'

            c_stage = root / '_c'
            save_locres(c_stage / 'TS2Prototype/Content/Localization/CSXHeavyHaul/en/CSXHeavyHaul.locres',
                        {'UI/CORE': (native_hash('Core Text'), 'Core Text')})
            save_locres(c_stage / 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres',
                        {'UI/CORE': (native_hash('Core Text'), '核心文本')})
            _pack_dir(c_stage, core_dir / 'TS2Prototype-WindowsNoEditor.pak')

            # DLC 1: Held pak (must be excluded by hold_paks unless --include-held-paks)
            s_held = root / '_held'
            save_locres(s_held / 'TS2Prototype/Plugins/DLC/HeldRoute/Content/Localization/HeldRoute/en/HeldRoute.locres',
                        {'UI/H1': (native_hash('Held Route Name'), 'Held Route Name')})
            _pack_dir(s_held, dlc_dir / 'TS2Prototype-WindowsNoEditor-HeldRoute.pak')

            # DLC 2: 50% zh coverage (unlocalized at threshold=0.80, healthy at threshold=0.40)
            s_half = root / '_half'
            half_en = 'TS2Prototype/Plugins/DLC/HalfCov/Content/Localization/HalfCov/en/HalfCov.locres'
            half_zh = 'TS2Prototype/Plugins/DLC/HalfCov/Content/Localization/HalfCov/zh/HalfCov.locres'
            save_locres(s_half / half_en, {
                'UI/A': (native_hash('Alpha Text'), 'Alpha Text'),
                'UI/B': (native_hash('Beta Text'), 'Beta Text'),
            })
            save_locres(s_half / half_zh, {
                'UI/A': (native_hash('Alpha Text'), '阿尔法文本'),
            })
            _pack_dir(s_half, dlc_dir / 'TS2Prototype-WindowsNoEditor-HalfCov.pak')

            # DLC 3: 100% zh coverage, 1/4 bad keys in audit JSON (25% >= 20% threshold -> auto-promoted overhaul!)
            s_rate = root / '_rate'
            rate_en = 'TS2Prototype/Plugins/DLC/RatePromo/Content/Localization/RatePromo/en/RatePromo.locres'
            rate_zh = 'TS2Prototype/Plugins/DLC/RatePromo/Content/Localization/RatePromo/zh/RatePromo.locres'
            save_locres(s_rate / rate_en, {
                'UI/1': (native_hash('First Label'), 'First Label'),
                'UI/2': (native_hash('Second Label'), 'Second Label'),
                'UI/3': (native_hash('Third Label'), 'Third Label'),
                'UI/4': (native_hash('Fourth Label'), 'Fourth Label'),
            })
            save_locres(s_rate / rate_zh, {
                'UI/1': (native_hash('First Label'), '第一标签'),
                'UI/2': (native_hash('Second Label'), '第二标签'),
                'UI/3': (native_hash('Third Label'), '第三标签'),
                'UI/4': (native_hash('Fourth Label'), '错误标签'),
            })
            _pack_dir(s_rate, dlc_dir / 'TS2Prototype-WindowsNoEditor-RatePromo.pak')

            audit_json = root / 'audit.json'
            audit_json.write_text(json.dumps({
                'overhaul_paks': [],
                'keys': [{'pak': 'RatePromo', 'slot': rate_zh, 'loc_key': 'UI/4', 'reason': 'bad', 'zh': '错误标签'}],
            }), encoding='utf-8')
            sel_json = root / 'dlc_selection.json'
            sel_json.write_text(json.dumps({
                'official_dlc_mode': 'audit_driven',
                'reuse_official_as_tm': False,
                'unlocalized_han_ratio_threshold': 0.80,
                'overhaul_retranslate_rate_threshold': 0.20,
                'force_overhaul_paks': [],
                'hold_paks': {'HeldRoute': 'test hold'},
                'exclude_zero_change_official_tables': True,
                'kick_official_p1_failures_to_retranslate': True,
                'output_overhaul_to_separate_pak': True,
                'reuse_previous_drive_tm': False,
            }), encoding='utf-8')

            old_paths = (
                extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH,
                extract_pack.MOD_SNAPSHOT_PATH, extract_pack.MOD_KEY_REGISTRY_PATH,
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
                    '--mode', 'dlc', '--no-fix-ref', '--no-binary-patches', '--no-stock-fixes',
                    '--dlc-selection', str(sel_json), '--audit-retranslate', str(audit_json),
                    '--core-dir', str(core_dir), '--dlc-dir', str(dlc_dir), '--mod-dir', str(mod_dir),
                    '--out', str(out_zip),
                ])
            finally:
                (
                    extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH,
                    extract_pack.MOD_SNAPSHOT_PATH, extract_pack.MOD_KEY_REGISTRY_PATH,
                    extract_pack.OUTPUT_DIR,
                ) = old_paths

            with ZipFile(out_zip) as zf:
                meta = json.loads(zf.read('meta.json'))
                dlc_tbls = json.loads(zf.read('dlc_tables.json'))

            self.assertEqual(meta['dlc_selection']['unlocalized_han_ratio_threshold'], 0.80)
            self.assertEqual(meta['dlc_selection']['overhaul_retranslate_rate_threshold'], 0.20)
            self.assertIn('RatePromo', meta['dlc_selection']['overhaul_sources']['threshold'])
            self.assertTrue(dlc_tbls[rate_zh].get('overhaul'))
            self.assertIn(half_zh, dlc_tbls)
            self.assertFalse(any(k.startswith('TS2Prototype/Plugins/DLC/HeldRoute/') for k in dlc_tbls))
            self.assertEqual(len(meta['dlc_selection']['held_slots']), 1)

    def test_full_migrated_mod_assets_arbiter_polish_and_unattended(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            zpath = root / 'full_v10.zip'
            s_short = 'Open the door'
            s_long = (
                'Connecting Birmingham New Street and Shrewsbury, this historic railway route showcases '
                'varied landscapes across the Midlands with passenger services operating throughout the day.'
            )
            s_mod = 'Custom Mod Scenario Title'
            s_core = 'Mod Core Extra Entry'
            s_cab = 'Brake'
            sid_short, sid_long = text_sha16(s_short), text_sha16(s_long)
            sid_mod, sid_core, sid_cab = text_sha16(s_mod), text_sha16(s_core), text_sha16(s_cab)

            strings = {
                sid_short: {'s': s_short, 'paks': ['PakA'], 'scopes': ['dlc'], 'role': 'objective'},
                sid_long: {'s': s_long, 'paks': ['PakA'], 'scopes': ['dlc'], 'role': 'lore'},
                sid_cab: {'s': s_cab, 'paks': ['PakA'], 'scopes': ['dlc'], 'role': 'cab_ui'},
                sid_mod: {'s': s_mod, 'paks': ['ModOne'], 'scopes': ['mod'], 'role': 'general'},
                sid_core: {'s': s_core, 'paks': ['ModOne'], 'scopes': ['mod'], 'role': 'general'},
            }
            dlc_tables = {
                'TS2Prototype/Plugins/DLC/PakA/Content/Localization/PakA/zh/PakA.locres': {
                    'pak': 'PakA',
                    'entries': [
                        ['UI/OPEN', native_hash(s_short), None, sid_short],
                        ['UI/LONG', native_hash(s_long), None, sid_long],
                        ['UI/CAB', native_hash(s_cab), None, sid_cab],
                    ],
                },
            }
            mod_tables = {
                'core_path': 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres',
                'stock_core': [],
                'host_dlc': {
                    'slot': 'TS2Prototype/Plugins/DLC/HostOK/Content/Localization/HostOK/zh/HostOK.locres',
                    'pak': 'HostOK',
                    'base_entries': [['BASE/1', native_hash('Base Label'), '基础标签']],
                },
                'mods': {
                    'ModOne': {
                        'native_tables': {
                            'TS2Prototype/Plugins/ModOne/Content/Localization/ModOne/zh/ModOne.locres': [
                                ['M/1', native_hash(s_mod), None, sid_mod],
                            ],
                        },
                        'core_additions': [['C/1', native_hash(s_core), sid_core]],
                    },
                },
            }
            kb = load_kb(ROOT / 'kb')
            meta = {
                'schema': 2,
                'bundle_mode': 'full',
                'binary_mode': 'separate',
                'binary_sources': {'TS2Prototype/Plugins/DLC/PakA/Content/Patch.uexp': {'pak': 'PakA'}},
                'dlc_selection': {'mode': 'audit_driven', 'reuse_official_as_tm': False, 'output_overhaul_to_separate_pak': True},
                'kb': {'schema_version': 1, 'sha256': kb.sha256, 'files': len(kb.build_zip_snapshot_entries())},
            }
            with ZipFile(zpath, 'w', compression=ZIP_DEFLATED) as zf:
                zf.writestr('meta.json', json.dumps(meta))
                zf.writestr('strings.json', json.dumps(strings))
                zf.writestr('dlc_tables.json', json.dumps(dlc_tables))
                zf.writestr('mod_tables.json', json.dumps(mod_tables))
                zf.writestr('official_memory.json', '{}')
                zf.writestr('glossary.json', '{}')
                zf.writestr('dictionaries.json', '{}')
                zf.writestr('binary_patches/TS2Prototype/Plugins/DLC/PakA/Content/Patch.uexp', b'PATCH_BYTES')
                for zname, raw in kb.build_zip_snapshot_entries():
                    zf.writestr(zname, raw)

            # Seed manual_overrides.csv for cab_ui
            work = root / 'work'
            (work / 'library').mkdir(parents=True)
            (work / 'library' / 'manual_overrides.csv').write_text('source,zh\nBrake,手动制动\n', encoding='utf-8-sig')

            trans_map = {
                s_short: '打开车门',
                s_long: '连接伯明翰新街和什鲁斯伯里，这条历史悠久的铁路线展示了英格兰中部多变的风貌，全天都有客运列车运行。',
                s_mod: '自定义模组场景标题',
                s_core: '模组核心补充词条',
            }

            def _mock_main(_sys, user, _opts):
                rows = json.loads(user)
                return json.dumps({'rows': [{'id': r['id'], 'zh': trans_map[r['src']]} for r in rows]}, ensure_ascii=False)

            seen_prompts = []

            def _mock_review(sys_prompt, user, _opts):
                seen_prompts.append(sys_prompt)
                rows = json.loads(user)
                out = []
                for r in rows:
                    if 'old' in r and 'cur' in r:
                        # Arbiter prompt call
                        out.append({'verdict': 'KEEP_OLD', 'note': '极性翻转已拦截'})
                    elif r['src'] == s_short:
                        # Polarity flip triggers Stage-A screener -> Stage-B arbiter!
                        out.append({'zh': '关闭车门', 'note': '测试极性翻转'})
                    elif r['src'] == s_long:
                        # Polish or review suggestion -> staged proposal!
                        out.append({'zh': '这条历史悠久的铁路线连接伯明翰新街与什鲁斯伯里，沿途风光多变，全天开行客运列车。', 'note': '去翻译腔'})
                    else:
                        out.append('OK')
                return json.dumps(out, ensure_ascii=False)

            finalized = []
            from tswloc.workflow import TranslationWorkflow
            cfg = WorkflowConfig(
                work_root=work,
                input_zip=zpath,
                run_tag='v10-full-migrated',
                repak_bin=REPAK,
                review_scope='all',
                arbiter_enabled=True,
                polish_enabled=True,
                stage_proposals=True,
                release_prefix='v10-full',
            )
            wf = TranslationWorkflow(
                cfg,
                main_client=OpenAICompatClient('http://mock', 'm', transport=_mock_main),
                review_client=OpenAICompatClient('http://mock', 'r', transport=_mock_review),
            )
            res = wf.run_unattended(on_finalize=lambda err: finalized.append(err))
            self.assertEqual(finalized, [None])
            pak_names = sorted(p.name for p in res['pack']['built_paks'])
            self.assertEqual(pak_names, ['TSW7-ZH-Assets.pak', 'TSW7-ZH-DLC.pak', 'TSW7-ZH-Mods.pak'])
            self.assertEqual(res['review']['arbiter']['flagged'], 1)
            self.assertEqual(res['review']['arbiter']['reverted'], 1)
            self.assertGreaterEqual(res['review']['polish']['polished'], 1)
            rdir = res['pack']['release_dir']
            for expected_file in (
                'RUN_SUMMARY.md', 'ai_review_changes.csv', 'ai_review_arbiter.csv',
                'ai_polish_changes.csv', 'ai_review_proposals.csv', 'review_report.csv',
            ):
                self.assertTrue((rdir / expected_file).is_file(), f'Missing {expected_file}')
            # Verify manual override won for cab_ui
            self.assertEqual(wf.plan()['resolved_layers'][sid_cab], ('manual_override', '手动制动'))
            # Verify mod_state.json was saved for delta merges
            self.assertTrue(wf.storage.mod_state_path.is_file())


if __name__ == '__main__':
    unittest.main()
