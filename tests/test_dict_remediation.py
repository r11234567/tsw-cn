"""Regression tests for dictionary pollution and call-chain remediation."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from tswloc.kb_loader import load_kb
from tswloc.llm_client import OpenAICompatClient
from tswloc.locres import read as read_locres
from tswloc.planner import build_work_plan
from tswloc.rules_engine import RulesEngine
from tswloc.storage import RunStorage
from tswloc.text_utils import (
    infer_pak_region_context,
    is_ambiguous_short_control,
    match_term_spans,
    text_sha16,
)
from tswloc.translator import run_stage1_stations, run_stage2_translate
from tswloc.workflow import TranslationWorkflow, WorkflowConfig

ROOT = Path(__file__).resolve().parents[1]
REPAK = ROOT / 'tools' / 'repak.exe'


class TestDictionaryRemediation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.kb = load_kb(ROOT / 'kb')
        cls.rules = RulesEngine(cls.kb)
        cls.eff = cls.kb.load_effective_dictionaries(ROOT)

    def test_match_term_spans_blocks_collisions_and_keeps_positives(self) -> None:
        dmap = {
            'Frei': '解除监控',
            'Eas': 'Eas 敞车',
            'Chester': '切斯特',
            'Cab': '驾驶室',
            'Cab Car': '控制车',
            'MOM': '现场运营主管',
            'Coupling': '连挂',
            'Uncoupling': '解挂',
            'Direct Brake': '直接制动',
            'EP Brake': '电空制动',
            'Class 70': 'Class 70 机车',
            'HEA': 'HEA',
            'ATS': 'ATS',
            'FCA': 'FCA',
            'Main Reservoir': '总风缸',
            'Main Reservoir Pipe': '总风管',
        }
        # Negative collision checks
        self.assertEqual(match_term_spans('AI Freight Wagons at Freiberg', dmap), [])
        self.assertEqual(match_term_spans('Hold To Release Brake Cylinders', dmap), [])
        self.assertEqual(match_term_spans('1W20 Milford Haven to Manchester Piccadilly', dmap), [])
        self.assertEqual(match_term_spans('Fuse Cabinet and Jumper Cables', dmap), [])
        self.assertEqual(match_term_spans('WAIT A MOMENT', dmap), [])
        self.assertEqual(match_term_spans('Indirect Brake applied', dmap), [])
        self.assertEqual(match_term_spans('Westcode 3 Step Brake', dmap), [])
        self.assertEqual(match_term_spans('Class 700 Thameslink', dmap), [])
        self.assertEqual(match_term_spans('Heat on Minehead', dmap), [])
        self.assertEqual(match_term_spans('Nishi-Wakamatsu', dmap), [])

        # Positive retention + longest-span shadowing checks
        self.assertEqual({s.term for s in match_term_spans('PZB Frei', dmap)}, {'Frei'})
        self.assertEqual({s.term for s in match_term_spans('Eas wagon', dmap)}, {'Eas'})
        self.assertEqual({s.term for s in match_term_spans('FCAx32 loaded', dmap)}, {'FCA'})
        self.assertEqual({s.term for s in match_term_spans('Switch to direct brakes', dmap)}, {'Direct Brake'})
        self.assertEqual({s.term for s in match_term_spans('Start uncoupling the units', dmap)}, {'Uncoupling'})
        self.assertEqual({s.term for s in match_term_spans('Enter the Cab Car', dmap)}, {'Cab Car'})
        self.assertEqual({s.term for s in match_term_spans('Main Reservoir Pipe', dmap)}, {'Main Reservoir Pipe'})

    def test_glossary_violation_and_writeback_symmetry(self) -> None:
        # Shadowed sub-term must NOT cause glossary violation
        terms = {'Main Reservoir': '总风缸', 'Main Reservoir Pipe': '总风管'}
        self.assertEqual(self.rules.find_glossary_violations('Main Reservoir Pipe', '总风管', terms), [])

        # Polluted substring term must NOT unlock allow_direct writeback on Cable
        dec, _reason = self.rules.evaluate_writeback(
            'Jumper Cable', '跨接电缆', '驾驶室', row_terms={'Cab': '驾驶室'},
        )
        self.assertEqual(dec, 'stage_proposal')

        # Canonical terms: Parking Brake -> 停放制动, Cut-In -> 切入
        dec_pb, _ = self.rules.evaluate_writeback(
            'Parking Brake', '驻车制动', '停放制动',
            row_terms={'Parking Brake': self.eff['tiered_dicts']['L1']['Parking Brake']},
        )
        self.assertEqual(dec_pb, 'allow_direct')
        dec_ci, _ = self.rules.evaluate_writeback(
            'Cut-In', '投入', '切入',
            row_terms={'Cut-In': self.eff['tiered_dicts']['L2']['us']['Cut-In']},
        )
        self.assertEqual(dec_ci, 'allow_direct')

        # Coast false-friend rule must NOT fire on West Coast Main Line
        flagged = self.rules.detect_suspicious_review_changes([{
            'sid': '1', 'ctx': 'BRClass805', 'source': 'West Coast Main Line',
            'old_zh': 'West Coast Main Line', 'new_zh': '西海岸干线',
        }])
        self.assertEqual(flagged, [])

    def test_fixed_text_domain_gate_catches_verified_errors(self) -> None:
        self.assertTrue(self.rules.check_fixed_text_domain_issues('Press Left Bumper', '按左缓冲键'))
        self.assertTrue(self.rules.check_fixed_text_domain_issues('Door Release', '缓解车门'))
        self.assertTrue(self.rules.check_fixed_text_domain_issues('Grain Oil Terminal', '谷物油终点站'))
        self.assertTrue(self.rules.check_fixed_text_domain_issues('Upperby TMD', '上村机务检修段'))
        # Reverser synonym is NOT blocked on retained official text
        self.assertEqual(self.rules.check_fixed_text_domain_issues('Reverser', '换向器'), [])
        # Loaded variant [已装载] is clean
        self.assertNotIn('tag_dropped', self.rules.hard_rejection_reasons('DB Habbiins [Loaded]', '德铁 Habbiins 车厢 [已装载]'))

    def test_non_han_verbatim_deadlock_broken(self) -> None:
        self.assertTrue(self.rules.is_valid_non_han_override('GB Railfreight', 'GBRf'))
        self.assertTrue(self.rules.is_valid_non_han_override('Vectron', 'Vectron'))
        self.assertTrue(self.rules.is_valid_non_han_override('18c', '18℃'))

        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='nonhan', input_sha='0000000000000000')
            s1 = text_sha16('GB Railfreight')
            strings = {s1: {'s': 'GB Railfreight', 'paks': ['BRClass805'], 'scopes': ['dlc']}}
            dlc_tables = {'slot': {'pak': 'BRClass805', 'entries': [['k1', 1, None, s1]]}}
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=self.eff['tiered_dicts'], curated_overrides=self.eff['curated_overrides'],
                routes=self.eff['routes'],
            )
            self.assertEqual(plan['resolved_scoped'][('BRClass805', s1)], 'GBRf')
            self.assertEqual(plan['individual_queue'], [])

    def test_ai_tm_beats_curated_overrides_on_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='tm-prio', input_sha='0000000000000000')
            src = 'Southeastern'
            sid = text_sha16(src)
            st.append_ai_tm([{'k': f'PakUK::{sid}', 'sid': sid, 's': src, 'zh': '已审定东南铁路'}])
            strings = {sid: {'s': src, 'paks': ['PakUK'], 'scopes': ['dlc']}}
            dlc_tables = {'slot': {'pak': 'PakUK', 'entries': [['k1', 1, None, sid]]}}
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=self.eff['tiered_dicts'],
                curated_overrides={'Southeastern': '东南铁路'},
                routes={'countries': {'PakUK': 'uk'}},
            )
            self.assertEqual(plan['resolved_scoped'][('PakUK', sid)], '已审定东南铁路')

    def test_ambiguous_short_control_slot_split_and_review(self) -> None:
        self.assertTrue(is_ambiguous_short_control('High', self.rules.prompt_stopwords))
        self.assertTrue(is_ambiguous_short_control('Normal', self.rules.prompt_stopwords))

        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='slot-split', input_sha='0000000000000000')
            sid = text_sha16('High')
            strings = {
                sid: {
                    's': 'High', 'paks': ['PakDE'], 'scopes': ['dlc'], 'role': 'cab_ui',
                    'slot_ctx': {
                        'PakDE::HornSlot': {'de': 'Hochton', 'neighbors': ['Horn', 'Low']},
                        'PakDE::LightSlot': {'de': 'Fernlicht', 'neighbors': ['Headlights', 'Low']},
                    },
                }
            }
            dlc_tables = {
                'TS2Prototype/Plugins/DLC/PakDE/Content/HornSlot.locres': {'pak': 'PakDE', 'entries': [['/h1', 1, None, sid]]},
                'TS2Prototype/Plugins/DLC/PakDE/Content/LightSlot.locres': {'pak': 'PakDE', 'entries': [['/l1', 1, None, sid]]},
            }
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                glossary=self.eff['glossary'], tiered_dicts=self.eff['tiered_dicts'],
                routes={'countries': {'PakDE': 'de'}}, use_glossary_exact=True,
            )
            # Must NOT be hijacked by glossary.csv ('高')
            self.assertEqual(len(plan['individual_queue']), 2)
            self.assertEqual(
                {m['references']['ref'] for m in plan['item_meta'].values()},
                {'Hochton', 'Fernlicht'},
            )
            # Without de ref, ambiguous short control must enter risky review
            hits = self.rules.select_for_review('Normal', '普通', has_de_ref=False)
            self.assertIn('sel_ambiguous_short_control', [h.rule_id for h in hits])
            hits_with_de = self.rules.select_for_review('Normal', '正常', has_de_ref=True)
            self.assertNotIn('sel_ambiguous_short_control', [h.rule_id for h in hits_with_de])

    def test_cl_region_and_stage1_verified_station_seeding(self) -> None:
        self.assertEqual(infer_pak_region_context(['CL-Taschenwagen'], '', self.eff['routes'])[0], 'de_at')
        self.assertEqual(infer_pak_region_context(['CL-Gas'], '', self.eff['routes'])[0], 'de_at')
        self.assertEqual(infer_pak_region_context(['CL-Military'], '', self.eff['routes'])[0], 'uk')

        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='stations', input_sha='0000000000000000')
            svc = '4L67: Trafford Park F.L.T. to Felixstowe North F.L.T.'
            reading = 'Reading Light'
            s_svc, s_rd = text_sha16(svc), text_sha16(reading)
            strings = {
                s_svc: {'s': svc, 'paks': ['BRClass805'], 'scopes': ['dlc']},
                s_rd: {'s': reading, 'paks': ['BRClass805'], 'scopes': ['dlc']},
            }
            dlc_tables = {'slot': {'pak': 'BRClass805', 'entries': [['k1', 1, None, s_svc], ['k2', 2, None, s_rd]]}}
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=self.eff['tiered_dicts'], curated_overrides=self.eff['curated_overrides'],
                routes=self.eff['routes'],
            )
            # Both stations seeded deterministically into locked_stations, 0 sent to LLM!
            self.assertEqual(plan['station_queue'], [])
            self.assertEqual(set(plan['locked_stations'].values()), {'特拉福德公园货运集装箱站', '费利克斯托北货运集装箱站'})
            # Reading Light must NOT be locked as station 雷丁
            self.assertNotIn(s_rd, plan['resolved_layers'])

            # Stage 1 marks locked stations as confidence=high
            cli = OpenAICompatClient('', 'mock', transport=lambda *a, **kw: '{"rows":[]}')
            st_zh, audit = run_stage1_stations(plan, kb=self.kb, rules=self.rules, storage=st, client=cli)
            self.assertTrue(all(r['confidence'] == 'high' for r in audit))
            self.assertEqual(len(st_zh), 2)

    def test_subseries_digit_boundary(self) -> None:
        terms = {'AWC Class 805': '阿万蒂西海岸 Class 805 动车组', 'BR 185': 'BR 185'}
        self.assertEqual(match_term_spans('AWC Class 805/0 [Loaded]', terms), [])
        self.assertEqual(match_term_spans('BR 185.2 [Loaded]', terms), [])
        self.assertEqual(
            [sp.term for sp in match_term_spans('AWC Class 805 [Loaded]', terms)],
            ['AWC Class 805'],
        )
        self.assertEqual(
            [sp.term for sp in match_term_spans('BR 185 [Loaded]', terms)],
            ['BR 185'],
        )

    def test_mandatory_slot_split_audit_alignment(self) -> None:
        from tswloc.packer import pack_and_archive

        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='mand-slot', input_sha='0000000000000000')
            sid = text_sha16('Off')
            slot_a = 'TS2Prototype/Plugins/DLC/PakDE/Content/SlotA.locres'
            slot_b = 'TS2Prototype/Plugins/DLC/PakDE/Content/SlotB.locres'
            strings = {
                sid: {
                    's': 'Off', 'paks': ['PakDE'], 'scopes': ['dlc'], 'role': 'cab_ui',
                    'slot_ctx': {
                        'PakDE::SlotA': {'de': 'Aus', 'neighbors': ['On']},
                        'PakDE::SlotB': {'de': 'Ab', 'neighbors': ['An']},
                    },
                }
            }
            dlc_tables = {
                slot_a: {'pak': 'PakDE', 'entries': [['/a1', 1, None, sid]]},
                slot_b: {'pak': 'PakDE', 'entries': [['/b1', 2, None, sid]]},
            }
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=self.eff['tiered_dicts'],
                routes={'countries': {'PakDE': 'de'}},
                audit_force_pairs={('PakDE', sid)},
            )
            self.assertEqual(
                sorted(plan['required_mandatory'].keys()),
                [f'PakDE@SlotA::{sid}', f'PakDE@SlotB::{sid}'],
            )
            self.assertEqual(plan['required_mandatory'][f'PakDE@SlotA::{sid}']['slot_stem'], 'SlotA')
            self.assertEqual(plan['required_mandatory'][f'PakDE@SlotB::{sid}']['slot_stem'], 'SlotB')

            # Simulate distinct reviewed translations per slot
            wid_a = f'PakDE@SlotA::{sid}'
            wid_b = f'PakDE@SlotB::{sid}'
            plan['resolved_layers'][wid_a] = ('ai_llm', '关闭')
            plan['resolved_layers'][wid_b] = ('ai_llm', '断开')
            plan['resolved_slot_scoped'][('PakDE', 'SlotA', sid)] = '关闭'
            plan['resolved_slot_scoped'][('PakDE', 'SlotB', sid)] = '断开'
            st.append_review_done([
                {'k': wid_a, 'wid': wid_a, 'sid': sid, 'pak': 'PakDE', 'tier': 'tier0', 'status': 'OK', 'zh_hash': text_sha16('关闭')},
                {'k': wid_b, 'wid': wid_b, 'sid': sid, 'pak': 'PakDE', 'tier': 'tier0', 'status': 'OK', 'zh_hash': text_sha16('断开')},
            ])
            st.merge_mandatory_audit_state(upserts=[], resolved_keys=[wid_a, wid_b])
            import unittest.mock as mock

            def _fake_build(name, resources, repak_bin, out_dir, **kwargs):
                out_dir.mkdir(parents=True, exist_ok=True)
                dest = out_dir / name
                dest.write_bytes(b'MOCKPAK')
                return dest

            with mock.patch('tswloc.packer._build_verified_pak', side_effect=_fake_build) as mocked_build:
                out = pack_and_archive(
                    plan, strings, dlc_tables, {'mods': {}},
                    rules=self.rules, storage=st, repak_bin=Path(tmp) / 'unused_repak',
                    diagnostic_only=False, strict_p1_gate=True, require_audit_file=True,
                    allow_partial=False,
                )
            self.assertEqual(out['remaining'], 0)
            self.assertTrue(mocked_build.called)
            # Confirm distinct per-slot translations reached the packed resources
            packed_res = mocked_build.call_args.args[1]
            self.assertEqual(packed_res[slot_a]['/a1'][1], '关闭')
            self.assertEqual(packed_res[slot_b]['/b1'][1], '断开')


if __name__ == '__main__':
    unittest.main()
