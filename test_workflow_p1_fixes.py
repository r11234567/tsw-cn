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
import text_ops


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


if __name__ == '__main__':
    unittest.main()
