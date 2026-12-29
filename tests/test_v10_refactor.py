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

        # 3. Tools locres.py and text_ops.py are thin facades with zero duplicated rule tables
        self.assertLess(len((ROOT / 'tools/locres.py').read_text(encoding='utf-8').splitlines()), 40)
        text_ops_src = (ROOT / 'tools/text_ops.py').read_text(encoding='utf-8')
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


class TestV10Round3ArchitectureClosure(unittest.TestCase):
    """Real-execution Round-3 closure tests (no grep-only assertions, zero live GPU required)."""

    def _make_v10_zip(
        self,
        zpath: Path,
        rows: list[tuple[str, str, str, str]],
        *,
        include_kb: bool = True,
        kb_sha_override: str | None = None,
        schema: int = 2,
        dlc_selection: dict | None = None,
        pak_name: str = 'PakA',
    ) -> dict[str, str]:
        strings: dict[str, dict] = {}
        entries = []
        sids: dict[str, str] = {}
        for key, src, role, _label in rows:
            sid = text_sha16(src)
            sids[key] = sid
            strings[sid] = {'s': src, 'paks': [pak_name], 'scopes': ['dlc'], 'role': role}
            entries.append([key, native_hash(src), None, sid])
        dlc_tables = {
            f'TS2Prototype/Plugins/DLC/{pak_name}/Content/Localization/{pak_name}/zh/{pak_name}.locres': {
                'pak': pak_name,
                'entries': entries,
            },
        }
        mod_tables = {'core_path': 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}
        kb = load_kb(ROOT / 'kb')
        kb_entries = kb.build_zip_snapshot_entries() if include_kb else []
        meta = {
            'schema': schema,
            'bundle_mode': 'full',
            'binary_mode': 'none',
            'dlc_selection': dlc_selection if dlc_selection is not None else {
                'mode': 'audit_driven',
                'reuse_official_as_tm': False,
                'reuse_previous_drive_tm': False,
                'output_overhaul_to_separate_pak': True,
            },
        }
        if include_kb:
            meta['kb'] = {
                'schema_version': 1,
                'sha256': kb_sha_override if kb_sha_override is not None else kb.sha256,
                'files': len(kb_entries),
            }
        with ZipFile(zpath, 'w', compression=ZIP_DEFLATED) as zf:
            zf.writestr('meta.json', json.dumps(meta))
            zf.writestr('strings.json', json.dumps(strings))
            zf.writestr('dlc_tables.json', json.dumps(dlc_tables))
            zf.writestr('mod_tables.json', json.dumps(mod_tables))
            zf.writestr('official_memory.json', '{}')
            zf.writestr('glossary.json', '{}')
            zf.writestr('dictionaries.json', '{}')
            for zname, raw in kb_entries:
                zf.writestr(zname, raw)
        return sids

    def test_01_same_run_tag_checkpoint_resume(self):
        from tswloc.workflow import TranslationWorkflow
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            zpath = root / 'resume.zip'
            self._make_v10_zip(zpath, [('UI/1', 'Open the passenger doors', 'objective', 's1')])
            calls = []

            def _mock_main(_sys, user, _opts):
                calls.append(user)
                rows = json.loads(user)
                return json.dumps([{'id': r['id'], 'zh': '打开乘客车门'} for r in rows], ensure_ascii=False)

            cfg = WorkflowConfig(
                work_root=root / 'ws', input_zip=zpath, run_tag='run-resume',
                repak_bin=REPAK, review_enabled=False,
            )
            wf1 = TranslationWorkflow(cfg, main_client=OpenAICompatClient('http://mock', 'm', transport=_mock_main))
            r1 = wf1.run_translate()
            wf1.run_review(r1['plan'])
            self.assertEqual(r1['remaining'], 0)
            self.assertEqual(len(calls), 1)

            calls.clear()
            wf2 = TranslationWorkflow(cfg, main_client=OpenAICompatClient('http://mock', 'm', transport=_mock_main))
            self.assertEqual(wf2.plan_summary()['individual'], 0)
            r2 = wf2.run_translate()
            self.assertEqual(r2['remaining'], 0)
            self.assertEqual(len(calls), 0)
            wf2.storage.verify_mandatory_audit_gate(require_file=True)

    def test_02_cross_run_tag_audit_ledger_and_unresolved_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / 'ws'
            st_a = RunStorage(ws, run_tag='run-A', input_sha='sha1111111111111')
            st_b = RunStorage(ws, run_tag='run-B', input_sha='sha1111111111111')
            self.assertNotEqual(st_a.run_output_dir, st_b.run_output_dir)

            # Exp 1: Run A writes passing empty ledger; Run B MUST reject it
            st_a.merge_mandatory_audit_state(upserts=[], resolved_keys=[])
            with self.assertRaises(RuntimeError):
                st_b.verify_mandatory_audit_gate(require_file=True)

            # Even if Run A's ledger file is copied into Run B's directory, Fail-Closed rejects run mismatch
            st_b.mandatory_audit_path.write_text(st_a.mandatory_audit_path.read_text(encoding='utf-8'), encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, '批次不匹配'):
                st_b.verify_mandatory_audit_gate(require_file=True)
            with self.assertRaisesRegex(RuntimeError, '批次不匹配'):
                st_b.merge_mandatory_audit_state(upserts=[])
            st_b.mandatory_audit_path.unlink()

            # Exp 2: Run A writes an unresolved item; Run B MUST NOT inherit it
            st_a.merge_mandatory_audit_state(upserts=[{'key': 'A::1', 'ctx': 'A', 'sid': '1'}])
            state_b = st_b.merge_mandatory_audit_state(upserts=[])
            self.assertEqual(state_b['items'], {})
            self.assertEqual(state_b['unresolved_count'], 0)

            # Mod state boundary respects allow_cross_run
            st_a.save_mod_state({'mods': {'ModX': {'k': 'v'}}})
            self.assertEqual(st_b.load_mod_state(allow_cross_run=False), {})
            self.assertIn('ModX', st_b.load_mod_state(allow_cross_run=True)['mods'])

            # Shared TM isolates runs unless reuse_all_runs=True
            st_a.append_ai_tm([{'k': 'k1', 'sid': 's1', 'zh': '甲'}])
            self.assertEqual(st_b.load_ai_tm(reuse_all_runs=False), {})
            self.assertIn('k1', st_b.load_ai_tm(reuse_all_runs=True))

    def test_03_cross_input_sha_isolation_on_same_run_tag(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / 'ws'
            st_v1 = RunStorage(ws, run_tag='same-tag', input_sha='1111aaaa2222bbbb')
            st_v2 = RunStorage(ws, run_tag='same-tag', input_sha='9999cccc8888dddd')
            st_v1.merge_mandatory_audit_state(upserts=[], resolved_keys=[])
            st_v1.append_ai_tm([{'k': 'k1', 'sid': 's1', 'zh': '旧输入译文'}])
            st_v1.append_review_done([{'k': 'r1', 'status': 'ok'}])

            self.assertNotEqual(st_v1.run_output_dir, st_v2.run_output_dir)
            with self.assertRaisesRegex(RuntimeError, '缺少 mandatory_audit_state.json'):
                st_v2.verify_mandatory_audit_gate(require_file=True)
            # Even if the stale ledger file is manually copied into st_v2's directory, Fail-Closed rejects input_sha mismatch
            st_v2.mandatory_audit_path.write_text(st_v1.mandatory_audit_path.read_text(encoding='utf-8'), encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, '输入包版本不匹配'):
                st_v2.verify_mandatory_audit_gate(require_file=True)
            with self.assertRaisesRegex(RuntimeError, '输入包版本不匹配'):
                st_v2.merge_mandatory_audit_state(upserts=[])
            self.assertEqual(st_v2.load_ai_tm(reuse_all_runs=False), {})
            self.assertEqual(st_v2.load_review_done(), {})

    def test_04_studio_bench_v10_end_to_end_no_legacy_keyerror(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from tools import benchmark
        from tswloc.workflow import TranslationWorkflow

        class _MockHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                payload = json.loads(self.rfile.read(length).decode('utf-8'))
                rows = json.loads(payload['messages'][1]['content'])
                content = json.dumps({'rows': [{'id': r['id'], 'zh': '测试译文'} for r in rows]}, ensure_ascii=False)
                body = json.dumps({'choices': [{'message': {'content': content}}]}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                return

        srv = ThreadingHTTPServer(('127.0.0.1', 0), _MockHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = f'http://127.0.0.1:{srv.server_port}/v1'
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                zpath = root / 'bench.zip'
                self._make_v10_zip(zpath, [
                    ('UI/1', 'London Euston', 'general', 'st'),
                    ('UI/2', 'Proceed to the next signal safely', 'objective', 'g1'),
                ])
                cfg = WorkflowConfig(work_root=root / 'ws', input_zip=zpath, run_tag='bench-v10', repak_bin=REPAK)
                wf = TranslationWorkflow(cfg)
                cli = OpenAICompatClient(url, 'mock-model')
                bench_dir = root / 'bench_out'
                bench_dir.mkdir()
                data = (wf.strings, wf.dlc_tables, wf.mod_tables, wf.official_mem, wf.glossary)
                res = benchmark.sweep(
                    {'workflow': wf, 'client': cli, 'MODEL': 'mock-model', 'OUTPUT_DIR': root / 'ws'},
                    data, url, 'mock-model', 2, [(1, 1200)], bench_dir, 0, 2,
                )
                self.assertEqual(res['model'], 'mock-model')
                self.assertEqual(res['slots'], 1)
                self.assertTrue((bench_dir / 'winner.json').is_file())
                # Calibration MUST NOT pollute live TM
                self.assertFalse(wf.storage.ai_tm_path.exists())
                summaries = list(bench_dir.rglob('general-summary.json'))
                self.assertEqual(len(summaries), 1)
                self.assertEqual(json.loads(summaries[0].read_text(encoding='utf-8'))['passed'], 2)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_05_dossier_plan_and_verify_actually_called_and_injected(self):
        from tswloc.workflow import TranslationWorkflow
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            zpath = root / 'dossier.zip'
            self._make_v10_zip(zpath, [('UI/1', 'Depart from Paddington station', 'objective', 's1')], pak_name='GWE')
            kb = load_kb(ROOT / 'kb')
            seen_sys: list[str] = []

            def _mock_main(sys_prompt, user_content, _opts):
                seen_sys.append(sys_prompt)
                if sys_prompt == kb.render_prompt('dossier_plan'):
                    return json.dumps({'route_queries': ['Paddington']})
                if sys_prompt == kb.render_prompt('dossier_verify'):
                    return json.dumps({'verified': True, 'route_brief': '大西部铁路主干线（已核验）', 'verified_notes': {'Paddington': {'usable': True, 'summary': '帕丁顿站'}}}, ensure_ascii=False)
                rows = json.loads(user_content)
                return json.dumps([{'id': r['id'], 'zh': '从帕丁顿站发车'} for r in rows], ensure_ascii=False)

            cfg = WorkflowConfig(
                work_root=root / 'ws', input_zip=zpath, run_tag='dos-v10',
                repak_bin=REPAK, dossier_enabled=True, review_enabled=False,
            )
            wf = TranslationWorkflow(cfg, main_client=OpenAICompatClient('http://mock', 'm', transport=_mock_main))
            # No explicit llm_call passed -> MUST default to main_client!
            from unittest.mock import patch
            page = {'title': 'Paddington', 'extract': 'Station', 'url': 'https://en.wikipedia.org/?curid=1'}
            with patch('tswloc.dossier._fetch_pages', return_value={'Paddington': page}):
                dossiers = wf.prepare_dossiers()
            self.assertTrue(dossiers['GWE']['verified'])
            self.assertIn(kb.render_prompt('dossier_plan'), seen_sys)
            self.assertIn(kb.render_prompt('dossier_verify'), seen_sys)
            self.assertTrue((wf.storage.dossiers_dir / 'GWE.json').is_file())

            seen_sys.clear()
            wf.run_translate()
            self.assertTrue(any('大西部铁路主干线（已核验）' in s for s in seen_sys))
            self.assertTrue(any('Paddington -> 帕丁顿站' in s for s in seen_sys))

    def test_06_unattended_stage_aware_model_switching_and_recovery(self):
        from tswloc.workflow import TranslationWorkflow
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            zpath = root / 'unattended.zip'
            self._make_v10_zip(zpath, [('UI/1', 'Release the parking brake', 'objective', 's1')])

            events: list[tuple[str, int | None]] = []
            recoveries: list[tuple[str, str]] = []
            state = {'tr_fails': 1, 'rev_fails': 1}

            def _mock_tr(_sys, user, _opts):
                if state['tr_fails'] > 0:
                    state['tr_fails'] -= 1
                    raise RuntimeError('CUDA error: out of memory')
                rows = json.loads(user)
                return json.dumps([{'id': r['id'], 'zh': '缓解停放制动'} for r in rows], ensure_ascii=False)

            def _mock_rev(_sys, user, _opts):
                if state['rev_fails'] > 0:
                    state['rev_fails'] -= 1
                    raise RuntimeError('CUDA error: out of memory')
                rows = json.loads(user)
                return json.dumps(['OK' for _ in rows], ensure_ascii=False)

            def _ensure(kind: str, slots_override: int | None):
                events.append((kind, slots_override))
                if kind == 'review':
                    return OpenAICompatClient('http://mock', 'r', transport=_mock_rev)
                return OpenAICompatClient('http://mock', 'm', transport=_mock_tr)

            cfg = WorkflowConfig(
                work_root=root / 'ws', input_zip=zpath, run_tag='unatt-rec',
                repak_bin=REPAK, max_workers=4, max_recoveries=2, review_scope='all',
            )
            wf = TranslationWorkflow(cfg)
            res = wf.run_unattended(
                on_ensure_stage_model=_ensure,
                on_recover=lambda st, act, _reason: recoveries.append((st, act)),
            )
            self.assertEqual(res['pack']['remaining'], 0)
            # Translate OOM lowers translate slots 4->2; review starts at 4, OOM lowers review slots 4->2
            self.assertEqual(events, [('translate', 4), ('translate', 2), ('review', 4), ('review', 2)])
            self.assertEqual(recoveries, [('translate', 'LOWER_SLOTS'), ('review', 'LOWER_SLOTS')])

            # RETRY_SAME restarts the exact failing model with unchanged slots
            retry_ev: list[tuple[str, int | None]] = []
            retry_state = {'n': 0}

            def _flaky():
                retry_state['n'] += 1
                if retry_state['n'] == 1:
                    raise RuntimeError('ReadTimeout: temporary upstream timeout')
                return 'ok'

            ans = wf._run_with_recovery(
                'translate', 'translate', _flaky,
                slots_state={'translate': 3, 'review': 2},
                on_ensure_stage_model=lambda k, s: (retry_ev.append((k, s)), OpenAICompatClient('http://mock', 'm'))[1],
            )
            self.assertEqual(ans, 'ok')
            self.assertEqual(retry_ev, [('translate', 3)])

            # review_only=True path skips translate model and ensures review model directly
            ev2: list[tuple[str, int | None]] = []
            wf2 = TranslationWorkflow(cfg)
            wf2.run_unattended(
                review_only=True,
                on_ensure_stage_model=lambda k, s: (ev2.append((k, s)), OpenAICompatClient('http://mock', 'r', transport=lambda _s, u, _o: json.dumps(['OK' for _ in json.loads(u)])))[1],
            )
            self.assertEqual(ev2, [('review', 4)])

    def test_07_real_concurrent_batch_execution(self):
        import threading
        from tswloc.llm_client import run_parallel_batches

        barrier = threading.Barrier(2, timeout=2.0)

        def _worker(x: int) -> int:
            # Will time out if batches execute sequentially!
            barrier.wait()
            return x * 10

        out = run_parallel_batches([1, 2], _worker, max_workers=2)
        self.assertEqual(out, [10, 20])

    def test_08_stall_watchdog_triggers_timeout(self):
        import threading
        import time
        from tswloc.llm_client import StallWatchdog, run_parallel_batches

        wd = StallWatchdog(timeout_sec=0.06)
        stop = threading.Event()

        def _hang(_x: int) -> int:
            stop.wait(5.0)
            return 1

        t0 = time.monotonic()
        try:
            with self.assertRaisesRegex(TimeoutError, '看门狗熔断'):
                run_parallel_batches([1, 2], _hang, max_workers=2, watchdog=wd, poll_interval_sec=0.01)
            self.assertLess(time.monotonic() - t0, 2.0)
        finally:
            stop.set()

    def test_09_external_tool_bootstrap_repak_and_llama_server(self):
        import hashlib
        import io
        import tarfile
        from types import SimpleNamespace
        from tswloc.llm_client import ensure_llama_server
        from tswloc.packer import ensure_repak

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. Synthetic repak tar.xz
            buf_xz = io.BytesIO()
            with tarfile.open(fileobj=buf_xz, mode='w:xz') as tf:
                payload = b'#!/bin/sh\necho repak 0.2.3\n'
                ti = tarfile.TarInfo('repak_dir/repak')
                ti.size = len(payload)
                tf.addfile(ti, io.BytesIO(payload))
            xz_bytes = buf_xz.getvalue()
            xz_sha = hashlib.sha256(xz_bytes).hexdigest()

            calls = {'repak': 0}

            def _fake_get(_url, **_kw):
                calls['repak'] += 1
                return SimpleNamespace(content=xz_bytes, raise_for_status=lambda: None)

            with self.assertRaises(ValueError):
                ensure_repak(root / 'r_bad', preferred='__missing_repak__', http_get=_fake_get, expected_sha256='0' * 64, machine='x86_64')
            r_bin = ensure_repak(root / 'r_ok', preferred='__missing_repak__', http_get=_fake_get, expected_sha256=xz_sha, machine='x86_64')
            self.assertTrue(r_bin.is_file())
            prev_calls = calls['repak']
            r_bin2 = ensure_repak(root / 'r_ok', preferred='__missing_repak__', http_get=_fake_get, expected_sha256=xz_sha, machine='x86_64')
            self.assertEqual(r_bin, r_bin2)
            self.assertEqual(calls['repak'], prev_calls)  # cached reuse!

            # 2. Synthetic llama-server tar.gz
            buf_gz = io.BytesIO()
            with tarfile.open(fileobj=buf_gz, mode='w:gz') as tf:
                b1 = b'FAKE_LLAMA_SERVER'
                t1 = tarfile.TarInfo('bin/llama-server')
                t1.size = len(b1)
                tf.addfile(t1, io.BytesIO(b1))
                b2 = b'FAKE_SO'
                t2 = tarfile.TarInfo('bin/libtest.so')
                t2.size = len(b2)
                tf.addfile(t2, io.BytesIO(b2))
            gz_bytes = buf_gz.getvalue()
            gz_sha = hashlib.sha256(gz_bytes).hexdigest()
            dl_calls = {'llama': 0}

            def _dl(_url, dst: Path):
                dl_calls['llama'] += 1
                dst.write_bytes(gz_bytes)

            with self.assertRaises(ValueError):
                ensure_llama_server(
                    root / 'l_bad', preferred='__missing_llama__', release='test',
                    artifacts={'a.tar.gz': 'f' * 64}, downloader=_dl, machine='x86_64',
                )
            self.assertFalse((root / 'l_bad' / 'a.tar.gz').exists())  # corrupt file deleted!

            l_bin, env_extra = ensure_llama_server(
                root / 'l_ok', preferred='__missing_llama__', release='test',
                artifacts={'a.tar.gz': gz_sha}, downloader=_dl, machine='x86_64',
            )
            self.assertTrue(l_bin.is_file())
            self.assertIn('LD_LIBRARY_PATH', env_extra)
            prev_dl = dl_calls['llama']
            l_bin2, _ = ensure_llama_server(
                root / 'l_ok', preferred='__missing_llama__', release='test',
                artifacts={'a.tar.gz': gz_sha}, downloader=_dl, machine='x86_64',
            )
            self.assertEqual(l_bin, l_bin2)
            self.assertEqual(dl_calls['llama'], prev_dl)  # cached reuse!

    def test_10_config_precedence_and_provenance(self):
        from tswloc.workflow import TranslationWorkflow
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            zpath = root / 'prec.zip'
            self._make_v10_zip(
                zpath,
                [('UI/1', 'Confirm route selection', 'objective', 's1')],
                dlc_selection={
                    'reuse_previous_drive_tm': True,
                    'output_overhaul_to_separate_pak': False,
                },
            )
            # reuse_drive_tm=None -> zip_policy (True); reuse_official_tm=None -> kb_policy (False);
            # separate_overhaul_pak=True -> user (True overrides zip False!)
            cfg = WorkflowConfig(
                work_root=root / 'ws', input_zip=zpath, run_tag='prec-v10',
                repak_bin=REPAK, reuse_drive_tm=None, reuse_official_tm=None,
                separate_overhaul_pak=True, review_enabled=False,
            )
            wf = TranslationWorkflow(
                cfg,
                main_client=OpenAICompatClient('http://mock', 'm', transport=lambda _s, u, _o: json.dumps([{'id': r['id'], 'zh': '确认线路选择'} for r in json.loads(u)], ensure_ascii=False)),
            )
            self.assertEqual(wf.effective_config['reuse_drive_tm'], {'value': True, 'source': 'zip_policy'})
            self.assertEqual(wf.effective_config['reuse_official_tm'], {'value': False, 'source': 'kb_policy'})
            self.assertEqual(wf.effective_config['separate_overhaul_pak'], {'value': True, 'source': 'user'})
            tr = wf.run_translate()
            wf.run_review(tr['plan'])
            pack_res = wf.run_pack(tr['plan'])
            summary_txt = (pack_res['release_dir'] / 'RUN_SUMMARY.md').read_text(encoding='utf-8')
            self.assertIn("config.reuse_drive_tm=True (source=zip_policy)", summary_txt)
            self.assertIn("config.reuse_official_tm=False (source=kb_policy)", summary_txt)
            self.assertIn("config.separate_overhaul_pak=True (source=user)", summary_txt)

    def test_11_input_zip_compatibility_and_kb_tamper_detection(self):
        from tswloc.workflow import TranslationWorkflow
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            z_native = root / 'native.zip'
            z_legacy = root / 'legacy.zip'
            z_tamper = root / 'tamper.zip'
            z_badver = root / 'badver.zip'
            rows = [('UI/1', 'Start engine', 'objective', 's1')]
            self._make_v10_zip(z_native, rows, include_kb=True)
            self._make_v10_zip(z_legacy, rows, include_kb=False)
            self._make_v10_zip(z_tamper, rows, include_kb=True, kb_sha_override='0' * 64)
            self._make_v10_zip(z_badver, rows, include_kb=False, schema=99)

            self.assertEqual(TranslationWorkflow(WorkflowConfig(work_root=root / 'w1', input_zip=z_native, run_tag='t1', repak_bin=REPAK)).input_compatibility, 'v10_native')
            self.assertEqual(TranslationWorkflow(WorkflowConfig(work_root=root / 'w2', input_zip=z_legacy, run_tag='t2', repak_bin=REPAK)).input_compatibility, 'legacy_compat')
            with self.assertRaisesRegex(RuntimeError, '校验不匹配'):
                TranslationWorkflow(WorkflowConfig(work_root=root / 'w3', input_zip=z_tamper, run_tag='t3', repak_bin=REPAK))
            with self.assertRaisesRegex(ValueError, '不兼容的输入 ZIP schema'):
                TranslationWorkflow(WorkflowConfig(work_root=root / 'w4', input_zip=z_badver, run_tag='t4', repak_bin=REPAK))

    def test_12_score_golden_defaults_to_v10_kb_not_legacy_runtime(self):
        from unittest import mock
        from eval import score_golden

        kb = load_kb(ROOT / 'kb')
        orig_read_text = Path.read_text

        def _guarded_read_text(self_path: Path, *args, **kwargs):
            if 'colab_runtime.py' in str(self_path):
                raise AssertionError(f'Default score_golden must NOT read legacy runtime: {self_path}')
            return orig_read_text(self_path, *args, **kwargs)

        with mock.patch.object(Path, 'read_text', _guarded_read_text):
            helpers = score_golden.load_prod_runtime_helpers()
            core, suffixes = score_golden.load_prod_role_prompts()
            matcher = score_golden.build_prod_matcher_for('uk', 'TestPak', helpers=helpers)
            self.assertEqual(helpers.get('mode'), 'v10_kb')
            self.assertEqual(core, kb.render_prompt('core_rules'))
            self.assertIn('cab_ui', suffixes)
            self.assertTrue(callable(matcher))


class TestV10Round4ProductionHardening(unittest.TestCase):
    """Strict automated assertions covering all 11 probes and Round-4 findings from 04_TSW7_V10第三轮架构复审.md."""

    def _make_wf(self, root: Path, name: str, rows=None, mutate=None, **cfg_kw):
        from tswloc.workflow import TranslationWorkflow

        base_zip = root / f'{name}_base.zip'
        ids = TestV10Round3ArchitectureClosure()._make_v10_zip(
            base_zip,
            rows or [('UI/1', 'Open the passenger doors', 'objective', 's1')],
        )
        with ZipFile(base_zip) as f:
            raw = {n: f.read(n) for n in f.namelist()}
        meta = json.loads(raw['meta.json'])
        meta['audit_force_items'] = [['PakA', s] for s in ids.values()]
        if mutate:
            mutate(meta, raw, ids)
        raw['meta.json'] = json.dumps(meta)
        dst = root / f'{name}.zip'
        with ZipFile(dst, 'w', compression=ZIP_DEFLATED) as f:
            for n, b in raw.items():
                f.writestr(n, b)
        cfg = WorkflowConfig(work_root=root / name, input_zip=dst, run_tag=name, repak_bin=REPAK, **cfg_kw)
        return TranslationWorkflow(cfg), ids

    def _mock_cli(self, fn):
        return OpenAICompatClient(
            'http://offline', 'mock',
            transport=lambda _sys, usr, _opts: json.dumps(fn(json.loads(usr)), ensure_ascii=False),
        )

    def test_r4_01_forced_review_gate_all_modes_strict_parser_and_zh_hash_invalidation(self):
        from tswloc.reviewer import _parse_review_response

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # All 5 modes from Probe 02
            for op, should_pack in [('disabled', False), ('empty', False), ('format', True), ('ok', True), ('prose', True)]:
                wf, _ids = self._make_wf(
                    root, op,
                    review_enabled=(op != 'disabled'),
                    review_scope=('prose' if op == 'prose' else 'all'),
                    arbiter_enabled=False,
                )
                wf.main_client = self._mock_cli(lambda rs: ['打开乘客车门' for _ in rs])
                wf.review_client = self._mock_cli(
                    lambda rs, _op=op: ({r['id']: ['OK'] for r in rs} if _op == 'format' else [{} if _op == 'empty' else 'OK' for _ in rs])
                )
                plan = wf.run_translate()['plan']
                stats = wf.run_review(plan)
                if should_pack:
                    self.assertEqual(stats['reviewed'], 1, op)
                    self.assertEqual(stats['ok'], 1, op)
                    self.assertEqual(stats['unresolved'], 0, op)
                    res = wf.run_pack(plan)
                    self.assertEqual([p.name for p in res['built_paks']], ['TSW7-ZH-DLC.pak'])
                else:
                    with self.assertRaises(RuntimeError, msg=f'Mode {op} MUST be blocked'):
                        wf.run_pack(plan)

            # Translation change invalidates old review verdict (zh_hash mismatch)
            wf_h, ids_h = self._make_wf(root, 'hash_inv', review_scope='all', arbiter_enabled=False)
            sid = next(iter(ids_h.values()))
            wf_h.main_client = self._mock_cli(lambda rs: ['打开乘客车门' for _ in rs])
            wf_h.review_client = self._mock_cli(lambda rs: ['OK' for _ in rs])
            plan_h = wf_h.run_translate()['plan']
            wf_h.run_review(plan_h)
            # Mutate resolved translation after review -> pack gate MUST reject stale zh_hash!
            plan_h['resolved_layers'][sid] = ('ai_llm', '已修改的新译文')
            plan_h['resolved_scoped'][('PakA', sid)] = '已修改的新译文'
            with self.assertRaisesRegex(RuntimeError, '必审覆盖不完整'):
                wf_h.run_pack(plan_h)

            # Strict parser rejects duplicate keys, missing IDs, duplicate list IDs, empty dicts
            chunk = [{'wid': 'w1'}, {'wid': 'w2'}]
            with self.assertRaises(ValueError):
                _parse_review_response('{"w1": ["OK"], "w1": ["OK"], "w2": ["OK"]}', chunk)
            with self.assertRaises(ValueError):
                _parse_review_response('{"w1": ["OK"]}', chunk)
            with self.assertRaises(ValueError):
                _parse_review_response('[{"id":"w1","ok":true},{"id":"w1","ok":true}]', chunk)
            with self.assertRaises(ValueError):
                _parse_review_response('[{}, {}]', chunk)

    def test_r4_02_dual_pak_cab_ui_isolation_swapped_resume_and_general_dedup(self):
        from tswloc.locres import read as read_locres

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            def _dual(meta, raw, _ids, pak_pair=('PakA', 'PakB'), forced_pak='PakB'):
                dl = json.loads(raw['dlc_tables.json'])
                st = json.loads(raw['strings.json'])
                sid = next(iter(st))
                st[sid]['paks'] = list(pak_pair)
                slot0 = next(iter(dl))
                base_tbl = dl.pop(slot0)
                for pk in pak_pair:
                    dl[slot0.replace('PakA', pk)] = {**base_tbl, 'pak': pk}
                raw['strings.json'] = json.dumps(st)
                raw['dlc_tables.json'] = json.dumps(dl)
                meta['audit_force_items'] = [[forced_pak, sid]]

            for label, pair in [('normal', ('PakA', 'PakB')), ('swapped', ('PakB', 'PakA'))]:
                wf, _ids = self._make_wf(
                    root, f'scope_{label}', [('UI/1', 'Open', 'cab_ui', '')],
                    mutate=lambda m, r, i, p=pair: _dual(m, r, i, pak_pair=p, forced_pak='PakB'),
                    review_scope='all', arbiter_enabled=False,
                )
                sid = next(iter(wf.strings))
                wf.storage.append_ai_tm([
                    {'k': f'PakA::{sid}', 'sid': sid, 'zh': '打开', 'pak': 'PakA', 's': 'Open'},
                    {'k': f'PakB::{sid}', 'sid': sid, 'zh': '开启', 'pak': 'PakB', 's': 'Open'},
                ])
                plan = wf.plan()
                self.assertEqual(plan['resolved_scoped'][('PakA', sid)], '打开')
                self.assertEqual(plan['resolved_scoped'][('PakB', sid)], '开启')
                self.assertEqual(list(plan['required_mandatory'].keys()), [f'PakB::{sid}'])
                wf.review_client = self._mock_cli(lambda rs: ['OK' for _ in rs])
                rev = wf.run_review(plan)
                self.assertEqual(rev['reviewed'], 2)
                pak_path = wf.run_pack(plan)['built_paks'][0]
                udir = root / f'unp_{label}'
                subprocess.run([str(REPAK), 'unpack', str(pak_path), '-o', str(udir), '-q'], check=True)
                got = {p.name: next(iter(read_locres(p).values()))[1] for p in udir.rglob('*.locres')}
                self.assertEqual(got, {'PakA.locres': '打开', 'PakB.locres': '开启'})

                # Checkpoint resume preserves both isolated values with 0 LLM calls
                plan2 = wf.plan()
                self.assertEqual(plan2['individual_queue'], [])
                self.assertEqual(plan2['resolved_scoped'][('PakA', sid)], '打开')
                self.assertEqual(plan2['resolved_scoped'][('PakB', sid)], '开启')

                # Missing PakB scoped value MUST NOT silently borrow PakA's translation in packer!
                plan_miss = copy.deepcopy(plan)
                plan_miss['resolved_scoped'].pop(('PakB', sid))
                plan_miss['resolved_layers'].pop(f'PakB::{sid}', None)
                with self.assertRaisesRegex(RuntimeError, '未翻译|必审'):
                    wf.run_pack(plan_miss)

            # General same-region string safely deduplicates into a single global work item
            def _gen_dual(meta, raw, _ids):
                _dual(meta, raw, _ids, pak_pair=('PakA', 'PakB'), forced_pak='PakB')

            wf_g, _ = self._make_wf(
                root, 'gen_dedup', [('UI/1', 'Follow the scheduled timetable carefully', 'objective', '')],
                mutate=_gen_dual,
            )
            p_g = wf_g.plan()
            self.assertEqual(len(p_g['item_meta']), 1)
            self.assertEqual(next(iter(p_g['item_meta'].values()))['isolation_scope'], 'global')

            # General cross-region string splits per region
            def _gen_cross_reg(meta, raw, _ids):
                _dual(meta, raw, _ids, pak_pair=('GWE', 'NEC'), forced_pak='NEC')

            wf_r, _ = self._make_wf(
                root, 'gen_reg', [('UI/1', 'Proceed at authorized line speed ahead', 'objective', '')],
                mutate=_gen_cross_reg,
            )
            p_r = wf_r.plan()
            self.assertGreaterEqual(len(p_r['item_meta']), 1)
            scopes = {m['region']: m['isolation_scope'] for m in p_r['item_meta'].values()}
            if len(scopes) > 1:
                self.assertTrue(all(v == 'region' for v in scopes.values()))

    def test_r4_03_input_integrity_and_honest_config_provenance(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            def _drop_kb(_m, raw, _i):
                for n in list(raw):
                    if n.startswith('kb/'):
                        del raw[n]

            w_nokb, _ = self._make_wf(root, 'noKB', mutate=_drop_kb)
            self.assertEqual(w_nokb.input_compatibility, 'legacy_compat')

            w_nodig, _ = self._make_wf(root, 'noDigest', mutate=lambda m, _r, _i: m['kb'].pop('sha256'))
            self.assertEqual(w_nodig.input_compatibility, 'legacy_compat_unverified_kb')

            w_nosch, _ = self._make_wf(root, 'noSchema', mutate=lambda m, _r, _i: m.pop('schema'))
            self.assertEqual(w_nosch.input_compatibility, 'legacy_compat_unverified_kb')

            w_cfg, _ = self._make_wf(
                root, 'cfg_ign',
                mutate=lambda m, _r, _i: m['dlc_selection'].update(review_enabled=False, max_workers=6),
            )
            self.assertEqual(w_cfg.input_compatibility, 'v10_native')
            self.assertEqual(w_cfg.effective_config['max_workers'], {'value': 1, 'source': 'default', 'zip_ignored': True})
            self.assertEqual(w_cfg.effective_config['review_enabled'], {'value': True, 'source': 'default', 'zip_ignored': True})

    def test_r4_04_same_tag_different_input_sha_isolates_proposals_and_reports(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / 'ws'
            x = RunStorage(ws, run_tag='abc', input_sha='aaa11111')
            y = RunStorage(ws, run_tag='abc', input_sha='bbb22222')
            z = RunStorage(ws, run_tag='def', input_sha='aaa11111')
            self.assertNotEqual(x.run_output_dir, y.run_output_dir)
            self.assertNotEqual(x.proposals_csv_path, y.proposals_csv_path)
            x.merge_mandatory_audit_state(upserts=[])
            x.verify_mandatory_audit_gate(require_file=True)
            with self.assertRaises(RuntimeError):
                y.verify_mandatory_audit_gate(require_file=True)
            with self.assertRaises(RuntimeError):
                z.verify_mandatory_audit_gate(require_file=True)
            x.append_proposals([{'ctx': 'PakA', 'sid': 'a', 'proposed_zh': 'test1'}])
            y.append_proposals([{'ctx': 'PakB', 'sid': 'b', 'proposed_zh': 'test2'}])
            y_txt = y.proposals_csv_path.read_text(encoding='utf-8-sig')
            self.assertIn('test2', y_txt)
            self.assertNotIn('test1', y_txt)

    def test_r4_05_watchdog_triggers_single_and_multi_worker(self):
        import threading
        from tswloc.llm_client import StallWatchdog, run_parallel_batches

        for workers, count in [(1, 1), (1, 2), (2, 2)]:
            stop = threading.Event()
            try:
                with self.assertRaisesRegex(TimeoutError, '看门狗熔断'):
                    run_parallel_batches(
                        list(range(count)),
                        lambda _x, s=stop: s.wait(5.0),
                        max_workers=workers,
                        watchdog=StallWatchdog(0.03),
                        poll_interval_sec=0.01,
                    )
            finally:
                stop.set()

    def test_r4_06_serial_rolling_context_with_multiple_workers(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf, _ = self._make_wf(
                root, 'rolling',
                [
                    ('UI/0', 'Open the passenger doors', 'objective', ''),
                    ('UI/1', 'Close the passenger doors', 'objective', ''),
                    ('UI/2', 'Wait for passengers', 'objective', ''),
                ],
                batch_rows=1, max_workers=4,
                mutate=lambda meta, *_: meta.update(audit_force_items=[]),
            )
            seen = []
            wf.main_client = self._mock_cli(lambda rs: (seen.append([r.get('recent_module_translations') for r in rs]), ['请操作车门' for _ in rs])[1])
            self.assertEqual(wf.run_translate()['remaining'], 0)
            self.assertIsNone(seen[0][0])
            self.assertEqual(len(seen[1][0]), 1)
            self.assertEqual(len(seen[2][0]), 2)

    def test_r4_07_cross_run_station_reuse_shared_between_planner_and_stage1(self):
        from tswloc.translator import run_stage1_stations

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf, _ = self._make_wf(root, 'station', [('U', 'Portal - From London', 'timetable', 'x')], reuse_drive_tm=True)
            p0 = wf.plan()
            old = RunStorage(wf.cfg.work_root, run_tag='old')
            old.append_station_tm([{'k': k, 'zh': '伦敦', 's': v} for k, v in p0['station_texts'].items()])
            p1 = wf.plan()
            self.assertEqual(p1['station_queue'], [])
            st_map, _audit = run_stage1_stations(
                p1, kb=wf.kb, rules=wf.rules, storage=wf.storage,
                client=self._mock_cli(lambda rs: ['站' for _ in rs]),
                reuse_all_runs=True,
            )
            self.assertIn('伦敦', st_map.values())

    def test_r4_08_dossier_schema_alignment_invalid_verify_and_off_switch(self):
        from tswloc.dossier import build_dossier

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf, _ = self._make_wf(root, 'dossier', dossier_enabled=False, reuse_drive_tm=False)
            old = RunStorage(wf.cfg.work_root, run_tag='previous')
            replies = iter([
                json.dumps({'route_queries': ['Example'], 'rolling_stock_queries': [], 'term_queries': ['AWS']}),
                json.dumps({'route_brief': 'ROUTE-EXAMPLE', 'verified_notes': {'AWS': {'usable': True, 'summary': '自动警告系统'}, 'BAD': {'usable': False, 'summary': '错配'}}}),
            ])
            from unittest.mock import patch
            page = {'title': 'AWS', 'extract': 'Automatic Warning System', 'url': 'https://en.wikipedia.org/?curid=2'}
            with patch('tswloc.dossier._fetch_pages', return_value={'AWS': page}):
                dos = build_dossier('PakA', ['test'], kb=wf.kb, dossier_dir=old.dossiers_dir, llm_call=lambda *_a: next(replies))
            self.assertTrue(dos['verified'])
            self.assertEqual(dos['summary'], 'ROUTE-EXAMPLE')
            self.assertEqual(dos['terms'], {'AWS': '自动警告系统'})

            bad_replies = iter(['{"summary":"OLD-DOSSIER-99"}', 'notjson'])
            dos_bad = build_dossier('PakA', ['test'], kb=wf.kb, dossier_dir=old.dossiers_dir, llm_call=lambda *_a: next(bad_replies), force=True)
            self.assertFalse(dos_bad['verified'])

            seen_sys = []
            wf.main_client = OpenAICompatClient(
                'http://offline', 'mock',
                transport=lambda sys_p, _u, _o: (seen_sys.append(sys_p), json.dumps(['打开乘客车门']))[1],
            )
            self.assertEqual(wf.run_translate()['remaining'], 0)
            self.assertFalse(any('OLD-DOSSIER-99' in s for s in seen_sys))

    def test_r4_09_timeout_budget_stop_and_genuine_stubborn_fallback(self):
        import requests
        from commercial_api import BudgetStop

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Continuous ReadTimeout triggers recovery, exhausts max_recoveries, raises (never packs fallback.csv!)
            wf_t, _ = self._make_wf(root, 'timeout_unatt', max_recoveries=2)
            ev = []

            def _timeout(*_a):
                ev.append('attempt')
                raise requests.ReadTimeout('ReadTimeout: timeout')

            wf_t.main_client = OpenAICompatClient('http://offline', 'mock', transport=_timeout)
            wf_t.review_client = self._mock_cli(lambda rs: ['OK' for _ in rs])
            with self.assertRaises(requests.ReadTimeout):
                wf_t.run_unattended(on_recover=lambda st, act, _r: ev.append((st, act)))
            self.assertEqual(ev, ['attempt', ('translate', 'RETRY_SAME'), 'attempt', ('translate', 'RETRY_SAME'), 'attempt'])
            self.assertFalse(list(wf_t.storage.releases_dir.rglob('fallback.csv')))
            self.assertTrue(list(wf_t.storage.releases_dir.rglob('ERROR_DIAGNOSIS.md')))

            # BudgetStop aborts on attempt 1 with ZERO retries and NEVER sets confirmed_stubborn
            wf_b, _ = self._make_wf(root, 'budget_stop')
            b_ev = []

            def _budget(*_a):
                b_ev.append('attempt')
                raise BudgetStop('budget')

            wf_b.main_client = OpenAICompatClient('http://offline', 'mock', transport=_budget)
            with self.assertRaises(BudgetStop):
                wf_b.run_unattended()
            self.assertEqual(b_ev, ['attempt'])
            self.assertFalse(wf_b.confirmed_stubborn)

    def test_r4_10_real_notebook_callback_force_restart_and_slot_sync(self):
        import types
        import build_unattended_notebook as bun
        from tswloc.llm_client import GPU_PROFILES

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf, _ = self._make_wf(root, 'nb_cb', max_workers=4, review_max_workers=6)
            ev = []
            cli = self._mock_cli(lambda _rs: [])
            mgr = types.SimpleNamespace(
                active_model='main', active_slots=4,
                proc=types.SimpleNamespace(poll=lambda: None),
                stop=lambda: ev.append('stop'),
                start=lambda model, **kw: (ev.append(('start', model, kw['slots'])), setattr(mgr, 'active_model', model), setattr(mgr, 'active_slots', kw['slots']), cli)[3],
            )
            ns = dict(
                SERVER_MGR=mgr, WF=wf, EFFECTIVE_MAIN_MODEL='main', EFFECTIVE_REVIEW_MODEL='review',
                AI_REVIEW_ENABLED=True, _FORCED_SLOTS=4, L4_QUANT='test',
                GPU_PROFILE=GPU_PROFILES['L4'], time=types.SimpleNamespace(sleep=lambda _n: None),
            )
            exec(bun.UNATTENDED_CELL2.split('RESULT = WF.run_unattended')[0], ns)
            wf.main_client = cli
            state = {'n': 0}

            def _fail_once():
                state['n'] += 1
                if state['n'] == 1:
                    raise RuntimeError('ReadTimeout: temporary upstream timeout')
                return 'ok'

            ans = wf._run_with_recovery(
                'translate', 'translate', _fail_once,
                slots_state={'translate': 4, 'review': 6},
                on_ensure_stage_model=ns['_ensure_stage_model'],
            )
            self.assertEqual(ans, 'ok')
            self.assertEqual(ev, ['stop', ('start', 'main', 4)])

            # LOWER_SLOTS on review lowers both server slots and WF.cfg.review_max_workers
            ev.clear()
            rev_state = {'n': 0}

            def _oom_once():
                rev_state['n'] += 1
                if rev_state['n'] == 1:
                    raise RuntimeError('CUDA error: out of memory')
                return 'rev_ok'

            ans2 = wf._run_with_recovery(
                'review', 'review', _oom_once,
                slots_state={'translate': 4, 'review': 6},
                on_ensure_stage_model=ns['_ensure_stage_model'],
            )
            self.assertEqual(ans2, 'rev_ok')
            self.assertEqual(ev, ['stop', ('start', 'review', 3)])
            self.assertEqual(wf.active_review_max_workers, 3)
            # Original cfg stays immutable for subsequent workflows
            self.assertEqual(wf.cfg.review_max_workers, 6)

    def test_r4_11_overhaul_exact_matching_dual_hit_and_exclusion_reasons(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            core_dir, dlc_dir, mod_dir = root / 'core', root / 'dlc', root / 'mods'
            mod_dir.mkdir(parents=True)
            out_zip = root / 'overhaul_exact.zip'

            c_stage = root / '_c'
            save_locres(c_stage / 'TS2Prototype/Content/Localization/CSXHeavyHaul/en/CSXHeavyHaul.locres', {'UI/CORE': (native_hash('Core'), 'Core')})
            save_locres(c_stage / 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres', {'UI/CORE': (native_hash('Core'), '核心')})
            _pack_dir(c_stage, core_dir / 'TS2Prototype-WindowsNoEditor.pak')

            for pk, en_txt, zh_txt in [
                ('Foo', 'Label One', '标签一'),
                ('FooBar', 'Label Two', '标签二'),
                ('HeldOne', 'Label Three', '标签三'),
            ]:
                st = root / f'_s_{pk}'
                save_locres(st / f'TS2Prototype/Plugins/DLC/{pk}/Content/Localization/{pk}/en/{pk}.locres', {'UI/1': (native_hash(en_txt), en_txt)})
                save_locres(st / f'TS2Prototype/Plugins/DLC/{pk}/Content/Localization/{pk}/zh/{pk}.locres', {'UI/1': (native_hash(en_txt), zh_txt)})
                _pack_dir(st, dlc_dir / f'TS2Prototype-WindowsNoEditor-{pk}.pak')

            audit_json = root / 'audit.json'
            audit_json.write_text(json.dumps({
                'overhaul_paks': [],
                'keys': [{'pak': 'Foo', 'slot': 'TS2Prototype/Plugins/DLC/Foo/Content/Localization/Foo/zh/Foo.locres', 'loc_key': 'UI/1', 'reason': 'bad', 'zh': '标签一'}],
            }), encoding='utf-8')
            sel_json = root / 'sel.json'
            sel_json.write_text(json.dumps({
                'official_dlc_mode': 'audit_driven',
                'reuse_official_as_tm': False,
                'unlocalized_han_ratio_threshold': 0.70,
                'overhaul_retranslate_rate_threshold': 0.50,
                'force_overhaul_paks': ['Foo', 'HeldOne', 'MissingPak'],
                'hold_paks': {'HeldOne': 'hold test'},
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
            comp = meta['dlc_selection']['overhaul_comparison']
            # Exact match: FooBar MUST NOT be matched by force_overhaul_paks=['Foo']
            self.assertNotIn('TS2Prototype/Plugins/DLC/FooBar/Content/Localization/FooBar/zh/FooBar.locres', dlc_tbls)
            # Dual hit: Foo is in BOTH force_list and threshold_all_exceeded with 1/1 = 1.0
            self.assertIn('Foo', comp['threshold_all_exceeded'])
            self.assertEqual(comp['threshold_metrics']['Foo'], {'bad': 1, 'total': 1, 'rate': 1.0})
            self.assertEqual(comp['pak_reasons']['Foo'], ['force_list', 'threshold'])
            self.assertEqual(comp['actual_output_paks'], ['Foo'])
            self.assertEqual(comp['candidate_exclusions']['HeldOne'], 'held')
            self.assertEqual(comp['candidate_exclusions']['MissingPak'], 'not_found_in_dlc_dir')


if __name__ == '__main__':
    unittest.main()
