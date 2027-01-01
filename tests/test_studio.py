import hashlib
import json
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tools import locres
from tools import text_ops

ROOT = Path(__file__).resolve().parents[1]
REPAK = ROOT / 'tools' / 'repak.exe'


_LEGACY_V9_CURATED_KEYS = frozenset({
    'AWC Class 805', 'CD 750 Green', 'Cab', 'Cabin Lights On', 'Carlisle N.Y.',
    'Class 165 GWR', 'Class 170/5 WMT', 'Class 70', 'Class 70 FL', 'Class 90 DB Blue',
    'Class 90 DB Blue Light Engine', 'Cross City', 'DB BR 101', 'Doncaster R.M.T.',
    'Electro-Motive', 'FKA', 'Felixstowe North F.L.T.', 'Freightliner',
    'Freightliner Class 70', 'GB Railfreight', 'GBRf', 'Grampus - Medway Valley Line',
    'Headlights', 'Henley-on-Thames', 'Hodkovice nad Mohelkou', 'Lawley Street F.L.T.', 'Liberec',
    'Liberec - Stará Paka', 'London Gateway Frghtliner', 'M.C.T.',
    'Manchester Airport Commuter', 'Medway Valley Line', 'Medway Valley: Strood - Tonbridge',
    'Neckartalbahn', 'South Yorkshire Jn.', 'Southampton M.C.T.', 'Southeastern',
    'Stará Paka', 'Strood', 'THROTTLE/BRAKE', 'Tilbury', 'Timetable',
    'Trafford Park F.L.T.', 'WCML: Crewe to Milton Keynes', 'West Coast Main Line',
    'ÖBB 5022 (Cityjet)', 'Železný Brod',
})


def _load_legacy_v9_curated_fixture() -> dict[str, str]:
    """Build archived V9 flat dictionary fixture after Wave 2 migrated duplicates into L1/L2/L3."""
    merged: dict[str, str] = {}
    ddir = ROOT / 'kb' / 'dictionaries'
    for rel in (
        sorted((ddir / 'L2_region').glob('*.json'))
        + sorted((ddir / 'L3_dlc').glob('*.json'))
        + [ddir / 'L1_global.json', ddir / 'curated_overrides.json']
    ):
        if rel.is_file():
            data = json.loads(rel.read_text(encoding='utf-8'))
            for k, v in data.items():
                if isinstance(k, str) and isinstance(v, str) and k in _LEGACY_V9_CURATED_KEYS:
                    merged[k] = v
    return merged


def load_colab_engine(work_root: Path):
    """Load pure engine + pack_lib sections from colab_runtime.py into an isolated namespace."""
    src = (ROOT / 'archive_legacy' / 'colab_runtime.py').read_text(encoding='utf-8')
    sections = {}
    for part in src.split('# %% ')[1:]:
        name, body = part.split('\n', 1)
        sections[name.strip()] = body

    ns = {
        '__builtins__': __builtins__,
        'csv': __import__('csv'),
        'hashlib': hashlib,
        'io': __import__('io'),
        'json': json,
        'os': __import__('os'),
        'platform': __import__('platform'),
        're': __import__('re'),
        'shutil': __import__('shutil'),
        'subprocess': subprocess,
        'tarfile': __import__('tarfile'),
        'tempfile': tempfile,
        'threading': threading,
        'time': __import__('time'),
        'Counter': __import__('collections').Counter,
        'defaultdict': __import__('collections').defaultdict,
        'ThreadPoolExecutor': __import__('concurrent.futures', fromlist=['ThreadPoolExecutor']).ThreadPoolExecutor,
        'as_completed': __import__('concurrent.futures', fromlist=['as_completed']).as_completed,
        'datetime': __import__('datetime', fromlist=['datetime']).datetime,
        'timezone': __import__('datetime', fromlist=['timezone']).timezone,
        'Path': Path,
        'PurePosixPath': __import__('pathlib').PurePosixPath,
        'requests': __import__('requests'),
        # locres & text_ops symbols
        'read': locres.read,
        'save': locres.save,
        'native_hash': locres.native_hash,
        'LOCMETA_MAGIC': locres.LOCMETA_MAGIC,
        'build_locmeta_bytes': locres.build_locmeta_bytes,
        'save_locmeta': locres.save_locmeta,
        'HAN': text_ops.HAN,
        'TOKEN': text_ops.TOKEN,
        'text_sha16': text_ops.text_sha16,
        'is_translatable': text_ops.is_translatable,
        'is_valid_translation': text_ops.is_valid_translation,
        'hard_rejection_reasons': text_ops.hard_rejection_reasons,
        'is_acceptable_translation': text_ops.is_acceptable_translation,
        'describe_defects': text_ops.describe_defects,
        'decompose_service': text_ops.decompose_service,
        'assemble_service': text_ops.assemble_service,
        'mask_protected': text_ops.mask_protected,
        'unmask_protected': text_ops.unmask_protected,
        'make_template': text_ops.make_template,
        'restore_template': text_ops.restore_template,
        'has_model_artifact': text_ops.has_model_artifact,
        'audit_translation': text_ops.audit_translation,
        'check_sentence_drop': text_ops.check_sentence_drop,
        'find_station_consistency_issues': text_ops.find_station_consistency_issues,
        'is_verbatim_exempt_vehicle_code': text_ops.is_verbatim_exempt_vehicle_code,
        'normalize_zh_punctuation': text_ops.normalize_zh_punctuation,
        'is_boilerplate_drive_service_desc': text_ops.is_boilerplate_drive_service_desc,
        'is_prefixed_non_service_title': text_ops.is_prefixed_non_service_title,
        'is_natural_prose_for_review': text_ops.is_natural_prose_for_review,
        'RAIL_CODE_RE': text_ops.RAIL_CODE_RE,
        'MASK_TOKEN_RE': text_ops.MASK_TOKEN_RE,
        'decompose_location_track': text_ops.decompose_location_track,
        'assemble_location_track': text_ops.assemble_location_track,
        'try_compose_formation': text_ops.try_compose_formation,
        'infer_pak_region_context': text_ops.infer_pak_region_context,
        'needs_context_isolated_tm': text_ops.needs_context_isolated_tm,
        'is_polysemous_ctx_term': text_ops.is_polysemous_ctx_term,
        'clustering_stem_key': text_ops.clustering_stem_key,
        'is_high_risk_review_item': text_ops.is_high_risk_review_item,
        'is_tutorial_or_scenario_title': text_ops.is_tutorial_or_scenario_title,
        'fold_diacritics': text_ops.fold_diacritics,
        'is_vehicle_card': text_ops.is_vehicle_card,
        'is_passenger_vehicle_card': text_ops.is_passenger_vehicle_card,
        'TEXT_ROLE_LABELS': text_ops.TEXT_ROLE_LABELS,
        'infer_text_role': text_ops.infer_text_role,
        'find_glossary_violations': text_ops.find_glossary_violations,
        'review_regression_reasons': text_ops.review_regression_reasons,
        'detect_suspicious_review_changes': text_ops.detect_suspicious_review_changes,
        'audit_intra_route_consistency': text_ops.audit_intra_route_consistency,
        'normalize_service_emdash': text_ops.normalize_service_emdash,
        'restore_line_endings': text_ops.restore_line_endings,
        'strip_operator_suffix': text_ops.strip_operator_suffix,
        'sanitize_legacy_zh': text_ops.sanitize_legacy_zh,
        'IN_COLAB': False,
        'ZIP_CURATED_OVERRIDES': _load_legacy_v9_curated_fixture(),
        'ZIP_DICTIONARIES': {},
        'CURATED_OVERRIDES_PATH': work_root / 'library' / 'curated_overrides.json',
        'DICTIONARIES_DIR': work_root / 'library' / 'dictionaries',
        # Config defaults
        'SCOPE': 'all',
        'BUNDLE_MODE': 'full',
        'REUSE_DRIVE_TM': False,
        'AUTO_HEAL_DRIVE_TM': True,
        'USE_TEMPLATE_COMPRESSION': False,
        'USE_GERMAN_REF': False,
        'REUSE_OFFICIAL_TM': True,
        'BATCH_ROWS': 10,
        'STATION_BATCH_ROWS': 20,
        'PREVIEW_ROWS': 12,
        'USE_GLOSSARY_EXACT': True,
        'USE_IMPORTED_PAKS': False,
        'FORCE_RETRANSLATE_PAKS': [],
        'EXCLUDE_DLC_PAKS': [],
        'EXCLUDE_MOD_PAKS': [],
        'PRUNE_LIBRARY_TO_CURRENT': False,
        'RESUME_CURRENT_RUN': True,
        'RUN_TAG': 'run-1',
        'SESSION_ID': 'sess-1',
        'ACTIVE_MOD_PAKS': None,
        'MERGE_PREVIOUS_MODS': True,
        'ALLOW_PARTIAL_PACK': True,
        'MAX_BATCH_CHARS': 1200,
        'AI_REVIEW_ENABLED': True,
        'AI_REVIEW_MODEL': 'gemma4-31b',
        'AI_REVIEW_SCOPE': 'risky',
        'AI_REVIEW_MIN_CHARS': 55,
        'AI_REVIEW_MIN_WORDS': 8,
        'AI_REVIEW_BATCH_ROWS': 4,
        'AI_REVIEW_REASONING_EFFORT': 'low',
        'AI_REVIEW_REASONING_BUDGET': 512,
        'AI_REVIEW_TEMPERATURE': 0.25,
        'AI_REVIEW_TOP_P': 0.95,
        'AI_REVIEW_SKIP_DONE': True,
        'RESPONSE_FORMAT_MODE': 'llama.cpp',
        'TERM_OVERRIDES': {},
        'LOCAL_CACHE': work_root / 'cache',
        'WORK_ROOT': work_root,
        'INPUT_DIR': work_root / 'inputs',
        'IMPORT_DIR': work_root / 'imports',
        'LIB_DIR': work_root / 'library',
        'OUTPUT_DIR': work_root / 'outputs',
        'MANUAL_CSV': work_root / 'library' / 'manual_overrides.csv',
        'AI_TM_PATH': work_root / 'library' / 'ai_tm.jsonl',
        'STATION_TM_PATH': work_root / 'library' / 'station_tm.jsonl',
        'TEMPLATE_TM_PATH': work_root / 'library' / 'template_tm.jsonl',
        'MOD_STATE_PATH': work_root / 'library' / 'mod_state.json',
        'AI_REVIEW_DONE_PATH': work_root / 'library' / 'ai_review_done.jsonl',
    }
    for d in ('cache', 'inputs', 'imports', 'library', 'outputs'):
        (work_root / d).mkdir(parents=True, exist_ok=True)
    exec(sections['engine'], ns)
    exec(sections['pack_lib'], ns)
    return ns


