"""Regression tests for systemic V9.3+ workflow fixes (zero whack-a-mole hardcoding)."""
from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import import_official_audit
from archive_legacy import reference_pass
from tools import text_ops


class TestWorkflowP1Fixes(unittest.TestCase):
    def test_single_pass_longest_match_no_tautology(self):
        self.assertEqual(text_ops.sanitize_legacy_zh('车门超驰控制'), '车门超控')
        self.assertEqual(text_ops.sanitize_legacy_zh('车门超控控制'), '车门超控')
        self.assertEqual(text_ops.sanitize_legacy_zh('车门超驰'), '车门超控')
        self.assertEqual(text_ops.sanitize_legacy_zh('车门超控'), '车门超控')
        # Verify compiled single-pass engine never cascades
        rx, mp = text_ops._compile_longest_match_sub((('A', 'AB'), ('AB', 'C')))
        self.assertEqual(rx.sub(lambda m: mp[m.group(0)], 'AB A'), 'C AB')

    def test_hard_p1_coupling(self):
        en = "You've stopped short of the couple range. Release the brakes and apply power to move closer."
        bad_variants = [
            '你停车位置距离车钩连接范围太近。请缓解制动并施加牵引力，使车辆靠近。',
            '你停车位置距离车钩过近。缓解制动并施加牵引，以便靠近。',
            '你已在连挂范围内停车，请向前靠近。',
        ]
        for bad in bad_variants:
            self.assertIn('p1_coupling_reversed', text_ops.check_hard_p1_issues(en, bad))
            self.assertTrue(text_ops.hard_rejection_reasons(en, bad))
        good = '你停车位置未进入连挂范围。缓解制动并施加牵引，向前靠近。'
        self.assertEqual(text_ops.check_hard_p1_issues(en, good), [])
        self.assertEqual(text_ops.hard_rejection_reasons(en, good), [])

    def test_hard_p1_circuit_breaker(self):
        en1 = 'The Main Circuit Breaker has opened. Try closing the Main Circuit Breaker again.'
        bad1 = '主电路断路器打开了。试试重新关掉主电路断路器。'
        good1 = '主电路断路器已断开。请尝试重新合上主电路断路器。'
        self.assertIn('p1_circuit_breaker_close', text_ops.check_hard_p1_issues(en1, bad1))
        self.assertTrue(text_ops.hard_rejection_reasons(en1, bad1))
        self.assertEqual(text_ops.check_hard_p1_issues(en1, good1), [])

        en2 = 'Open and then close the Main Circuit Breaker'
        bad2 = '打开然后再关闭主电路断路器'
        good2 = '先断开再合上主电路断路器'
        self.assertIn('p1_circuit_breaker_close', text_ops.check_hard_p1_issues(en2, bad2))
        self.assertEqual(text_ops.check_hard_p1_issues(en2, good2), [])

        en3 = 'When the circuit breaker is open, close the LZB/PZB isolation cock to release emergency braking.'
        bad3 = '当电路断电器开启时，关闭 LZB/PZB 列车保护系统断流阀以缓解紧急制动。'
        good3 = '当电路断路器断开时，关闭 LZB/PZB 列车保护系统断流阀以缓解紧急制动。'
        self.assertIn('p1_circuit_breaker_open', text_ops.check_hard_p1_issues(en3, bad3))
        self.assertEqual(text_ops.check_hard_p1_issues(en3, good3), [])

    def test_hard_p1_direction_placeholder_and_headcode(self):
        self.assertIn(
            'p1_direction_reversed',
            text_ops.check_hard_p1_issues('Open/Close Passenger Doors Right', '打开/关闭左侧乘客门'),
        )
        self.assertEqual(
            text_ops.check_hard_p1_issues('Open/Close Passenger Doors Right', '打开/关闭右侧乘客门'),
            [],
        )
        self.assertIn(
            'p1_direction_reversed',
            text_ops.check_hard_p1_issues(
                'Press left arrow key to change the camera view to center the MTD panel',
                '按下右方向键将摄像机视角更改为 MTD 视角',
            ),
        )
        self.assertEqual(
            text_ops.check_hard_p1_issues(
                'Press left arrow key to change the camera view to center the MTD panel',
                '按下左方向键将摄像机视角更改为 MTD 视角',
            ),
            [],
        )
        self.assertIn('p1_token_mismatch', text_ops.check_hard_p1_issues('{Step}', '{踏板}'))
        self.assertEqual(text_ops.check_hard_p1_issues('{Step}', '{Step}'), [])
        self.assertIn(
            'p1_headcode_drift',
            text_ops.check_hard_p1_issues('204-10 Elephant & Castle to Harrow & Wealdstone', '240-10 象堡—哈罗与威尔德斯通'),
        )
        self.assertEqual(
            text_ops.check_hard_p1_issues('204-10 Elephant & Castle to Harrow & Wealdstone', '204-10 象堡—哈罗与威尔德斯通'),
            [],
        )

    def test_station_consistency_covers_short_and_service_titles(self):
        strings = {'s1': {'s': '6F36 Brindle Heath to Runcorn'}}
        resolved = {'s1': '6F36 布林德尔希思—兰开斯特'}
        issues = text_ops.find_station_consistency_issues(resolved, strings, {'Runcorn': '朗科恩'})
        self.assertIn('s1', issues)

    def test_generic_table_term_consistency_catches_any_button_split(self):
        # 1) Service Retention split (without hardcoding 'Service Retention')
        rows1 = [
            ('/K1', 'Press the Service Retention button', '按下保持制动按钮'),
            ('/K2', 'Press the Service Retention Cancel button', '按下保持运行取消键'),
        ]
        warns1 = text_ops.check_table_term_consistency('MarseilleAvignon_Route_Gameplay.locres', rows1)
        self.assertTrue(any('Service Retention' in w['issues'] for w in warns1))

        # 2) Unseen arbitrary control button split (proves generic mechanism)
        rows2 = [
            ('/K3', 'Press the Pantograph Lock button', '按下受电弓锁定按钮'),
            ('/K4', 'Press the Pantograph Lock Cancel button', '按下集电弓闭锁取消键'),
        ]
        warns2 = text_ops.check_table_term_consistency('AnyFutureDLC.locres', rows2)
        self.assertTrue(any('Pantograph Lock' in w['issues'] for w in warns2))

        # 3) Consistent translations produce zero warnings
        rows3 = [
            ('/K5', 'Press the Service Retention button', '按下保持运行按钮'),
            ('/K6', 'Press the Service Retention Cancel button', '按下保持运行取消键'),
        ]
        self.assertEqual(text_ops.check_table_term_consistency('Clean.locres', rows3), [])

    def test_import_official_audit_placeholder_and_objective_channel(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            zpath = tmp_dir / 'audit.zip'
            fixes_path = tmp_dir / 'official_fixes.json'
            ret_out = tmp_dir / 'audit_retranslate_clean.json'

            with zipfile.ZipFile(zpath, 'w') as zf:
                zf.writestr('00_dlc_scorecard.csv', 'dlc_pak,recommend_action\nLFR_DB_BR103,keep\nNRM_DB_BR422,keep\n')
                zf.writestr(
                    '02_retranslate_keys.json',
                    json.dumps({
                        'LFR_DB_BR103': [
                            {
                                'slot': 'TS2Prototype/Plugins/DLC/LFR_DB_BR103/Content/Localization/LFR_DB_BR103/LFR_DB_BR103.locres',
                                'loc_key': '/41D12A464C187A1CCDE23191B1E000C2',
                                'en': '{Step}',
                                'zh': '{踏板}',
                                'reason': 'placeholder broken',
                                'stage': 'v21',
                            },
                            {
                                'slot': 'TS2Prototype/Plugins/DLC/LFR_DB_BR103/Content/Localization/LFR_DB_BR103/LFR_DB_BR103.locres',
                                'loc_key': '/EMPTY_PH',
                                'en': '{Format}',
                                'zh': '',
                                'reason': 'missing_zh',
                                'stage': 'rule',
                            },
                        ],
                    }, ensure_ascii=False),
                )
                buf = io.StringIO()
                w = csv.DictWriter(buf, fieldnames=['dlc_pak', 'slot', 'loc_key', 'verdict', 'find', 'replace', 'en', 'zh'])
                w.writeheader()
                w.writerow({
                    'dlc_pak': 'NRM_DB_BR422',
                    'slot': 'TS2Prototype/Plugins/DLC/NRM_DB_BR422/Content/Localization/NRM_DB_BR422/NRM_DB_BR422.locres',
                    'loc_key': '/FD2D07DD4FD11F37807CECB2059B7A3B',
                    'verdict': 'batch_replace',
                    'find': '左侧',
                    'replace': '右侧',
                    'en': 'Open/Close Passenger Doors Right',
                    'zh': '打开/关闭左侧乘客门',
                })
                zf.writestr('03_full_audit_detail.csv', buf.getvalue())

            stats = import_official_audit.import_audit_zip(zpath, fixes_path=fixes_path, retranslate_out=ret_out)
            self.assertEqual(stats['skipped_placeholder'], 1)
            self.assertEqual(stats['objective_fix_keys'], 2)
            saved = json.loads(fixes_path.read_text(encoding='utf-8'))
            by_src = {g['source']: g['translation'] for g in saved}
            self.assertEqual(by_src['{Step}'], '{Step}')
            self.assertEqual(by_src['Open/Close Passenger Doors Right'], '打开/关闭右侧乘客门')

    def test_token_printf_no_percent_false_positive(self):
        en = 'This train accelerates 30% faster than the older model.'
        zh = '这列火车比旧型号加速快 30%。'
        self.assertEqual(text_ops.TOKEN.findall(en), [])
        self.assertEqual(text_ops.check_hard_p1_issues(en, zh), [])
        # Real printf specifiers must still be captured and enforced
        self.assertEqual(text_ops.TOKEN.findall('Speed: %d km/h (%.1f mph)'), ['%d', '%.1f'])
        self.assertIn('p1_token_mismatch', text_ops.check_hard_p1_issues('Speed: %d km/h', '速度：公里/小时'))

    def test_stopped_short_negated_coupling_not_false_positive(self):
        en = "You've stopped short of the couple range. Release the brakes and apply power to move closer."
        for good in (
            '你目前还不在连挂距离内。请缓解制动并施加牵引以向前靠近。',
            '你尚未在连挂距离内，请向前移动。',
            '你没有已在连挂范围内，请向前靠近。',
        ):
            self.assertEqual(text_ops.check_hard_p1_issues(en, good), [])
        self.assertIn(
            'p1_coupling_reversed',
            text_ops.check_hard_p1_issues(en, '你已在连挂范围内，请向前移动。'),
        )

    def test_review_regression_reasons_polarity_negation_numbers_units(self):
        polarity_cases = [
            ('release_apply', 'Release the brakes', '缓解制动', '施加制动'),
            ('forward_reverse', 'Set Reverser to Forward', '将反向器设为前进', '将反向器设为后退'),
            ('raise_lower', 'Raise the pantograph', '升起受电弓', '降下受电弓'),
            ('open_close', 'Close the main circuit breaker', '合上主电路断路器', '断开主电路断路器'),
            ('left_right', 'Open the left passenger doors', '打开左侧车门', '打开右侧车门'),
            ('increase_decrease', 'Increase throttle to notch 3', '增加牵引至 3 档', '减小牵引至 3 档'),
            ('activate_deactivate', 'Activate the master key', '开启主钥匙', '关闭主钥匙'),
            ('isolate_unisolate', 'Isolate the brake cylinder', '隔离制动缸', '解除隔离制动缸'),
            ('couple_uncouple', 'Couple to the freight consist', '与货运编组连挂', '与货运编组解挂'),
        ]
        for label, src, old_zh, bad_zh in polarity_cases:
            reasons = text_ops.review_regression_reasons(src, old_zh, bad_zh)
            self.assertIn(f'polarity_flipped:{label}', reasons)

        # Legitimate fix when old_zh had wrong polarity must be allowed
        self.assertEqual(
            text_ops.review_regression_reasons('Release the brakes', '施加制动', '缓解制动'),
            [],
        )

        # Negation drop & hallucination
        self.assertIn(
            'negation_dropped',
            text_ops.review_regression_reasons('Do not exceed 40 mph', '切勿超过 40 英里/小时', '请超过 40 英里/小时'),
        )
        self.assertIn(
            'negation_hallucinated',
            text_ops.review_regression_reasons('Apply full service brake', '施加常用全制动', '切勿施加常用全制动'),
        )

        # Number & unit regressions
        self.assertIn(
            'number_regressed',
            text_ops.review_regression_reasons(
                'Proceed to Platform 3 at 40 mph',
                '以 40 英里/小时驶向 3 号站台',
                '以 50 英里/小时驶向 3 号站台',
            ),
        )
        self.assertIn(
            'unit_regressed:mph_vs_kmh',
            text_ops.review_regression_reasons(
                'Speed limit is 60 mph',
                '限速为 60 英里/小时',
                '限速为 60 公里/小时',
            ),
        )

    def test_official_fixes_manifest_passes_p1_gate_and_rejects_bad_entry(self):
        from tools import locres
        from tools import official_sources

        # 1) resolve_fixes must reject any entry failing check_hard_p1_issues
        with tempfile.TemporaryDirectory() as tmp:
            bad_manifest = Path(tmp) / 'bad_fixes.json'
            src = 'Close the Main Circuit Breaker'
            bad_manifest.write_text(
                json.dumps([{
                    'pak': 'TestDLC',
                    'slot': 'Test/zh/Test.locres',
                    'native_hash': locres.native_hash(src),
                    'source': src,
                    'previous': '关闭主电路断路器',
                    'translation': '关闭主电路断路器',
                    'reason': 'bad',
                    'keys': ['/K1'],
                }], ensure_ascii=False),
                encoding='utf-8',
            )
            with self.assertRaises(ValueError):
                official_sources.resolve_fixes(bad_manifest, {}, {}, ('en', 'en-GB', 'en-US', 'zh-Hans', 'zh-CN', 'zh'))

        # 2) Real official_fixes.json in repo must have zero hard-P1 violations
        manifest_path = Path(__file__).resolve().parents[1] / 'data/official_fixes.json'
        if manifest_path.exists():
            entries = json.loads(manifest_path.read_text(encoding='utf-8'))
            failures = []
            for idx, group in enumerate(entries):
                bad = text_ops.check_hard_p1_issues(group['source'], group['translation'])
                if bad:
                    failures.append((idx, group['pak'], bad, group['source'], group['translation']))
            self.assertEqual(failures, [], f'official_fixes.json contains hard-P1 violations: {failures[:5]}')

    def test_module3_pak_cleaning_title_match_and_wiki_lookup_fallback(self):
        from archive_legacy import reference_pass

        self.assertEqual(reference_pass._clean_pak_query('DLG_DB_BR146-2'), 'DB BR 146')
        self.assertEqual(reference_pass._clean_pak_query('SHB_DB_BR423'), 'DB BR 423')
        self.assertEqual(reference_pass._clean_pak_query('Mittenwaldbahn_Route_Gameplay'), 'Mittenwaldbahn')
        self.assertTrue(reference_pass._is_generic_facility_phrase('North Siding'))
        self.assertFalse(reference_pass._is_generic_facility_phrase('Bletchley Yard'))

        # Strict title overlap: reject unrelated main-line or wrong locomotive class
        self.assertFalse(reference_pass._title_matches_term('Runcorn', 'West Coast Main Line'))
        self.assertFalse(reference_pass._title_matches_term('DB BR 146', 'DB Class 185'))
        self.assertTrue(reference_pass._title_matches_term('DB BR 146', 'DB-Baureihe 146'))
        self.assertTrue(reference_pass._title_matches_term('DB BR 146', 'DB Class 146'))

        # Mocked Wikipedia: de.wiki returns disambiguation / missing, en.wiki direct title returns real railway summary
        class _FakeResp:
            def __init__(self, data):
                self._data = data
            def raise_for_status(self):
                return None
            def json(self):
                return self._data

        def _fake_get(url, params=None, headers=None, timeout=None, allow_redirects=False):
            params = params or {}
            if 'de.wikipedia.org' in url:
                if 'titles' in params:
                    return _FakeResp({'query': {'pages': {'-1': {'missing': ''}}}})
                return _FakeResp({'query': {'search': [{'pageid': 11, 'title': 'Mittenwaldbahn (Begriffsklärung)', 'snippet': 'Mittenwaldbahn steht für Eisenbahn'}]}})
            if 'en.wikipedia.org' in url and 'titles' in params:
                return _FakeResp({
                    'query': {
                        'pages': {
                            '99': {
                                'title': 'Mittenwald Railway',
                                'extract': 'The Mittenwald Railway is an electrified railway line linking Innsbruck in Austria with Garmisch-Partenkirchen in Germany.',
                            }
                        }
                    }
                })
            return _FakeResp({'query': {'search': []}})

        info = reference_pass._wiki_lookup_local('Mittenwald Railway', 'de_at', _fake_get)
        self.assertEqual(info['lang'], 'en')
        self.assertIn('electrified railway line', info['summary'])

    def test_module3_dossier_v2_cache_hygiene_and_ai_plan_verify(self):
        from archive_legacy import reference_pass

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            # 1) Legacy v1 cache (no schema_version) must have dirty wiki_notes evicted when offline
            (cache_dir / 'DresdenLeipzig.json').write_text(
                json.dumps({
                    'pak': 'DresdenLeipzig',
                    'region': 'de_at',
                    'stations': {'Dresden Hbf': '德累斯顿中央车站'},
                    'terms': {'PZB': 'PZB'},
                    'wiki_notes': {
                        'DirtyTerm': {'lang': 'de', 'title': 'Wrong Line', 'summary': 'Some wrong railway article'},
                    },
                }, ensure_ascii=False),
                encoding='utf-8',
            )
            offline_dos = reference_pass.build_pak_dossier(
                'DresdenLeipzig', 'de_at', ['Proceed to Dresden Hbf'],
                cache_dir=cache_dir, online=False, save_cache=False,
            )
            self.assertEqual(offline_dos['wiki_notes'], {})
            self.assertEqual(offline_dos['route_brief'], '')
            self.assertIn('Dresden Hbf', offline_dos['stations'])

            # 2) Online build with AI planner & verifier: persists schema_version=2, keeps only usable=True, sets route_brief
            class _FakeResp:
                def __init__(self, data):
                    self._data = data
                def raise_for_status(self):
                    return None
                def json(self):
                    return self._data

            def _fake_get(url, params=None, headers=None, timeout=None, allow_redirects=False):
                params = params or {}
                title_q = params.get('titles', '')
                if title_q == 'Leipzig–Dresden railway':
                    return _FakeResp({'query': {'pages': {'101': {'title': 'Leipzig–Dresden railway', 'extract': 'The Leipzig–Dresden railway is a 15 kV AC electrified railway line operated by Deutsche Bahn.'}}}})
                if title_q == 'BadTerm':
                    return _FakeResp({'query': {'pages': {'102': {'title': 'BadTerm', 'extract': 'BadTerm is a railway museum in another country.'}}}})
                return _FakeResp({'query': {'pages': {'-1': {'missing': ''}}, 'search': []}})

            def _plan_fn(pak_n, reg_n, pak_q, sta_list, raw_cands, samples):
                return {'route_queries': ['Leipzig–Dresden railway'], 'rolling_stock_queries': [], 'term_queries': ['BadTerm']}

            def _verify_fn(pak_n, reg_n, sta_list, fetched):
                return {
                    'route_brief': '线路：莱比锡—德累斯顿铁路（Leipzig–Dresden railway），DB 运营，15 kV 交流接触网，PZB/LZB 信号。',
                    'verified_notes': {
                        'Leipzig–Dresden railway': {'usable': True, 'summary': '德国莱比锡—德累斯顿干线铁路'},
                        'BadTerm': {'usable': False, 'summary': ''},
                    },
                }

            online_dos = reference_pass.build_pak_dossier(
                'DresdenLeipzig', 'de_at', ['Welcome to Leipzig–Dresden railway'],
                cache_dir=cache_dir, online=True, save_cache=True,
                get=_fake_get, llm_plan_fn=_plan_fn, llm_verify_fn=_verify_fn,
            )
            self.assertEqual(online_dos['schema_version'], 2)
            self.assertIn('15 kV', online_dos['route_brief'])
            self.assertIn('Leipzig–Dresden railway', online_dos['wiki_notes'])
            self.assertNotIn('BadTerm', online_dos['wiki_notes'])

            # System prompt always includes route_brief; wiki_context only includes batch-matched terms
            sys_blk = reference_pass.format_pak_dossier_prompt(online_dos, include_wiki=False)
            self.assertIn('本包线路与车型背景', sys_blk)
            self.assertIn('15 kV', sys_blk)
            self.assertEqual(reference_pass.format_pak_wiki_context(online_dos, batch_sources=['Release the brakes']), '')
            self.assertIn('莱比锡', reference_pass.format_pak_wiki_context(online_dos, batch_sources=['Welcome to Leipzig–Dresden railway']))

    def test_stage1_station_confidence_and_wiki_hints(self):
        from archive_legacy import reference_pass

        # Locked dict always high
        self.assertEqual(text_ops.assess_station_confidence('Runcorn', '朗科恩', in_locked_dict=True), ('high', []))
        # Clean wiki-verified station -> high
        self.assertEqual(
            text_ops.assess_station_confidence('Runcorn', '朗科恩', verified_by_wiki=True, wiki_checked=True),
            ('high', []),
        )
        # Unverified non-station facility -> low
        conf_fac, reasons_fac = text_ops.assess_station_confidence(
            'North Reversing Siding', '北折返侧线', verified_by_wiki=False, wiki_checked=True,
        )
        self.assertEqual(conf_fac, 'low')
        self.assertIn('facility_not_station', reasons_fac)
        self.assertIn('wiki_unverified', reasons_fac)
        # Leftover Latin or severe length mismatch -> low
        conf_lat, reasons_lat = text_ops.assess_station_confidence('Runcorn', 'Runcorn站')
        self.assertEqual(conf_lat, 'low')
        self.assertIn('leftover_latin', reasons_lat)
        conf_len, reasons_len = text_ops.assess_station_confidence('Runcorn', '兰开斯特大中央总站')
        self.assertEqual(conf_len, 'low')
        self.assertIn('length_mismatch', reasons_len)

        # Station wiki lookup + cache persistence
        class _FakeResp:
            def __init__(self, data):
                self._data = data
            def raise_for_status(self):
                return None
            def json(self):
                return self._data

        calls = []
        def _fake_get(url, params=None, headers=None, timeout=None, allow_redirects=False):
            params = params or {}
            calls.append(params.get('titles') or params.get('srsearch'))
            if params.get('titles') == 'Runcorn railway station':
                return _FakeResp({
                    'query': {
                        'pages': {
                            '501': {
                                'title': 'Runcorn railway station',
                                'extract': 'Runcorn railway station serves the town of Runcorn in Cheshire, England, on the West Coast Main Line.',
                            }
                        }
                    }
                })
            return _FakeResp({'query': {'pages': {'-1': {'missing': ''}}, 'search': []}})

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / 'station_wiki_cache.json'
            hints = reference_pass.lookup_station_wiki_hints(
                [('uk', 'Runcorn')], cache_path=cache_path, online=True, limit=5, get=_fake_get,
            )
            self.assertIn(('uk', 'Runcorn'), hints)
            self.assertIn('Cheshire', hints[('uk', 'Runcorn')]['summary'])
            self.assertTrue(cache_path.is_file())
            # Offline second read hits cache without network calls
            prev_calls = len(calls)
            hints2 = reference_pass.lookup_station_wiki_hints(
                [('uk', 'Runcorn')], cache_path=cache_path, online=False, get=_fake_get,
            )
            self.assertEqual(len(calls), prev_calls)
            self.assertIn(('uk', 'Runcorn'), hints2)

    def test_design_review_regression_fixes(self):
        # 1. Unified coupling distance rule passes BOTH hard_rejection_reasons and check_hard_p1_issues
        src_couple = "You've stopped short of coupling distance"
        zh_couple = "你目前还不在连挂距离内"
        self.assertEqual(text_ops.hard_rejection_reasons(src_couple, zh_couple, mode='general'), [])
        self.assertEqual(text_ops.check_hard_p1_issues(src_couple, zh_couple), [])
        # Genuine mistranslation still blocked in both
        self.assertTrue(text_ops.hard_rejection_reasons(src_couple, '你已在连挂范围内', mode='general'))
        self.assertTrue(text_ops.check_hard_p1_issues(src_couple, '你已在连挂范围内'))

        # 2. Expanded review_regression_reasons: before/after, at least/at most, dual-polarity order swap, number order
        self.assertTrue(any('polarity_flipped:before_after' in r for r in text_ops.review_regression_reasons(
            'Apply brakes before entering the tunnel',
            '进入隧道前施加制动',
            '进入隧道后施加制动',
        )))
        self.assertTrue(any('polarity_flipped:at_least_at_most' in r for r in text_ops.review_regression_reasons(
            'Wait at least 30 seconds',
            '至少等待 30 秒',
            '最多等待 30 秒',
        )))
        self.assertTrue(any('polarity_order_swapped:release_apply' in r for r in text_ops.review_regression_reasons(
            'Release the brake and apply throttle',
            '缓解制动并施加牵引',
            '施加牵引并缓解制动',
        )))
        self.assertTrue(any('polarity_order_swapped:brake_throttle' in r for r in text_ops.review_regression_reasons(
            'Move the brake handle then the throttle',
            '先操作制动手柄再操作牵引手柄',
            '先操作牵引手柄再操作制动手柄',
        )))
        self.assertTrue(any('number_order_regressed' in r for r in text_ops.review_regression_reasons(
            'Reduce speed from 60 to 30 mph',
            '将速度从 60 降至 30 英里/小时',
            '将速度从 30 降至 60 英里/小时',
        )))

        # 3. Strict _title_matches_term: reject York -> New York and Class 15 -> Class 150
        self.assertFalse(reference_pass._title_matches_term('York', 'New York railway station'))
        self.assertTrue(reference_pass._title_matches_term('York', 'York railway station'))
        self.assertFalse(reference_pass._title_matches_term('Class 15', 'British Rail Class 150'))
        self.assertTrue(reference_pass._title_matches_term('Class 150', 'British Rail Class 150'))

        # 4. Strict AI verification gating & use_web_context decoupling in build_pak_dossier
        class _FakeResp:
            def __init__(self, data):
                self._data = data
            def raise_for_status(self):
                return None
            def json(self):
                return self._data

        def _fake_wiki_get(url, params=None, headers=None, timeout=None, allow_redirects=False):
            params = params or {}
            title = params.get('titles') or ''
            if title in ('British Rail Class 150', 'Class 150'):
                return _FakeResp({
                    'query': {
                        'redirects': [{'from': 'Class 150', 'to': 'British Rail Class 150'}] if title == 'Class 150' else [],
                        'pages': {
                            '150': {
                                'title': 'British Rail Class 150',
                                'extract': 'British Rail Class 150 Sprinter is a diesel multiple unit built for British Rail.',
                            }
                        }
                    }
                })
            return _FakeResp({'query': {'pages': {'-1': {'missing': ''}}, 'search': []}})

        with tempfile.TemporaryDirectory() as tmp:
            base_cache = Path(tmp) / 'dossiers'
            srcs_150 = ['Drive the Class 150 to Leeds', 'Operate the Class 150 cab controls']
            # 4a. LLM verify returns None -> verify_failed, never verified=True, empty route_brief
            d_fail = reference_pass.build_pak_dossier(
                'Class150', 'uk', srcs_150,
                cache_dir=base_cache / 'fail', online=True, get=_fake_wiki_get,
                llm_verify_fn=lambda *a, **k: None,
            )
            self.assertEqual(d_fail.get('verify_status'), 'verify_failed')
            self.assertEqual(d_fail.get('wiki_notes'), {})
            self.assertEqual(d_fail.get('route_brief'), '')
            self.assertIn('Class 150', d_fail.get('raw_unverified_wiki', {}))
            self.assertFalse(d_fail['raw_unverified_wiki']['Class 150'].get('verified'))

            # 4b. LLM rejects all -> ai_rejected_all, drop ungrounded route_brief
            d_rej = reference_pass.build_pak_dossier(
                'Class150', 'uk', srcs_150,
                cache_dir=base_cache / 'rej', online=True, get=_fake_wiki_get,
                llm_verify_fn=lambda *a, **k: {'verified_notes': {'Class 150': {'usable': False}}, 'route_brief': 'Hallucinated brief'},
            )
            self.assertEqual(d_rej.get('verify_status'), 'ai_rejected_all')
            self.assertEqual(d_rej.get('wiki_notes'), {})
            self.assertEqual(d_rej.get('route_brief'), '')

            # 4c. Verified cache is reused when online=False & use_web_context=True,
            #     but stripped when use_web_context=False
            ok_cache = base_cache / 'ok'
            d_ok = reference_pass.build_pak_dossier(
                'Class150', 'uk', srcs_150,
                cache_dir=ok_cache, online=True, get=_fake_wiki_get,
                llm_verify_fn=lambda *a, **k: {
                    'verified_notes': {'Class 150': {'usable': True, 'summary': '英国 Class 150 柴油动车组'}},
                    'route_brief': '英国 Class 150 柴油动车组',
                },
            )
            self.assertEqual(d_ok.get('verify_status'), 'ai_verified')
            self.assertIn('Class 150', d_ok.get('wiki_notes', {}))
            self.assertEqual(d_ok.get('route_brief'), '英国 Class 150 柴油动车组')

            d_cached = reference_pass.build_pak_dossier(
                'Class150', 'uk', srcs_150,
                cache_dir=ok_cache, online=False, use_web_context=True, save_cache=False,
            )
            self.assertIn('Class 150', d_cached.get('wiki_notes', {}))
            self.assertEqual(d_cached.get('route_brief'), '英国 Class 150 柴油动车组')

            d_off = reference_pass.build_pak_dossier(
                'Class150', 'uk', srcs_150,
                cache_dir=ok_cache, online=False, use_web_context=False, save_cache=False,
            )
            self.assertEqual(d_off.get('wiki_notes'), {})
            self.assertEqual(d_off.get('route_brief'), '')

        # 5. 5-tuple entries unpack cleanly in baseline.py and export_pending.py
        from tools import baseline
        from archive_legacy import export_pending
        strings_5 = {'s1': {'s': 'Hello'}, 's2': {'s': 'World'}}
        dlc_5 = {
            'Game/Loc/Test.locres': {
                'pak': 'TestPak',
                'entries': [
                    ['K1', 'h1', '你好', None, 'official_mem'],
                    ['K2', 'h2', None, 's2', 'pending'],
                ],
            }
        }
        mods_5 = {
            'core_path': 'Game/Loc/Core.locres',
            'mods': {
                'ModA': {
                    'native_tables': {
                        'Game/Loc/ModA.locres': [
                            ['MK1', 'mh1', '固定', None, 'official_mem'],
                            ['MK2', 'mh2', None, 's1', 'pending'],
                        ]
                    },
                    'core_additions': [],
                }
            },
        }
        base_rows = list(baseline.entries(strings_5, dlc_5, mods_5))
        self.assertEqual(len(base_rows), 2)
        dlc_sids, mod_sids = export_pending._collect_pak_sids(dlc_5, mods_5, strings_5)
        self.assertEqual(dlc_sids, {'TestPak': {'s2'}})
        self.assertEqual(mod_sids, {'ModA': {'s1'}})


if __name__ == '__main__':
    unittest.main()