class StudioTests(unittest.TestCase):
    def test_locres_roundtrip_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'Sample.locres'
            rows = {
                'NS/Key1': (locres.native_hash('London Euston'), '伦敦尤斯顿'),
                'NS/Key2': (locres.native_hash('Open Doors'), '打开车门'),
                '/EmptyKey': (0, ''),
            }
            locres.save(p, rows)
            self.assertEqual(locres.read(p), rows)

    def test_text_ops_noise_service_and_template_regressions(self):
        # P1-2: genuine uppercase slash/hyphen labels & temperatures must NOT be rejected
        for good in (
            'THROTTLE/BRAKE', 'DOORS/COMM', 'DOORS/HATCHES', 'TRANS-PENNINE', 'RE-RECORD',
            '18c', '27c', 'London Euston', 'Open the Cab Door', 'Drive {TrainName} to Crewe',
        ):
            self.assertTrue(text_ops.is_translatable(good, is_mod=True), f'should accept {good!r}')

        # Genuine technical codes & fragments MUST still be rejected
        for bad in ('', 'r', 's', 'T-', 'b.', 'REX 58', '1A23', 'R 1234', '377/3', '86/2', 'A/B', '/Game/Route/Test', 'A_B_C'):
            self.assertFalse(text_ops.is_translatable(bad, is_mod=True), f'should reject {bad!r}')

        # P0-1: prefixless prose & UI prompts MUST NOT be split by decompose_service
        for non_service in (
            'Begin by setting the headlights to the tail position.',
            'Click the Right Mouse button to switch between Look and Control modes.',
            'Continue to walk the length of the train, checking as you go',
            'Drive this Avanti West Coast service from London Euston to Milton Keynes Central.',
            'Move to Guard Panel',
            'Set the DRA to OFF',
            'Pantograph Selector to AUTO',
            'A - B to C',
        ):
            self.assertIsNone(text_ops.decompose_service(non_service), f'must not decompose {non_service!r}')

        # P0-1: tight-dash headcodes, alphanumeric pairs, parenthesized trains, and trailing spaces MUST work
        svc_tight = text_ops.decompose_service('1Y28- Birmingham New Street to London Euston')
        self.assertIsNotNone(svc_tight)
        self.assertEqual(svc_tight['origin'], 'Birmingham New Street')
        self.assertEqual(svc_tight['destination'], 'London Euston')

        svc_s3 = text_ops.decompose_service('S3 (5731) Bregenz to St. Margrethen ')
        self.assertIsNotNone(svc_s3)
        self.assertEqual(svc_s3['origin'], 'Bregenz')
        self.assertEqual(svc_s3['destination'], 'St. Margrethen')
        self.assertEqual(
            text_ops.assemble_service('S3 (5731) Bregenz to St. Margrethen ', svc_s3, '布雷根茨', '圣马格雷滕'),
            'S3 (5731) 布雷根茨—圣马格雷滕 ',
        )

        svc_201 = text_ops.decompose_service('201D-01 - Harrow & Wealdstone to Elephant & Castle')
        self.assertIsNotNone(svc_201)
        self.assertEqual(svc_201['origin'], 'Harrow & Wealdstone')

        # P2-3: comma-separated Part suffix
        svc_comma = text_ops.decompose_service('1W00 Brighton to Bedford, Part 1')
        self.assertIsNotNone(svc_comma)
        self.assertEqual(svc_comma['origin'], 'Brighton')
        self.assertEqual(svc_comma['destination'], 'Bedford')
        self.assertEqual(
            text_ops.assemble_service('1W00 Brighton to Bedford, Part 1', svc_comma, '布莱顿', '贝德福德'),
            '1W00 布莱顿—贝德福德，第 1 部分',
        )

        # P0-2: template with residual alphanumeric digits (S3, Mk2D, 201D) + natural Chinese reordering
        s_mk2d = 'Class 86/2 Intercity 12 + 4 Mk2D Coaches'
        tpl = text_ops.make_template(s_mk2d, '', {})
        self.assertIsNotNone(tpl)
        self.assertEqual(
            text_ops.restore_template(s_mk2d, tpl['literals'], 'Class ⟦T0⟧/⟦T1⟧ 城际 ⟦T2⟧ + ⟦T3⟧ Mk2D 车厢'),
            s_mk2d.replace('Intercity', '城际').replace('Coaches', '车厢'),
        )
        # Reordered markers in Chinese
        s_plat = 'Platform 2 at 08:30'
        tpl_plat = text_ops.make_template(s_plat, '', {})
        self.assertEqual(
            text_ops.restore_template(s_plat, tpl_plat['literals'], '⟦T1⟧ 在 ⟦T0⟧ 号站台'),
            '08:30 在 2 号站台',
        )
        # Hallucinated extra digit or missing marker must still fail
        self.assertIsNone(text_ops.restore_template(s_plat, tpl_plat['literals'], '⟦T1⟧ 在 ⟦T0⟧ 号站台 9'))
        self.assertIsNone(text_ops.restore_template(s_plat, tpl_plat['literals'], '⟦T1⟧ 在站台'))

    def test_reuse_force_import_glossary_and_delta_mod_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)

            s_a = 'Open Cab Door'
            s_b = 'Close Cab Door'
            s_n = 'Neckartalbahn Route Intro'
            s_svc1 = '1H15: London Euston to Crewe'
            s_svc2 = '2C10: Crewe to Neckarstadt'
            s_tpl_single = 'Platform 9 ready'
            s_sw = 'Switch'
            s_horn = 'Horn'
            s_m1 = 'Doncaster Heritage Special'
            s_m2 = 'Sheffield Flyer'
            s_m_unused = 'Removed Route Mod'
            s_m3 = 'Leeds Express'

            strings = {}
            for s, scopes, paks in [
                (s_a, ['dlc'], ['Class70']),
                (s_b, ['dlc'], ['Class70']),
                (s_n, ['dlc'], ['Neckartalbahn']),
                (s_svc1, ['dlc'], ['Class70', 'Neckartalbahn']),
                (s_svc2, ['dlc'], ['Neckartalbahn']),
                (s_tpl_single, ['dlc'], ['Class70']),
                (s_sw, ['dlc'], ['Class70']),
                (s_horn, ['dlc'], ['Class70']),
                (s_m1, ['mod'], ['ModA']),
                (s_m2, ['mod'], ['ModB']),
                (s_m_unused, ['mod'], ['ModUnused']),
            ]:
                strings[text_ops.text_sha16(s)] = {'s': s, 'de': '', 'scopes': scopes, 'paks': paks}

            dlc_tables = {
                'TS2Prototype/Plugins/DLC/Class70/Content/Localization/Class70/zh/Class70.locres': {
                    'pak': 'Class70',
                    'entries': [
                        ['NS/K1', locres.native_hash(s_a), None, text_ops.text_sha16(s_a)],
                        ['NS/K2', locres.native_hash(s_b), None, text_ops.text_sha16(s_b)],
                        ['NS/K3', locres.native_hash(s_svc1), None, text_ops.text_sha16(s_svc1)],
                        ['NS/K5', locres.native_hash(s_tpl_single), None, text_ops.text_sha16(s_tpl_single)],
                        ['NS/KSW', locres.native_hash(s_sw), None, text_ops.text_sha16(s_sw)],
                        ['NS/KH', locres.native_hash(s_horn), None, text_ops.text_sha16(s_horn)],
                    ],
                },
                'TS2Prototype/Plugins/DLC/Neckar/Content/Localization/Neckar/zh/Neckar.locres': {
                    'pak': 'Neckartalbahn',
                    'entries': [
                        ['NS/KN', locres.native_hash(s_n), None, text_ops.text_sha16(s_n)],
                        ['NS/KN2', locres.native_hash(s_svc2), None, text_ops.text_sha16(s_svc2)],
                    ],
                },
            }
            core_path = 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres'
            mod_tables = {
                'core_path': core_path,
                'stock_core': [['CORE/K0', locres.native_hash('Core'), '核心']],
                'mods': {
                    'ModA': {'native_tables': {}, 'core_additions': [['MOD/A1', locres.native_hash(s_m1), text_ops.text_sha16(s_m1)]]},
                    'ModB': {'native_tables': {}, 'core_additions': [['MOD/B1', locres.native_hash(s_m2), text_ops.text_sha16(s_m2)]]},
                    'ModUnused': {'native_tables': {}, 'core_additions': [['MOD/U1', locres.native_hash(s_m_unused), text_ops.text_sha16(s_m_unused)]]},
                },
            }
            official_mem = {
                text_ops.text_sha16('London Euston'): '伦敦尤斯顿',
                text_ops.text_sha16('Crewe'): '克鲁',
                text_ops.text_sha16('Switch'): '切换',
            }
            glossary = {'Switch': '道岔', 'Horn': '鸣笛'}

            # Seed history + single-item template history
            tpl_example = text_ops.make_template('Platform 2 ready', '', {})
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': text_ops.text_sha16(s_a), 's': s_a, 'zh': '旧译打开门', 'run': 'old-run', 'sess': 's0'},
                {'k': text_ops.text_sha16(s_n), 's': s_n, 'zh': '旧译内卡', 'run': 'old-run', 'sess': 's0'},
                {'k': text_ops.text_sha16(s_b), 's': s_b, 'zh': '新译关门', 'run': 'run-1', 'sess': 'sess-1'},
            ])
            ns['append_jsonl_tm'](ns['TEMPLATE_TM_PATH'], [
                {'k': tpl_example['key'], 'src': tpl_example['src'], 'zh': '站台 ⟦T0⟧ 就绪', 'run': 'old-run', 'sess': 's0'},
            ])

            # 1) Force retranslate (REUSE_DRIVE_TM=False, RESUME_CURRENT_RUN=True) + Glossary reconciliation
            p1 = ns['compute_work_plan'](
                strings, dlc_tables, mod_tables, official_mem, glossary,
                reuse_drive_tm=False, reuse_official_tm=True, use_glossary_exact=True,
                resume_current_run=True, run_tag='run-1', session_id='sess-1',
            )
            self.assertNotIn(text_ops.text_sha16(s_a), p1['resolved'])
            self.assertEqual(p1['resolved'][text_ops.text_sha16(s_b)], '新译关门')
            self.assertEqual(p1['resolved'][text_ops.text_sha16(s_svc1)], '1H15: 伦敦尤斯顿—克鲁')
            self.assertEqual(p1['resolved'][text_ops.text_sha16(s_sw)], '切换')  # official_mem beats glossary conflict
            self.assertEqual(p1['resolved'][text_ops.text_sha16(s_horn)], '鸣笛')  # non-conflicting glossary reused

            # 2) Reuse Drive TM + single-item template reuse (explicitly enabled) + shared-station FORCE_RETRANSLATE_PAKS
            p2 = ns['compute_work_plan'](
                strings, dlc_tables, mod_tables, official_mem, glossary,
                reuse_drive_tm=True, use_template_compression=True, force_retranslate_paks=['Neckartalbahn'],
                resume_current_run=True, run_tag='run-1', session_id='sess-1',
            )
            self.assertEqual(p2['resolved'][text_ops.text_sha16(s_a)], '旧译打开门')
            self.assertEqual(p2['resolved'][text_ops.text_sha16(s_tpl_single)], '站台 9 就绪')  # P1-1c singleton reused!
            self.assertNotIn(text_ops.text_sha16(s_n), p2['resolved'])
            # P1-1a: shared station 'Crewe' (used in both Class70 and Neckartalbahn) MUST be forced!
            self.assertIn(text_ops.text_sha16('Crewe'), p2['station_queue'])
            self.assertIn(text_ops.text_sha16('Neckarstadt'), p2['station_queue'])

            # 3) Import external .pak with 1 matching hash and 1 stale hash
            imp_stage = root / 'imp_stage'
            locres.save(imp_stage / 'TS2Prototype/Plugins/DLC/Class70/Content/Localization/Class70/zh/Class70.locres', {
                'NS/K1': (locres.native_hash(s_a), '导入包开门'),
            })
            locres.save(imp_stage / 'TS2Prototype/Plugins/DLC/Neckar/Content/Localization/Neckar/zh/Neckar.locres', {
                'NS/KN': (locres.native_hash('OLD ENGLISH SOURCE'), '过期内卡译文'),
            })
            subprocess.run([str(REPAK), 'pack', str(imp_stage), str(root / 'imports' / 'external.pak'), '--version', 'V11', '-q'], check=True)

            p3 = ns['compute_work_plan'](
                strings, dlc_tables, mod_tables, official_mem, glossary,
                reuse_drive_tm=False, use_imported_paks=True, resume_current_run=False, repak_bin=REPAK,
            )
            self.assertEqual(p3['resolved'][text_ops.text_sha16(s_a)], '导入包开门')
            self.assertNotIn(text_ops.text_sha16(s_n), p3['resolved'])

            # 4) Full mod pack followed by mods_delta merge with manual override + uninstalled Mod pruning
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': text_ops.text_sha16(s_m1), 's': s_m1, 'zh': '唐卡斯特遗产专列', 'run': 'run-1', 'sess': 'sess-1'},
                {'k': text_ops.text_sha16(s_m2), 's': s_m2, 'zh': '谢菲尔德快车', 'run': 'run-1', 'sess': 'sess-1'},
                {'k': text_ops.text_sha16(s_m_unused), 's': s_m_unused, 'zh': '将被卸载模组', 'run': 'run-1', 'sess': 'sess-1'},
            ])
            built1 = ns['pack_outputs'](
                strings, dlc_tables, mod_tables, official_mem, glossary,
                bundle_mode='mods', scope='mods', allow_partial=True, reuse_drive_tm=True, repak_bin=REPAK,
            )
            self.assertEqual([p.name for p in built1], ['TSW7-ZH-Mods.pak'])

            # Edit manual_overrides.csv for ModA (untouched in delta) & uninstall ModUnused
            ns['MANUAL_CSV'].write_text(f'source,zh\n{s_m1},唐卡斯特遗产专列_人工修正\n', encoding='utf-8-sig')
            s_m2_new = 'Sheffield Flyer Updated'
            strings_delta = {
                text_ops.text_sha16(s_m2_new): {'s': s_m2_new, 'de': '', 'scopes': ['mod'], 'paks': ['ModB']},
                text_ops.text_sha16(s_m3): {'s': s_m3, 'de': '', 'scopes': ['mod'], 'paks': ['ModC']},
            }
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': text_ops.text_sha16(s_m2_new), 's': s_m2_new, 'zh': '谢菲尔德快车新版', 'run': 'run-2', 'sess': 'sess-2'},
                {'k': text_ops.text_sha16(s_m3), 's': s_m3, 'zh': '利兹特快', 'run': 'run-2', 'sess': 'sess-2'},
            ])
            mod_tables_delta = {
                'core_path': core_path,
                'stock_core': [['CORE/K0', locres.native_hash('Core'), '核心']],
                'mods': {
                    'ModB': {'native_tables': {}, 'core_additions': [['MOD/B1', locres.native_hash(s_m2_new), text_ops.text_sha16(s_m2_new)]]},
                    'ModC': {'native_tables': {}, 'core_additions': [['MOD/C1', locres.native_hash(s_m3), text_ops.text_sha16(s_m3)]]},
                },
            }
            built2 = ns['pack_outputs'](
                strings_delta, {}, mod_tables_delta, official_mem, glossary,
                bundle_mode='mods_delta', scope='mods', allow_partial=False, merge_previous_mods=True,
                reuse_drive_tm=True, run_tag='run-2', session_id='sess-2',
                active_mod_paks=['ModA', 'ModB', 'ModC'], repak_bin=REPAK,
            )
            unpack_dir = root / 'verify_mods'
            subprocess.run([str(REPAK), 'unpack', str(built2[0]), '-o', str(unpack_dir), '-q'], check=True)
            self.assertFalse((unpack_dir / core_path).exists())  # Never overwrite base CSXHeavyHaul.locres!
            uplugin_data = json.loads((unpack_dir / ns['MOD_UPLUGIN']).read_text(encoding='utf-8'))
            self.assertEqual(uplugin_data['LocalizationTargets'][0]['Name'], 'TSW7_ZH_Mods')
            self.assertEqual(uplugin_data['LocalizationTargets'][0]['LoadingPolicy'], 'Always')
            manifest_data = json.loads((unpack_dir / ns['MOD_UPLUGINMANIFEST']).read_text(encoding='utf-8'))
            self.assertEqual(manifest_data['Contents'][0]['Descriptor']['LocalizationTargets'][0]['Name'], 'TSW7_ZH_Mods')
            ugc_data = json.loads((unpack_dir / ns['MOD_UGC']).read_text(encoding='utf-8'))
            self.assertEqual(ugc_data['Name'], 'TSW7_ZH_Mods')
            self.assertTrue((unpack_dir / ns['MOD_LOCMETA']).read_bytes().startswith(locres.LOCMETA_MAGIC))
            mod_zh_res = locres.read(unpack_dir / ns['MOD_LOCRES_ZH'])
            mod_en_res = locres.read(unpack_dir / ns['MOD_LOCRES_EN'])
            self.assertNotIn('CORE/K0', mod_zh_res)
            self.assertEqual(mod_zh_res['MOD/A1'][1], '唐卡斯特遗产专列_人工修正')  # live re-resolved from manual_overrides!
            self.assertEqual(mod_en_res['MOD/A1'][1], s_m1)
            self.assertEqual(mod_zh_res['MOD/B1'][1], '谢菲尔德快车新版')
            self.assertEqual(mod_zh_res['MOD/C1'][1], '利兹特快')
            self.assertNotIn('MOD/U1', mod_zh_res)  # uninstalled ModUnused pruned!

    def test_delta_preserved_import_station_refresh_and_uninstall_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            core_path = 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres'

            s_imp = 'Preserved Mod Importable Text'
            s_stale = 'Preserved Mod Stale Text'
            s_svc = '1H15: Brighton to Bedford'
            strings_full = {
                text_ops.text_sha16(s_imp): {'s': s_imp, 'de': '', 'scopes': ['mod'], 'paks': ['ModA']},
                text_ops.text_sha16(s_stale): {'s': s_stale, 'de': '', 'scopes': ['mod'], 'paks': ['ModA']},
                text_ops.text_sha16(s_svc): {'s': s_svc, 'de': '', 'scopes': ['mod'], 'paks': ['ModA']},
            }
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': text_ops.text_sha16(s_imp), 's': s_imp, 'zh': '旧译模组甲', 'run': 'run-1', 'sess': 'sess-1'},
                {'k': text_ops.text_sha16(s_stale), 's': s_stale, 'zh': '旧译过期', 'run': 'run-1', 'sess': 'sess-1'},
            ])
            ns['append_jsonl_tm'](ns['STATION_TM_PATH'], [
                {'k': text_ops.text_sha16('Brighton'), 's': 'Brighton', 'zh': '布莱顿', 'run': 'run-1', 'sess': 'sess-1'},
                {'k': text_ops.text_sha16('Bedford'), 's': 'Bedford', 'zh': '贝德福德旧译', 'run': 'run-1', 'sess': 'sess-1'},
            ])
            mod_tables_full = {
                'core_path': core_path,
                'stock_core': [['CORE/K0', locres.native_hash('Core'), '核心']],
                'mods': {
                    'ModA': {
                        'native_tables': {},
                        'core_additions': [
                            ['MOD/A_IMP', locres.native_hash(s_imp), text_ops.text_sha16(s_imp)],
                            ['MOD/A_STALE', locres.native_hash(s_stale), text_ops.text_sha16(s_stale)],
                            ['MOD/A_SVC', locres.native_hash(s_svc), text_ops.text_sha16(s_svc)],
                        ],
                    },
                    'ModB': {
                        'native_tables': {},
                        'core_additions': [['MOD/B1', locres.native_hash(s_imp), text_ops.text_sha16(s_imp)]],
                    },
                },
            }
            ns['pack_outputs'](
                strings_full, {}, mod_tables_full, {}, {},
                bundle_mode='mods', scope='mods', allow_partial=False,
                reuse_drive_tm=True, run_tag='run-1', session_id='sess-1', repak_bin=REPAK,
            )

            # P1-2A: Put external.pak in imports/ targeting ModA (NOT present in delta mod_tables['mods'])
            imp_stage = root / 'imp_delta'
            locres.save(imp_stage / core_path, {
                'MOD/A_IMP': (locres.native_hash(s_imp), '外部包新译模组甲'),
                'MOD/A_STALE': (locres.native_hash('OUTDATED SOURCE'), '外部包过期译文'),
            })
            subprocess.run([str(REPAK), 'pack', str(imp_stage), str(root / 'imports' / 'mod_patch.pak'), '--version', 'V11', '-q'], check=True)

            # P1-2B: Update station 'Bedford' in station_tm under run-2 (ModA timetable service must refresh!)
            ns['append_jsonl_tm'](ns['STATION_TM_PATH'], [
                {'k': text_ops.text_sha16('Bedford'), 's': 'Bedford', 'zh': '贝德福德新译', 'run': 'run-2', 'sess': 'sess-2'},
            ])

            # P2-2: Uninstall-only mods_delta (mods={}, active_mod_paks=['ModA'])
            # Put Brighton in official_mem so Brighton resolves even with reuse_drive_tm=False while Bedford comes from run-2
            mod_tables_prune = {'core_path': core_path, 'stock_core': [['CORE/K0', locres.native_hash('Core'), '核心']], 'mods': {}}
            built = ns['pack_outputs'](
                {}, {}, mod_tables_prune, {text_ops.text_sha16('Brighton'): '布莱顿'}, {},
                bundle_mode='mods_delta', scope='mods', allow_partial=False, merge_previous_mods=True,
                reuse_drive_tm=False, use_imported_paks=True,
                run_tag='run-2', session_id='sess-2', active_mod_paks=['ModA'], repak_bin=REPAK,
            )
            unpack_dir = root / 'verify_delta_prune'
            subprocess.run([str(REPAK), 'unpack', str(built[0]), '-o', str(unpack_dir), '-q'], check=True)
            core_res = locres.read(unpack_dir / ns['MOD_LOCRES_ZH'])
            self.assertEqual(core_res['MOD/A_IMP'][1], '外部包新译模组甲')  # P1-2A refreshed from imports/*.pak!
            self.assertEqual(core_res['MOD/A_STALE'][1], '旧译过期')  # stale hash rejected!
            self.assertEqual(core_res['MOD/A_SVC'][1], '1H15: 布莱顿—贝德福德新译')  # P1-2B station refresh!
            self.assertNotIn('MOD/B1', core_res)  # P2-2 ModB pruned on uninstall-only delta!

    def test_intra_mod_ambiguous_key_preserved_in_extract_pack(self):
        import extract_pack
        import struct

        def make_ftext(ns_str: str, key_hex32: str, src: str) -> bytes:
            def fstr(t: str) -> bytes:
                b = t.encode('ascii') + b'\0'
                return struct.pack('<i', len(b)) + b
            # uint32 flags=0 (plus padding byte 0 before namespace), fstring(ns), fstring(key_hex32), fstring(src)
            return b'\x00' * 5 + fstr(ns_str) + fstr(key_hex32) + fstr(src)

        key_hex = '061C11B148B1D807F2CE45954C3DFE6A'
        uexp_bytes = make_ftext('NS', key_hex, 'Short Objective') + b'\x00\x00' + make_ftext('NS', key_hex, 'Long Detailed Objective Text')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            core_dir = root / 'core'
            dlc_dir = root / 'dlc'
            mod_dir = root / 'mods'
            for d in (core_dir, dlc_dir, mod_dir):
                d.mkdir()
            # Minimal core pak with CSXHeavyHaul.locres
            core_stage = root / 'core_stage'
            core_path = 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres'
            locres.save(core_stage / core_path, {'CORE/K0': (locres.native_hash('Core'), '核心')})
            subprocess.run([str(REPAK), 'pack', str(core_stage), str(core_dir / 'Core.pak'), '--version', 'V11', '-q'], check=True)

            # Minimal mod pak with intra-mod ambiguous key in Scenarios/S1.uexp
            mod_stage = root / 'mod_stage'
            uexp_path = mod_stage / 'TS2Prototype/Plugins/DLC/TestMod/Content/Scenarios/S1.uexp'
            uexp_path.parent.mkdir(parents=True, exist_ok=True)
            uexp_path.write_bytes(uexp_bytes)
            subprocess.run([str(REPAK), 'pack', str(mod_stage), str(mod_dir / 'ModAmbig.pak'), '--version', 'V11', '-q'], check=True)

            out_zip = root / 'out.zip'
            # Isolate extract_pack cache/output paths cleanly
            old_paths = (extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH, extract_pack.MOD_SNAPSHOT_PATH,
                         extract_pack.MOD_KEY_REGISTRY_PATH, extract_pack.OUTPUT_DIR)
            try:
                extract_pack.CACHE_DIR = root / 'cache'
                extract_pack.INDEX_CACHE_PATH = extract_pack.CACHE_DIR / 'pak_index_cache.json'
                extract_pack.MOD_SNAPSHOT_PATH = extract_pack.CACHE_DIR / 'last_mod_snapshot.json'
                extract_pack.MOD_KEY_REGISTRY_PATH = extract_pack.CACHE_DIR / 'mod_key_registry.json'
                extract_pack.OUTPUT_DIR = root / 'output'
                extract_pack.OUTPUT_DIR.mkdir()
                extract_pack.main(['--mode', 'mods', '--core-dir', str(core_dir), '--dlc-dir', str(dlc_dir), '--mod-dir', str(mod_dir), '--out', str(out_zip)])

                reg = json.loads(extract_pack.MOD_KEY_REGISTRY_PATH.read_text(encoding='utf-8'))
                self.assertEqual(reg['ModAmbig'][f'NS/{key_hex}'], ['Long Detailed Objective Text', 'Short Objective'])
                report_text = (extract_pack.OUTPUT_DIR / 'Mod-report.csv').read_text(encoding='utf-8-sig')
                self.assertIn('ModAmbig,0,0,0,0,1,0', report_text)  # ambiguous=1!
            finally:
                (extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH, extract_pack.MOD_SNAPSHOT_PATH,
                 extract_pack.MOD_KEY_REGISTRY_PATH, extract_pack.OUTPUT_DIR) = old_paths

    def test_mock_openai_transient_retry_bisect_and_parallel(self):
        attempts = {'count': 0}
        lock = threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                body = json.loads(self.rfile.read(length))
                items = json.loads(body['messages'][1]['content'])
                with lock:
                    attempts['count'] += 1
                    n = attempts['count']
                # Inject transient 503 on first 2 calls to verify backoff retry
                if n <= 2:
                    self.send_response(503)
                    self.end_headers()
                    self.wfile.write(b'server busy')
                    return
                if len(items) > 2:
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(b'context length exceeded')
                    return
                rows = [{'id': it['id'], 'zh': f'中文_{it["src"]}'} for it in items]
                payload = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'rows': rows})}}]})
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(payload.encode('utf-8'))

            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                ns = load_colab_engine(Path(tmp))
                ns['time'].sleep = lambda _s: None  # speed up backoff in unit test
                url = f'http://127.0.0.1:{srv.server_port}'
                ids = ['id1', 'id2', 'id3', 'id4']
                src_map = {'id1': 'Hello {0}', 'id2': 'Door', 'id3': 'Brake', 'id4': 'Horn'}

                def row_fn(k, pos):
                    masked, saved = text_ops.mask_protected(src_map[k])
                    return {'id': pos, 'src': masked}, saved

                def val_fn(k, zh, saved):
                    return text_ops.unmask_protected(zh, saved)

                collected = {}

                def worker(b):
                    ans = ns['translate_with_bisect'](b, row_fn, val_fn, 'sys', url, 'qwen4', {})
                    collected.update(ans)

                ns['run_parallel_batches'](ns['make_batches'](ids, row_fn, 4), worker, len(ids), 2, 'test')
                self.assertEqual(collected['id1'], '中文_Hello {0}')
                self.assertEqual(len(collected), 4)
                self.assertGreaterEqual(attempts['count'], 5)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_qa_audit_translation_and_qa_check(self):
        self.assertEqual(text_ops.audit_translation('Open {0} doors', '打开 {0} 扇车门'), [])
        self.assertIn('token_mismatch', text_ops.audit_translation('Open {0} doors', '打开车门'))
        self.assertIn('number_mismatch', text_ops.audit_translation('Speed 80 km/h', '限速 120 公里/小时'))
        self.assertIn('model_artifact', text_ops.audit_translation('Cab Light', '驾驶室灯 ⟦T0⟧'))
        self.assertIn('model_artifact', text_ops.audit_translation('Cab Light', '```json\n{"zh": "灯"}'))
        self.assertIn('no_han', text_ops.audit_translation('Cab Light', 'Cab Light'))
        self.assertIn('length_anomaly', text_ops.audit_translation('Drive this long freight train all the way from Carlisle to Crewe.', '开'))
        self.assertIn('high_latin_ratio', text_ops.audit_translation('Drive this service to London Euston terminal', '开往 London Euston terminal station service'))

    def test_dlc_scope_missing_and_fixes_and_prune(self):
        import extract_pack
        from tools import qa_check
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            core_dir, dlc_dir, mod_dir, ref_dir = root / 'core', root / 'dlc', root / 'mods', root / 'ref'
            for d in (core_dir, dlc_dir, mod_dir, ref_dir):
                d.mkdir()

            # Core pak
            core_stage = root / 'core_stage'
            core_path = 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres'
            locres.save(core_stage / core_path, {'CORE/K0': (locres.native_hash('Core'), '核心')})
            subprocess.run([str(REPAK), 'pack', str(core_stage), str(core_dir / 'Core.pak'), '--version', 'V11', '-q'], check=True)

            # 1) Healthy official DLC (has 10/11 translated + 1 missing abbr 'LZB' + 1 non-Han format '{Temperature}°C')
            #    PLUS 1 known-bad official translation ('Bad Official') + 1 NBSP-only tweak + 1 English reversion
            healthy_slot_en = 'TS2Prototype/Plugins/DLC/Healthy/Content/Localization/Healthy/en/Healthy.locres'
            healthy_slot_zh = 'TS2Prototype/Plugins/DLC/Healthy/Content/Localization/Healthy/zh/Healthy.locres'
            h_stage = root / 'h_stage'
            en_rows = {f'NS/OK{i}': (locres.native_hash(f'Train Brake {i}'), f'Train Brake {i}') for i in range(10)}
            en_rows['NS/LZB'] = (locres.native_hash('LZB'), 'LZB')
            en_rows['NS/TEMP'] = (locres.native_hash('{Temperature}°C'), '{Temperature}°C')
            en_rows['NS/BAD'] = (locres.native_hash('Heathrow Connect'), 'Heathrow Connect')
            en_rows['NS/NBSP'] = (locres.native_hash('Platform 1'), 'Platform 1')
            en_rows['NS/ENG'] = (locres.native_hash('Cardiff Bay'), 'Cardiff Bay')
            locres.save(h_stage / healthy_slot_en, en_rows)

            zh_rows = {f'NS/OK{i}': (locres.native_hash(f'Train Brake {i}'), f'列车制动 {i}') for i in range(10)}
            zh_rows['NS/TEMP'] = (locres.native_hash('{Temperature}°C'), '{Temperature}°C')
            zh_rows['NS/BAD'] = (locres.native_hash('Heathrow Connect'), '希思罗遗产铁路')
            zh_rows['NS/NBSP'] = (locres.native_hash('Platform 1'), '站台\xa01')
            zh_rows['NS/ENG'] = (locres.native_hash('Cardiff Bay'), '卡迪夫湾站')
            locres.save(h_stage / healthy_slot_zh, zh_rows)
            subprocess.run([str(REPAK), 'pack', str(h_stage), str(dlc_dir / 'TS2Prototype-WindowsNoEditor-Healthy.pak'), '--version', 'V11', '-q'], check=True)

            # Reference fix tree matching Healthy
            ref_rows = dict(zh_rows)
            ref_rows['NS/BAD'] = (locres.native_hash('Heathrow Connect'), '社区参考希思罗连线')
            ref_rows['NS/NBSP'] = (locres.native_hash('Platform 1'), '站台 1')  # NBSP only -> ignored!
            ref_rows['NS/ENG'] = (locres.native_hash('Cardiff Bay'), 'Cardiff Bay')  # English reversion -> ignored!
            locres.save(ref_dir / healthy_slot_zh, ref_rows)

            # 2) Low-coverage DLC (1/10 = 10% < 70%) -> treated as unlocalized, all 9 missing queued
            low_slot_en = 'TS2Prototype/Plugins/DLC/LowCov/Content/Localization/LowCov/en/LowCov.locres'
            low_slot_zh = 'TS2Prototype/Plugins/DLC/LowCov/Content/Localization/LowCov/zh/LowCov.locres'
            l_stage = root / 'l_stage'
            locres.save(l_stage / low_slot_en, {f'NS/L{i}': (locres.native_hash(f'Cab Switch {i}'), f'Cab Switch {i}') for i in range(10)})
            locres.save(l_stage / low_slot_zh, {'NS/L0': (locres.native_hash('Cab Switch 0'), '驾驶室开关 0')})
            subprocess.run([str(REPAK), 'pack', str(l_stage), str(dlc_dir / 'TS2Prototype-WindowsNoEditor-LowCov.pak'), '--version', 'V11', '-q'], check=True)

            out_zip = root / 'clean.zip'
            old_paths = (extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH, extract_pack.MOD_SNAPSHOT_PATH,
                         extract_pack.MOD_KEY_REGISTRY_PATH, extract_pack.OUTPUT_DIR)
            try:
                extract_pack.CACHE_DIR = root / 'cache'
                extract_pack.INDEX_CACHE_PATH = extract_pack.CACHE_DIR / 'pak_index_cache.json'
                extract_pack.MOD_SNAPSHOT_PATH = extract_pack.CACHE_DIR / 'last_mod_snapshot.json'
                extract_pack.MOD_KEY_REGISTRY_PATH = extract_pack.CACHE_DIR / 'mod_key_registry.json'
                extract_pack.OUTPUT_DIR = root / 'output'
                extract_pack.OUTPUT_DIR.mkdir()
                extract_pack.main([
                    '--mode', 'dlc', '--dlc-scope', 'missing-and-fixes', '--trust-official',
                    '--fix-ref-dir', str(ref_dir),
                    '--core-dir', str(core_dir), '--dlc-dir', str(dlc_dir), '--mod-dir', str(mod_dir),
                    '--out', str(out_zip),
                ])
            finally:
                (extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH, extract_pack.MOD_SNAPSHOT_PATH,
                 extract_pack.MOD_KEY_REGISTRY_PATH, extract_pack.OUTPUT_DIR) = old_paths

            with ZipFile(out_zip) as zf:
                meta = json.loads(zf.read('meta.json'))
                off_mem = json.loads(zf.read('official_memory.json'))
                strings = json.loads(zf.read('strings.json'))
                dlc_tables = json.loads(zf.read('dlc_tables.json'))
                glossary = json.loads(zf.read('glossary.json'))

            self.assertEqual(meta['stats']['dlc_fix_keys'], 1)
            # Only NS/BAD ('Heathrow Connect') should be pending in Healthy; LZB, {Temperature}°C, NBSP, ENG must NOT be queued!
            healthy_pending = [e for e in dlc_tables[healthy_slot_zh]['entries'] if e[3] is not None]
            self.assertEqual(len(healthy_pending), 1)
            self.assertEqual(strings[healthy_pending[0][3]]['s'], 'Heathrow Connect')
            # Known-bad official translation '希思罗遗产铁路' MUST NOT be in official_memory!
            self.assertNotIn(text_ops.text_sha16('Heathrow Connect'), off_mem)
            # LowCov (10% coverage) has all 9 missing keys queued
            low_pending = [e for e in dlc_tables[low_slot_zh]['entries'] if e[3] is not None]
            self.assertEqual(len(low_pending), 9)

            # Now test Colab pack_outputs: EXCLUDE_DLC_PAKS + PRUNE_LIBRARY_TO_CURRENT + PAK diff + qa_check
            ns = load_colab_engine(root / 'colab_ws')
            # Seed ai_tm with current strings + 1 stale string not in current strings
            records = [
                {'k': sid, 's': rec['s'], 'zh': f'中文译文_{i}', 'run': 'run-1', 'sess': 'sess-1'}
                for i, (sid, rec) in enumerate(strings.items())
            ]
            records.append({'k': 'deadbeef00000000', 's': 'Obsolete String', 'zh': '过期译文', 'run': 'run-1', 'sess': 'sess-1'})
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], records)

            # Build initial PAK containing BOTH Healthy & LowCov
            ns['pack_outputs'](
                strings, dlc_tables, {'core_path': core_path, 'stock_core': [], 'mods': {}},
                off_mem, glossary, bundle_mode='dlc', scope='dlc', reuse_drive_tm=True,
                allow_partial=False, repak_bin=REPAK,
            )
            # Now exclude Healthy & prune library under full+all -> old PAK had 2 tables, new has 1 table (1 removed!)
            built = ns['pack_outputs'](
                strings, dlc_tables, {'core_path': core_path, 'stock_core': [], 'mods': {}},
                off_mem, glossary, bundle_mode='full', scope='all', reuse_drive_tm=True,
                exclude_dlc_paks=['Healthy'], prune_library=True,
                allow_partial=False, repak_bin=REPAK,
            )
            self.assertTrue((ns['LIB_DIR'] / 'ai_tm.jsonl.bak').is_file())
            self.assertNotIn('Obsolete String', ns['AI_TM_PATH'].read_text(encoding='utf-8'))
            listed = subprocess.check_output([str(REPAK), 'list', str(built[0])], text=True, encoding='utf-8').splitlines()
            self.assertEqual(listed, [low_slot_zh])

            # Verify qa_check.inspect_pak runs cleanly on built PAK (with LowCov only)
            low_only_zip = root / 'low_only.zip'
            with ZipFile(out_zip) as src_z, ZipFile(low_only_zip, 'w') as dst_z:
                for n in src_z.namelist():
                    if n == 'dlc_tables.json':
                        dst_z.writestr(n, json.dumps({low_slot_zh: dlc_tables[low_slot_zh]}))
                    else:
                        dst_z.writestr(n, src_z.read(n))
            summary, qa_issues = qa_check.inspect_pak(low_only_zip, built[0], repak_bin=REPAK)
            self.assertEqual(summary['checked_entries'], 10)
            self.assertEqual(qa_issues, [])

    def test_hard_rejection_reasons_and_domain_gates(self):
        # 1. Quote-cut & dangling verb truncations
        self.assertIn(
            'truncated_dangling',
            text_ops.hard_rejection_reasons('Next, navigate to the Switches page and enable the Driver Vigilance Device.', '接着，进入'),
        )
        self.assertIn(
            'truncated_dangling',
            text_ops.hard_rejection_reasons('Set the Signal Lights to HEADLIGHTS', '将信号灯设置为'),
        )
        self.assertIn(
            'truncated_no_term',
            text_ops.hard_rejection_reasons(
                "The Class 805s consist of thirteen 5-car sets, replacing the older Class 221 'Super Voyager' units from 2002. These can be seen on services from London to Birmingham, Chester and North Wales. The units are maintained at Oxley depot near Wolverhampton.",
                '805 型由十三列 5 节编组组成，用于替换 2002 年起使用的较旧的 221 型',
            ),
        )
        # 2. Formation truncations
        self.assertIn(
            'truncated_formation',
            text_ops.hard_rejection_reasons("GWR Class 43 '43002' + Mk3 Coaches x8 [Down Loaded]", 'GWR 43 型'),
        )
        self.assertIn(
            'truncated_formation',
            text_ops.hard_rejection_reasons("GWR Class 43 'The Welshman' + Mk3 Coaches x8 [Down Loaded]", '+ Mk3 客车 x8 [下行重载]'),
        )
        # 3. Spurious ellipsis & model artifact
        self.assertIn(
            'truncated_ellipsis',
            text_ops.hard_rejection_reasons(
                'Good morning, today You will be taking NEx from Česká Třebová to Hamburg.',
                '早上好！今天您要驾驶 NEx 列车从捷克特热博瓦……',
            ),
        )
        self.assertIn(
            'model_artifact',
            text_ops.hard_rejection_reasons('Take the loco at track 10b.', '取用 ⟦T10b⟧ 道的 ⟦Class 750⟧ 机车。'),
        )
        # 4. Number dropped vs allowed decades/currency/leading zero
        self.assertIn(
            'number_dropped',
            text_ops.hard_rejection_reasons("Enter '9 15 24 20'", '输入'),
        )
        self.assertIn(
            'number_dropped',
            text_ops.hard_rejection_reasons('Built between 2009 and 2012.', '1990 至 2012 年间制造。'),
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Introduced in the 1950s and renovated at a cost of £100m on Track 03.',
                '20 世纪 50 年代引入，并在 3 道耗资 1 亿英镑翻修。',
            ),
            [],
        )
        # 5. Embedded English & domain mistranslations
        self.assertIn(
            'inline_untranslated',
            text_ops.hard_rejection_reasons(
                'Operate on the West Coast Main Line near Watford Junction.',
                '在西 coast 干线沃特福德 junction 附近运行。',
            ),
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons('6O05 - Colnbrook to Grain Oil Terminal', '6O05 - 科恩布鲁克 — 谷物油脂终点站'),
        )
        # US unit grain train MUST be allowed to translate "grain" as 谷物
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Continue the run of a unit grain train from Summit to San Bernardino.',
                '继续驾驶谷物专列从萨米特前往圣贝纳迪诺。',
            ),
            [],
        )
        # Short UI button labels & neutral position must NOT false-trigger dangling/no_term
        self.assertEqual(text_ops.hard_rejection_reasons('Quick Tap Down', '快速点按下'), [])
        self.assertEqual(
            text_ops.hard_rejection_reasons('Set the Reverser handle into the Neutral position.', '将反向器手柄设置为空档'),
            [],
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons('Class 70', '车型 70'),
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons('Press the left side door button.', '按下右侧车门按钮。'),
        )
        # 6. Untranslated stations rejected in station mode, livery codes tolerated in general mode
        self.assertIn(
            'untranslated_station',
            text_ops.hard_rejection_reasons('Henley-on-Thames', 'Henley-on-Thames', mode='station'),
        )
        # 7. Sentence drop check & station drift check
        self.assertTrue(
            text_ops.check_sentence_drop(
                'This is the first sentence. Here is the second sentence about the route. Finally this third sentence explains the brakes.',
                '这是第一句。',
            )
        )
        self.assertFalse(
            text_ops.check_sentence_drop(
                'Drive down to St. Mary Jn. today. Check No. 1 valve carefully. Keep within 40 mph.',
                '今天驾驶前往圣玛丽枢纽。仔细检查 1 号阀门，并保持 40 英里/小时以内。',
            )
        )
        self.assertIn(
            'sentence_dropped',
            text_ops.hard_rejection_reasons(
                'This is sentence one with details. This is sentence two with more details. This is sentence three with final details.',
                '这是第一句带细节的话。',
            ),
        )
        drift_res = text_ops.find_station_consistency_issues(
            {'sid1': '在斯特拉德和汤布里奇之间运行东南铁路班次。'},
            {'sid1': {'s': 'Run Southeastern services between Strood and Tonbridge.'}},
            {'Strood': '斯特鲁德'},
        )
        self.assertIn('sid1', drift_res)

        # 8. Cross City / WCML / Czech-diacritic bare places caught; parenthetical glosses preserved
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('170/5 Class WMT Cross City', '170/5 型（WMT）交叉城市'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('WCML: Crewe to Milton Keynes', 'WCML：克鲁至米尔顿凯恩斯'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('Manchester Airport Commuter', '曼彻斯特机场通勤列车'))
        self.assertIn('untranslated_foreign_place', text_ops.hard_rejection_reasons('Liberec - Stará Paka', '利贝雷茨 - Stará Paka'))
        self.assertIn('untranslated_foreign_place', text_ops.hard_rejection_reasons('Stará Paka 2 - Kostalov 2', 'Stará Paka 站 2 道 - Kostalov 站 2 道'))
        self.assertIn('untranslated_foreign_place', text_ops.hard_rejection_reasons('Drive through Malá Skála.', '驶过 Malá Skála 站。'))
        self.assertIn('unsolicited_paren_gloss', text_ops.audit_translation('Drive to Stará Paka.', '驾驶前往斯塔拉帕卡（Stará Paka）。'))
        self.assertEqual(text_ops.hard_rejection_reasons('Drive to Stará Paka.', '驾驶前往斯塔拉帕卡（Stará Paka）。'), [])
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Drive this Southeastern passenger service between Strood and Paddock Wood.',
                '驾驶这趟东南铁路客运列车，从斯特鲁德开往帕多克伍德。',
            ),
            [],
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons('Drive to Stará Paka.', '驾驶前往斯塔拉帕卡。'),
            [],
        )
        self.assertIn('斯特鲁德', drift_res['sid1'][0])

        # 9. General bare_foreign_word / unsolicited_paren_gloss (soft QA warnings routed to Pass-2 Critic) / Freightliner-GBRf-Southeastern / awkward_vehicle_card / inconsistent_oebb
        self.assertIn(
            'bare_foreign_word',
            text_ops.audit_translation(
                'Drive this Hull Trains Service from Doncaster to Selby.',
                '驾驶这趟 Hull Trains 列车，从唐卡斯特站开往塞尔比。',
            ),
        )
        self.assertIn(
            'bare_foreign_word',
            text_ops.audit_translation(
                'Almtalbahn: Wels - Grünau im Almtal',
                '阿尔姆河谷铁路：韦尔斯—格林瑙 im 阿尔姆谷',
            ),
        )
        self.assertIn(
            'bare_foreign_word',
            text_ops.audit_translation(
                '1D11 0708 Birmingham Int to Holyhead',
                '1D11 0708 伯明翰Int — 霍利黑德',
            ),
        )
        self.assertIn(
            'unsolicited_paren_gloss',
            text_ops.audit_translation(
                'Drive this empty London Underground train from Kilburn High Road.',
                '驾驶这趟空载的伦敦地铁（London Underground）列车，从基尔本高路站（Kilburn High Road）出发。',
            ),
        )
        self.assertIn(
            'unsolicited_paren_gloss',
            text_ops.audit_translation(
                '6M72 1855 Doncaster Up Decoy to Carlisle N.Y.',
                '6M72 1855 唐卡斯特上行迪科伊调车场（Doncaster Up Decoy）— 卡莱尔新编组场',
            ),
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Drive this Hull Trains Service from Doncaster to Selby.',
                '驾驶这趟 Hull Trains 列车，从唐卡斯特站开往塞尔比。',
            ),
            [],
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons(
                'Drive this GB Railfreight Intermodal Train between Camden Junction and Milton Keynes.',
                '驾驶这趟英国铁路货运公司（GB Railfreight）多式联运列车，在卡姆登枢纽与米尔顿凯恩斯之间运行。',
            ),
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons(
                'Drive this Freightliner Coal Train between Wembley and Bletchley.',
                '驾驶这趟货运班列（Freightliner）煤炭列车，在温布利与布莱奇利之间运行。',
            ),
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons(
                'Explore Kent aboard the Southeastern Class 375/3.',
                '乘坐东南高铁线 375/3 型动车组游览肯特郡。',
            ),
        )
        s_ecs = 'Drive this Southeastern ECS service around Maidstone West.'
        z_ecs = '驾驶这趟 Southeastern 空客车底服务，在梅德斯通西站周边运行。'
        defect_desc = text_ops.describe_defects(s_ecs, z_ecs)
        self.assertIn('空车回送列车', defect_desc)
        soft_desc = text_ops.describe_defects(s_ecs, z_ecs, reasons=text_ops.audit_translation(s_ecs, z_ecs))
        self.assertIn('Southeastern', soft_desc)
        # Clean Chinese prose, Freightliner/GBRf brand names, short (EMD) glosses, source parens, & pure vehicle codes pass
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Drive this empty London Underground train from Kilburn High Road.',
                '驾驶这列伦敦地铁空车，从基尔本高路站出发。',
            ),
            [],
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Drive this GB Railfreight Intermodal Train between Camden Junction and Milton Keynes.',
                '驾驶这趟 GBRf 联运列车，在卡姆登枢纽与米尔顿凯恩斯之间运行。',
            ),
            [],
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons(
                'Drive this Avanti West Coast service between London Euston and Milton Keynes Central.',
                '驾驶这趟阿万蒂西海岸列车，往返于伦敦尤斯顿站与米尔顿凯恩斯中央站之间。',
            ),
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons(
                'Drive this Avanti West Coast service between Watford Junction and London Euston.',
                '驾驶这趟阿万蒂西海岸列车，往返沃特福德枢纽站与伦敦尤斯顿站之间。',
            ),
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Drive this Avanti West Coast service between London Euston and Milton Keynes Central.',
                '驾驶这趟阿万蒂西海岸列车，从伦敦尤斯顿站开往米尔顿凯恩斯中央站。',
            ),
            [],
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons(
                'In this tutorial, you will learn how to carry out a full cold start on the Freightliner Class 70 locomotive.',
                '在本教程中，您将学习如何对福莱特莱纳英铁 70 型机车完成一次完整的冷启动。',
            ),
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'In this tutorial, you will learn how to carry out a full cold start on the Freightliner Class 70 locomotive.',
                '在本教程中，您将学习如何对福莱特莱纳 Class 70 机车完成一次完整的冷启动。',
            ),
            [],
        )
        self.assertIn(
            'bare_foreign_word',
            text_ops.audit_translation(
                '4M43: London Gateway Frghtliner to Lawley Street F.L.T.',
                '4M43: Freightliner 伦敦门户站至劳利街货运集装箱站',
            ),
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons(
                '4M43: London Gateway Frghtliner to Lawley Street F.L.T.',
                '4M43: Freightliner 伦敦门户站至劳利街货运集装箱站',
            ),
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons(
                '4M43: London Gateway Frghtliner to Lawley Street F.L.T.',
                '4M43: 福莱特莱纳伦敦门户站至劳利街货运集装箱站',
            ),
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                '4M43: London Gateway Frghtliner to Lawley Street F.L.T.',
                '4M43: 伦敦门户港货运集装箱站 — 劳利街货运集装箱站',
            ),
            [],
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons(
                'Drive this special service from Doncaster R.M.T. to Peterborough.',
                '驾驶这趟特殊列车，从唐卡斯特站 R.M.T. 驶往彼得伯勒。',
            ),
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Drive this special service from Doncaster R.M.T. to Peterborough.',
                '驾驶这趟专列，从唐卡斯特皇家邮政货运站开往彼得伯勒。',
            ),
            [],
        )
        self.assertIn(
            'domain_mistranslation',
            text_ops.hard_rejection_reasons(
                'Drive this Avanti West Coast ECS service between London Euston and Wembley Inter City Depot.',
                '驾驶这趟阿万蒂西海岸的空车转线列车，往返于伦敦尤斯顿站与温布利城际车辆段之间。',
            ),
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Drive this Avanti West Coast ECS service between London Euston and Wembley Inter City Depot.',
                '驾驶这趟阿万蒂西海岸空车回送列车，从伦敦尤斯顿站开往温布利城际车辆段。',
            ),
            [],
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Drive this Freightliner Coal Train between Wembley and Bletchley.',
                '驾驶这趟福莱特莱纳煤炭列车，从温布利开往布莱奇利。',
            ),
            [],
        )
        self.assertEqual(text_ops.hard_rejection_reasons('Electro-Motive', '易安迪（EMD）'), [])
        self.assertEqual(text_ops.hard_rejection_reasons('ÖBB 5022 (Cityjet)', '奥铁 5022 型（Cityjet）'), [])
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                'Drive this Southeastern ECS service around Maidstone West.',
                '驾驶这趟东南铁路空客车底班次，在梅德斯通西站周边运行。',
            ),
            [],
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons('Class 375/3 SEB', 'Class 375/3 SEB'),
            [],
        )
        self.assertEqual(
            text_ops.hard_rejection_reasons(
                '66010 Freightliner x20 HKA [Loaded]',
                '66010 Freightliner ×20 HKA [重车]',
            ),
            [],
        )
        # Awkward "X 型 OP" cards & inconsistent ÖBB caught; non-UK technical codes like "171 型 DMCL" allowed
        self.assertIn('awkward_vehicle_card', text_ops.hard_rejection_reasons('Class 375/3 SEB', '375/3 型 SEB'))
        self.assertIn('awkward_vehicle_card', text_ops.hard_rejection_reasons('Class 150/1 NT', '150/1 型 NT'))
        self.assertEqual(text_ops.hard_rejection_reasons('BR 171 DMCL', '171 型 DMCL'), [])
        self.assertIn('inconsistent_oebb', text_ops.hard_rejection_reasons('ÖBB 5022 (Cityjet - VOR)', '奥地利联邦铁路 5022 型（“城市快线”-VOR）'))
        self.assertIn('inconsistent_oebb', text_ops.hard_rejection_reasons('ÖBB 5022 (Cityjet - OÖVV)', 'ÖBB 5022（Cityjet - 上奥地利）'))

    def test_audit_and_repair_end_to_end(self):
        from archive_legacy import audit_repair
        from zipfile import ZipFile

        s_bad_cut = 'Next, navigate to the Switches page and enable the Driver Vigilance Device.'
        s_bad_num = "Enter '9 15 24 20'"
        s_good = 'Open Cab Door'
        s_svc = '6O05 Carlisle N.Y. to Grain Oil Terminal'
        s_dead = 'Obsolete Deleted Line'

        calls = {'prompts': [], 'counts': {}}
        lock = threading.Lock()

        class RepairHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                body = json.loads(self.rfile.read(length))
                sys_msg = body['messages'][0]['content']
                items = json.loads(body['messages'][1]['content'])
                rows = []
                with lock:
                    calls['prompts'].append(sys_msg)
                    for it in items:
                        src = it['src']
                        n = calls['counts'].get(src, 0) + 1
                        calls['counts'][src] = n
                        if src == s_bad_cut:
                            # First attempt simulates ASCII-quote truncation; retry repairs cleanly
                            if n == 1:
                                rows.append({'id': it['id'], 'zh': '接着，进入'})
                            else:
                                rows.append({'id': it['id'], 'zh': '接着，进入“开关”页面并启用司机警惕装置。'})
                        elif src == s_bad_num:
                            rows.append({'id': it['id'], 'zh': '输入“9 15 24 20”'})
                        else:
                            rows.append({'id': it['id'], 'zh': f'已译_{src}'})
                payload = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'rows': rows})}}]})
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(payload.encode('utf-8'))

            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(('127.0.0.1', 0), RepairHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                ns = load_colab_engine(root)
                ns['RUN_TAG'] = 'repair-test'

                strings = {}
                for s in (s_bad_cut, s_bad_num, s_good, s_svc):
                    strings[text_ops.text_sha16(s)] = {'s': s, 'de': '', 'scopes': ['dlc'], 'paks': ['Class70']}

                slot = 'TS2Prototype/Plugins/DLC/Class70/Content/Localization/Class70/zh/Class70.locres'
                dlc_tables = {
                    slot: {
                        'pak': 'Class70',
                        'entries': [
                            ['NS/K1', locres.native_hash(s_bad_cut), None, text_ops.text_sha16(s_bad_cut)],
                            ['NS/K2', locres.native_hash(s_bad_num), None, text_ops.text_sha16(s_bad_num)],
                            ['NS/K3', locres.native_hash(s_good), None, text_ops.text_sha16(s_good)],
                            ['NS/K4', locres.native_hash(s_svc), None, text_ops.text_sha16(s_svc)],
                        ],
                    }
                }
                core_path = 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres'
                mod_tables = {'core_path': core_path, 'stock_core': [], 'mods': {}}

                # Seed dirty Drive TM (bad cut + bad num + bad station + stale line + 1 good line)
                ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                    {'k': text_ops.text_sha16(s_bad_cut), 's': s_bad_cut, 'zh': '接着，进入', 'run': 'old'},
                    {'k': text_ops.text_sha16(s_bad_num), 's': s_bad_num, 'zh': '输入', 'run': 'old'},
                    {'k': text_ops.text_sha16(s_good), 's': s_good, 'zh': '打开驾驶室门', 'run': 'old'},
                    {'k': text_ops.text_sha16(s_dead), 's': s_dead, 'zh': '废旧条目', 'run': 'old'},
                ])
                ns['append_jsonl_tm'](ns['STATION_TM_PATH'], [
                    {'k': text_ops.text_sha16('Carlisle N.Y.'), 's': 'Carlisle N.Y.', 'zh': '卡莱尔纽约站', 'run': 'old'},
                ])

                in_zip = root / 'inputs' / 'test_input.zip'
                with ZipFile(in_zip, 'w') as zf:
                    zf.writestr('meta.json', json.dumps({'schema': 2, 'bundle_mode': 'full'}))
                    zf.writestr('glossary.json', json.dumps({'Class': '级'}))
                    zf.writestr('official_memory.json', json.dumps({}))
                    zf.writestr('strings.json', json.dumps(strings))
                    zf.writestr('dlc_tables.json', json.dumps(dlc_tables))
                    zf.writestr('mod_tables.json', json.dumps(mod_tables))

                res = audit_repair.audit_and_repair_workspace(
                    root,
                    in_zip,
                    endpoint_url=f'http://127.0.0.1:{srv.server_port}',
                    slots=1,
                    run_tag='repair-test',
                    scope='all',
                    prune_stale=True,
                    pack=True,
                    repak_bin=REPAK,
                )

                # Before had rejected items (2 AI bad + 1 station bad); After has 0 hard defects and 0 unresolved
                self.assertEqual(len(res['before']['hard_defects']), 3)
                self.assertEqual(res['after']['hard_defects'], [])
                self.assertEqual(res['after']['unresolved_count'], 0)
                # SYSTEM_REPAIR prompt was sent with prev_bad/defect feedback, and bad cache was purged
                self.assertTrue(any('prev_bad' in p for p in calls['prompts']))
                ai_text = (root / 'library' / 'ai_tm.jsonl').read_text(encoding='utf-8')
                self.assertNotIn('接着，进入\n', ai_text)
                self.assertNotIn(s_dead, ai_text)
                self.assertIn('打开驾驶室门', ai_text)
                # Built PAK passes offline audit_paks with 0 hard defects and repaired station override
                rep = audit_repair.audit_paks(in_zip, dlc_pak=res['built_paks'][0], repak_bin=REPAK)
                self.assertEqual(rep['hard_unique_count'], 0)
                self.assertEqual(rep['struct_counts'], {})
        finally:
            srv.shutdown()
            srv.server_close()

    def test_high_quality_defaults_and_override_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)

            # Verify Colab config section defaults match high-quality strategy
            src = (ROOT / 'archive_legacy' / 'colab_runtime.py').read_text(encoding='utf-8')
            cfg_ns = {}
            exec(src.split('# %% config\n', 1)[1].split('# %% load', 1)[0], cfg_ns)
            self.assertFalse(cfg_ns['USE_TEMPLATE_COMPRESSION'])
            self.assertEqual(cfg_ns['BATCH_ROWS'], 10)
            self.assertEqual(cfg_ns['STATION_BATCH_ROWS'], 20)
            self.assertEqual(cfg_ns['MAX_BATCH_CHARS'], 1200)
            self.assertEqual(cfg_ns['PARALLEL_SLOTS'], 2)

            s_num1 = 'Platform 1 ready'
            s_num2 = 'Platform 2 ready'
            s_cab = 'Cabin Lights On'
            s_bad_off = 'Open the left side doors'
            strings = {
                text_ops.text_sha16(s_num1): {'s': s_num1, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
                text_ops.text_sha16(s_num2): {'s': s_num2, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
                text_ops.text_sha16(s_cab): {'s': s_cab, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
                text_ops.text_sha16(s_bad_off): {'s': s_bad_off, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
            }
            dlc_tables = {
                'TS2Prototype/Plugins/DLC/DLC1/Content/Localization/DLC1/zh/DLC1.locres': {
                    'pak': 'DLC1',
                    'entries': [[f'NS/K{i}', locres.native_hash(rec['s']), None, sid] for i, (sid, rec) in enumerate(strings.items())],
                }
            }
            mod_tables = {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}
            # Poison official_mem with known bad translations
            official_mem = {
                text_ops.text_sha16(s_cab): '开车厢灯',
                text_ops.text_sha16(s_bad_off): '打开右侧车门',
            }

            plan = ns['compute_work_plan'](
                strings, dlc_tables, mod_tables, official_mem, {},
                reuse_drive_tm=False, reuse_official_tm=True, use_glossary_exact=True,
                auto_heal_drive_tm=True, use_template_compression=False,
            )
            # 1) Template compression disabled -> numeric variants go straight to individual_queue
            self.assertEqual(plan['tpl_queue'], [])
            self.assertIn(text_ops.text_sha16(s_num1), plan['individual_queue'])
            self.assertIn(text_ops.text_sha16(s_num2), plan['individual_queue'])
            # 2) BUILTIN_TERM_OVERRIDES beats bad official_mem
            self.assertEqual(plan['resolved'][text_ops.text_sha16(s_cab)], '驾驶室照明开启')
            # 3) Bad official_mem (left side -> 右侧) is rejected by quality gate and queued for fresh translation
            self.assertIn(text_ops.text_sha16(s_bad_off), plan['individual_queue'])
            # 4) Switches/Switch=道岔 must NOT poison prompt_terms when resolving old glossary
            _, compiled_terms = ns['resolve_glossary_and_terms']({'Switches': '道岔', 'Switch': '道岔', 'Door': '车门'}, {})
            term_keys = {t[1] for t in compiled_terms}
            self.assertNotIn('Switches', term_keys)
            self.assertNotIn('Switch', term_keys)
            self.assertIn('Door', term_keys)
            # 5) Builtin curated vehicle & route-title terms resolve cleanly and beat stale Drive TM
            exact_map, _ = ns['resolve_glossary_and_terms'](
                {'Southeastern': '东南铁路'},
                {},
                official_mem={text_ops.text_sha16('Southeastern'): '东南高铁线'},
                reuse_official_tm=True,
            )
            self.assertEqual(exact_map['Southeastern'], '东南铁路')  # curated_overrides beats official_mem!
            self.assertEqual(exact_map['GB Railfreight'], 'GBRf')
            self.assertEqual(exact_map['Manchester Airport Commuter'], '曼彻斯特机场通勤线')
            self.assertEqual(exact_map['Class 70 FL'], '福莱特莱纳 Class 70 机车')
            self.assertEqual(exact_map['Freightliner'], '福莱特莱纳')
            self.assertEqual(exact_map['London Gateway Frghtliner'], '伦敦门户港货运集装箱站')
            self.assertEqual(exact_map['Doncaster R.M.T.'], '唐卡斯特皇家邮政货运站')
            self.assertEqual(exact_map['Class 90 DB Blue'], '德铁蓝色涂装 Class 90 电力机车')
            self.assertEqual(exact_map['Class 90 DB Blue Light Engine'], '德铁蓝色涂装 Class 90 电力机车（单机）')
            self.assertEqual(exact_map['Class 165 GWR'], '大西铁路 Class 165 动车组')
            self.assertEqual(exact_map['Cross City'], '伯明翰跨城线')
            self.assertEqual(exact_map['WCML: Crewe to Milton Keynes'], '西海岸干线：克鲁—米尔顿凯恩斯')
            self.assertEqual(exact_map['CD 750 Green'], '捷克铁路绿色涂装 750 型机车')

            s_c70 = 'Class 70 FL'
            s_c165 = 'Class 165 GWR'
            s_manual_ovr = 'Class 170/5 WMT'
            strings_ovr = {
                text_ops.text_sha16(s_c70): {'s': s_c70, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
                text_ops.text_sha16(s_c165): {'s': s_c165, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
                text_ops.text_sha16(s_manual_ovr): {'s': s_manual_ovr, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
            }
            dlc_ovr = {
                'TS2Prototype/Plugins/DLC/DLC1/Content/Localization/DLC1/zh/DLC1.locres': {
                    'pak': 'DLC1',
                    'entries': [[f'NS/O{i}', locres.native_hash(rec['s']), None, sid] for i, (sid, rec) in enumerate(strings_ovr.items())],
                }
            }
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': text_ops.text_sha16(s_c70), 's': s_c70, 'zh': '70 型 FL', 'run': 'old-run', 'sess': 'old-sess'},
                {'k': text_ops.text_sha16(s_c165), 's': s_c165, 'zh': '165 型 GWR', 'run': 'old-run', 'sess': 'old-sess'},
                {'k': text_ops.text_sha16(s_manual_ovr), 's': s_manual_ovr, 'zh': '170/5 型 WMT 交叉城市', 'run': 'old-run', 'sess': 'old-sess'},
            ])
            ns['MANUAL_CSV'].write_text(f'source,zh\n{s_manual_ovr},手动覆盖_西米德兰170/5\n', encoding='utf-8-sig')
            plan_ovr = ns['compute_work_plan'](
                strings_ovr, dlc_ovr, mod_tables, {}, {},
                reuse_drive_tm=True, auto_heal_drive_tm=True,
            )
            self.assertEqual(plan_ovr['resolved'][text_ops.text_sha16(s_c70)], '福莱特莱纳 Class 70 机车')
            self.assertEqual(plan_ovr['resolved'][text_ops.text_sha16(s_c165)], '大西铁路 Class 165 动车组')
            self.assertEqual(plan_ovr['resolved'][text_ops.text_sha16(s_manual_ovr)], '手动覆盖_西米德兰170/5')

    def test_ai_review_opt_in_critic_safety_and_checkpoint(self):
        from zipfile import ZipFile

        s_clean = 'Embark on a scenic route through Kent between Tonbridge and Paddock Wood.'
        s_fix = 'Set the Signal Lights to HEADLIGHTS before departing the station.'
        s_guard = 'Next, navigate to the Switches page and enable the Driver Vigilance Device in the cab.'
        s_manual = 'Manual Override Protected Sentence With Enough Length To Enter Prose Scope.'

        seen_calls = []
        lock = threading.Lock()

        class CriticHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                body = json.loads(self.rfile.read(length))
                items = json.loads(body['messages'][1]['content'])
                rows = []
                with lock:
                    seen_calls.append([it['src'] for it in items])
                    for it in items:
                        src = it['src']
                        if src == s_clean:
                            rows.append({'id': it['id'], 'ok': True, 'zh': it['cur'], 'note': ''})
                        elif src == s_fix:
                            rows.append({'id': it['id'], 'ok': False, 'zh': '在驶离车站前，将信号灯设置为“前照灯”。', 'note': 'HEADLIGHTS 应为前照灯而非标志灯'})
                        elif src == s_guard:
                            # Simulate broken critic returning dangling truncated text -> MUST be rejected safely
                            rows.append({'id': it['id'], 'ok': False, 'zh': '接着，进入', 'note': '误截断'})
                payload = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'rows': rows})}}]})
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(payload.encode('utf-8'))

            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(('127.0.0.1', 0), CriticHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                ns = load_colab_engine(root)
                strings = {}
                for s in (s_clean, s_fix, s_guard, s_manual):
                    strings[text_ops.text_sha16(s)] = {'s': s, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']}
                dlc_tables = {
                    'TS2Prototype/Plugins/DLC/DLC1/Content/Localization/DLC1/zh/DLC1.locres': {
                        'pak': 'DLC1',
                        'entries': [[f'NS/K{i}', locres.native_hash(rec['s']), None, sid] for i, (sid, rec) in enumerate(strings.items())],
                    }
                }
                mod_tables = {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}
                ns['MANUAL_CSV'].write_text(f'source,zh\n{s_manual},人工锁定译文不参与二审。\n', encoding='utf-8-sig')
                ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                    {'k': text_ops.text_sha16(s_clean), 's': s_clean, 'zh': '在汤布里奇与帕多克伍德之间踏上肯特郡风景之旅。', 'run': 'r1', 'sess': 's1'},
                    {'k': text_ops.text_sha16(s_fix), 's': s_fix, 'zh': '在驶离车站前，将信号灯设置为“标志灯”。', 'run': 'r1', 'sess': 's1'},
                    {'k': text_ops.text_sha16(s_guard), 's': s_guard, 'zh': '接着，进入“开关”页面并在驾驶室内启用司机警惕装置。', 'run': 'r1', 'sess': 's1'},
                ])

                url = f'http://127.0.0.1:{srv.server_port}'
                res1 = ns['run_ai_review'](
                    strings, dlc_tables, mod_tables, {}, {},
                    endpoint_url=url, model_name='qwen4', req_headers={},
                    active_slots=1, scope='dlc', reuse_drive_tm=True,
                    review_scope='prose', min_chars=35, batch_rows=8, skip_done=True,
                )
                # Manual entry excluded; clean ok=True; s_fix fixed; s_guard bad edit rejected safely
                self.assertEqual(res1['fixed'], 1)
                self.assertEqual(res1['changes'][0]['new_zh'], '在驶离车站前，将信号灯设置为“前照灯”。')
                # Ensure s_guard was NOT overwritten by broken critic output
                plan_after = ns['compute_work_plan'](
                    strings, dlc_tables, mod_tables, {}, {},
                    scope='dlc', reuse_drive_tm=True, auto_heal_drive_tm=True,
                )
                self.assertEqual(plan_after['resolved'][text_ops.text_sha16(s_fix)], '在驶离车站前，将信号灯设置为“前照灯”。')
                self.assertEqual(plan_after['resolved'][text_ops.text_sha16(s_guard)], '接着，进入“开关”页面并在驾驶室内启用司机警惕装置。')
                self.assertTrue((root / 'outputs' / 'ai_review_changes.csv').is_file())

                # Second run with skip_done=True skips already reviewed s_clean & newly fixed s_fix (0 changes)
                calls_before = len(seen_calls)
                res2 = ns['run_ai_review'](
                    strings, dlc_tables, mod_tables, {}, {},
                    endpoint_url=url, model_name='qwen4', req_headers={},
                    active_slots=1, scope='dlc', reuse_drive_tm=True,
                    review_scope='prose', min_chars=35, batch_rows=8, skip_done=True,
                )
                # s_clean and s_fix were recorded in ai_review_done.jsonl and skipped; only rejected s_guard would retry
                flat_calls2 = [s for batch in seen_calls[calls_before:] for s in batch]
                self.assertNotIn(s_clean, flat_calls2)
                self.assertNotIn(s_fix, flat_calls2)
                self.assertEqual(res2['fixed'], 0)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_mod_host_dlc_carrier_and_extract_selection(self):
        from archive_legacy import audit_repair
        import extract_pack
        from tools import qa_check
        import struct
        from zipfile import ZipFile

        def make_ftext(ns_str: str, key_hex32: str, src: str) -> bytes:
            def fstr(t: str) -> bytes:
                b = t.encode('ascii') + b'\0'
                return struct.pack('<i', len(b)) + b
            return b'\x00' * 5 + fstr(ns_str) + fstr(key_hex32) + fstr(src)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            core_dir = root / 'core'
            dlc_dir = root / 'dlc'
            mod_dir = root / 'mods'
            for d in (core_dir, dlc_dir, mod_dir):
                d.mkdir()

            core_stage = root / 'core_stage'
            core_path = 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres'
            locres.save(core_stage / core_path, {'CORE/K0': (locres.native_hash('Core'), '核心')})
            subprocess.run([str(REPAK), 'pack', str(core_stage), str(core_dir / 'Core.pak'), '--version', 'V11', '-q'], check=True)

            # Build DLC PAKs: UnlocDLC (0% zh), SmallOK (2 entries, 100% zh), LargeOK (4 entries, 100% zh)
            unloc_stage = root / 'dlc_unloc'
            locres.save(
                unloc_stage / 'TS2Prototype/Plugins/DLC/UnlocDLC/Content/Localization/UnlocDLC/en/UnlocDLC.locres',
                {'DLC/U1': (locres.native_hash('English Station'), 'English Station')},
            )
            subprocess.run([str(REPAK), 'pack', str(unloc_stage), str(dlc_dir / 'TS2Prototype-WindowsNoEditor-UnlocDLC.pak'), '--version', 'V11', '-q'], check=True)

            small_stage = root / 'dlc_small'
            small_en = {f'SM/K{i}': (locres.native_hash(f'Small {i}'), f'Small {i}') for i in range(2)}
            small_zh = {f'SM/K{i}': (locres.native_hash(f'Small {i}'), f'小型官方{i}') for i in range(2)}
            locres.save(small_stage / 'TS2Prototype/Plugins/DLC/SmallOK/Content/Localization/SmallOK/en/SmallOK.locres', small_en)
            locres.save(small_stage / 'TS2Prototype/Plugins/DLC/SmallOK/Content/Localization/SmallOK/zh/SmallOK.locres', small_zh)
            subprocess.run([str(REPAK), 'pack', str(small_stage), str(dlc_dir / 'TS2Prototype-WindowsNoEditor-SmallOK.pak'), '--version', 'V11', '-q'], check=True)

            large_stage = root / 'dlc_large'
            large_en = {f'LG/K{i}': (locres.native_hash(f'Large {i}'), f'Large {i}') for i in range(4)}
            large_zh = {f'LG/K{i}': (locres.native_hash(f'Large {i}'), f'大型官方{i}') for i in range(4)}
            locres.save(large_stage / 'TS2Prototype/Plugins/DLC/LargeOK/Content/Localization/LargeOK/en/LargeOK.locres', large_en)
            locres.save(large_stage / 'TS2Prototype/Plugins/DLC/LargeOK/Content/Localization/LargeOK/zh/LargeOK.locres', large_zh)
            subprocess.run([str(REPAK), 'pack', str(large_stage), str(dlc_dir / 'TS2Prototype-WindowsNoEditor-LargeOK.pak'), '--version', 'V11', '-q'], check=True)

            mod_stage = root / 'mod_stage'
            uexp_path = mod_stage / 'TS2Prototype/Plugins/DLC/MyMod/Content/Scenarios/S1.uexp'
            uexp_path.parent.mkdir(parents=True, exist_ok=True)
            uexp_path.write_bytes(make_ftext('MODNS', '11223344556677889900AABBCCDDEEFF', 'Dresden Park Railway'))
            subprocess.run([str(REPAK), 'pack', str(mod_stage), str(mod_dir / 'DresdenMod.pak'), '--version', 'V11', '-q'], check=True)

            out_zip = root / 'full.zip'
            old_paths = (extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH, extract_pack.MOD_SNAPSHOT_PATH,
                         extract_pack.MOD_KEY_REGISTRY_PATH, extract_pack.OUTPUT_DIR)
            try:
                extract_pack.CACHE_DIR = root / 'cache'
                extract_pack.INDEX_CACHE_PATH = extract_pack.CACHE_DIR / 'pak_index_cache.json'
                extract_pack.MOD_SNAPSHOT_PATH = extract_pack.CACHE_DIR / 'last_mod_snapshot.json'
                extract_pack.MOD_KEY_REGISTRY_PATH = extract_pack.CACHE_DIR / 'mod_key_registry.json'
                extract_pack.OUTPUT_DIR = root / 'output'
                extract_pack.OUTPUT_DIR.mkdir()
                extract_pack.main([
                    '--mode', 'all', '--no-fix-ref', '--trust-official',
                    '--core-dir', str(core_dir), '--dlc-dir', str(dlc_dir), '--mod-dir', str(mod_dir),
                    '--out', str(out_zip),
                ])
            finally:
                (extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH, extract_pack.MOD_SNAPSHOT_PATH,
                 extract_pack.MOD_KEY_REGISTRY_PATH, extract_pack.OUTPUT_DIR) = old_paths

            with ZipFile(out_zip) as zf:
                strings = json.loads(zf.read('strings.json'))
                dlc_tables = json.loads(zf.read('dlc_tables.json'))
                mod_tables = json.loads(zf.read('mod_tables.json'))
                official_mem = json.loads(zf.read('official_memory.json'))

            expected_host = 'TS2Prototype/Plugins/DLC/SmallOK/Content/Localization/SmallOK/zh/SmallOK.locres'
            self.assertNotIn(expected_host, dlc_tables)
            self.assertEqual(mod_tables['host_dlc']['slot'], expected_host)
            self.assertEqual(mod_tables['host_dlc']['pak'], 'SmallOK')
            self.assertEqual(len(mod_tables['host_dlc']['base_entries']), 2)

            # Pack Mods via host_dlc carrier and verify QA + Audit both pass
            ns = load_colab_engine(root / 'drive')
            s_mod = 'Dresden Park Railway'
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': text_ops.text_sha16(s_mod), 's': s_mod, 'zh': '德累斯顿公园铁路', 'run': 'r1', 'sess': 's1'},
            ])
            built = ns['pack_outputs'](
                strings, dlc_tables, mod_tables, official_mem, {},
                bundle_mode='mods', scope='mods', allow_partial=False,
                reuse_drive_tm=True, repak_bin=REPAK,
            )
            self.assertEqual([p.name for p in built], ['TSW7-ZH-Mods.pak'])
            unpack_dir = root / 'verify_carrier'
            subprocess.run([str(REPAK), 'unpack', str(built[0]), '-o', str(unpack_dir), '-q'], check=True)
            unpacked_files = [p.relative_to(unpack_dir).as_posix() for p in unpack_dir.rglob('*') if p.is_file()]
            self.assertEqual(unpacked_files, [expected_host])
            merged = locres.read(unpack_dir / expected_host)
            self.assertEqual(merged['SM/K0'][1], '小型官方0')
            self.assertEqual(merged['SM/K1'][1], '小型官方1')
            self.assertEqual(merged['MODNS/11223344556677889900AABBCCDDEEFF'][1], '德累斯顿公园铁路')

            summary, issues = qa_check.inspect_pak(out_zip, built[0], repak_bin=REPAK)
            self.assertEqual(summary['pak_kind_mods'], 1)
            self.assertEqual(issues, [])
            audit_res = audit_repair.audit_paks(out_zip, mods_pak=built[0], repak_bin=REPAK)
            self.assertEqual(audit_res['struct_counts'], {})
            self.assertEqual(audit_res['hard_unique_count'], 0)

            # Also test backwards compatibility when ZIP lacks mod_tables['host_dlc']
            compat_zip = root / 'compat.zip'
            compat_mod_tables = {k: v for k, v in mod_tables.items() if k != 'host_dlc'}
            with ZipFile(out_zip, 'r') as zin, ZipFile(compat_zip, 'w') as zout:
                for info in zin.infolist():
                    if info.filename == 'mod_tables.json':
                        zout.writestr('mod_tables.json', json.dumps(compat_mod_tables))
                    else:
                        zout.writestr(info, zin.read(info.filename))
            compat_summary, compat_issues = qa_check.inspect_pak(compat_zip, built[0], repak_bin=REPAK)
            self.assertEqual(compat_summary['pak_kind_mods'], 1)
            self.assertEqual(compat_issues, [])

    def test_patch_culture_invariant_ftext_and_dlc_embed(self):
        from archive_legacy import audit_repair
        import extract_pack
        from tools import qa_check
        import struct
        from zipfile import ZipFile

        # Verify expanded MOD_TEXT matches Almtalbahn & Euro Mod asset paths
        for hit_path in (
            'TS2Prototype/Plugins/DLC/AA_BPH_Almtalbahn/Content/RouteOrganization/AlmtalbahnRouteDef.uexp',
            'TS2Prototype/Plugins/DLC/AA_BPH_Almtalbahn/Content/RouteOrganization/ATBTheme.uexp',
            'TS2Prototype/Plugins/DLC/AA_BPH_Almtalbahn/Content/FreeRoam/FreeRoam_TT.uexp',
            'TS2Prototype/Plugins/DLC/AA_AustriaBR204Pack/Content/RailDriver/EHC_BR204_MBS.uexp',
        ):
            self.assertIsNotNone(extract_pack.MOD_TEXT.search(hit_path), hit_path)
            self.assertIsNone(extract_pack.EXCLUDE_ASSET.search(hit_path), hit_path)

        # Build a minimal valid single-export UE4 .uasset/.uexp pair with CultureInvariant FText
        old_title = 'Medway Valley Line'
        old_fstr = struct.pack('<i', len(old_title) + 1) + old_title.encode('ascii') + b'\x00'
        needle = b'\x02\x00\x00\x00\xff\x01\x00\x00\x00' + old_fstr
        uexp = bytearray(b'\x00' * 16 + struct.pack('<i', len(needle)) + b'\x00' * 5 + needle + b'\xaa\xbb\xc1\x83\x2a\x9e')

        hdr_prefix = bytearray(b'\xc1\x83\x2a\x9e' + b'\x00' * 16 + struct.pack('<i', 0))  # cv_cnt=0 -> p=24
        # At p=24: TotalHeaderSize(4), FolderName("None"), PackageFlags(4), NameCnt/Off(8), GatherCnt/Off(8), ExpCnt/Off(8), BulkOff(8)
        folder_fstr = locres.serialize_string('None')
        name_off = 24 + 4 + len(folder_fstr) + 4 + 8 + 8 + 8 + 8  # right after BulkDataStartOffset
        exp_off = name_off + 16
        total_hdr = exp_off + 24
        uasset = bytearray(hdr_prefix)
        uasset += struct.pack('<i', total_hdr) + folder_fstr + struct.pack('<I', 0)
        uasset += struct.pack('<ii', 1, name_off)
        uasset += struct.pack('<ii', 0, 0)
        uasset += struct.pack('<ii', 1, exp_off)
        bulk_pos = len(uasset)
        uasset += struct.pack('<q', total_hdr + len(uexp) - 4)
        uasset += b'\x00' * (name_off - len(uasset)) + b'\x00' * (exp_off - name_off)
        uasset += b'\x00' * 8 + struct.pack('<qq', len(uexp) - 4, total_hdr)

        new_ua, new_ue = locres.patch_culture_invariant_ftext(bytes(uasset), bytes(uexp), old_title, '梅德韦河谷线')
        self.assertIn('梅德韦河谷线'.encode('utf-16-le'), new_ue)
        self.assertNotIn(b'Medway Valley Line', new_ue)
        expected_delta = len(locres.serialize_string('梅德韦河谷线')) - len(old_fstr)
        self.assertEqual(struct.unpack_from('<i', new_ue, 16)[0], len(needle) + expected_delta)
        self.assertEqual(struct.unpack_from('<qq', new_ua, exp_off + 8), (len(new_ue) - 4, len(new_ua)))
        self.assertEqual(struct.unpack_from('<q', new_ua, bulk_pos)[0], len(new_ua) + len(new_ue) - 4)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            s_en = 'Medway Valley: Strood - Tonbridge'
            sid = text_ops.text_sha16(s_en)
            strings = {sid: {'s': s_en, 'de': '', 'scopes': ['dlc'], 'paks': ['MedwayValleyLine']}}
            slot = 'TS2Prototype/Plugins/DLC/MedwayValley/Content/Localization/MedwayValley/zh/MedwayValley.locres'
            dlc_tables = {slot: {'pak': 'MedwayValleyLine', 'entries': [['NS/K1', locres.native_hash(s_en), None, sid]]}}
            patches = {
                'TS2Prototype/Plugins/DLC/MedwayValley/Content/RouteDefinition/MedwayValleyRouteDefinition.uasset': new_ua,
                'TS2Prototype/Plugins/DLC/MedwayValley/Content/RouteDefinition/MedwayValleyRouteDefinition.uexp': new_ue,
            }
            built = ns['pack_outputs'](
                strings, dlc_tables, {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}, {}, {},
                bundle_mode='dlc', scope='dlc', allow_partial=False,
                reuse_drive_tm=True, dlc_binary_patches=patches, repak_bin=REPAK,
            )
            self.assertEqual([p.name for p in built], ['TSW7-ZH-DLC.pak'])
            listed = set(subprocess.check_output([str(REPAK), 'list', str(built[0])], text=True).splitlines())
            self.assertEqual(listed, {slot, *patches.keys()})
            unpack_dir = root / 'unp'
            subprocess.run([str(REPAK), 'unpack', str(built[0]), '-o', str(unpack_dir), '-q'], check=True)
            self.assertEqual(locres.read(unpack_dir / slot)['NS/K1'][1], '梅德韦河谷线：斯特鲁德—汤布里奇')

            in_zip = root / 'dlc.zip'
            with ZipFile(in_zip, 'w') as zf:
                zf.writestr('strings.json', json.dumps(strings))
                zf.writestr('dlc_tables.json', json.dumps(dlc_tables))
                zf.writestr('mod_tables.json', json.dumps({'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}))
            summary, issues = qa_check.inspect_pak(in_zip, built[0], repak_bin=REPAK)
            self.assertEqual(summary['pak_kind_dlc'], 1)
            self.assertEqual(issues, [])
            audit_res = audit_repair.audit_paks(in_zip, dlc_pak=built[0], repak_bin=REPAK)
            self.assertEqual(audit_res['struct_counts'], {})
            self.assertEqual(audit_res['hard_unique_count'], 0)

            # Exclusion check: excluding MedwayValley omits both its .locres and binary patch
            built_excl = ns['pack_outputs'](
                strings, dlc_tables, {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}, {}, {},
                bundle_mode='dlc', scope='dlc', allow_partial=False, exclude_dlc_paks=['MedwayValleyLine', 'MedwayValley'],
                dlc_binary_patches=patches, repak_bin=REPAK,
            )
            self.assertEqual(built_excl, [])

            # Partial exclusion: another DLC stays while MedwayValley binary patch is omitted
            s_other = 'Other Station'
            sid_other = text_ops.text_sha16(s_other)
            strings2 = {**strings, sid_other: {'s': s_other, 'de': '', 'scopes': ['dlc'], 'paks': ['OtherDLC']}}
            slot2 = 'TS2Prototype/Plugins/DLC/OtherDLC/Content/Localization/OtherDLC/zh/OtherDLC.locres'
            dlc2 = {**dlc_tables, slot2: {'pak': 'OtherDLC', 'entries': [['NS/K2', locres.native_hash(s_other), None, sid_other]]}}
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [{'k': sid_other, 's': s_other, 'zh': '其他站', 'run': 'r1', 'sess': 's1'}])
            built_excl2 = ns['pack_outputs'](
                strings2, dlc2, {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}, {}, {},
                bundle_mode='dlc', scope='dlc', allow_partial=False, exclude_dlc_paks=['MedwayValleyLine', 'MedwayValley'],
                reuse_drive_tm=True, dlc_binary_patches=patches, repak_bin=REPAK,
            )
            listed_excl = set(subprocess.check_output([str(REPAK), 'list', str(built_excl2[0])], text=True).splitlines())
            self.assertEqual(listed_excl, {slot2})

    def test_prune_guard_and_backup_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            s_mod = 'Leeds Express'
            s_dlc = 'London Euston Route Intro'
            sid_mod = text_ops.text_sha16(s_mod)
            sid_dlc = text_ops.text_sha16(s_dlc)

            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': sid_dlc, 's': s_dlc, 'zh': '伦敦尤斯顿线路简介', 'run': 'r1', 'sess': 's1'},
                {'k': sid_mod, 's': s_mod, 'zh': '利兹特快', 'run': 'r1', 'sess': 's1'},
            ])
            strings_mods = {sid_mod: {'s': s_mod, 'de': '', 'scopes': ['mod'], 'paks': ['ModA']}}
            mod_tables = {
                'core_path': 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres',
                'stock_core': [],
                'mods': {'ModA': {'native_tables': {}, 'core_additions': [['MOD/1', locres.native_hash(s_mod), sid_mod]]}},
            }

            # 1) Prune MUST be blocked under bundle_mode='mods_delta' or scope='mods'
            ns['pack_outputs'](
                strings_mods, {}, mod_tables, {}, {},
                bundle_mode='mods_delta', scope='all', prune_library=True,
                reuse_drive_tm=True, allow_partial=False, repak_bin=REPAK,
            )
            self.assertIn(sid_dlc, ns['AI_TM_PATH'].read_text(encoding='utf-8'))

            ns['pack_outputs'](
                strings_mods, {}, mod_tables, {}, {},
                bundle_mode='full', scope='mods', prune_library=True,
                reuse_drive_tm=True, allow_partial=False, repak_bin=REPAK,
            )
            self.assertIn(sid_dlc, ns['AI_TM_PATH'].read_text(encoding='utf-8'))

            # 2) Backup rotation preserves multiple historical .bak generations
            for extra in ('OldA', 'OldB', 'OldC'):
                ns['append_jsonl_tm'](ns['AI_TM_PATH'], [{'k': text_ops.text_sha16(extra), 's': extra, 'zh': f'旧{extra}', 'run': 'r1'}])
                ns['prune_library_to_current']({sid_dlc: {'s': s_dlc}, sid_mod: {'s': s_mod}})
            self.assertTrue((ns['LIB_DIR'] / 'ai_tm.jsonl.bak').is_file())
            self.assertTrue((ns['LIB_DIR'] / 'ai_tm.jsonl.bak.1').is_file())
            self.assertTrue((ns['LIB_DIR'] / 'ai_tm.jsonl.bak.2').is_file())

    def test_number_tolerance_verbatim_exempt_and_punctuation(self):
        # 1. Thousands separators, decimal trailing zeros, and Chinese numerals
        for src, tgt in (
            ('Haul 1,200 tonnes of coal.', '牵引 1200 吨煤炭。'),
            ('Wait 1.50 minutes before departure.', '发车前等待 1.5 分钟。'),
            ('Complete within 30 minutes.', '请在半小时内完成。'),
            ('Reach 100 km/h on the mainline.', '在干线上加速至一百公里/小时。'),
        ):
            self.assertEqual(text_ops.hard_rejection_reasons(src, tgt), [], f'{src!r} -> {tgt!r}')
            self.assertEqual(text_ops.audit_translation(src, tgt), [], f'audit {src!r} -> {tgt!r}')
        self.assertIn('number_dropped', text_ops.hard_rejection_reasons('Haul 1,200 tonnes of coal.', '牵引煤炭。'))
        self.assertIn('number_dropped', text_ops.hard_rejection_reasons('Wait 1.50 minutes.', '等待 2.5 分钟。'))

        # 2. Verbatim exempt vehicle codes pass audit & are skipped by AI review flagged scope
        self.assertEqual(text_ops.audit_translation('Class 375/3 SEB', 'Class 375/3 SEB'), [])
        self.assertEqual(text_ops.audit_translation('Class 166 GWG', 'Class 166 GWG'), [])
        self.assertIn('untranslated', text_ops.audit_translation('Cab Light', 'Cab Light'))
        self.assertIn('no_han', text_ops.audit_translation('Cab Light', 'Cab Light'))

        with tempfile.TemporaryDirectory() as tmp:
            ns = load_colab_engine(Path(tmp))
            s_veh = 'Class 375/3 SEB'
            sid_v = text_ops.text_sha16(s_veh)
            s_prose = 'Open the left door and engage power.'
            sid_p = text_ops.text_sha16(s_prose)
            strings = {
                sid_v: {'s': s_veh, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
                sid_p: {'s': s_prose, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
            }
            dlc_tables = {'DLC1.locres': {'pak': 'DLC1', 'entries': []}}
            mod_tables = {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': sid_v, 's': s_veh, 'zh': s_veh, 'run': 'run-1', 'sess': 'sess-1'},
                {'k': sid_p, 's': s_prose, 'zh': '打开左侧车门并施加牵引力。', 'run': 'run-1', 'sess': 'sess-1'},
            ])
            plan = ns['compute_work_plan'](strings, dlc_tables, mod_tables, {}, {}, reuse_drive_tm=True)
            cands, _, _ = ns['select_ai_review_candidates'](plan, strings, scope='flagged')
            self.assertNotIn(sid_v, cands)

        # 3. Deterministic punctuation & spacing normalization
        self.assertEqual(text_ops.normalize_zh_punctuation('170/5 Class WMT', '170/5 型 （WMT）'), '170/5 型（WMT）')
        self.assertEqual(text_ops.normalize_zh_punctuation('WCML: Crewe', '西海岸干线:  克鲁'), '西海岸干线：克鲁')
        self.assertEqual(
            text_ops.normalize_zh_punctuation('Drive Southeastern service', '驾驶 东南铁路 （Southeastern） 客运列车'),
            '驾驶 东南铁路（Southeastern）客运列车',
        )
        # Preserve ASCII headcode colon, time colon, tokens, and trailing spaces
        self.assertEqual(text_ops.normalize_zh_punctuation('1H15: London to Crewe ', '1H15: 伦敦 — 克鲁 '), '1H15: 伦敦—克鲁 ')
        self.assertEqual(text_ops.normalize_zh_punctuation('Open {0} doors at 08:30.', '08:30 打开 {0} 扇门。'), '08:30 打开 {0} 扇门。')

    def test_partial_json_salvage_memoize_terms_and_curated_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)

            # 1. Partial JSON salvage when response is truncated with finish_reason='length'
            truncated = '{"rows":[{"id":0,"zh":"打开车门"},{"id":1,"zh":"关闭车门"},{"id":2,"zh":"未完'
            salvaged = ns['_extract_partial_json_rows'](truncated)
            self.assertEqual(salvaged, [{'id': 0, 'zh': '打开车门'}, {'id': 1, 'zh': '关闭车门'}])

            # 2. Single-pass term matcher & memoize_row_builder
            _, compiled = ns['resolve_glossary_and_terms']({'Main Line': '干线', 'West Coast Main Line': '西海岸干线', 'Door': '车门'}, {})
            matcher = ns['build_term_matcher'](compiled)
            matched = matcher('Open the Door on the West Coast Main Line.')
            self.assertEqual(matched, {'Door': '车门', 'West Coast Main Line': '西海岸干线'})

            build_calls = {'n': 0}

            @ns['memoize_row_builder']
            def _row_fn(item_id, pos):
                build_calls['n'] += 1
                return {'id': pos, 'src': item_id}, None

            batches = list(ns['make_batches'](['a', 'b'], _row_fn, 10))
            self.assertEqual(len(batches), 1)
            r_a0, _ = _row_fn('a', 0)
            r_a3, _ = _row_fn('a', 3)
            self.assertEqual(r_a0['id'], 0)
            self.assertEqual(r_a3['id'], 3)
            self.assertEqual(build_calls['n'], 2)  # called once per unique key across make_batches + lookups!

            # 3. Curated overrides: default one-way authority (Drive does NOT reverse-override ZIP seed),
            #    while explicit allow_drive_override=True still allows user-editable Drive overrides + ref precedence in prompt
            self.assertTrue(ns['CURATED_OVERRIDES_PATH'].is_file())
            self.assertIn('ref', ns['SYSTEM_GENERAL'])
            self.assertIn('以英文 src 为准', ns['SYSTEM_GENERAL'])
            saved_curated = json.loads(ns['CURATED_OVERRIDES_PATH'].read_text(encoding='utf-8'))
            orig_class70_fl = saved_curated.get('Class 70 FL')
            saved_curated['Class 70 FL'] = '用户自定义货运 70 型'
            saved_curated['Class 70'] = ''  # empty string disables seed override when allow_drive_override=True
            ns['CURATED_OVERRIDES_PATH'].write_text(json.dumps(saved_curated, ensure_ascii=False), encoding='utf-8')
            # Default: Drive edit is ignored to prevent stale Drive snapshots from poisoning GitHub baseline
            reloaded_default = ns['load_curated_overrides']()
            if orig_class70_fl is not None:
                self.assertEqual(reloaded_default['Class 70 FL'], orig_class70_fl)
            self.assertIn('Class 70', reloaded_default)
            # Explicit opt-in: allow_drive_override=True honors Drive edits
            reloaded_optin = ns['load_curated_overrides'](allow_drive_override=True)
            self.assertEqual(reloaded_optin['Class 70 FL'], '用户自定义货运 70 型')
            self.assertNotIn('Class 70', reloaded_optin)

            # 4. With allow_drive_override=True, untouched seed auto-upgrades cleanly while customized file keeps edits
            auto_dir = root / 'auto_curated'
            auto_dir.mkdir()
            cur_file = auto_dir / 'curated_overrides.json'
            ns['load_curated_overrides'](drive_path=cur_file, seed_overrides={'A': '旧A', 'B': 'B1'}, allow_drive_override=True)
            upgraded = ns['load_curated_overrides'](drive_path=cur_file, seed_overrides={'A': '新A', 'B': 'B1'}, allow_drive_override=True)
            self.assertEqual(upgraded['A'], '新A')
            self.assertEqual(json.loads(cur_file.read_text(encoding='utf-8'))['A'], '新A')

            # User customizes file -> future seed update must NOT overwrite user's edited value for A when allow_drive_override=True
            user_data = json.loads(cur_file.read_text(encoding='utf-8'))
            user_data['A'] = '用户保留A'
            cur_file.write_text(json.dumps(user_data, ensure_ascii=False), encoding='utf-8')
            kept = ns['load_curated_overrides'](drive_path=cur_file, seed_overrides={'A': '再新A', 'B': 'B2', 'C': '新C'}, allow_drive_override=True)
            self.assertEqual(kept['A'], '用户保留A')
            self.assertEqual(kept['C'], '新C')

    def test_veh_regex_newline_punctuation_and_spool_recovery(self):
        # 1. Digit-leading non-vehicle strings MUST NOT be exempted by _VEH_OR_FORM_RE
        for non_veh in ('2024 West Coast Main Line', '2024 Timetable', '1986 Cargo Line', '60 mph limit'):
            self.assertFalse(text_ops.is_verbatim_exempt_vehicle_code(non_veh), non_veh)
        self.assertEqual(
            text_ops.audit_translation('2024 West Coast Main Line', '2024 West Coast Main Line'),
            ['untranslated', 'no_han', 'high_latin_ratio'],
        )
        self.assertIn(
            'bare_foreign_word',
            text_ops.audit_translation('1986 Cargo Line', '1986 货运 Line'),
        )
        self.assertEqual(text_ops.hard_rejection_reasons('1986 Cargo Line', '1986 货运 Line'), [])
        self.assertIn(
            'unsolicited_paren_gloss',
            text_ops.audit_translation('2024 Timetable', '2024 时刻表（Timetable）'),
        )
        self.assertEqual(text_ops.hard_rejection_reasons('2024 Timetable', '2024 时刻表（Timetable）'), [])
        for genuine_veh in ('Class 375/3 SEB', 'ÖBB 5022', '375/3 SEB', '66010 Freightliner x20 HKA [Loaded]'):
            self.assertTrue(text_ops.is_verbatim_exempt_vehicle_code(genuine_veh), genuine_veh)

        # 2. normalize_zh_punctuation MUST handle leading/trailing \n and \t without doubling tokens
        self.assertEqual(
            text_ops.normalize_zh_punctuation('\nWCML: Crewe\n', '\n西海岸干线:  克鲁\n'),
            '\n西海岸干线：克鲁\n',
        )
        self.assertEqual(
            text_ops.normalize_zh_punctuation('\tClass 170/5\t', '\t170/5 型 （WMT）\t'),
            '\t170/5 型（WMT）\t',
        )
        # 2b. Stop-count parenthetical suffix normalization
        self.assertEqual(
            text_ops.normalize_zh_punctuation(
                'Drive this Avanti West Coast service between London Euston and Milton Keynes Central. (1 Stop)',
                '驾驶这趟阿万蒂西海岸列车，在伦敦尤斯顿站与米尔顿凯恩斯中央站之间运行。（1 站停）',
            ),
            '驾驶这趟阿万蒂西海岸列车，在伦敦尤斯顿站与米尔顿凯恩斯中央站之间运行。（经停 1 站）',
        )
        self.assertEqual(
            text_ops.normalize_zh_punctuation(
                'Drive this Avanti West Coast service between London Euston and Milton Keynes Central. (2 Stops)',
                '驾驶这趟阿万蒂西海岸列车，在伦敦尤斯顿站与米尔顿凯恩斯中央站之间运行。（2 站停车）',
            ),
            '驾驶这趟阿万蒂西海岸列车，在伦敦尤斯顿站与米尔顿凯恩斯中央站之间运行。（经停 2 站）',
        )
        self.assertEqual(
            text_ops.normalize_zh_punctuation(
                'Drive this Avanti West Coast service between London Euston and Milton Keynes Central. (2 stops)',
                '驾驶这趟阿万蒂西海岸列车，在伦敦尤斯顿站与米尔顿凯恩斯中央站之间运行。（停靠 2 站）',
            ),
            '驾驶这趟阿万蒂西海岸列车，在伦敦尤斯顿站与米尔顿凯恩斯中央站之间运行。（经停 2 站）',
        )
        self.assertEqual(
            text_ops.normalize_zh_punctuation('Other (1 站停)', '其他（1 站停）'),
            '其他（1 站停）',
        )

        # 3. Crash-safe tm_spool recovery (both spool-only and leftover .flushing recovery)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            ns['_is_drive_fuse_path'] = lambda _p: True

            s1, s2 = 'Crash Test One', 'Crash Test Two'
            k1, k2 = text_ops.text_sha16(s1), text_ops.text_sha16(s2)
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [{'k': k1, 's': s1, 'zh': '崩溃测试一', 'run': 'r1', 'sess': 's1'}])
            # Not flushed yet -> only in spool, Drive file does not exist yet
            self.assertFalse(ns['AI_TM_PATH'].is_file())
            spool = ns['_tm_spool_path'](ns['AI_TM_PATH'])
            self.assertTrue(spool.is_file())

            # Simulate kernel crash (memory pending counters wiped) -> load_jsonl_tm auto-recovers 100%
            ns['_PENDING_COUNTS'].clear()
            hist, _, _ = ns['load_jsonl_tm'](ns['AI_TM_PATH'], 'r1', 's1')
            self.assertEqual(hist.get(k1), '崩溃测试一')
            self.assertFalse(spool.is_file())

            # Simulate interrupted flush leaving a .flushing file behind
            flushing = spool.with_suffix(spool.suffix + '.flushing')
            flushing.write_text(json.dumps({'k': k2, 's': s2, 'zh': '中断恢复二', 'run': 'r1', 'sess': 's1'}, ensure_ascii=False) + '\n', encoding='utf-8')
            hist2, _, _ = ns['load_jsonl_tm'](ns['AI_TM_PATH'], 'r1', 's1')
            self.assertEqual(hist2.get(k1), '崩溃测试一')
            self.assertEqual(hist2.get(k2), '中断恢复二')
            self.assertFalse(flushing.is_file())

    def test_ref_off_city_terms_month_spacing_and_medway_valley(self):
        # 1. Month/day spacing normalization & Medway Valley consistency gate
        self.assertEqual(
            text_ops.normalize_zh_punctuation('Doncaster Static - Apr/Dec (FKA)', '唐卡斯特静态编组 - 4 月/12 月 （FKA）'),
            '唐卡斯特静态编组 - 4月/12月（FKA）',
        )
        self.assertEqual(
            text_ops.normalize_zh_punctuation('Doncaster Static - Apr/Jul (HST)', '唐卡斯特静态编组——四月/七月 （HST）'),
            '唐卡斯特静态编组 - 4月/7月（HST）',
        )
        self.assertEqual(
            text_ops.normalize_zh_punctuation('Class 70 - Cold Start', '70 型机车——冷机启动'),
            '70 型机车 - 冷机启动',
        )
        self.assertEqual(
            text_ops.normalize_zh_punctuation('Completed on 15 Jan 2024', '2024 年 1 月 15 日完成'),
            '2024 年 1月 15日完成',
        )
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('Medway Valley Line', '梅德韦谷线'))
        self.assertEqual(text_ops.hard_rejection_reasons('Medway Valley Line', '梅德韦河谷线'), [])
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('Trafford Park F.L.T.', '特拉福德帕克货运集装箱站'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('4M51: Tilbury Container Tml Fl to Trafford Park', '4M51: 蒂尔堡集装箱码头至特拉福德公园'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('South Yorkshire Jn.', '南约克郡站'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('Doncaster Static - Apr/Jul (HST)', '唐卡斯特静态展示 - 4月/7月（HST）'))

        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('Doncaster Static - Aug/Nov (FKA)', '唐卡斯特静态编组 - 8月/11月（原福雷弗马克特阿比）'))
        self.assertEqual(text_ops.hard_rejection_reasons('Doncaster Static - Aug/Nov (FKA)', '唐卡斯特静态编组 - 8月/11月（FKA）'), [])
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('4O38: Lawley Street F.L.T. to Southampton M.C.T.', '4O38：劳利街货运集装箱站至南安普顿马尔兰货运集装箱站'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('2024 Timetable', '2024 年运行图'))
        self.assertEqual(text_ops.hard_rejection_reasons('2024 Timetable', '2024 年时刻表'), [])

        flt_svc = text_ops.decompose_service('4L69: Lawley Street F.L.T. to Felixstowe North F.L.T.')
        self.assertIsNotNone(flt_svc)
        self.assertEqual(flt_svc['origin'], 'Lawley Street F.L.T.')
        self.assertEqual(flt_svc['destination'], 'Felixstowe North F.L.T.')

        # 2. Notebook uses selective German references, explicit False still opts out.
        src = (ROOT / 'archive_legacy' / 'colab_runtime.py').read_text(encoding='utf-8')
        cfg_ns = {}
        exec(src.split('# %% config\n', 1)[1].split('# %% load', 1)[0], cfg_ns)
        self.assertEqual(cfg_ns['USE_GERMAN_REF'], 'auto')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            self.assertEqual(ns['BUILTIN_TERM_OVERRIDES']['Cab'], '驾驶室')
            self.assertEqual(ns['BUILTIN_TERM_OVERRIDES']['Medway Valley Line'], '梅德韦河谷线')
            self.assertEqual(ns['BUILTIN_TERM_OVERRIDES']['Trafford Park F.L.T.'], '特拉福德公园货运集装箱站')
            self.assertEqual(ns['BUILTIN_TERM_OVERRIDES']['Tilbury'], '蒂尔伯里')
            self.assertEqual(ns['BUILTIN_TERM_OVERRIDES']['South Yorkshire Jn.'], '南约克郡枢纽')
            self.assertEqual(ns['BUILTIN_TERM_OVERRIDES']['Grampus - Medway Valley Line'], '格兰普斯道砟车—梅德韦河谷线')
            self.assertEqual(ns['BUILTIN_TERM_OVERRIDES']['FKA'], 'FKA')
            self.assertEqual(ns['BUILTIN_TERM_OVERRIDES']['M.C.T.'], '海运集装箱码头')
            self.assertEqual(ns['BUILTIN_TERM_OVERRIDES']['Southampton M.C.T.'], '南安普敦海运集装箱码头')
            self.assertEqual(ns['BUILTIN_TERM_OVERRIDES']['Timetable'], '时刻表')

            _, compiled_fka = ns['resolve_glossary_and_terms']({}, {})
            fka_matcher = ns['build_term_matcher'](compiled_fka)
            self.assertEqual(fka_matcher('Doncaster Static - Aug/Nov (FKA)').get('FKA'), 'FKA')

            exact_map, compiled = ns['resolve_glossary_and_terms'](
                {'Doncaster': '唐卡斯特'},
                {},
                official_mem={text_ops.text_sha16('Doncaster'): '唐卡斯特站'},
                reuse_official_tm=True,
            )
            terms_dict = {t[1]: t[2] for t in compiled}
            self.assertEqual(terms_dict['Doncaster'], '唐卡斯特')
            self.assertEqual(exact_map['Doncaster'], '唐卡斯特')

            # 3. Execute translation plan with USE_GERMAN_REF=False -> 'ref' MUST NOT be sent
            seen_items = []

            class NoRefHandler(BaseHTTPRequestHandler):
                def do_POST(self):
                    body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
                    items = json.loads(body['messages'][1]['content'])
                    seen_items.extend(items)
                    rows = [{'id': it['id'], 'zh': '周六夜缓行'} for it in items]
                    payload = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'rows': rows})}}]})
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(payload.encode('utf-8'))

                def log_message(self, *args):
                    pass

            srv = ThreadingHTTPServer(('127.0.0.1', 0), NoRefHandler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                s_crawl = 'Saturday Night Crawl'
                sid = text_ops.text_sha16(s_crawl)
                strings = {sid: {'s': s_crawl, 'de': 'Samstagnacht-Fahrt', 'scopes': ['dlc'], 'paks': ['DLC1']}}
                dlc_tables = {'DLC1.locres': {'pak': 'DLC1', 'entries': [['NS/K1', locres.native_hash(s_crawl), None, sid]]}}
                ns['execute_translation_plan'](
                    strings, dlc_tables, {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}, {}, {},
                    endpoint_url=f'http://127.0.0.1:{srv.server_port}', model_name='qwen4', req_headers={},
                    scope='dlc', reuse_drive_tm=False,
                )
                self.assertEqual(len(seen_items), 1)
                self.assertNotIn('ref', seen_items[0])
            finally:
                srv.shutdown()
                srv.server_close()

    def test_audit_repo_deep_fixes(self):
        from archive_legacy import audit_repair
        import extract_pack
        from zipfile import ZipFile

        # 1. Stopword filtering: exact_map keeps single-word UI buttons, build_term_matcher skips them in prose
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            exact_map, compiled = ns['resolve_glossary_and_terms'](
                {'On': '打开', 'Off': '关闭', 'Set': '设置', 'High': '高', 'Doncaster': '唐卡斯特', 'Door': '车门'},
                {},
                official_mem={text_ops.text_sha16('Doncaster'): '唐卡斯特站'},
                reuse_official_tm=True,
            )
            self.assertEqual(exact_map['On'], '打开')
            self.assertEqual(exact_map['Set'], '设置')
            matcher = ns['build_term_matcher'](compiled)
            self.assertEqual(
                matcher('Before we can move anywhere, the cab needs to be set up on Kilburn High Road near the Door.'),
                {'Cab': '驾驶室', 'Door': '车门'},
            )

            # 1b. Standalone Doncaster exact-match resolves to '唐卡斯特' even when official_mem has '唐卡斯特站'
            sid_don = text_ops.text_sha16('Doncaster')
            sid_svc = text_ops.text_sha16('1A00: Doncaster to Crewe')
            plan_don = ns['compute_work_plan'](
                {
                    sid_don: {'s': 'Doncaster', 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
                    sid_svc: {'s': '1A00: Doncaster to Crewe', 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']},
                },
                {'DLC1.locres': {'pak': 'DLC1', 'entries': []}},
                {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}},
                {sid_don: '唐卡斯特站', text_ops.text_sha16('Crewe'): '克鲁'},
                {'Doncaster': '唐卡斯特'},
                reuse_drive_tm=False, reuse_official_tm=True, use_glossary_exact=True,
            )
            self.assertEqual(plan_don['resolved'][sid_don], '唐卡斯特')
            self.assertEqual(plan_don['resolved'][sid_svc], '1A00: 唐卡斯特—克鲁')

        # 2. audit_translation: decades/currency/single Chinese numerals must NOT false-trigger number_mismatch
        self.assertEqual(text_ops.audit_translation('Introduced in the 1950s.', '20 世纪 50 年代引入。'), [])
        self.assertEqual(text_ops.audit_translation('Wait 2 minutes.', '等待两分钟。'), [])
        self.assertIn('number_mismatch', text_ops.audit_translation('Track 3', '1 道'))
        self.assertIn('number_mismatch', text_ops.audit_translation('Speed 80 km/h', '限速 120 公里/小时'))

        # 3. extract_pack: renamed patch PAK with /zh/*.locres + .uexp is skipped; zero-gap host_dlc skips gapped DLC; broken patch skips gracefully
        self.assertTrue(
            extract_pack.is_loc_patch_pak(
                Path('MyCustomPatch.pak'),
                [
                    'TS2Prototype/Plugins/DLC/MedwayValley/Content/RouteDefinition/MedwayValleyRouteDefinition.uexp',
                    'TS2Prototype/Plugins/DLC/Foo/Content/Localization/Foo/zh/Foo.locres',
                ],
            )
        )
        self.assertFalse(
            extract_pack.is_loc_patch_pak(
                Path('RealGameplayMod.pak'),
                [
                    'TS2Prototype/Plugins/DLC/Bar/Content/Scenarios/S1.uexp',
                    'TS2Prototype/Plugins/DLC/Bar/Content/Localization/Bar/en/Bar.locres',
                    'TS2Prototype/Plugins/DLC/Bar/Content/Localization/Bar/zh/Bar.locres',
                ],
            )
        )

        # 4. audit_repair preserves binary_patches/* & skips gap DLC as host_dlc
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dlc_dir, core_dir, mod_dir = root / 'dlc', root / 'core', root / 'mods'
            for d in (dlc_dir, core_dir, mod_dir):
                d.mkdir()
            core_stage = root / 'core_stage'
            core_path = 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres'
            locres.save(core_stage / core_path, {'CORE/K0': (locres.native_hash('Core'), '核心')})
            subprocess.run([str(REPAK), 'pack', str(core_stage), str(core_dir / 'Core.pak'), '--version', 'V11', '-q'], check=True)

            # GappedOK has 9/10 translated (90% >= 70% so not unlocalized, yet has 1 gap 'Gap Key') -> MUST NOT be picked as host_dlc!
            gapped_stage = root / 'gapped'
            gap_en = {f'GP/K{i}': (locres.native_hash(f'Text {i}'), f'Text {i}') for i in range(9)}
            gap_zh = {f'GP/K{i}': (locres.native_hash(f'Text {i}'), f'文本 {i}') for i in range(9)}
            gap_en['GP/GAP'] = (locres.native_hash('English Gap'), 'English Gap')
            locres.save(gapped_stage / 'TS2Prototype/Plugins/DLC/GappedOK/Content/Localization/GappedOK/en/GappedOK.locres', gap_en)
            locres.save(gapped_stage / 'TS2Prototype/Plugins/DLC/GappedOK/Content/Localization/GappedOK/zh/GappedOK.locres', gap_zh)
            subprocess.run([str(REPAK), 'pack', str(gapped_stage), str(dlc_dir / 'TS2Prototype-WindowsNoEditor-GappedOK.pak'), '--version', 'V11', '-q'], check=True)

            zero_gap_stage = root / 'zerogap'
            zg_en = {f'ZG/K{i}': (locres.native_hash(f'Zero {i}'), f'Zero {i}') for i in range(12)}
            zg_zh = {f'ZG/K{i}': (locres.native_hash(f'Zero {i}'), f'零缺口 {i}') for i in range(12)}
            locres.save(zero_gap_stage / 'TS2Prototype/Plugins/DLC/ZeroGapOK/Content/Localization/ZeroGapOK/en/ZeroGapOK.locres', zg_en)
            locres.save(zero_gap_stage / 'TS2Prototype/Plugins/DLC/ZeroGapOK/Content/Localization/ZeroGapOK/zh/ZeroGapOK.locres', zg_zh)
            subprocess.run([str(REPAK), 'pack', str(zero_gap_stage), str(dlc_dir / 'TS2Prototype-WindowsNoEditor-ZeroGapOK.pak'), '--version', 'V11', '-q'], check=True)

            # Also add MedwayValleyRouteDefinition.uasset/.uexp WITHOUT expected ASCII -> patch warns & skips without crashing
            mv_stage = root / 'mv'
            mv_uasset = mv_stage / 'TS2Prototype/Plugins/DLC/MedwayValley/Content/RouteDefinition/MedwayValleyRouteDefinition.uasset'
            mv_uexp = mv_stage / 'TS2Prototype/Plugins/DLC/MedwayValley/Content/RouteDefinition/MedwayValleyRouteDefinition.uexp'
            mv_uasset.parent.mkdir(parents=True, exist_ok=True)
            mv_uasset.write_bytes(b'BAD_UASSET')
            mv_uexp.write_bytes(b'BAD_UEXP')
            locres.save(mv_stage / 'TS2Prototype/Plugins/DLC/MedwayValley/Content/Localization/MedwayValley/en/MedwayValley.locres', {'MV/K1': (locres.native_hash('Medway Line'), 'Medway Line')})
            subprocess.run([str(REPAK), 'pack', str(mv_stage), str(dlc_dir / 'TS2Prototype-WindowsNoEditor-MedwayValley.pak'), '--version', 'V11', '-q'], check=True)

            out_zip = root / 'deep.zip'
            old_paths = (extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH, extract_pack.MOD_SNAPSHOT_PATH,
                         extract_pack.MOD_KEY_REGISTRY_PATH, extract_pack.OUTPUT_DIR)
            try:
                extract_pack.CACHE_DIR = root / 'cache'
                extract_pack.INDEX_CACHE_PATH = extract_pack.CACHE_DIR / 'pak_index_cache.json'
                extract_pack.MOD_SNAPSHOT_PATH = extract_pack.CACHE_DIR / 'last_mod_snapshot.json'
                extract_pack.MOD_KEY_REGISTRY_PATH = extract_pack.CACHE_DIR / 'mod_key_registry.json'
                extract_pack.OUTPUT_DIR = root / 'output'
                extract_pack.OUTPUT_DIR.mkdir()
                extract_pack.main([
                    '--mode', 'all', '--no-fix-ref', '--trust-official',
                    '--core-dir', str(core_dir), '--dlc-dir', str(dlc_dir), '--mod-dir', str(mod_dir),
                    '--out', str(out_zip),
                ])
            finally:
                (extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH, extract_pack.MOD_SNAPSHOT_PATH,
                 extract_pack.MOD_KEY_REGISTRY_PATH, extract_pack.OUTPUT_DIR) = old_paths

            with ZipFile(out_zip) as zf:
                mod_tbls = json.loads(zf.read('mod_tables.json'))
            self.assertEqual(mod_tbls['host_dlc']['pak'], 'ZeroGapOK')

            # Verify audit_and_repair_workspace preserves binary_patches/* inside rebuilt TSW7-ZH-DLC.pak
            with ZipFile(out_zip, 'a') as zf:
                zf.writestr('binary_patches/TS2Prototype/Plugins/DLC/MedwayValley/Content/RouteDefinition/MedwayValleyRouteDefinition.uasset', b'UA_PATCH')
                zf.writestr('binary_patches/TS2Prototype/Plugins/DLC/MedwayValley/Content/RouteDefinition/MedwayValleyRouteDefinition.uexp', b'UE_PATCH')

            ws = root / 'ws'
            (ws / 'library').mkdir(parents=True)
            sid_mv = text_ops.text_sha16('Medway Line')
            (ws / 'library' / 'ai_tm.jsonl').write_text(
                json.dumps({'k': sid_mv, 's': 'Medway Line', 'zh': '梅德韦线', 'run': 'r1'}, ensure_ascii=False) + '\n',
                encoding='utf-8',
            )
            res = audit_repair.audit_and_repair_workspace(ws, out_zip, pack=True, repak_bin=REPAK)
            dlc_pak_built = next(p for p in res['built_paks'] if p.name == 'TSW7-ZH-DLC.pak')
            listed = subprocess.check_output([str(REPAK), 'list', str(dlc_pak_built)], text=True).splitlines()
            self.assertIn('TS2Prototype/Plugins/DLC/MedwayValley/Content/RouteDefinition/MedwayValleyRouteDefinition.uexp', listed)

        # 5. translate_with_bisect keeps system_prompt byte-identical and puts prev_bad + defect in user JSON on single-item retry
        calls = []

        class PrefixCacheRetryHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
                calls.append((body['messages'][0]['content'], json.loads(body['messages'][1]['content'])))
                items = calls[-1][1]
                rows = []
                for it in items:
                    if len(calls) == 1:
                        rows.append({'id': it['id'], 'zh': '170/5 型 SEB'})  # triggers awkward_vehicle_card!
                    else:
                        rows.append({'id': it['id'], 'zh': '东南铁路 Class 170/5 动车组'})
                payload = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'rows': rows})}}]})
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(payload.encode('utf-8'))

            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(('127.0.0.1', 0), PrefixCacheRetryHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                ns = load_colab_engine(Path(tmp))
                url = f'http://127.0.0.1:{srv.server_port}'
                src_text = 'Class 170/5 SEB'
                ans = ns['translate_with_bisect'](
                    ['s1'],
                    lambda k, pos: ({'id': pos, 'src': src_text}, None),
                    lambda k, zh, _t: zh if text_ops.is_acceptable_translation(src_text, zh) else None,
                    'FIXED_SYS_PROMPT',
                    url, 'qwen4', {},
                    feedback_fn=lambda k, bad: text_ops.describe_defects(src_text, bad),
                )
                self.assertEqual(ans, {'s1': '东南铁路 Class 170/5 动车组'})
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0][0], 'FIXED_SYS_PROMPT')
                self.assertEqual(calls[1][0], 'FIXED_SYS_PROMPT')  # Prefix Cache preserved!
                self.assertEqual(calls[1][1][0]['prev_bad'], '170/5 型 SEB')
                self.assertIn('生硬', calls[1][1][0]['defect'])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_plan_b_plus_review_routing_and_term_case_sensitivity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)

            # 1) Stopwords & case-sensitive 2-3 char ALL-CAPS acronym matcher
            exact_map, compiled_terms = ns['resolve_glossary_and_terms'](
                {
                    'Northern': '北方列车',
                    'Neutral': '中立',
                    'Couple': '连挂',
                    'MR': '主风缸',
                    'CC': '越野铁路',
                    'NT': '北方列车',
                    'Class 70 FL': '福莱特莱纳 70 型机车',
                    'FL': '福莱特莱纳',
                },
                {},
            )
            self.assertEqual(exact_map['Northern'], '北方列车')
            self.assertEqual(exact_map['Neutral'], '中立')
            self.assertEqual(exact_map['Couple'], '连挂')
            prompt_keys = {t[1] for t in compiled_terms}
            self.assertNotIn('Northern', prompt_keys)
            self.assertNotIn('Neutral', prompt_keys)
            self.assertNotIn('Couple', prompt_keys)

            matcher = ns['build_term_matcher'](compiled_terms)
            self.assertEqual(matcher('Travel across northern England with Mr. Smith in neutral for a couple of minutes.'), {})
            self.assertEqual(matcher('Check MR pressure on NT Class 70 FL unit.'), {'MR': '主风缸', 'NT': '北方列车', 'Class 70 FL': '福莱特莱纳 Class 70 机车'})

            # 2) Deterministic review candidate classification helpers (incl. trailing (N Stops) and T.M.D./C.S.)
            self.assertTrue(text_ops.is_boilerplate_drive_service_desc('Drive this Avanti West Coast service between London Euston and Milton Keynes Central.'))
            self.assertTrue(text_ops.is_boilerplate_drive_service_desc('Drive this Avanti West Coast service between London Euston and Milton Keynes Central. (2 Stops)'))
            self.assertTrue(text_ops.is_boilerplate_drive_service_desc('Operate this service from Crewe C.S. to Stafford T.M.D. (1 Stop)'))
            self.assertTrue(text_ops.is_boilerplate_drive_service_desc('Operate this service from St. Pancras to Luton.'))
            self.assertFalse(text_ops.is_boilerplate_drive_service_desc('Drive this service between London Euston and Milton Keynes Central. Keep an eye on adverse signals ahead. (2 Stops)'))

            self.assertTrue(text_ops.is_prefixed_non_service_title('1P07 - Saturday Night Crawl'))
            self.assertTrue(text_ops.is_prefixed_non_service_title('1A26 - Blocked at Camden'))
            self.assertFalse(text_ops.is_prefixed_non_service_title('4L67: Trafford Park F.L.T. to Felixstowe North F.L.T.'))
            self.assertFalse(text_ops.is_prefixed_non_service_title('0S46: Shunt Move (Part 1)'))

            # 3) select_ai_review_candidates routing under scope='prose'
            s_bp_clean = 'Drive this Avanti West Coast service between London Euston and Milton Keynes Central.'
            s_bp_flag = 'Drive this service between Wembley Yard and Bescot Down Side in 5 minutes.'
            s_bp_multi = 'Drive this service between London Euston and Watford Junction. Watch for speed restrictions.'
            s_short_label = '4-car DMU Consist with Brake Van'
            s_title_crawl = '1P07 - Saturday Night Crawl'
            s_title_camden = '1A26 - Blocked at Camden'
            s_prose_long = 'Before we can move anywhere, the cab needs to be set up properly for departure.'
            all_texts = [s_bp_clean, s_bp_flag, s_bp_multi, s_short_label, s_title_crawl, s_title_camden, s_prose_long]
            strings = {
                text_ops.text_sha16(s): {'s': s, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']}
                for s in all_texts
            }
            dlc_tables = {
                'TS2Prototype/Plugins/DLC/DLC1/Content/Localization/DLC1/zh/DLC1.locres': {
                    'pak': 'DLC1',
                    'entries': [[f'NS/R{i}', locres.native_hash(rec['s']), None, sid] for i, (sid, rec) in enumerate(strings.items())],
                }
            }
            mod_tables = {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': text_ops.text_sha16(s_bp_clean), 's': s_bp_clean, 'zh': '驾驶这趟阿万蒂西海岸列车，在伦敦尤斯顿与米尔顿凯恩斯中央之间运行。', 'run': 'r1'},
                {'k': text_ops.text_sha16(s_bp_flag), 's': s_bp_flag, 'zh': '驾驶这趟列车，在温布利与贝斯科特之间运行。', 'run': 'r1'},
                {'k': text_ops.text_sha16(s_bp_multi), 's': s_bp_multi, 'zh': '驾驶这趟列车在伦敦尤斯顿与沃特福德枢纽之间运行，请注意前方限速。', 'run': 'r1'},
                {'k': text_ops.text_sha16(s_short_label), 's': s_short_label, 'zh': '带守车的四节内燃动车组', 'run': 'r1'},
                {'k': text_ops.text_sha16(s_title_crawl), 's': s_title_crawl, 'zh': '1P07 - 周六夜行', 'run': 'r1'},
                {'k': text_ops.text_sha16(s_title_camden), 's': s_title_camden, 'zh': '1A26 - 卡姆登受阻', 'run': 'r1'},
                {'k': text_ops.text_sha16(s_prose_long), 's': s_prose_long, 'zh': '在我们能出发之前，驾驶室需要先正确设置好。', 'run': 'r1'},
            ])
            plan = ns['compute_work_plan'](strings, dlc_tables, mod_tables, {}, {}, scope='dlc', reuse_drive_tm=True)
            cands, _, _ = ns['select_ai_review_candidates'](plan, strings, scope='prose', min_chars=55, min_words=8, skip_done=False)
            cand_srcs = {strings[sid]['s'] for sid in cands}
            self.assertNotIn(s_bp_clean, cand_srcs)
            self.assertNotIn(s_short_label, cand_srcs)
            self.assertIn(s_bp_flag, cand_srcs)
            self.assertIn(s_bp_multi, cand_srcs)
            self.assertIn(s_title_crawl, cand_srcs)
            self.assertIn(s_title_camden, cand_srcs)
            self.assertIn(s_prose_long, cand_srcs)

            # 4) Translation keeps thinking OFF; AI Review uses low thinking & auto-falls back if json_schema conflicts
            req_log = []

            class PlanBPlusHandler(BaseHTTPRequestHandler):
                def do_POST(self):
                    body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
                    req_log.append(body)
                    items = json.loads(body['messages'][1]['content'])
                    kwargs = body.get('chat_template_kwargs', {})
                    if kwargs.get('enable_thinking') and 'response_format' in body:
                        self.send_response(400)
                        self.send_header('Content-Type', 'application/json')
                        self.end_headers()
                        self.wfile.write(b'{"error": "Unexpected empty grammar stack after accepting piece: <think>"}')
                        return
                    if not kwargs.get('enable_thinking'):
                        if any('cur' in it for it in items):
                            rows = [{'id': it['id'], 'ok': True, 'zh': it['cur'], 'note': ''} for it in items]
                        elif len(req_log) == 2:
                            # Simulate repair-cached item failing a 2nd time with a new defect
                            rows = [{'id': it['id'], 'zh': '170/5 型 SEB'} for it in items]
                        else:
                            rows = [
                                {'id': it['id'], 'zh': '东南铁路 Class 170/5 动车组' if it['src'] == 'Class 170/5 SEB' else f'测试译文_{it["id"]}'}
                                for it in items
                            ]
                        content = json.dumps({'rows': rows}, ensure_ascii=False)
                    else:
                        rows = [
                            {'id': it['id'], 'ok': False, 'zh': '1P07 - 周六夜缓行', 'note': 'Crawl 意为缓行'}
                            if it['src'] == s_title_crawl
                            else {'id': it['id'], 'ok': True, 'zh': it['cur'], 'note': ''}
                            for it in items
                        ]
                        content = '<think>Short reasoning check.</think>\n```json\n' + json.dumps({'rows': rows}, ensure_ascii=False) + '\n```'
                    payload = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]})
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(payload.encode('utf-8'))

                def log_message(self, *args):
                    pass

            srv = ThreadingHTTPServer(('127.0.0.1', 0), PlanBPlusHandler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                url = f'http://127.0.0.1:{srv.server_port}'
                tr = ns['llm_translate_batch']([{'id': 0, 'src': 'Hello'}], 'SYS', url, 'qwen4', {})
                self.assertEqual(tr, {0: '测试译文_0'})
                self.assertEqual(req_log[0]['chat_template_kwargs'], {'enable_thinking': False})
                self.assertIn('response_format', req_log[0])

                # Single-item retry overwrites pre-existing Drive-cache prev_bad/defect with newest failure feedback
                src_veh = 'Class 170/5 SEB'
                repaired = ns['translate_with_bisect'](
                    ['s_rep'],
                    lambda k, pos: ({'id': pos, 'src': src_veh, 'prev_bad': '旧缓存错译', 'defect': '旧缺陷'}, None),
                    lambda k, zh, _t: zh if text_ops.is_acceptable_translation(src_veh, zh) else None,
                    'SYS_REP', url, 'qwen4', {},
                    feedback_fn=lambda k, bad: text_ops.describe_defects(src_veh, bad),
                )
                self.assertEqual(repaired, {'s_rep': '东南铁路 Class 170/5 动车组'})
                self.assertEqual(json.loads(req_log[2]['messages'][1]['content'])[0]['prev_bad'], '170/5 型 SEB')
                self.assertIn('生硬', json.loads(req_log[2]['messages'][1]['content'])[0]['defect'])

                # Non-thinking review omits reasoning_effort as well
                rev_off = ns['llm_review_batch'](
                    [{'id': 0, 'src': 'Open Door', 'cur': '打开车门'}], 'SYS_REV', url, 'qwen4', {},
                    reasoning_effort='off',
                )
                self.assertEqual(rev_off, {0: {'ok': True, 'zh': '打开车门', 'note': ''}})
                self.assertEqual(req_log[3]['chat_template_kwargs'], {'enable_thinking': False})

                rev = ns['run_ai_review'](
                    strings, dlc_tables, mod_tables, {}, {},
                    endpoint_url=url, model_name='qwen4', req_headers={},
                    active_slots=1, scope='dlc', reuse_drive_tm=True,
                    review_scope='prose',
                )
                self.assertEqual(rev['fixed'], 0)
                self.assertEqual(rev['staged'], 1)
                self.assertEqual(rev['proposals'][0]['proposed_zh'], '1P07 - 周六夜缓行')
                review_reqs = [r for r in req_log[4:] if r.get('chat_template_kwargs', {}).get('enable_thinking')]
                self.assertGreaterEqual(len(review_reqs), 2)
                self.assertEqual(review_reqs[0]['chat_template_kwargs'], {'enable_thinking': True, 'reasoning_effort': 'low'})
                self.assertEqual(review_reqs[0]['temperature'], 0.25)
                self.assertEqual(review_reqs[0]['top_p'], 0.95)
                self.assertEqual(review_reqs[0]['max_tokens'], 3200)
                self.assertIn('response_format', review_reqs[0])
                self.assertNotIn('response_format', review_reqs[1])

                # run_audit_and_repair honors REUSE_DRIVE_TM=False from globals when reuse_drive_tm is omitted
                ws_fresh = root / 'fresh_ws'
                ns2 = load_colab_engine(ws_fresh)
                ns2['REUSE_DRIVE_TM'] = False
                s_win = 'Open Cab Window'
                sid_w = text_ops.text_sha16(s_win)
                ns2['append_jsonl_tm'](ns2['AI_TM_PATH'], [{'k': sid_w, 's': s_win, 'zh': '旧译打开司机室车窗', 'run': 'old-run'}], force_sync=True)
                strings_w = {sid_w: {'s': s_win, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC1']}}
                dlc_w = {'DLC1.locres': {'pak': 'DLC1', 'entries': [['NS/W0', locres.native_hash(s_win), None, sid_w]]}}
                ar = ns2['run_audit_and_repair'](
                    strings_w, dlc_w, mod_tables, {}, {},
                    endpoint_url=url, model_name='qwen4', req_headers={},
                    active_slots=1, scope='dlc', run_tag='fresh-new',
                )
                self.assertEqual(ar['before']['plan']['layer_counts'].get('drive_tm', 0), 0)
                self.assertEqual(ar['after']['plan']['resolved'][sid_w], '测试译文_0')
            finally:
                srv.shutdown()
                srv.server_close()

            # 5) # %% config & # %% backend reasoning-budget defaults check
            rt_src = (ROOT / 'archive_legacy' / 'colab_runtime.py').read_text(encoding='utf-8')
            cfg_ns = {}
            exec(rt_src.split('# %% config\n', 1)[1].split('# %% load', 1)[0], cfg_ns)
            self.assertTrue(cfg_ns['AI_REVIEW_ENABLED'])
            self.assertEqual(cfg_ns['AI_REVIEW_MIN_CHARS'], 55)
            self.assertEqual(cfg_ns['AI_REVIEW_MIN_WORDS'], 8)
            self.assertEqual(cfg_ns['AI_REVIEW_BATCH_ROWS'], 4)
            self.assertEqual(cfg_ns['AI_REVIEW_REASONING_EFFORT'], 'low')
            self.assertEqual(cfg_ns['AI_REVIEW_REASONING_BUDGET'], 512)
            self.assertIn("'--reasoning', 'auto', '--reasoning-budget'", rt_src)

    def test_v3_dense_pipeline_tiered_dicts_ctx_tm_tracks_formations_and_clustering(self):
        from tools import glossary_workbench
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from zipfile import ZipFile

        # 1) Config defaults: Qwen3.8-27B + Gemma 4 31B, neither loads mmproj, risky review scope
        rt_src = (ROOT / 'archive_legacy' / 'colab_runtime.py').read_text(encoding='utf-8')
        cfg_ns = {}
        exec(rt_src.split('# %% config\n', 1)[1].split('# %% load', 1)[0], cfg_ns)
        self.assertEqual(cfg_ns['MODEL'], 'qwen3.8-27b')
        self.assertEqual(cfg_ns['AI_REVIEW_MODEL'], 'gemma4-31b')
        self.assertEqual(cfg_ns['AI_REVIEW_SCOPE'], 'risky')
        self.assertEqual(cfg_ns['PARALLEL_SLOTS'], 2)
        self.assertIn("'--no-mmproj'", rt_src)

        # 2) Pit 1: bare_foreign_word & unsolicited_paren_gloss soft-flagged (NOT hard rejected)
        s_dispatch = 'Befehl 2 ausführen und Sperrfahrt bis Signal 52.'
        t_dispatch = '执行 Befehl 2 并作为 Sperrfahrt 越过 52 号信号机。'
        self.assertEqual(text_ops.hard_rejection_reasons(s_dispatch, t_dispatch), [])
        self.assertIn('bare_foreign_word', text_ops.audit_translation(s_dispatch, t_dispatch))
        self.assertEqual(text_ops.hard_rejection_reasons('Enable ZugBeSy now.', '立即启用列车控制系统（ZugBeSy）。'), [])
        self.assertIn('unsolicited_paren_gloss', text_ops.audit_translation('Enable ZugBeSy now.', '立即启用列车控制系统（ZugBeSy）。'))

        # 3) Anti-trap deterministic hard gates + formation multiplier digit check
        anti_trap_cases = [
            ('Unisolate Brake', '隔离制动系统'),
            ('Deactivate Cab', '激活司机室'),
            ('Press Left Bumper to zoom', '按下左后杠缩放视角'),
            ('Shoes Down', '鞋跟放下'),
            ('Low Cool', '冷却液液位低'),
            ('Mk2D BFK', 'Mk2D 牛肉货车'),
            ('15x Roos [Wood]', '2 列 Roos 木材车'),
        ]
        for s_bad, z_bad in anti_trap_cases:
            self.assertTrue(text_ops.hard_rejection_reasons(s_bad, z_bad), f'Expected hard rejection for {s_bad!r} -> {z_bad!r}')
        self.assertEqual(text_ops.hard_rejection_reasons('Unisolate Brake', '解除制动隔离'), [])
        self.assertEqual(text_ops.hard_rejection_reasons('Deactivate Cab', '停用司机室'), [])
        self.assertEqual(text_ops.hard_rejection_reasons('Shoes Down', '集电靴降下'), [])
        self.assertEqual(text_ops.hard_rejection_reasons('Low Cool', '制冷低档'), [])
        self.assertEqual(text_ops.hard_rejection_reasons('2x CD 750 + 15x Roos [Wood]', '2× CD 750 + 15× Roos 敞车【原木】'), [])

        # 4) Rail code masking (NA 7-letter train codes, signal IDs, wagon codes; preserves normal caps)
        masked_na, tok_na = text_ops.mask_protected('Operate ZLPKLAC ahead of HWATBAR past Signal NL5473.')
        self.assertEqual({v for _, v in tok_na}, {'ZLPKLAC', 'HWATBAR', 'NL5473'})
        self.assertEqual(text_ops.unmask_protected(masked_na, tok_na), 'Operate ZLPKLAC ahead of HWATBAR past Signal NL5473.')
        masked_sig, tok_sig = text_ops.mask_protected('Wait at H-BARKAI for 1x Roos [Wood].')
        sig_vals = {v for _, v in tok_sig}
        self.assertIn('H-BARKAI', sig_vals)
        self.assertIn('Roos', sig_vals)
        masked_caps, tok_caps = text_ops.mask_protected('THROTTLE AND BRAKE CONTROLS')
        self.assertEqual(tok_caps, [])
        self.assertEqual(masked_caps, 'THROTTLE AND BRAKE CONTROLS')

        # 5) Structured takeover: track/platform/portal decomposition + deterministic formation assembly
        s_cz_trk = 'Hodkovice nad Mohelkou kolej 2 - Liberec kolej 10'
        dec_cz = text_ops.decompose_location_track(s_cz_trk)
        self.assertIsNotNone(dec_cz)
        self.assertEqual(dec_cz['places'], ['Hodkovice nad Mohelkou', 'Liberec'])
        self.assertEqual(
            text_ops.assemble_location_track(s_cz_trk, dec_cz, {'Hodkovice nad Mohelkou': '莫赫尔卡河畔霍德科维采', 'Liberec': '利贝雷茨'}),
            '莫赫尔卡河畔霍德科维采 2 道—利贝雷茨 10 道',
        )
        s_plat = 'London Euston Platform 7'
        dec_plat = text_ops.decompose_location_track(s_plat)
        self.assertEqual(text_ops.assemble_location_track(s_plat, dec_plat, {'London Euston': '伦敦尤斯顿'}), '伦敦尤斯顿 7 号站台')
        s_portal = 'Portal - From Chatterley'
        dec_portal = text_ops.decompose_location_track(s_portal)
        self.assertEqual(text_ops.assemble_location_track(s_portal, dec_portal, {'Chatterley': '查特利'}), '地图边界 - 来自查特利')

        static_dicts = glossary_workbench.load_static_dictionaries()
        cz_lookup = {
            **static_dicts.get('L1', {}),
            **static_dicts.get('L2', {}).get('cz', {}),
            **static_dicts.get('L3', {}).get('LiberecStaraPaka', {}),
        }
        form_zh = text_ops.try_compose_formation('2x CD 750 + 15x Roos [Wood]', cz_lookup)
        self.assertIsNotNone(form_zh)
        self.assertIn('2 台', form_zh)
        self.assertIn('15 辆', form_zh)
        self.assertIn('[木材]', form_zh)

        # 6) Pit 2 ctx inference + context-isolated TM + scoped L2/L3 dicts + Stage 1->3 feedback + stem clustering
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            self.assertLessEqual(len(ns['SYSTEM_GENERAL']), 480)
            ns['ZIP_DICTIONARIES'] = static_dicts

            s_afreight = 'AFREIGHT'
            s_tanks = 'Tanks'
            s_open = 'Open Electric Compartment Doors'
            s_close = 'Close Electric Compartment Doors'
            s_service = '1H15: Strood to Paddock Wood'
            s_prose_with_stn = 'Proceed toward Paddock Wood before clearing the signal.'
            s_short_unisolate = 'Unisolate Valve'
            sid_af = text_ops.text_sha16(s_afreight)
            sid_tk = text_ops.text_sha16(s_tanks)
            sid_op = text_ops.text_sha16(s_open)
            sid_cl = text_ops.text_sha16(s_close)
            sid_sv = text_ops.text_sha16(s_service)
            sid_pr = text_ops.text_sha16(s_prose_with_stn)
            sid_un = text_ops.text_sha16(s_short_unisolate)

            strings = {
                sid_af: {'s': s_afreight, 'de': '', 'scopes': ['dlc'], 'paks': ['Neckartalbahn']},
                sid_tk: {'s': s_tanks, 'de': '', 'scopes': ['dlc'], 'paks': ['CL-Military', 'CL-Gas']},
                sid_op: {'s': s_open, 'de': '', 'scopes': ['dlc'], 'paks': ['MedwayValleyLine']},
                sid_cl: {'s': s_close, 'de': '', 'scopes': ['dlc'], 'paks': ['MedwayValleyLine']},
                sid_sv: {'s': s_service, 'de': '', 'scopes': ['dlc'], 'paks': ['MedwayValleyLine']},
                sid_pr: {'s': s_prose_with_stn, 'de': '', 'scopes': ['dlc'], 'paks': ['MedwayValleyLine']},
                sid_un: {'s': s_short_unisolate, 'de': '', 'scopes': ['dlc'], 'paks': ['MedwayValleyLine']},
            }
            dlc_tables = {
                'Neckar.locres': {'pak': 'Neckartalbahn', 'entries': [['N/A', locres.native_hash(s_afreight), None, sid_af]]},
                'Mil.locres': {'pak': 'CL-Military', 'entries': [['M/T', locres.native_hash(s_tanks), None, sid_tk]]},
                'Gas.locres': {'pak': 'CL-Gas', 'entries': [['G/T', locres.native_hash(s_tanks), None, sid_tk]]},
                'Medway.locres': {
                    'pak': 'MedwayValleyLine',
                    'entries': [
                        ['M/1', locres.native_hash(s_open), None, sid_op],
                        ['M/2', locres.native_hash(s_close), None, sid_cl],
                        ['M/3', locres.native_hash(s_service), None, sid_sv],
                        ['M/4', locres.native_hash(s_prose_with_stn), None, sid_pr],
                        ['M/5', locres.native_hash(s_short_unisolate), None, sid_un],
                    ],
                },
            }
            mod_tables = {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}
            # Pre-seed scoped Drive TM: CL-Military already has Tanks=坦克, should NOT leak into CL-Gas!
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': f'CL-Military::{sid_tk}', 's': s_tanks, 'zh': '坦克', 'ctx_domain': 'CL-Military', 'run': 'r1'},
                {'k': sid_af, 's': s_afreight, 'zh': 'AFREIGHT_DUMMY', 'run': 'r1'},
            ], force_sync=True)

            plan = ns['compute_work_plan'](strings, dlc_tables, mod_tables, {}, {}, scope='dlc', reuse_drive_tm=True)
            # L3 Neckartalbahn dictionary wins directly for AFREIGHT!
            self.assertEqual(plan['resolved'][sid_af], '惊魂货运')
            # Pit 2: CL-Military reuses '坦克' while CL-Gas still waits in individual_queue with scoped work_id!
            self.assertEqual(plan['resolved_scoped'].get(('CL-Military', sid_tk)), '坦克')
            self.assertIn(f'CL-Gas::{sid_tk}', plan['individual_queue'])
            self.assertNotIn(f'CL-Military::{sid_tk}', plan['individual_queue'])

            # Stem clustering puts Open/Close Electric Compartment Doors side-by-side in individual_queue
            pos_open = plan['individual_queue'].index(sid_op)
            pos_close = plan['individual_queue'].index(sid_cl)
            self.assertEqual(abs(pos_open - pos_close), 1)

            # Verify no UK Freightliner leakage into German L2/L3 term matchers!
            de_terms = plan['match_terms_for']('AFREIGHT Freight Train', 'de_at', 'Neckartalbahn')
            self.assertNotIn('Freightliner', de_terms)

            # Mock Qwen (thinking OFF) & Gemma 4 (thinking ON without reasoning_effort) HTTP execution
            req_calls = []

            class V3MockHandler(BaseHTTPRequestHandler):
                def do_POST(self):
                    body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
                    req_calls.append(body)
                    items = json.loads(body['messages'][1]['content'])
                    if any('cur' in it for it in items):
                        rows = [{'id': it['id'], 'ok': True, 'zh': it['cur'], 'note': ''} for it in items]
                    else:
                        rows = []
                        for it in items:
                            s = it['src']
                            if s == 'Strood':
                                zh = '斯特鲁德'
                            elif s == 'Paddock Wood':
                                zh = '帕多克伍德'
                            elif s == s_tanks:
                                zh = '罐车'
                            elif s == s_open:
                                zh = '打开电气隔间门'
                            elif s == s_close:
                                zh = '关闭电气隔间门'
                            elif s == s_prose_with_stn:
                                zh = '越过信号机前先驶向帕多克伍德。'
                            elif s == s_short_unisolate:
                                zh = '解除阀门隔离'
                            else:
                                zh = f'译_{s}'
                            rows.append({'id': it['id'], 'zh': zh})
                    content = json.dumps({'rows': rows}, ensure_ascii=False)
                    payload = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]})
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(payload.encode('utf-8'))

                def log_message(self, *args):
                    pass

            srv = ThreadingHTTPServer(('127.0.0.1', 0), V3MockHandler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                url = f'http://127.0.0.1:{srv.server_port}'
                ex_res = ns['execute_translation_plan'](
                    strings, dlc_tables, mod_tables, {}, {},
                    endpoint_url=url, model_name='qwen3.8-27b', req_headers={},
                    active_slots=1, scope='dlc', reuse_drive_tm=True,
                )
                # Stage 1 -> Stage 3 feedback injected 'Paddock Wood': '帕多克伍德' into Stage 3 prose request!
                stage3_reqs = [
                    it for req in req_calls for it in json.loads(req['messages'][1]['content'])
                    if it.get('src') == s_prose_with_stn
                ]
                self.assertTrue(stage3_reqs)
                self.assertEqual(stage3_reqs[0].get('terms', {}).get('Paddock Wood'), '帕多克伍德')
                self.assertIn('ctx', stage3_reqs[0])

                # Context-isolated Tanks resolution splits CL-Military vs CL-Gas cleanly
                self.assertEqual(ex_res['resolved_scoped'].get(('CL-Military', sid_tk)), '坦克')
                self.assertEqual(ex_res['resolved_scoped'].get(('CL-Gas', sid_tk)), '罐车')

                # Pass-2 risky selection grabs short Unisolate trap + skips ordinary clean prose unless risky
                plan_after = ns['compute_work_plan'](strings, dlc_tables, mod_tables, {}, {}, scope='dlc', reuse_drive_tm=True)
                cands_risky, _, _ = ns['select_ai_review_candidates'](plan_after, strings, scope='risky', skip_done=False)
                self.assertIn(sid_un, cands_risky)

                # Heterogeneous Gemma 4 Pass-2 Critic sends {'enable_thinking': True} WITHOUT reasoning_effort!
                pre_len = len(req_calls)
                ns['run_ai_review'](
                    strings, dlc_tables, mod_tables, {}, {},
                    endpoint_url=url, model_name='gemma4-31b', req_headers={},
                    active_slots=1, scope='dlc', reuse_drive_tm=True,
                    review_scope='risky',
                )
                gemma_reqs = req_calls[pre_len:]
                self.assertTrue(gemma_reqs)
                self.assertEqual(gemma_reqs[0]['chat_template_kwargs'], {'enable_thinking': True})

                # Pruning keeps context-isolated scoped keys (ctx_domain::sid) intact!
                ns['compact_and_purge_tm'](strings, prune_stale=True)
                ai_after_prune = ns['AI_TM_PATH'].read_text(encoding='utf-8')
                self.assertIn(f'CL-Military::{sid_tk}', ai_after_prune)
                self.assertIn(f'CL-Gas::{sid_tk}', ai_after_prune)
            finally:
                srv.shutdown()
                srv.server_close()

        # 7) glossary_workbench export + import round-trip
        with tempfile.TemporaryDirectory() as tmp:
            wb_root = Path(tmp)
            dict_root = wb_root / 'dictionaries'
            zip_p = wb_root / 'sample.zip'
            s1 = 'Stará Paka kolej 3'
            s2 = 'CD 750 Brejlovec Special'
            with ZipFile(zip_p, 'w') as zf:
                zf.writestr('meta.json', json.dumps({'bundle_mode': 'full'}))
                zf.writestr('glossary.json', json.dumps({}))
                zf.writestr('curated_overrides.json', json.dumps({}))
                zf.writestr('official_memory.json', json.dumps({}))
                zf.writestr('strings.json', json.dumps({
                    text_ops.text_sha16(s1): {'s': s1, 'de': '', 'scopes': ['dlc'], 'paks': ['TestCzRoute']},
                    text_ops.text_sha16(s2): {'s': s2, 'de': '', 'scopes': ['dlc'], 'paks': ['TestCzRoute']},
                }))
                zf.writestr('dlc_tables.json', json.dumps({}))
                zf.writestr('mod_tables.json', json.dumps({}))
            exported = glossary_workbench.export_prompts(zip_p, wb_root / 'prompts', dlc_filter=['TestCzRoute'], dict_dir=dict_root)
            self.assertEqual(len(exported), 1)
            self.assertIn('Stará Paka', exported[0].read_text(encoding='utf-8'))

            checked_json = wb_root / 'checked.json'
            checked_json.write_text(json.dumps({
                'Stará Paka': '斯塔拉帕卡',
                'CD 750': '捷铁 750 型（眼镜蛇）',
            }, ensure_ascii=False), encoding='utf-8')
            saved_path, n_parsed, n_added = glossary_workbench.import_dlc_json('TestCzRoute', checked_json, dict_dir=dict_root)
            self.assertEqual((n_parsed, n_added), (2, 2))
            self.assertTrue(saved_path.is_file())
            reloaded = glossary_workbench.load_static_dictionaries(dict_root)
            self.assertEqual(reloaded['L3']['TestCzRoute']['CD 750'], '捷铁 750 型（眼镜蛇）')

    def test_mod_dirty_ids_single_digit_card_conservation_and_anti_row_shift(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        # 1) Single-digit conservation alongside multi-digit numbers (Siding 2 -> 5 道, x2, 037-5)
        s_siding = 'Shunt this 158 into Preston Carriage Siding 2'
        z_bad_siding = '将这列 158 型调车进入普雷斯顿客车车场 5 道'
        z_ok_siding = '将这列 158 型调车进入普雷斯顿客车车场 2 道'
        self.assertIn('number_dropped', text_ops.hard_rejection_reasons(s_siding, z_bad_siding))
        self.assertIn('number_mismatch', text_ops.audit_translation(s_siding, z_bad_siding))
        self.assertEqual(text_ops.hard_rejection_reasons(s_siding, z_ok_siding), [])
        self.assertEqual(text_ops.audit_translation(s_siding, z_ok_siding), [])
        self.assertEqual(text_ops.hard_rejection_reasons('Wait 2 minutes', '等待两分钟'), [])
        self.assertEqual(text_ops.audit_translation('Wait 2 minutes', '等待两分钟'), [])

        # 2) Dirty Mod internal asset IDs & bare placeholders filtered without losing real spaceless names
        for dirty in (
            'FRM_EDN_DRS66_Tesco Random x30',
            'FRM_Tesco Random x6',
            'WCMLPresCar',
            'ItemName',
            'PortalOut',
            'StationNameA',
            'FreddieTheShepherd',
        ):
            self.assertFalse(text_ops.is_translatable(dirty, is_mod=True), f'must reject {dirty!r}')
        self.assertFalse(text_ops.is_translatable('ItemName', is_mod=False))
        self.assertFalse(text_ops.is_translatable('StationNameB', is_mod=False))
        for real_name in ('BahnhofZoo', 'SevernValleyRailway', 'BridgeNorth', '2T33: PortalOut'):
            self.assertTrue(text_ops.is_translatable(real_name, is_mod=True), f'must keep {real_name!r}')

        # 3) Card structural conservation: [Empty]/[Loaded], x2, trailing slash, duplicate model, traps
        self.assertIn('tag_dropped', text_ops.hard_rejection_reasons('ÖBB 4024 CityShuttle/VVT [Empty]', '奥铁 4024 型福拉尔贝格州涂装'))
        self.assertIn('number_dropped', text_ops.hard_rejection_reasons('ÖBB 4024 Cityjet/VMOBIL x2 [Loaded]', '奥铁 4024 型福拉尔贝格交通联盟 [载客]'))
        self.assertIn('truncated_dangling', text_ops.hard_rejection_reasons('ÖBB 4124 037-5 CityShuttle/"Chris Lohner"', '奥铁 4124 037-5 CityShuttle/'))
        self.assertIn('duplicate_model', text_ops.hard_rejection_reasons('ÖBB 4024 Cityjet [Loaded]', '奥铁 4024 型“城市快车”涂装 4024 型动车组 [载客]'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('ÖBB 4024 Cityjet [Loaded]', '奥铁 4024 型城市快车 [载货]'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('Freightliner Intermodal Service', '福莱特莱纳双层集装箱班列'))
        self.assertEqual(text_ops.hard_rejection_reasons('BNSF Intermodal Double Stack', 'BNSF 双层集装箱多式联运列车'), [])
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('GB Class 390 Car 2 Outer [Loaded]', '英国铁路 390 型 2 号车（外观）[载客]'))

        # 4) Disambiguated P.S. (Preston Parcel Sidings vs Dungeness Power Station)
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('5S57 Preston to Preston P.S.', '5S57 普雷斯顿 — 普雷斯顿发电厂'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('6M95 Dungeness P.S. to Crewe', '6M95 邓杰内斯乘降所 — 克鲁'))
        self.assertEqual(text_ops.hard_rejection_reasons('5S57 Preston to Preston P.S.', '5S57 普雷斯顿 — 普雷斯顿包裹存车线'), [])

        # 5) Adwick Plat#2 atomic decomposition
        dec_plat = text_ops.decompose_location_track('Adwick Plat#2')
        self.assertIsNotNone(dec_plat)
        self.assertEqual(text_ops.assemble_location_track('Adwick Plat#2', dec_plat, {'Adwick': '阿德威克'}), '阿德威克 2 号站台')

        # 6) Uniform ASCII [status] bracket normalization & passenger [载客] formation composer
        self.assertEqual(
            text_ops.normalize_zh_punctuation('ÖBB 4024 Cityjet [Empty]', '奥铁 4024 型（Cityjet）【空载】'),
            '奥铁 4024 型（Cityjet）[空载]',
        )
        self.assertEqual(
            text_ops.normalize_zh_punctuation('ÖBB 4024 Cityjet [Loaded]', '奥铁 4024 型（Cityjet）［载客］'),
            '奥铁 4024 型（Cityjet）[载客]',
        )
        self.assertEqual(
            text_ops.normalize_zh_punctuation('Class 375/3 [AI]', '375/3 型 〔AI〕'),
            '375/3 型 [AI]',
        )
        self.assertEqual(
            text_ops.try_compose_formation('AWC Class 805 + 2x Mk3 Coaches [Loaded]', {'AWC Class 805': '阿万蒂西海岸 805 型动车组', 'Mk3': 'Mk3 型'}),
            '阿万蒂西海岸 805 型动车组 + 2 辆 Mk3 型 客车 [载客]',
        )
        self.assertEqual(
            text_ops.try_compose_formation('Freightliner Class 70 + 10x MLA Wagons [Loaded]', {'Freightliner Class 70': '福莱特莱纳 70 型机车', 'MLA': 'MLA'}),
            '福莱特莱纳 70 型机车 + 10 辆 MLA 货车 [满载]',
        )

        # 7) Stage 3 caps vehicle-card batches at <= 5 rows & injects Passenger EMU/DMU into ctx
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            cards = [f'ÖBB 4024 Cityjet/Livery{i} [Loaded]' for i in range(8)]
            strings = {
                text_ops.text_sha16(s): {'s': s, 'de': '', 'scopes': ['mod'], 'paks': ['FTS_SBN4024Expansion']}
                for s in cards
            }
            mod_tables = {
                'core_path': 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres',
                'stock_core': [],
                'mods': {
                    'FTS_SBN4024Expansion': {
                        'tables': [],
                        'core_additions': [[f'K/{i}', locres.native_hash(s), text_ops.text_sha16(s)] for i, s in enumerate(cards)],
                    }
                },
            }
            seen_batches = []

            class CardBatchHandler(BaseHTTPRequestHandler):
                def do_POST(self):
                    body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
                    items = json.loads(body['messages'][1]['content'])
                    seen_batches.append(items)
                    rows = [{'id': it['id'], 'zh': f"奥铁 4024 型涂装{it['id']} [载客]"} for it in items]
                    payload = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'rows': rows}, ensure_ascii=False)}}]})
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(payload.encode('utf-8'))

                def log_message(self, *args):
                    pass

            srv = ThreadingHTTPServer(('127.0.0.1', 0), CardBatchHandler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                url = f'http://127.0.0.1:{srv.server_port}'
                res = ns['execute_translation_plan'](
                    strings, {}, mod_tables, {}, {},
                    endpoint_url=url, model_name='qwen3.8-27b', req_headers={},
                    active_slots=1, scope='mods', reuse_drive_tm=False,
                )
                self.assertEqual(len(res['resolved']), 8)
                self.assertEqual([len(b) for b in seen_batches], [5, 3])
                self.assertIn('Passenger EMU/DMU', seen_batches[0][0]['ctx'])
            finally:
                srv.shutdown()
                srv.server_close()

    def test_v3_audit_fixes_preview_workid_masking_gemma_think_risky_and_isolation(self):
        import sys
        import types
        from tools import glossary_workbench
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        rt_src = (ROOT / 'archive_legacy' / 'colab_runtime.py').read_text(encoding='utf-8')
        preview_src = rt_src.split('# %% preview\n', 1)[1].split('# %% translate', 1)[0]

        # 1) P0-2: TEA drink guard, rail code word-order flex vs TOKEN strict order, & Critic unmasked rail codes
        m_drink, t_drink = text_ops.mask_protected('AFTERNOON TEA SPECIAL')
        self.assertEqual(t_drink, [])
        self.assertEqual(m_drink, 'AFTERNOON TEA SPECIAL')
        m_tank, t_tank = text_ops.mask_protected('Drive 22 TEA tanker wagons')
        self.assertEqual(t_tank, [('⟦T0⟧', 'TEA')])
        self.assertEqual(text_ops.mask_protected('Drive 10x TEA wagons', include_rail_codes=False)[1], [])

        # Rail codes can reorder cleanly in Chinese; TOKEN placeholders ({0}/{1}) stay order-strict
        self.assertEqual(
            text_ops.unmask_protected('由 ⟦T1⟧ 编入 ⟦T0⟧ 货车', [('⟦T0⟧', 'BFK'), ('⟦T1⟧', 'Roos')]),
            '由 Roos 编入 BFK 货车',
        )
        self.assertIsNone(
            text_ops.unmask_protected('由 ⟦T1⟧ 到 ⟦T0⟧', [('⟦T0⟧', '{0}'), ('⟦T1⟧', '{1}')]),
        )

        # 2) P0-3B: narrowed is_high_risk_review_item excludes boilerplate, vehicle cards, phrasal set-up/slow-down & known acronyms
        for skip_s in (
            'Drive this AWC service between London Euston and Milton Keynes Central. (2 Stops)',
            'ÖBB 4024 Cityjet [Loaded]',
            'Set up the cab and slow down before the station',
        ):
            self.assertFalse(text_ops.is_high_risk_review_item(skip_s), skip_s)
        for keep_s in (
            'Unisolate Brake', 'Shoes Down', '1P07 - Saturday Night Crawl', 'Check ZBS status',
            'Drive the empty stock move for the Class 323 Farewell Tour from Soho to Birmingham.',
            'A passenger door has become stuck. Identify and manually operate the door to unstick it.',
            'Begin your journey with the Class 805 Evero by learning the fundamentals of this modern bi-mode unit. '
            'From cab setup to smooth departures, get familiar with the systems and handling needed for high-speed express service.',
        ):
            self.assertTrue(text_ops.is_high_risk_review_item(keep_s), keep_s)

        # 3) P1-7: try_compose_formation handles [AI], [Expert], [Light]
        d_ok = {'DB BR 101': '德铁 101 型电力机车', 'Freightliner Class 70': '福莱特莱纳 70 型机车'}
        self.assertEqual(text_ops.try_compose_formation('DB BR 101 [Expert]', d_ok), '德铁 101 型电力机车 [专家版]')
        self.assertEqual(text_ops.try_compose_formation('DB BR 101 [AI]', d_ok), '德铁 101 型电力机车 [AI]')
        self.assertEqual(text_ops.try_compose_formation('Freightliner Class 70 [Light]', d_ok), '福莱特莱纳 70 型机车 [单机]')

        # 4) P2: Zero UK leakage from curated_overrides.json into L1 + config/RAM/NP3/flush settings
        static_dicts = glossary_workbench.load_static_dictionaries()
        cur_seed = json.loads((ROOT / 'kb/dictionaries/curated_overrides.json').read_text(encoding='utf-8'))
        reg_keys = {k for d in list(static_dicts['L2'].values()) + list(static_dicts['L3'].values()) for k in d}
        leaked = [k for k in cur_seed if k not in reg_keys and k not in static_dicts['L1']]
        self.assertEqual(leaked, [])

        cfg_ns = {}
        exec(rt_src.split('# %% config\n', 1)[1].split('# %% load', 1)[0], cfg_ns)
        self.assertFalse(cfg_ns['REUSE_DRIVE_TM'])
        self.assertIn('TM_SYNC_INTERVAL_SEC = 15.0', rt_src)
        self.assertIn('TM_SYNC_BATCH_LINES = 20', rt_src)
        self.assertIn('28672 if host_ram_mib >= 48000', rt_src)
        self.assertIn('{tier}-27B-{q}-NP{n}', rt_src)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            ns['ZIP_DICTIONARIES'] = static_dicts
            self.assertNotIn('模拟火车世界 7', ns['SYSTEM_GENERAL'])
            self.assertNotIn('模拟火车世界 7', ns['SYSTEM_CRITIC'])

            # P0-3A: Gemma 4 <|channel>thought ... <channel|> stripped cleanly (incl. unclosed block)
            gemma_out = '<|channel>thought\nchecking tea term\n<channel|>\n```json\n{"rows":[{"id":0,"ok":false,"zh":"驾驶 10 辆 TEA 油罐车","note":"TEA"}]}\n```'
            self.assertEqual(
                ns['_parse_json_rows'](gemma_out),
                [{'id': 0, 'ok': False, 'zh': '驾驶 10 辆 TEA 油罐车', 'note': 'TEA'}],
            )
            unclosed = '{"rows":[{"id":0,"zh":"测试"}]}<|channel>thought dangling...'
            self.assertEqual(ns['_parse_json_rows']('<|channel>thought oops'), [])
            self.assertEqual(ns['_parse_json_rows'](unclosed), [{'id': 0, 'zh': '测试'}])

            # 5) P0-1 (# %% preview with isolated :: work_id), P0-2A/B, & P1-5 (pack leak guard + audit count + delta refresh)
            s_tanks = 'Tanks'
            s_tea = 'Drive 10x TEA wagons'
            sid_tk = text_ops.text_sha16(s_tanks)
            sid_tea = text_ops.text_sha16(s_tea)
            strings = {
                sid_tk: {'s': s_tanks, 'de': '', 'scopes': ['dlc'], 'paks': ['CL-Military', 'CL-Gas']},
                sid_tea: {'s': s_tea, 'de': '', 'scopes': ['dlc'], 'paks': ['FreightlinerBRClass70']},
            }
            dlc_tables = {
                'Mil.locres': {'pak': 'CL-Military', 'entries': [['M/T', locres.native_hash(s_tanks), None, sid_tk]]},
                'Gas.locres': {'pak': 'CL-Gas', 'entries': [['G/T', locres.native_hash(s_tanks), None, sid_tk]]},
                'F70.locres': {'pak': 'FreightlinerBRClass70', 'entries': [['F/T', locres.native_hash(s_tea), None, sid_tea]]},
            }
            mod_tables = {'core_path': 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}
            # Pre-seed only CL-Military Tanks; CL-Gas Tanks remains untranslated!
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': f'CL-Military::{sid_tk}', 'sid': sid_tk, 's': s_tanks, 'zh': '坦克', 'run': 'run-1'},
                {'k': sid_tea, 'sid': sid_tea, 's': s_tea, 'zh': '驾驶 10 辆 泰晤士岸机场 货车', 'run': 'run-1'},
            ], force_sync=True)
            # Flag fake bad TEA translation cleanly by checking audit + P1-5 unresolved_count with CL-Gas::sid_tk
            st_before = ns['audit_current_state'](strings, dlc_tables, mod_tables, {}, {'TEA': 'TEA'}, scope='dlc', reuse_drive_tm=True)
            self.assertEqual(st_before['unresolved_count'], 1)
            self.assertEqual(st_before['plan']['isolated_extra_unresolved'], [f'CL-Gas::{sid_tk}'])

            # P1-5A: pack_outputs MUST NOT leak CL-Military's '坦克' into untranslated CL-Gas!
            built_leak_check = ns['pack_outputs'](
                strings, dlc_tables, mod_tables, {}, {'TEA': 'TEA'},
                bundle_mode='dlc', scope='dlc', reuse_drive_tm=True, allow_partial=True, repak_bin=REPAK,
            )
            with tempfile.TemporaryDirectory() as unpack_dir:
                out_d = Path(unpack_dir) / 'out'
                subprocess.run([str(REPAK), 'unpack', str(built_leak_check[0]), '-o', str(out_d), '-q'], check=True)
                gas_rows = locres.read(out_d / 'Gas.locres')
                mil_rows = locres.read(out_d / 'Mil.locres')
                self.assertEqual(mil_rows['M/T'][1], '坦克')
                self.assertEqual(gas_rows['G/T'][1], 'Tanks')

            # P0-1 (# %% preview) + P0-2A/B (Stage 3 skips masked TEA term; Pass-2 Critic sees real unmasked 'TEA')
            recorded = {'translate_rows': [], 'review_rows': []}

            class AuditMockHandler(BaseHTTPRequestHandler):
                def do_POST(self):
                    body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
                    items = json.loads(body['messages'][1]['content'])
                    if any('cur' in it for it in items):
                        recorded['review_rows'].extend(items)
                        rows = [{'id': it['id'], 'ok': False, 'zh': '驾驶 10 辆 TEA 罐车', 'note': 'TEA'} if 'TEA' in it['src'] else {'id': it['id'], 'ok': True, 'zh': it['cur'], 'note': ''} for it in items]
                        content = '<|channel>thought\nfix TEA\n<channel|>\n' + json.dumps({'rows': rows}, ensure_ascii=False)
                    else:
                        recorded['translate_rows'].extend(items)
                        rows = [{'id': it['id'], 'zh': '罐车' if it['src'] == s_tanks else f"译_{it['src']}"} for it in items]
                        content = json.dumps({'rows': rows}, ensure_ascii=False)
                    payload = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]})
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(payload.encode('utf-8'))

                def log_message(self, *args):
                    pass

            srv = ThreadingHTTPServer(('127.0.0.1', 0), AuditMockHandler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            old_mods = {m: sys.modules.get(m) for m in ('IPython', 'IPython.display', 'pandas')}
            try:
                url = f'http://127.0.0.1:{srv.server_port}'
                # Stub IPython.display & pandas to execute # %% preview end-to-end without KeyError!
                ip_mod = types.ModuleType('IPython')
                ip_disp = types.ModuleType('IPython.display')
                ip_disp.display = lambda *args, **kwargs: None
                ip_mod.display = ip_disp
                pd_mod = types.ModuleType('pandas')
                pd_mod.DataFrame = lambda rows: rows
                sys.modules['IPython'] = ip_mod
                sys.modules['IPython.display'] = ip_disp
                sys.modules['pandas'] = pd_mod

                p_ns = dict(ns)
                p_ns.update({
                    'STRINGS': strings, 'DLC_TABLES': dlc_tables, 'MOD_TABLES': mod_tables,
                    'OFFICIAL_MEM': {}, 'GLOSSARY': {'TEA': 'TEA'},
                    'REUSE_DRIVE_TM': True, 'base_url': url, 'chosen': 'qwen3.8-27b', 'headers': {},
                })
                exec(preview_src, p_ns)  # Would raise KeyError('CL-Gas::...') before P0-1 fix!

                # Stage 3 general_row keeps rail codes unmasked so the LLM sees 'TEA' and terms still match
                recorded['translate_rows'].clear()
                ns['execute_translation_plan'](
                    strings, dlc_tables, mod_tables, {}, {'TEA': 'TEA油罐车'},
                    endpoint_url=url, model_name='qwen3.8-27b', req_headers={}, active_slots=1,
                    scope='dlc', reuse_drive_tm=False, run_tag='run-2',
                )
                tea_req = [r for r in recorded['translate_rows'] if 'TEA' in r['src']][0]
                self.assertNotIn('⟦T0⟧', tea_req['src'])
                self.assertIn('TEA wagons', tea_req.get('terms', {}))

                # Pass-2 Critic _rev_row receives UNMASKED real 'TEA' in src/cur
                ns['run_ai_review'](
                    strings, dlc_tables, mod_tables, {}, {'TEA': 'TEA'},
                    endpoint_url=url, model_name='gemma4-31b', req_headers={}, active_slots=1,
                    scope='dlc', reuse_drive_tm=True, run_tag='run-2', review_scope='all',
                )
                tea_rev = [r for r in recorded['review_rows'] if 'TEA' in r['src']][0]
                self.assertIn('TEA', tea_rev['src'])
                self.assertNotIn('⟦T0⟧', tea_rev['src'])
            finally:
                for m, prev_m in old_mods.items():
                    if prev_m is None:
                        sys.modules.pop(m, None)
                    else:
                        sys.modules[m] = prev_m
                srv.shutdown()
                srv.server_close()

            # P1-5B: mods_delta refresh_preserved_entry resolves scoped f'{mod_name}::{sid}'
            ns_mod = load_colab_engine(root / 'mod_ws')
            m_name = 'CustomTankMod'
            m_src = 'Tanks'
            m_sid = text_ops.text_sha16(m_src)
            m_h = locres.native_hash(m_src)
            ns_mod['MOD_STATE_PATH'].write_text(json.dumps({
                'mods': {
                    m_name: {
                        'native_tables': {},
                        'core_additions': [['K/1', m_h, m_sid, m_src, '旧译储罐']],
                    }
                }
            }, ensure_ascii=False), encoding='utf-8')
            ns_mod['append_jsonl_tm'](ns_mod['AI_TM_PATH'], [
                {'k': f'{m_name}::{m_sid}', 'sid': m_sid, 's': m_src, 'zh': '新译液罐', 'run': 'r2'}
            ], force_sync=True)
            mod_tbl_delta = {'core_path': 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}
            built_mod = ns_mod['pack_outputs'](
                {}, {}, mod_tbl_delta, {}, {},
                bundle_mode='mods_delta', scope='mods', reuse_drive_tm=True, allow_partial=True, repak_bin=REPAK,
            )
            with tempfile.TemporaryDirectory() as unpack_mod:
                out_m = Path(unpack_mod) / 'out'
                subprocess.run([str(REPAK), 'unpack', str(built_mod[0]), '-o', str(out_m), '-q'], check=True)
                loc_p = out_m / ns_mod['MOD_LOCRES_ZH']
                self.assertEqual(locres.read(loc_p)['K/1'][1], '新译液罐')

    def test_export_pending_and_import_roundtrip(self):
        import csv
        from zipfile import ZipFile
        from archive_legacy import export_pending

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_zip = root / 'in.zip'
            out_dir = root / 'pending'
            out_csv = root / 'manual_overrides.csv'

            s_off = 'Emergency Brake'
            s_dlc = 'Open Door'
            s_dlc2 = 'Close Door'
            s_multi = 'Line 1\nLine 2 \\ check'
            s_mod = 'Custom Coach [Empty]'
            sid_off = text_ops.text_sha16(s_off)
            sid_dlc = text_ops.text_sha16(s_dlc)
            sid_dlc2 = text_ops.text_sha16(s_dlc2)
            sid_m = text_ops.text_sha16(s_multi)
            sid_mod = text_ops.text_sha16(s_mod)

            strings = {
                sid_off: {'s': s_off, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC_A']},
                sid_dlc: {'s': s_dlc, 'de': 'Tür öffnen', 'scopes': ['dlc'], 'paks': ['DLC_A']},
                sid_dlc2: {'s': s_dlc2, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC_A']},
                sid_m: {'s': s_multi, 'de': '', 'scopes': ['dlc'], 'paks': ['DLC_A']},
                sid_mod: {'s': s_mod, 'de': '', 'scopes': ['mod'], 'paks': ['Mod_X']},
            }
            dlc_tables = {
                'DLC_A.locres': {
                    'pak': 'DLC_A',
                    'entries': [
                        ['K/0', locres.native_hash(s_off), None, sid_off],
                        ['K/1', locres.native_hash(s_dlc), None, sid_dlc],
                        ['K/2', locres.native_hash(s_dlc2), None, sid_dlc2],
                        ['K/3', locres.native_hash(s_multi), None, sid_m],
                    ],
                }
            }
            mod_tables = {
                'core_path': 'CSXHeavyHaul.locres',
                'stock_core': [],
                'mods': {
                    'Mod_X': {
                        'tables': [],
                        'core_additions': [['M/1', locres.native_hash(s_mod), sid_mod]],
                    }
                },
            }
            with ZipFile(in_zip, 'w') as zf:
                zf.writestr('strings.json', json.dumps(strings))
                zf.writestr('dlc_tables.json', json.dumps(dlc_tables))
                zf.writestr('mod_tables.json', json.dumps(mod_tables))
                zf.writestr('official_memory.json', json.dumps({sid_off: '紧急制动'}))

            res = export_pending.export_pending(in_zip, out_dir)
            self.assertEqual(res['dlc_files'], 1)
            self.assertEqual(res['mod_files'], 1)
            self.assertEqual(res['unique_strings'], 4)

            dlc_txt_p = out_dir / 'txt_by_dlc' / 'DLC_A.txt'
            mod_txt_p = out_dir / 'txt_by_mod' / 'Mod_X.txt'
            dlc_txt = dlc_txt_p.read_text(encoding='utf-8')
            self.assertNotIn(s_off, dlc_txt)  # official_memory skipped
            self.assertIn('EN: Line 1\\nLine 2 \\\\ check\nZH: ', dlc_txt)
            # Stem clustering puts Close Door & Open Door adjacent
            self.assertLess(abs(dlc_txt.index(s_dlc) - dlc_txt.index(s_dlc2)), 30)

            # Fill ZH lines & import back into manual_overrides.csv
            dlc_filled = dlc_txt.replace('EN: Open Door\nZH: ', 'EN: Open Door\nZH: 打开车门').replace(
                'EN: Line 1\\nLine 2 \\\\ check\nZH: ',
                'EN: Line 1\\nLine 2 \\\\ check\nZH: 第1行\\n第2行 \\\\ 校验',
            )
            dlc_txt_p.write_text(dlc_filled, encoding='utf-8')
            mod_txt_p.write_text(
                mod_txt_p.read_text(encoding='utf-8').replace('EN: Custom Coach [Empty]\nZH: ', 'EN: Custom Coach [Empty]\nZH: 自定义客车 [空载]'),
                encoding='utf-8',
            )
            imp = export_pending.import_pending_txts(out_dir, out_csv)
            self.assertEqual(imp['imported_entries'], 3)
            with out_csv.open('r', encoding='utf-8-sig', newline='') as f:
                rows = {r['source']: r['zh'] for r in csv.DictReader(f)}
            self.assertEqual(rows[s_dlc], '打开车门')
            self.assertEqual(rows[s_multi], '第1行\n第2行 \\ 校验')
            self.assertEqual(rows[s_mod], '自定义客车 [空载]')

    def test_pack_from_txt_local_dlc_mod_scoped_and_only_touched(self):
        import csv
        from zipfile import ZipFile
        from archive_legacy import export_pending
        from archive_legacy import pack_from_txt

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_zip = root / 'in.zip'
            txt_dir = root / 'pending'
            out_dir = root / 'local_paks'
            out_touched = root / 'local_touched'

            s_tanks = 'Tanks'
            s_drive = 'Drive train'
            s_off = 'Emergency Brake'
            s_mod = 'Custom Coach [Empty]'
            sid_tk = text_ops.text_sha16(s_tanks)
            sid_dr = text_ops.text_sha16(s_drive)
            sid_of = text_ops.text_sha16(s_off)
            sid_md = text_ops.text_sha16(s_mod)

            strings = {
                sid_tk: {'s': s_tanks, 'de': '', 'scopes': ['dlc'], 'paks': ['CL-Military', 'CL-Gas']},
                sid_dr: {'s': s_drive, 'de': '', 'scopes': ['dlc'], 'paks': ['CL-Gas']},
                sid_of: {'s': s_off, 'de': '', 'scopes': ['dlc'], 'paks': ['CL-Gas']},
                sid_md: {'s': s_mod, 'de': '', 'scopes': ['mod'], 'paks': ['Mod_X']},
            }
            dlc_tables = {
                'Mil.locres': {'pak': 'CL-Military', 'entries': [['M/T', locres.native_hash(s_tanks), None, sid_tk]]},
                'Gas.locres': {
                    'pak': 'CL-Gas',
                    'entries': [
                        ['G/T', locres.native_hash(s_tanks), None, sid_tk],
                        ['G/D', locres.native_hash(s_drive), None, sid_dr],
                        ['G/O', locres.native_hash(s_off), None, sid_of],
                    ],
                },
            }
            mod_tables = {
                'core_path': 'TS2Prototype/Content/Localization/CSXHeavyHaul/zh/CSXHeavyHaul.locres',
                'stock_core': [],
                'mods': {
                    'Mod_X': {'tables': [], 'core_additions': [['K/M', locres.native_hash(s_mod), sid_md]]},
                },
            }
            with ZipFile(in_zip, 'w') as zf:
                zf.writestr('meta.json', json.dumps({'bundle_mode': 'full'}))
                zf.writestr('glossary.json', json.dumps({}))
                zf.writestr('curated_overrides.json', json.dumps({}))
                zf.writestr('official_memory.json', json.dumps({sid_of: '紧急制动'}))
                zf.writestr('strings.json', json.dumps(strings))
                zf.writestr('dlc_tables.json', json.dumps(dlc_tables))
                zf.writestr('mod_tables.json', json.dumps(mod_tables))

            export_pending.export_pending(in_zip, txt_dir)
            mil_p = txt_dir / 'txt_by_dlc' / 'CL-Military.txt'
            gas_p = txt_dir / 'txt_by_dlc' / 'CL-Gas.txt'
            mod_p = txt_dir / 'txt_by_mod' / 'Mod_X.txt'

            mil_p.write_text(mil_p.read_text(encoding='utf-8').replace('EN: Tanks\nZH: ', 'EN: Tanks\nZH: 坦克'), encoding='utf-8')
            gas_txt = gas_p.read_text(encoding='utf-8').replace('EN: Tanks\nZH: ', 'EN: Tanks\nZH: 罐车').replace(
                'EN: Drive train\nZH: ', 'EN: Drive train\nZH: 驾驶列车'
            )
            gas_p.write_text(gas_txt, encoding='utf-8')
            mod_p.write_text(
                mod_p.read_text(encoding='utf-8').replace('EN: Custom Coach [Empty]\nZH: ', 'EN: Custom Coach [Empty]\nZH: 自定义客车 [空载]'),
                encoding='utf-8',
            )

            res = pack_from_txt.pack_from_txt(in_zip, txt_dir, out_dir, repak_bin=REPAK)
            self.assertEqual([p.name for p in res['built_paks']], ['TSW7-ZH-DLC.pak', 'TSW7-ZH-Mods.pak'])
            self.assertEqual(res['conflicts'], 1)  # Tanks differs cleanly between CL-Military & CL-Gas

            # Saved non-conflicting corpus CSV has Drive train & Custom Coach, excludes conflicted Tanks
            with res['manual_csv'].open('r', encoding='utf-8-sig', newline='') as f:
                saved_manual = {r['source']: r['zh'] for r in csv.DictReader(f)}
            self.assertEqual(saved_manual, {'Drive train': '驾驶列车', 'Custom Coach [Empty]': '自定义客车 [空载]'})

            # Unpack DLC + Mods PAKs and check per-DLC Tanks isolation, manual override, official memory, and Mod output
            unp_dlc = root / 'unp_dlc'
            subprocess.run([str(REPAK), 'unpack', str(out_dir / 'TSW7-ZH-DLC.pak'), '-o', str(unp_dlc), '-q'], check=True)
            self.assertEqual(locres.read(unp_dlc / 'Mil.locres')['M/T'][1], '坦克')
            gas_loc = locres.read(unp_dlc / 'Gas.locres')
            self.assertEqual(gas_loc['G/T'][1], '罐车')
            self.assertEqual(gas_loc['G/D'][1], '驾驶列车')
            self.assertEqual(gas_loc['G/O'][1], '紧急制动')

            unp_mod = root / 'unp_mod'
            subprocess.run([str(REPAK), 'unpack', str(out_dir / 'TSW7-ZH-Mods.pak'), '-o', str(unp_mod), '-q'], check=True)
            mod_zh_loc = next(p for p in unp_mod.rglob('*.locres') if '/zh/' in p.as_posix().lower() or '/zh-hans/' in p.as_posix().lower())
            self.assertEqual(locres.read(mod_zh_loc)['K/M'][1], '自定义客车 [空载]')

            # --only-touched skips untouched DLCs (leave CL-Military blank)
            mil_p.write_text('EN: Tanks\nZH: \n\n', encoding='utf-8')
            res_t = pack_from_txt.pack_from_txt(in_zip, txt_dir, out_touched, only_touched=True, repak_bin=REPAK)
            listed_dlc = subprocess.check_output([str(REPAK), 'list', str(out_touched / 'TSW7-ZH-DLC.pak')], text=True, encoding='utf-8').splitlines()
            self.assertEqual(listed_dlc, ['Gas.locres'])

    def test_iteration_a_role_bucketing_and_prompts(self):
        # 1) Functional role classification across genres
        self.assertEqual(text_ops.infer_text_role('AWS Breaker', 'AABS_Class805'), 'cab_ui')
        self.assertEqual(text_ops.infer_text_role('Headout Left', 'AABS_Class805'), 'cab_ui')
        self.assertEqual(text_ops.infer_text_role('1W00 Brighton to Bedford', 'AABS_Gameplay'), 'timetable')
        self.assertEqual(text_ops.infer_text_role('Driver: Copy that, proceeding to platform 3.', 'AABS_Gameplay'), 'dialogue')
        self.assertEqual(text_ops.infer_text_role('Insert the Master Key and turn it to On.', 'AABS_Gameplay'), 'objective')
        self.assertEqual(
            text_ops.infer_text_role(
                'Connecting Birmingham New Street and Shrewsbury, this route showcases the varied landscapes of the Midlands. '
                'Trains leave the dense suburban network and enter rolling countryside.',
                'BirminghamShrewsbury',
            ),
            'lore',
        )

        # 2) make_batches strictly separates different roles within the same pak & prompt_for_role routes cleanly
        with tempfile.TemporaryDirectory() as tmp:
            ns = load_colab_engine(Path(tmp))
            fake_rows = {
                'a': {'id': 0, 'role': 'cab_ui', 'ctx': 'UK | DemoPak | 驾驶室控件/UI标签', 'src': 'AWS Breaker'},
                'b': {'id': 0, 'role': 'cab_ui', 'ctx': 'UK | DemoPak | 驾驶室控件/UI标签', 'src': 'Left Demist Switch'},
                'c': {'id': 0, 'role': 'dialogue', 'ctx': 'UK | DemoPak | 无线电/角色对话', 'src': 'Driver: Ready to depart.'},
                'd': {'id': 0, 'role': 'objective', 'ctx': 'UK | DemoPak | 任务目标/教程指令', 'src': 'Press the TDEU Right Away button.'},
            }
            batches = list(ns['make_batches'](['a', 'b', 'c', 'd'], lambda wid, pos: (fake_rows[wid], []), max_rows=10))
            self.assertEqual(batches, [['a', 'b'], ['c'], ['d']])
            self.assertIn('驾驶室控件/UI标签', ns['prompt_for_role']('cab_ui'))
            self.assertIn('无线电/角色对话', ns['prompt_for_role']('dialogue'))
            self.assertIn('prev_bad', ns['prompt_for_role']('objective', is_repair=True))

    def test_iteration_b_glossary_guard_and_intra_route_audit(self):
        # 1) Glossary violation detection (supports bare-place matching without trailing 站)
        terms = {'Nürnberg': '纽伦堡站', 'Right Away': '准许发车', 'AC': '交流电/空调'}
        self.assertEqual(text_ops.find_glossary_violations('Depart Nürnberg Rbf now.', '立即驶离纽伦堡编组站。', terms), [])
        self.assertEqual(
            text_ops.find_glossary_violations('Press the TDEU Right Away button.', '按下TDEU右侧按钮。', terms),
            ['Right Away->准许发车'],
        )

        # 2) Pass-2 review regression guard blocks connector/term/release/camera/code regressions
        self.assertIn(
            'connector_regressed',
            text_ops.review_regression_reasons('DGS (42796) Oldenzaal - Priestewitz', 'DGS（42796）奥尔登扎尔—普里斯特维茨', 'DGS (42796) 奥尔登扎尔至普里斯特维茨'),
        )
        self.assertIn(
            'release_regressed',
            text_ops.review_regression_reasons('TRY TO RELEASE', '尝试缓解', '尝试松开制动'),
        )
        self.assertIn(
            'camera_regressed',
            text_ops.review_regression_reasons('SWITCH CAMERA', '切换视角', '切换摄像机'),
        )
        self.assertIn(
            'code_dropped:IC',
            text_ops.review_regression_reasons('BR101 IC', 'BR101 IC', 'BR101 城际快车'),
        )
        self.assertIn(
            'glossary_regressed',
            text_ops.review_regression_reasons('Press the Right Away button.', '按下准许发车按钮。', '按下出发按钮。', {'Right Away': '准许发车'}),
        )

        # 3) Intra-route consistency audit catches term & connector drift within the same pak
        s1, s2 = text_ops.text_sha16('Move Reverser forward'), text_ops.text_sha16('Set Reverser to Neutral')
        s3, s4 = text_ops.text_sha16('1A00 - London to Crewe'), text_ops.text_sha16('1A01 - Crewe to London')
        fake_strings = {
            s1: {'s': 'Move Reverser forward'},
            s2: {'s': 'Set Reverser to Neutral'},
            s3: {'s': '1A00 - London to Crewe'},
            s4: {'s': '1A01 - Crewe to London'},
        }
        resolved_scoped = {
            ('DemoPak', s1): '将换向手柄推至前进位',
            ('DemoPak', s2): '将反向器置于中立位',
            ('DemoPak', s3): '1A00—伦敦—克鲁',
            ('DemoPak', s4): '1A01 - 克鲁 - 伦敦',
        }
        conflicts = text_ops.audit_intra_route_consistency(resolved_scoped, fake_strings)
        topics = {c['topic'] for c in conflicts}
        self.assertIn('Reverser', topics)
        self.assertIn('service_connector', topics)

    def test_v8_post_audit_fixes(self):
        # 1) Named {placeholders} allow Chinese reordering & CRLF unmasking
        s_ph = 'Trace found {platform} with tag {tag}'
        masked_ph, saved_ph = text_ops.mask_protected(s_ph, include_rail_codes=False)
        self.assertTrue(text_ops.is_valid_translation(s_ph, '检测到带有标签 {tag} 的站台 {platform}'))
        self.assertEqual(
            text_ops.unmask_protected('检测到带有标签 ⟦T1⟧ 的站台 ⟦T0⟧', saved_ph),
            '检测到带有标签 {tag} 的站台 {platform}',
        )
        s_crlf = '-  Isolating only changes the behaviour\r\n-  The system still has power'
        _, saved_crlf = text_ops.mask_protected(s_crlf, include_rail_codes=False)
        self.assertEqual(
            text_ops.unmask_protected('- 隔离仅改变逻辑状态\n- 系统仍处于通电状态', saved_crlf),
            '- 隔离仅改变逻辑状态\r\n- 系统仍处于通电状态',
        )
        self.assertEqual(
            text_ops.normalize_zh_punctuation(s_crlf, '- 隔离仅改变逻辑状态\n- 系统仍处于通电状态'),
            '- 隔离仅改变逻辑状态\r\n- 系统仍处于通电状态',
        )

        # 2) OÖVV allowlisted, StaticText & weathered signs passthrough
        self.assertEqual(
            text_ops.hard_rejection_reasons('ÖBB 4024 Cityjet/OÖVV [Loaded]', '奥铁 4024 型 Cityjet/OÖVV [满载]'),
            [],
        )
        self.assertTrue(text_ops.is_passthrough_code('StaticText'))
        self.assertTrue(text_ops.is_passthrough_code('Conceal  d Wo  ks <br>Entrances Ah    d'))

        # 3) New domain mistranslation triggers for Pass-1/Pass-2
        for src, bad_zh in [
            ('Drive this Light Loco to Fulda.', '驾驶这台轻载机车前往富尔达。'),
            ('4E39: Trafford Park Eurp Tml to Tees Dock', '4E39: 特拉福德公园欧洲隧道—蒂斯码头'),
            ('Take this intermodal train to Crewe.', '驾驶这列空陆联运列车前往克鲁。'),
            ('Metro Link AI Passenger Statics', 'Metro Link AI 旅客统计'),
            ('Put Power/Brake Controller to step 3.', '将功率/制动控制器置于 3 级。'),
            ('PORTAL - Ashburys Out', '传送门 - 阿什伯里出站'),
            ("4M61 Felixstowe North Gbrf to Ditton O'connor Gbrf", '4M61 费利克斯托北—迪顿奥康纳英铁'),
            ('NBÜ/ep-brake', '紧急制动超驰（NBÜ）/电空制动—制动'),
        ]:
            self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons(src, bad_zh), f'missed: {src}')

        # 4) Pass-2 regression guard blocks 解除制动 / 换向器 / 司机室 / Cityjet over-translation
        self.assertIn(
            'release_regressed',
            text_ops.review_regression_reasons('Use Left Bumper to release the brakes', '使用左肩键缓解制动', '使用左肩键解除制动'),
        )
        self.assertIn(
            'reverser_regressed',
            text_ops.review_regression_reasons('Insert the Reverser Handle.', '插入反向器手柄。', '插入换向器手柄。'),
        )
        self.assertIn(
            'cab_regressed',
            text_ops.review_regression_reasons('Activate the cab.', '激活驾驶室。', '激活司机室。'),
        )
        self.assertIn(
            'brand_dropped:Cityjet',
            text_ops.review_regression_reasons('SRM ÖBB 4024 Cityjet', 'SRM 奥铁 4024 型动车组 Cityjet', 'SRM 奥铁 4024 型动车组 城市快线'),
        )

        # 5) Doors Release excluded from brake Release consistency check & operator suffix stripping
        sd1, sd2 = text_ops.text_sha16('Doors Release'), text_ops.text_sha16('Release the brakes')
        c_doors = text_ops.audit_intra_route_consistency(
            {('DemoPak', sd1): '车门解锁', ('DemoPak', sd2): '缓解制动'},
            {sd1: {'s': 'Doors Release'}, sd2: {'s': 'Release the brakes'}},
        )
        self.assertEqual([c for c in c_doors if c['topic'] == 'Release'], [])
        self.assertEqual(text_ops.strip_operator_suffix("Ditton O'connor Gbrf"), ("Ditton O'connor", 'GBRf'))
        self.assertEqual(text_ops.normalize_service_emdash('1A00 - A to B', '1A00 - 甲 — 乙'), '1A00 - 甲—乙')

    def test_v9_post_audit_fixes(self):
        # 1) Standalone keyboard bracket in hold/press prompts is masked and restored cleanly
        masked, saved = text_ops.mask_protected('You can also hold [ to release the brakes')
        self.assertEqual(masked, 'You can also hold ⟦T0⟧ to release the brakes')
        self.assertEqual(text_ops.unmask_protected('您也可以按住 ⟦T0⟧ 键来缓解制动', saved), '您也可以按住 [ 键来缓解制动')

        # 2) Pass-1 hard rejection now catches full Light Locomotive, Reverser->换向器, release brake->松开/释放, cabless->司机室, BrandedFCA->品牌FCA
        for src, bad_zh in [
            ('Operate this Freightliner light locomotive move from Rugby.', '驾驶这台福莱特莱纳轻型机车，从拉格比出发。'),
            ('Insert the Reverser Handle.', '插入换向器手柄。'),
            ('Release the brakes before moving off.', '起步前请松开制动。'),
            ('Brakes were released too early.', '制动释放过早。'),
            ('Before moving off, release the wagon handbrake.', '起步前，请松开车辆手制动。'),
            ('23 cabless GP60B units', '23台无司机室的GP60B型机车'),
            ('BrandedFCAx24', '品牌FCAx24'),
            ('GBRF66_BrandedFCAx28', 'GBRF66_品牌FCAx28'),
        ]:
            self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons(src, bad_zh), f'missed: {src}')
        # Door release is NOT rejected by brake release rule
        self.assertNotIn('domain_mistranslation', text_ops.hard_rejection_reasons('Cab Door Release Left', '左侧驾驶室门解锁'))

        # 3) NBSP-padded em-dash and longer route descriptions are tightened
        self.assertEqual(
            text_ops.normalize_service_emdash(
                'Take a brief ride along Liberec - Stará Paka route and learn what is available for you to discover.',
                '沿利贝雷茨\u00a0—\u00a0斯塔拉帕卡线路短途行驶，探索可发现的内容',
            ),
            '沿利贝雷茨—斯塔拉帕卡线路短途行驶，探索可发现的内容',
        )

    def test_v12_editorial_context_diacritic_and_review_upgrades(self):
        # 1) Tutorial/scenario titles are NOT misclassified as vehicle cards or timetable
        for title in ('Class 750 Walkaround', 'CLASS 350/4 INTRODUCTION', 'Class 70 - Cold Start'):
            self.assertFalse(text_ops.is_vehicle_card(title), title)
            self.assertTrue(text_ops.is_tutorial_or_scenario_title(title), title)
            self.assertTrue(text_ops.is_high_risk_review_item(title), title)
            self.assertNotEqual(text_ops.infer_text_role(title, 'Route_Gameplay'), 'timetable', title)
        # Real vehicle cards stay vehicle cards
        self.assertTrue(text_ops.is_vehicle_card('Class 750 Najbrt'))
        self.assertTrue(text_ops.is_vehicle_card('Class 350/4 TPE 4 Car [Loaded]'))

        # 2) Diacritic-folded station consistency detection
        self.assertEqual(text_ops.fold_diacritics('Železný Brod'), 'Zelezny Brod')
        drift = text_ops.find_station_consistency_issues(
            {'s1': '从利贝雷茨开往铁布罗德的客运列车。'},
            {'s1': {'s': 'Drive this passenger service from Liberec to Zelezny Brod today.'}},
            {'Železný Brod': '热莱兹尼布罗德站'},
        )
        self.assertIn('s1', drift)
        self.assertIn('热莱兹尼布罗德站', drift['s1'][0])

        # 3) High-confidence domain & calque rejection rules
        for src, bad_zh in [
            ('Welcome to the Training Center.', '欢迎来到培训中心。'),
            ('Set the power handle to MAX BRAKE.', '将功率手柄置于最大制动位。'),
            ("Press the Deadman's Pedal.", '踩下死人踏板。'),
            ('Morning driver.', '早班司机。'),
            ('From dolní nádraží depart toward Liberec.', '从下站车站出发开往利贝雷茨。'),
            ('You will perform manipulations at the yard.', '你将在站场执行操纵操作。'),
            ('You will get to know some new and interesting things.', '您会发现一些新颖且有趣的知识。'),
            ('Zelezny Brod', '铁布罗德'),
            ('Vlecka c: V4324 kolej 3', 'V4324次列车 3 道'),
            ('Drive the included scenarios on this route.', '在该线路包含的情景中驾驶。'),
            ("You'll likely go on the slows to avoid delays.", '你可能需要限速运行以避免延误。'),
            ('Then... form 1 of 2, Sperrfahrt 99983.', '然后……第一组，共两组，封锁列车99983。'),
            ('I read back: form 1 of 2, Sperrfahrt 99983.', '司机：复诵：第1项指令（共2项），封锁列车99983。'),
            ('Move as close as possible to the other ICE.', '尽量尽可能靠近另一列ICE。'),
            ('Sander', '桑德'),
            ('{Adjustment} Bar', '{Adjustment} 酒吧'),
            ('Full Service', '全服务'),
            ('Full Service', '全功率'),
            ('Filling Impulse', '注水脉冲'),
            ('Lap', '空转'),
            ('Screen Heater', '屏幕加热器'),
            ('Power Controller', '功率控制器'),
            ('Saloon Lights', '沙龙照明'),
            ('Brake Overcharge', '制动过载'),
            ("Engineer's Seat", '工程师座椅'),
            ('0M23 Warrington Bank Quay to Warrington Bank Quay', '0M23 沃灵顿银行码头—沃灵顿银行码头'),
            ('industry Lead', '工业铅'),
            ('The isolation switch itself is located on the rear cab wall.', '隔离开关位于后驾驶室后壁上。'),
            ('A crew car will pick us up on Santa Fe Way.', '会有乘务车在圣菲铁路路接我们。'),
            ('ICE798 has broken down at km 297,4 just before Mühlbergtunnel.', 'ICE 798 次列车在 297.4 公里处、米特尔贝格隧道前发生故障。'),
        ]:
            self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons(src, bad_zh), f'missed: {src}')

        # 4) slot_notes context injection + risky scope covering lore/dialogue/tutorial titles/您
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            ns = load_colab_engine(work)
            s_title = 'Class 750 Walkaround'
            s_lore = 'Today we will inspect the exterior of the Class 750 locomotive before entering the cab.'
            s_dlg = 'Driver: Copy that, proceeding to the slow line now.'
            s_obj_nin = 'Press the AWS button to acknowledge.'
            sid_t, sid_l, sid_d, sid_o = [text_ops.text_sha16(x) for x in (s_title, s_lore, s_dlg, s_obj_nin)]
            strings = {
                sid_t: {'s': s_title, 'scopes': ['dlc'], 'paks': ['LiberecStaraPaka'], 'role': 'general', 'slot': 'Tut750', 'seq': 1},
                sid_l: {'s': s_lore, 'scopes': ['dlc'], 'paks': ['LiberecStaraPaka'], 'role': 'lore', 'slot': 'Tut750', 'seq': 2},
                sid_d: {'s': s_dlg, 'scopes': ['dlc'], 'paks': ['PrestonCrewe'], 'role': 'dialogue', 'slot': 'Scen1', 'seq': 1},
                sid_o: {'s': s_obj_nin, 'scopes': ['dlc'], 'paks': ['PrestonCrewe'], 'role': 'objective', 'slot': 'Scen1', 'seq': 2},
            }
            dlc_tables = {
                'Tut750': {'pak': 'LiberecStaraPaka', 'entries': [('k1', 1, 's', sid_t), ('k2', 2, 's', sid_l)]},
                'Scen1': {'pak': 'PrestonCrewe', 'entries': [('k3', 3, 's', sid_d), ('k4', 4, 's', sid_o)]},
            }
            ns['append_jsonl_tm'](ns['AI_TM_PATH'], [
                {'k': sid_t, 's': s_title, 'zh': '750型机车巡检', 'run': 'run-1'},
                {'k': sid_l, 's': s_lore, 'zh': '今天我们将检查750型机车外部。', 'run': 'run-1'},
                {'k': sid_d, 's': s_dlg, 'zh': '司机：收到，正在切入慢线。', 'run': 'run-1'},
                {'k': sid_o, 's': s_obj_nin, 'zh': '请您按下AWS按钮确认。', 'run': 'run-1'},
            ], force_sync=True)
            plan = ns['compute_work_plan'](strings, dlc_tables, {'mods': {}}, {}, {}, scope='dlc', reuse_drive_tm=True)
            self.assertIn(('LiberecStaraPaka', 'Tut750'), plan['slot_notes'])
            row_t, _ = ns['general_row'](plan, strings, sid_t, 0)
            self.assertIn('教学/场景标题', row_t['ctx'])
            self.assertIn('同模块语境:', row_t['ctx'])
            cands, _, _ = ns['select_ai_review_candidates'](plan, strings, scope='risky', skip_done=False)
            for expected_sid in (sid_t, sid_l, sid_d, sid_o):
                self.assertIn(expected_sid, cands)

    def test_v15_external_audit_and_legacy_zh_cleanup(self):
        # 1) New domain bad rules catch all confirmed external-audit AI & official_mem defects
        for src, bad_zh in [
            ('FEB', '前行制动'),
            ('NOV', '主风缸压力阀'),
            ('MAR', '标志灯'),
            ('SEP', '串并联'),
            ('AUG', '增强'),
            ('Service Application - 1B', '服务制动 - 1B'),
            ('Doncaster Carr Depot', '唐卡斯特卡车库'),
            ('Bright', '布莱顿'),
            ('Drive IC 1972 from Fulda to Kassel with coaches.', '驾驶 IC 1972 在教练陪同下从富尔达开往卡塞尔。'),
            ('Cut Bar', '切割杆'),
            ('Buckeye Coupler', 'Buckeye 耦合器'),
            ('Wait and check head code', '等待并检查车头代码'),
            ('AWS Override', 'AWS 超驰'),
            ('Alderley Edge', '奥尔德利奇'),
            ('Upperby TMD', '上村机车维修车库'),
            ('Willesden TMD', '威尔士登机车维修车库'),
            ('Door Release Handle', '车门缓解手柄'),
            ('Throttle', '节流阀'),
            ('Day Headlamp', '日用前照灯'),
            ('Riesa Rbf', '里萨 Rbf'),
            ('Tunstead SDGS', '坦斯特德 SDGS'),
            ('Toilet Compt Light', '厕所盥洗室灯'),
            ('Guard duties on stopping train', '站站停列车列车长职责'),
            ('Main reservoir pipe angle cock', '总风管风管折角塞门'),
            ('Shunt wagons at Wurzen', '在武尔岑调车车辆'),
        ]:
            self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons(src, bad_zh), f'missed: {src}')

        # Valid translations and legitimate climb-under (钻入车底) MUST NOT be rejected
        for src, good_zh in [
            ('FEB', '2月'),
            ('Look below the buffers and climb under to inspect the coupling.', '查看缓冲器下方并钻入车底检查车钩。'),
            ('Service Application - 1B', '常用制动 - 1B'),
            ('Door Release Handle', '车门解锁手柄'),
            ('Throttle', '牵引手柄'),
        ]:
            self.assertNotIn('domain_mistranslation', text_ops.hard_rejection_reasons(src, good_zh), f'false pos: {src}')

        # 2) NBSP and timetable ' -> ' arrow normalization
        self.assertEqual(
            text_ops.normalize_zh_punctuation('1H01 Crewe -> Manchester', '1H01 克鲁 -> 曼彻斯特\u00a0站'),
            '1H01 克鲁—曼彻斯特 站',
        )

        # 3) Legacy Dovetail official ZH passthrough sanitizer (BR204 / PaddingtonReading / WestSomerset)
        self.assertEqual(text_ops.sanitize_legacy_zh('BR 204 + 哈比斯卡车 x10 载货', 'MSBBR204'), 'BR 204 + Habbiins 侧移门棚车 x10 载货')
        self.assertEqual(text_ops.sanitize_legacy_zh('BR 204 + 希姆斯货车 x5 载货', 'MSBBR204'), 'BR 204 + Shimmns 卷钢平车 x5 载货')
        self.assertEqual(text_ops.sanitize_legacy_zh('BR 204 + 油船 x5 载货', 'MSBBR204'), 'BR 204 + 罐车 x5 载货')
        self.assertEqual(text_ops.sanitize_legacy_zh('BR 204 + 马车 x3 空车', 'MSBBR204'), 'BR 204 + 车厢 x3 空车')
        self.assertEqual(text_ops.sanitize_legacy_zh('刹车钥匙', 'MSBBR204'), '制动钥匙')
        self.assertEqual(text_ops.sanitize_legacy_zh('使用', 'MSBBR204'), '施加')
        self.assertEqual(text_ops.sanitize_legacy_zh('使用 DB BR 204机车进行调车。', 'MSBBR204'), '使用 DB BR 204机车进行调车。')
        self.assertEqual(text_ops.sanitize_legacy_zh('0A40：老橡树公地车站—雷丁火车维护站', 'TSW2PaddingtonReading'), '0A40：老橡树公地车辆段—雷丁机务检修段')
        self.assertEqual(text_ops.sanitize_legacy_zh('从右方驶离', 'TSW2PaddingtonReading'), '右侧探出车窗视角')
        self.assertEqual(text_ops.sanitize_legacy_zh('更换目的地', 'TSW2PaddingtonReading'), '换端')
        self.assertEqual(text_ops.sanitize_legacy_zh('西萨默赛特铁路线：将机车迂回到另一端，尽在在体验。', 'TSW2WestSomersetRailway'), '西萨默塞特铁路线：将机车绕行换挂到另一端，尽在体验。')
        self.assertEqual(text_ops.sanitize_legacy_zh('将司机制动设置为“Service 30%”的位置。', 'TSW2WestSomersetRailway'), '将司机制动设置为“常用制动 30%”的位置。')
        self.assertEqual(text_ops.sanitize_legacy_zh('运输服务{Service}', 'TSW2WestSomersetRailway'), '常用制动 {Service}')
        self.assertEqual(text_ops.sanitize_legacy_zh('准备运输服务。', 'TSW2WestSomersetRailway'), '准备运输服务。')
        self.assertEqual(text_ops.sanitize_legacy_zh('查看缓冲器下方并钻入车底。', 'LiberecStaraPaka'), '查看缓冲器下方并钻入车底。')

        # 4) pack_outputs applies sanitize_legacy_zh to sid=None passthrough entries
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = load_colab_engine(root)
            slot = 'TS2Prototype/Plugins/DLC/MSBBR204/Content/Localization/DB_BR204/zh/DB_BR204.locres'
            dlc_tables = {
                slot: {
                    'pak': 'MSBBR204',
                    'entries': [
                        ['NS/K1', 12345, 'BR 204 + 哈比斯卡车 x10 载货', None],
                        ['NS/K2', 12346, '跑步', None],
                    ],
                }
            }
            built = ns['pack_outputs'](
                {}, dlc_tables, {'core_path': 'CSXHeavyHaul.locres', 'stock_core': [], 'mods': {}}, {}, {},
                bundle_mode='dlc', scope='dlc', allow_partial=False, repak_bin=REPAK,
            )
            unp = root / 'unp'
            subprocess.run([str(REPAK), 'unpack', str(built[0]), '-o', str(unp), '-q'], check=True)
            res = locres.read(unp / slot)
            self.assertEqual(res['NS/K1'][1], 'BR 204 + Habbiins 侧移门棚车 x10 载货')
            self.assertEqual(res['NS/K2'][1], '运行')

            # 5) USE_GERMAN_REF='auto' passes DE ref for tutorial titles, editorial prose, and CZ/DE-AT non-timetable
            ns['USE_GERMAN_REF'] = 'auto'
            self.assertEqual(
                ns['_reference']({'s': 'Class 750 Walkaround', 'de': 'Class-750-Rundgang', 'paks': ['LiberecStaraPaka'], 'role': 'timetable'}),
                'Class-750-Rundgang',
            )
            self.assertEqual(
                ns['_reference']({'s': 'Drive this freight service and perform manipulations all the way to Liberec.', 'de': 'Fahren Sie diesen Güterzug und führen Sie unterwegs Rangierarbeiten bis nach Liberec durch.', 'paks': ['LiberecStaraPaka'], 'role': 'objective'}),
                'Fahren Sie diesen Güterzug und führen Sie unterwegs Rangierarbeiten bis nach Liberec durch.',
            )

    def test_v16_stutter_fix_p0_p1_and_timetable_connectors(self):
        # 1) v15 regression fix: no 牵引手柄手柄 stutter
        self.assertEqual(text_ops.sanitize_legacy_zh('将节流阀手柄推至档位 1', 'TSW2PaddingtonReading'), '将牵引手柄推至档位 1')
        self.assertEqual(text_ops.sanitize_legacy_zh('牵引手柄手柄', 'TSW2PaddingtonReading'), '牵引手柄')
        self.assertEqual(text_ops.sanitize_legacy_zh('节流阀', 'TSW2PaddingtonReading'), '牵引手柄')

        # 2) Confirmed P0/P1 deterministic fixes + safe boundary preservation
        self.assertEqual(text_ops.sanitize_legacy_zh('接线盒', 'Liberec_StaraPaka'), '道岔')
        self.assertEqual(text_ops.sanitize_legacy_zh('服务 {%}', 'AABS_Class70'), '常用制动 {%}')
        # Service {Service} is polysemous (timetable service vs brake notch) and must NOT be globally forced
        self.assertEqual(text_ops.sanitize_legacy_zh('服务 {Service}', 'JT_BR_Class47'), '服务 {Service}')
        self.assertEqual(text_ops.sanitize_legacy_zh('威尔士登机车维修车库', 'TSW2PaddingtonReading'), '威尔斯登机务检修段')
        self.assertEqual(text_ops.sanitize_legacy_zh('10.节点 2', 'GWRHST'), '10.档位 2')
        self.assertEqual(text_ops.sanitize_legacy_zh('23.节点 5', 'GWRHST'), '23.档位 5')
        self.assertEqual(text_ops.sanitize_legacy_zh('动力阀', 'TSW2PaddingtonReading'), '牵引手柄')
        self.assertEqual(text_ops.sanitize_legacy_zh('已使用动力阀', 'TSW2PaddingtonReading'), '已施加牵引')
        self.assertEqual(text_ops.sanitize_legacy_zh('将动力阀调至 3 档。', 'TSW2PaddingtonReading'), '将牵引手柄调至 3 档。')
        self.assertEqual(text_ops.sanitize_legacy_zh('DB BR 204 工程师', 'MSBBR204'), 'DB BR 204 司机')
        self.assertEqual(text_ops.sanitize_legacy_zh('坐在后方车厢的工程师座位上', 'TSW2PaddingtonReading'), '坐在后方车厢的司机座椅上')
        self.assertEqual(text_ops.sanitize_legacy_zh('纽纳顿土木工程师', 'CreweManchester'), '纽纳顿土木工程师')
        self.assertEqual(text_ops.sanitize_legacy_zh('TPWS 断流', 'GWRHST'), 'TPWS 隔离')
        self.assertEqual(text_ops.sanitize_legacy_zh('接地继电器断流开关', 'GWRHST'), '接地继电器切除开关')
        self.assertEqual(text_ops.sanitize_legacy_zh('ATP 转轨', 'GWRHST'), 'ATP 调车')
        self.assertEqual(text_ops.sanitize_legacy_zh('转轨', 'GWRHST'), '调车')
        self.assertEqual(text_ops.sanitize_legacy_zh('UIC 耦合器配置变更', 'GWRHST'), 'UIC 车钩配置变更')
        self.assertEqual(text_ops.sanitize_legacy_zh('切杆', 'CJP_BNSF_Autorack'), '提钩杆')
        self.assertEqual(text_ops.sanitize_legacy_zh('威利顿机车站迂回', 'TSW2WestSomersetRailway'), '威利顿机车换挂')
        self.assertEqual(text_ops.sanitize_legacy_zh('设定为“运输服务 30%”', 'TSW2WestSomersetRailway'), '设定为“常用制动 30%”')
        self.assertEqual(text_ops.sanitize_legacy_zh('设定为”运输服务 30%"', 'TSW2WestSomersetRailway'), '设定为“常用制动 30%”')
        self.assertEqual(text_ops.sanitize_legacy_zh('返程前需要加注燃料,', 'TSW2PaddingtonReading'), '返程前需要加注燃料，')
        self.assertEqual(text_ops.sanitize_legacy_zh('入口 - 北行', 'TSW2PaddingtonReading'), '地图边界 - 北行')

        # 3) P4 timetable connector normalization + trailing tab/multi-space cleanup + false-positive guards
        self.assertEqual(text_ops.sanitize_legacy_zh('1P23 伦敦帕丁顿 — 雷丁', 'TSW2PaddingtonReading'), '1P23 伦敦帕丁顿—雷丁')
        self.assertEqual(text_ops.sanitize_legacy_zh('1P23 从伦敦帕丁顿至雷丁\t', 'TSW2PaddingtonReading'), '1P23 伦敦帕丁顿—雷丁')
        self.assertEqual(text_ops.sanitize_legacy_zh('2C44 曼彻斯特皮卡迪利到克鲁   ', 'CreweManchester'), '2C44 曼彻斯特皮卡迪利—克鲁')
        self.assertEqual(text_ops.sanitize_legacy_zh('S1 慕尼黑东站 - 奥格斯堡主站', 'MunichAugsburg'), 'S1 慕尼黑东站—奥格斯堡主站')
        # Preserve trailing single space (for existing padding conventions), date ranges, brake modes, and prose
        self.assertEqual(text_ops.sanitize_legacy_zh('1P23 帕丁顿—雷丁 ', 'TSW2PaddingtonReading'), '1P23 帕丁顿—雷丁 ')
        self.assertEqual(text_ops.sanitize_legacy_zh('3S01 RHTT 十月至十二月', 'CreweManchester'), '3S01 RHTT 十月至十二月')
        self.assertEqual(text_ops.sanitize_legacy_zh('BSE O - 缓解', 'Liberec_StaraPaka'), 'BSE O - 缓解')
        self.assertEqual(text_ops.sanitize_legacy_zh('1P23 列车到达雷丁后换端。', 'TSW2PaddingtonReading'), '1P23 列车到达雷丁后换端。')
        # Route title connector normalization + Thames Valley / Bakerloo / ECML DR fixes (with prose guard)
        self.assertEqual(text_ops.sanitize_legacy_zh('西海岸干线：克鲁至米尔顿凯恩斯', 'WCMLTrentValley'), '西海岸干线：克鲁—米尔顿凯恩斯')
        self.assertEqual(text_ops.sanitize_legacy_zh('左莱茵河线：美因茨 - 科布伦茨', 'LeftRhine'), '左莱茵河线：美因茨—科布伦茨')
        self.assertEqual(text_ops.sanitize_legacy_zh('欢迎来到泰晤士支线', 'IT_ThamesBranches_Gameplay'), '欢迎来到泰晤士河谷支线')
        self.assertEqual(text_ops.sanitize_legacy_zh('伦敦地铁 - 贝克街线', 'SHG_CL-I_Gameplay'), '伦敦地铁 - 贝克卢线')
        self.assertEqual(text_ops.sanitize_legacy_zh('ECML DR Class 47', 'LE_BR_Class47'), '东海岸干线 DR Class 47 机车')
        self.assertEqual(text_ops.sanitize_legacy_zh('驾驶这趟客运列车从普雷斯顿至卡莱尔。', 'WCMLPresCar'), '驾驶这趟客运列车从普雷斯顿至卡莱尔。')

        # 4) Domain bad rules guard regressions
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('Junction', '接线盒'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('Service {%}', '服务 {%}'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('Willesden TMD', '威尔斯登机车维修车库'))
        self.assertIn('domain_mistranslation', text_ops.hard_rejection_reasons('Throttle Handle', '牵引手柄手柄'))
