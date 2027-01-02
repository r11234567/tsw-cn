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

    def test_extra_safe_no_han_codes_parsed_and_scoped(self) -> None:
        self.assertIn('SOS', self.rules.extra_safe_no_han_codes)
        self.assertIn('ZDS', self.rules.extra_safe_no_han_codes)
        self.assertIn('TAV', self.rules.extra_safe_no_han_codes)
        self.assertIn('SAT', self.rules.extra_safe_no_han_codes)
        self.assertIn('VAC', self.rules.extra_safe_no_han_codes)
        self.assertNotIn('codes', self.rules.extra_safe_no_han_codes)
        self.assertNotIn('enabled', self.rules.extra_safe_no_han_codes)
        self.assertNotIn('description', self.rules.extra_safe_no_han_codes)
        self.assertEqual(self.rules.audit_translation('ZDS', 'ZDS'), [])
        self.assertEqual(self.rules.audit_translation('SAT', 'SAT'), [])
        self.assertEqual(self.rules.audit_translation('TAV', 'TAV'), [])
        self.assertEqual(self.rules.audit_translation('VAC', 'VAC'), [])
        self.assertEqual(self.rules.audit_translation('SOS', 'SOS'), [])
        self.assertIn('untranslated', self.rules.audit_translation('open window', 'open window'))
        # Multi-word phrase containing an extra safe token must NOT be exempted wholesale
        self.assertIn('no_han', self.rules.audit_translation('mph limit', 'mph limit'))

    def test_non_han_audit_and_blockers_aligned(self) -> None:
        from tswloc.text_utils import HAN

        approved = [
            ('TSO', 'TSO'),
            ('FCA', 'FCA'),
            ('TGV', 'TGV'),
            ('HKA', 'HKA'),
            ('Railjet', 'Railjet'),
            ('GBRf', 'GBRf'),
            ('Gbrf', 'GBRf'),
            ('GB Railfreight', 'GBRf'),
            ('RABe 523', 'RABe 523'),
            ('TGV Réseau', 'TGV Réseau'),
            ('B{BrakeText}', 'B{BrakeText}'),
        ]
        for src, tgt in approved:
            self.assertEqual(self.rules.audit_translation(src, tgt), [], f'audit {src!r} -> {tgt!r}')
            self.assertEqual(self.rules.translation_blockers(src, tgt), [], f'blockers {src!r} -> {tgt!r}')

        # Every unique non-HAN pair across effective dictionaries must pass audit_translation cleanly
        pairs: dict[tuple[str, str], str] = {}
        for label, d in [
            ('glossary', self.eff['glossary']),
            ('curated', self.eff['curated_overrides']),
            ('L1', self.eff['tiered_dicts']['L1']),
        ]:
            for k, v in d.items():
                if isinstance(v, str) and not HAN.search(v):
                    pairs.setdefault((k, v), label)
        for reg, d in self.eff['tiered_dicts']['L2'].items():
            for k, v in d.items():
                if isinstance(v, str) and not HAN.search(v):
                    pairs.setdefault((k, v), f'L2/{reg}')
        for pak, d in self.eff['tiered_dicts']['L3'].items():
            for k, v in d.items():
                if isinstance(v, str) and not HAN.search(v):
                    pairs.setdefault((k, v), f'L3/{pak}')
        for (k, v), label in pairs.items():
            self.assertEqual(self.rules.audit_translation(k, v), [], f'[{label}] {k!r} -> {v!r}')

        # Anti-echo negatives must still be caught
        for src, tgt in [
            ('STOP', 'STOP'),
            ('WAIT', 'WAIT'),
            ('Car 10', 'Car 10'),
            ('open window', 'open window'),
            ('mph limit', 'mph limit'),
        ]:
            self.assertTrue(self.rules.audit_translation(src, tgt), f'expected audit issue for {src!r} -> {tgt!r}')
        self.assertIn('missing_han', self.rules.translation_blockers('GB Railfreight service to Crewe', 'GBRf'))

    def test_wave1_phrases_variants_and_ambiguous_removals(self) -> None:
        from tswloc.text_utils import try_compose_formation

        glossary = self.eff['glossary']
        de_at = self.eff['tiered_dicts']['L2']['de_at']
        curated = self.eff['curated_overrides']

        # Passenger seat / driver / first class / generic seat
        self.assertEqual(glossary.get('Sit In Passenger Seat'), '坐到乘客座位上')
        self.assertEqual(glossary.get('Sit in Passenger Seat'), '坐到乘客座位上')
        self.assertEqual(glossary.get("Sit in Driver's Seat"), '坐在驾驶座上')
        self.assertEqual(glossary.get('Sit in First Class Seat'), '坐在一等座座位上')
        self.assertNotIn('Sit in Seat', glossary)

        # Signal indication wording & punctuation (all '.'-ending glossary prompts omit trailing '。')
        self.assertEqual(glossary.get('Proceed as signals indicate.'), '依照信号指示行驶')
        self.assertEqual(glossary.get('Proceed as signals indicate'), '依照信号指示行驶')
        dot_entries = {k: v for k, v in glossary.items() if k.endswith('.')}
        self.assertTrue(dot_entries)
        for k, v in dot_entries.items():
            self.assertFalse(v.endswith('。'), f'unexpected trailing period in {k!r} -> {v!r}')

        # 11 removed ambiguous short words must not be in glossary and must remain pending
        removed = ('Released', 'Low', 'Off', 'Isolated', 'Forward', 'Reverse', 'High', 'Neutral', 'Normal', 'On', 'Set')
        for word in removed:
            self.assertNotIn(word, glossary)
        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='wave1-amb', input_sha='0000000000000000')
            strings = {}
            entries = []
            for idx, word in enumerate([*removed, 'Sit in Seat', 'Sit In Passenger Seat', 'Sit in Passenger Seat']):
                sid = text_sha16(word)
                strings[sid] = {'s': word, 'paks': ['BRClass805'], 'scopes': ['dlc']}
                entries.append([f'k{idx}', idx + 1, None, sid])
            plan = build_work_plan(
                strings, {'slot': {'pak': 'BRClass805', 'entries': entries}}, {'mods': {}},
                storage=st, rules=self.rules, glossary=glossary,
                tiered_dicts=self.eff['tiered_dicts'], curated_overrides=curated,
                routes=self.eff['routes'],
            )
            pending_sources = {plan['item_meta'][wid]['source'] for wid in plan['individual_queue']}
            for word in (*removed, 'Sit in Seat'):
                self.assertIn(word, pending_sources)
            self.assertEqual(plan['resolved_scoped'][('BRClass805', text_sha16('Sit In Passenger Seat'))], '坐到乘客座位上')
            self.assertEqual(plan['resolved_scoped'][('BRClass805', text_sha16('Sit in Passenger Seat'))], '坐到乘客座位上')

        # ÖBB 5022 space-style unification in de_at; flat curated_overrides migrated to L1/L2/L3 in Wave 2
        self.assertEqual(de_at.get('ÖBB 5022 (Cityjet)'), '奥铁 5022 型 Cityjet')
        self.assertEqual(de_at.get('ÖBB 5022 (CityShuttle)'), '奥铁 5022 型 CityShuttle')
        self.assertEqual(de_at.get('ÖBB 5022 CityShuttle'), '奥铁 5022 型 CityShuttle')
        self.assertEqual(curated, {})
        for src_5022 in (
            'ÖBB 5022 CityShuttle x1 [Empty]',
            'ÖBB 5022 CityShuttle x1 [Loaded]',
            'ÖBB 5022 CityShuttle x2 [Empty]',
            'ÖBB 5022 CityShuttle x2 [Loaded]',
        ):
            zh = try_compose_formation(src_5022, de_at)
            self.assertIsNotNone(zh)
            self.assertIn('奥铁 5022 型 CityShuttle', zh)
            self.assertEqual(self.rules.translation_blockers(src_5022, zh), [])
            self.assertEqual(self.rules.find_glossary_violations(src_5022, zh, de_at), [])

        # S-Bahn Steiermark alignment & inheritance filter
        self.assertEqual(de_at.get('S-Bahn Steiermark'), '施蒂利亚州城市快铁')
        self.assertEqual(de_at.get('S-Bahn'), '城市快铁')
        ch_inherited = self.rules.filter_inherited_dict('de_at', de_at)
        self.assertNotIn('S-Bahn Steiermark', ch_inherited)
        for src_4024 in (
            'ÖBB 4024 CityShuttle Regiobahn/S-Bahn Steiermark [Empty]',
            'ÖBB 4024 CityShuttle Regiobahn/S-Bahn Steiermark [Loaded]',
            'ÖBB 4024 CityShuttle Regiobahn/S-Bahn Steiermark x2 [Empty]',
            'ÖBB 4024 CityShuttle Regiobahn/S-Bahn Steiermark x2 [Loaded]',
        ):
            zh = try_compose_formation(src_4024, de_at)
            self.assertIsNotNone(zh)
            self.assertIn('施蒂利亚州城市快铁', zh)
            self.assertEqual(self.rules.translation_blockers(src_4024, zh), [])
            self.assertEqual(self.rules.find_glossary_violations(src_4024, zh, de_at), [])

    def test_wave1_top50_stations_and_scope_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='wave1-st', input_sha='0000000000000000')
            cases = [
                ('BRClass805', '2T71: London Euston - Euston'),
                ('BRClass805', '1H10: Manchester Piccadilly - Manchester Picc'),
                ('BRClass805', '1B20: Birmingham New Street - Birmingham NS'),
                ('BRClass805', '2K04: Milton Keynes Central - Milton Keynes'),
                ('BRClass805', '1S01: Crewe to Crewe Electric Depot'),
                ('BR145Expert', 'ICE 100 Dresden Hbf - Leipzig Hbf'),
                ('BR145Expert', 'ICE 200 München Hbf - Meißen Triebischtal'),
                ('Vorarlberg', 'S3 (5785) Bregenz to St. Margrethen'),
                ('BerninaLine', 'S3 (5785) Bregenz to St. Margrethen'),
                ('LiberecStaraPaka', 'Turnov kolej 7P - Semily kolej 1'),
                ('BRClass805', '1X01: Turnov to Crewe'),
                ('BRClass805', 'Tring'),
                ('BRClass805', 'Nottingham'),
            ]
            strings = {}
            entries = []
            for idx, (pak, src) in enumerate(cases):
                sid = text_sha16(src)
                strings[sid] = {'s': src, 'paks': [pak], 'scopes': ['dlc']}
                entries.append((pak, f'k{idx}', idx + 1, sid))
            dlc_tables = {}
            for pak, k, h, sid in entries:
                dlc_tables.setdefault(f'{pak}.locres', {'pak': pak, 'entries': []})['entries'].append([k, h, None, sid])
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=self.eff['tiered_dicts'], curated_overrides=self.eff['curated_overrides'],
                routes=self.eff['routes'],
            )
            locked = set(plan['locked_stations'].values())
            for expected in (
                '伦敦尤斯顿', '尤斯顿', '曼彻斯特皮卡迪利', '伯明翰新街',
                '米尔顿凯恩斯中央', '米尔顿凯恩斯', '克鲁',
                '德累斯顿总站', '莱比锡总站', '慕尼黑总站', '迈森特里比施塔尔',
                '布雷根茨', '圣玛格丽腾', '图尔诺夫',
            ):
                self.assertIn(expected, locked)
            # Depot must NOT be locked by bare station name Crewe
            pending_atoms = {plan['station_texts'][sk] for sk in plan['station_queue']}
            self.assertIn('Crewe Electric Depot', pending_atoms)
            # Turnov must stay pending in UK package (region-scoped)
            uk_turnov_keys = [
                sk for sk in plan['station_queue']
                if plan['station_texts'][sk] == 'Turnov' and plan['station_regions'][sk] == 'uk'
            ]
            self.assertEqual(len(uk_turnov_keys), 1)
            # Bregenz <-> St. Margrethen cross-border works in both de_at and ch
            for sk, atom in plan['station_texts'].items():
                if atom in ('Bregenz', 'St. Margrethen'):
                    self.assertIn(sk, plan['locked_stations'])

            # Whitelisted pure-toponym UK single-word stations match in UK prose and standalone dict_exact
            prose = (
                'Drive from Shrewsbury via Crewe, Preston, Sheffield, Carlisle, '
                'Leeds, Tring, Nottingham and Walsall to Doncaster and Edinburgh.'
            )
            hits = plan['match_terms_for'](prose, 'uk', 'BRClass805')
            for st_name in (
                'Crewe', 'Shrewsbury', 'Tring', 'Nottingham', 'Doncaster',
                'Edinburgh', 'Carlisle', 'Walsall', 'Preston', 'Sheffield', 'Leeds',
            ):
                self.assertIn(st_name, hits)
            self.assertEqual(plan['resolved_layers'][text_sha16('Tring')], ('dict_exact', '特灵'))
            self.assertEqual(plan['resolved_layers'][text_sha16('Nottingham')], ('dict_exact', '诺丁汉'))
            self.assertEqual(plan['resolved_scoped'][('BRClass805', text_sha16('Tring'))], '特灵')
            self.assertEqual(plan['resolved_scoped'][('BRClass805', text_sha16('Nottingham'))], '诺丁汉')
            # Conservative stations stay out of L2/uk so they cannot pollute prose
            uk_l2 = self.eff['tiered_dicts']['L2']['uk']
            for kept in ('Euston', 'Liverpool', 'York', 'Reading'):
                self.assertNotIn(kept, uk_l2)
            self.assertNotIn('Reading', plan['match_terms_for']('Reading Light', 'uk', 'BRClass805'))

    def test_check_kb_catches_scoped_overrides_and_station_desync(self) -> None:
        import shutil
        import check_kb

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            kb_copy = tmp_root / 'kb'
            shutil.copytree(ROOT / 'kb', kb_copy)

            # Inject a bad entry inside curated_overrides.by_pak and an invalid region in by_region
            co_path = kb_copy / 'dictionaries' / 'curated_overrides.json'
            co = json.loads(co_path.read_text(encoding='utf-8'))
            co['by_pak'] = {'BRClass805': {'Press Left Bumper': '按左缓冲键'}}
            co['by_region'] = {'mars': {'Test': '测试'}}
            co_path.write_text(json.dumps(co, ensure_ascii=False, indent=2), encoding='utf-8')

            # Desync routes.json stations
            rt_path = kb_copy / 'dictionaries' / 'routes.json'
            rt = json.loads(rt_path.read_text(encoding='utf-8'))
            rt['stations']['Fake Ghost Station'] = 'uk'
            rt_path.write_text(json.dumps(rt, ensure_ascii=False, indent=2), encoding='utf-8')

            kb_tmp = load_kb(kb_copy)
            errs: list[str] = []
            check_kb._audit_dicts(kb_tmp, tmp_root, errs)
            joined = '\n'.join(errs)
            self.assertIn('curated_overrides/by_pak/BRClass805', joined)
            self.assertIn('curated_overrides/by_region', joined)
            self.assertIn('Fake Ghost Station', joined)

    def test_wave2_domain_bad_116_context_and_5stage_consistency(self) -> None:
        from tswloc.packer import pack_and_archive

        src = 'Service {Service}'
        # Per-key rules: explicit brake blocks 班次 & allows 常用制动; unknown/Leistung/Zug do NOT auto-block 班次
        ev_d20_a = {'pak': 'DSNClass20', 'loc_key': '/7DEC2DBF4FE4330F5A7BF6BB9CEB6595', 'role': 'cab_ui', 'de_ref': 'Bremsen {Service}'}
        ev_d20_b = {'pak': 'DSNClass20', 'loc_key': '/8F75DFE84BAC0B363E9458A9F2FE0EF4', 'role': 'cab_ui', 'de_ref': 'Bremsleistung {Service}'}
        ev_d31_a = {'pak': 'DSNClass31', 'loc_key': '/CE6416CB45E2BE9862D5EABAA9381DC3', 'role': 'cab_ui', 'de_ref': 'Bremsen {Service}'}
        ev_d31_b = {'pak': 'DSNClass31', 'loc_key': '/EA3B39524785307E48463AA5B64BEB23', 'role': 'cab_ui', 'de_ref': 'Leistung {Service}'}
        ev_hfp = {'pak': 'BRHeavyFreightPack', 'loc_key': '/ABD10C9549F04D3A1406C99628E3C4D3', 'role': 'cab_ui', 'de_ref': 'Zug {Service}'}
        ev_train = {'role': 'cab_ui', 'approved_service_context': 'train_service'}

        for ev_b in (ev_d20_a, ev_d20_b, ev_d31_a):
            self.assertIn('domain_bad_116', self.rules.translation_blockers(src, '班次 {Service}', evidence=ev_b))
            self.assertEqual(self.rules.translation_blockers(src, '常用制动 {Service}', evidence=ev_b), [])
            self.assertEqual(self.rules.evaluate_writeback(src, '常用制动 {Service}', '班次 {Service}', evidence=ev_b)[0], 'reject')
        for ev_u in (ev_d31_b, ev_hfp, None):
            self.assertIn('domain_bad_116', self.rules.translation_blockers(src, '服务 {Service}', evidence=ev_u))
            self.assertNotIn('domain_bad_116', self.rules.translation_blockers(src, '班次 {Service}', evidence=ev_u))
            self.assertEqual(self.rules.translation_blockers(src, '常用制动 {Service}', evidence=ev_u), [])
        self.assertEqual(self.rules.translation_blockers(src, '班次 {Service}', evidence=ev_train), [])
        self.assertIn('domain_bad_116', self.rules.translation_blockers(src, '服务 {Service}', evidence=ev_train))
        # Placeholder preservation for both {Service} and {%}
        self.assertTrue(self.rules.translation_blockers(src, '常用制动', evidence=ev_d20_a))
        self.assertIn('domain_bad_116', self.rules.translation_blockers('Service {%}', '班次 {%}', evidence={'role': 'cab_ui', 'de_ref': 'Bremsleistung {%}'}))
        self.assertEqual(self.rules.translation_blockers('Service {%}', '常用制动 {%}', evidence={'role': 'cab_ui', 'de_ref': 'Bremsleistung {%}'}), [])
        self.assertTrue(self.rules.translation_blockers('Service {%}', '常用制动 {Service}', evidence={'role': 'cab_ui', 'de_ref': 'Bremsleistung {%}'}))

        # describe_defects emits readable message for fixed_review_tags id
        msg = self.rules.describe_defects(src, '班次 {Service}', ['domain_bad_116'], evidence=ev_d20_a)
        self.assertIn('常用制动', msg)

        # DSNClass20 (all brake) vs DSNClass31 (mixed conflict) through planner -> translator -> packer
        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='svc-ctx', input_sha='0000000000000000')
            sid = text_sha16(src)
            strings = {
                sid: {
                    's': src, 'paks': ['DSNClass20', 'DSNClass31'], 'scopes': ['dlc'], 'role': 'cab_ui',
                    'slot_ctx': {
                        'DSNClass20::DSN_BR_Class20': {
                            'de': '', 'de_conflict': True, 'role': 'cab_ui',
                            'key_de': {
                                '/7DEC2DBF4FE4330F5A7BF6BB9CEB6595': 'Bremsen {Service}',
                                '/8F75DFE84BAC0B363E9458A9F2FE0EF4': 'Bremsleistung {Service}',
                            },
                        },
                        'DSNClass31::DSN_BR_Class31-1': {
                            'de': '', 'de_conflict': True, 'role': 'cab_ui',
                            'key_de': {
                                '/CE6416CB45E2BE9862D5EABAA9381DC3': 'Bremsen {Service}',
                                '/EA3B39524785307E48463AA5B64BEB23': 'Leistung {Service}',
                            },
                        },
                    },
                }
            }
            dlc_tables = {
                'TS2Prototype/Plugins/DLC/DSN_BR_Class20/Content/DSN_BR_Class20.locres': {
                    'pak': 'DSNClass20', 'entries': [
                        ['/7DEC2DBF4FE4330F5A7BF6BB9CEB6595', 1463860688, None, sid],
                        ['/8F75DFE84BAC0B363E9458A9F2FE0EF4', 1463860688, None, sid],
                    ],
                },
                'TS2Prototype/Plugins/DLC/DSN_BR_Class31-1/Content/DSN_BR_Class31-1.locres': {
                    'pak': 'DSNClass31', 'entries': [
                        ['/CE6416CB45E2BE9862D5EABAA9381DC3', 1463860688, None, sid],
                        ['/EA3B39524785307E48463AA5B64BEB23', 1463860688, None, sid],
                    ],
                },
            }
            # Inject bad cached 班次 {Service} for DSNClass20 -> planner must reject it
            st.append_ai_tm([{'k': f'DSNClass20::{sid}', 'sid': sid, 's': src, 'zh': '班次 {Service}', 'pak': 'DSNClass20', 'role': 'cab_ui', 'layer': 'ai_llm'}])
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=self.eff['tiered_dicts'], curated_overrides=self.eff['curated_overrides'],
                routes=self.eff['routes'],
                audit_force_pairs={('DSNClass20', sid)},
                audit_force_meta={f'DSNClass20::{sid}': {'reason': '语义错误，Service在此指服务/班次而非制动', 'prev_bad': '常用制动 {Service}'}},
            )
            m20 = plan['item_meta'][f'DSNClass20::{sid}']
            m31 = plan['item_meta'][f'DSNClass31::{sid}']
            self.assertEqual(m20['service_context'], 'brake')
            self.assertNotIn('audit_force_meta', m20['references'])
            self.assertIn('key_ref', m20['references'])
            self.assertNotIn(f'DSNClass20::{sid}', plan['resolved_layers'])
            self.assertEqual(m31['service_context'], 'conflict')
            self.assertTrue(m31['is_audit_force'])
            self.assertIn(f'DSNClass31::{sid}', m31['mandatory_keys'])
            self.assertIn('key_ref', m31['references'])

            # Translator rejects 班次 {Service} for DSNClass20 (and mock echoes exact requested ids)
            def _bad_svc_transport(_sys_prompt, user_content, _params):
                req_rows = json.loads(user_content)
                out_rows = [{'id': r['id'], 'zh': '班次 {Service}'} for r in req_rows]
                return json.dumps({'rows': out_rows}, ensure_ascii=False)

            cli = OpenAICompatClient('', 'mock', transport=_bad_svc_transport)
            res2 = run_stage2_translate(plan, kb=self.kb, rules=self.rules, storage=st, client=cli)
            self.assertNotIn(f'DSNClass20::{sid}', plan['resolved_layers'])
            self.assertTrue(res2['failed'])

    def test_wave2_priority_reordering_6cell_matrix_and_polish_guard(self) -> None:
        from tswloc.reviewer import select_long_prose_polish_candidates

        src = 'ÖBB 5022 CityShuttle'
        sid = text_sha16(src)
        old_zh = '奥地利铁路 5022 型 CityShuttle'
        dict_zh = '奥铁 5022 型 CityShuttle'
        cur_with = {src: dict_zh}
        cur_empty: dict = {}

        def _run_cell(mode: str, curated: dict) -> tuple[str, str]:
            with tempfile.TemporaryDirectory() as tmp:
                st = RunStorage(Path(tmp), run_tag='cur-run', input_sha='1111111111111111')
                tm_key = f'FTS_OEBB5022::{sid}'
                if mode == 'other_run':
                    st.ai_tm_path.parent.mkdir(parents=True, exist_ok=True)
                    st.ai_tm_path.write_text(
                        json.dumps({'k': tm_key, 'sid': sid, 's': src, 'zh': old_zh, 'run': 'old-run', 'input_sha': '1111111111111111', 'pak': 'FTS_OEBB5022', 'role': 'timetable', 'layer': 'ai_llm'}, ensure_ascii=False) + '\n',
                        encoding='utf-8',
                    )
                elif mode == 'current_run':
                    st.append_ai_tm([{'k': tm_key, 'sid': sid, 's': src, 'zh': old_zh, 'pak': 'FTS_OEBB5022', 'role': 'timetable', 'layer': 'ai_llm'}])
                strings = {sid: {'s': src, 'paks': ['FTS_OEBB5022'], 'scopes': ['dlc'], 'role': 'timetable'}}
                dlc_tables = {'FTS_OEBB5022.locres': {'pak': 'FTS_OEBB5022', 'entries': [['k1', 1, None, sid]]}}
                plan = build_work_plan(
                    strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                    tiered_dicts=self.eff['tiered_dicts'], curated_overrides=curated,
                    routes=self.eff['routes'], reuse_all_runs=(mode == 'other_run'),
                )
                return plan['resolved_layers'][sid]

        self.assertEqual(_run_cell('empty', cur_with), ('curated_override', dict_zh))
        self.assertEqual(_run_cell('empty', cur_empty), ('dict_exact', dict_zh))
        self.assertEqual(_run_cell('other_run', cur_with), ('curated_override', dict_zh))
        # Wave 2 flip: approved dict_exact beats same-input other-run historical TM!
        self.assertEqual(_run_cell('other_run', cur_empty), ('dict_exact', dict_zh))
        self.assertEqual(_run_cell('current_run', cur_with), ('ai_tm', old_zh))
        self.assertEqual(_run_cell('current_run', cur_empty), ('ai_tm', old_zh))

        # No exact hit -> reuses valid historical TM; invalid current TM rejected; mandatory audit not skipped; polish skips dict_exact
        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='cur-run', input_sha='1111111111111111')
            no_hit = 'An ordinary sentence without dictionary match.'
            s_nh = text_sha16(no_hit)
            bad_cur = 'Open the circuit breaker before entering.'
            s_bc = text_sha16(bad_cur)
            forced_src = 'Forced Item Check'
            s_fs = text_sha16(forced_src)
            long_src = (
                'This is a long synthetic railway route description with more than twenty words '
                'designed strictly to verify that deterministic dict_exact resolutions are skipped '
                'by the long prose polish stage without calling the model.'
            )
            s_lg = text_sha16(long_src)
            st.ai_tm_path.parent.mkdir(parents=True, exist_ok=True)
            st.ai_tm_path.write_text(
                json.dumps({'k': s_nh, 'sid': s_nh, 's': no_hit, 'zh': '一条没有词典命中的普通句子。', 'run': 'old-run', 'input_sha': '1111111111111111', 'pak': 'FTS_OEBB5022', 'role': 'general', 'layer': 'ai_llm'}, ensure_ascii=False) + '\n',
                encoding='utf-8',
            )
            st.append_ai_tm([{'k': s_bc, 'sid': s_bc, 's': bad_cur, 'zh': '进入前打开断路器。', 'pak': 'FTS_OEBB5022', 'role': 'objective', 'layer': 'ai_llm'}])
            td_custom = {
                'L1': dict(self.eff['tiered_dicts']['L1']),
                'L2': {k: dict(v) for k, v in self.eff['tiered_dicts']['L2'].items()},
                'L3': {**self.eff['tiered_dicts']['L3'], 'FTS_OEBB5022': {forced_src: '必审定译', long_src: '这是一段很长的确定性词典译文，应被长段润色阶段跳过。'}},
            }
            strings = {
                s_nh: {'s': no_hit, 'paks': ['FTS_OEBB5022'], 'scopes': ['dlc'], 'role': 'general'},
                s_bc: {'s': bad_cur, 'paks': ['FTS_OEBB5022'], 'scopes': ['dlc'], 'role': 'objective'},
                s_fs: {'s': forced_src, 'paks': ['FTS_OEBB5022'], 'scopes': ['dlc'], 'role': 'general'},
                s_lg: {'s': long_src, 'paks': ['FTS_OEBB5022'], 'scopes': ['dlc'], 'role': 'lore'},
            }
            dlc_tables = {'FTS_OEBB5022.locres': {'pak': 'FTS_OEBB5022', 'entries': [['k1', 1, None, s_nh], ['k2', 2, None, s_bc], ['k3', 3, None, s_fs], ['k4', 4, None, s_lg]]}}
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=td_custom, routes=self.eff['routes'], reuse_all_runs=True,
                audit_force_pairs={('FTS_OEBB5022', s_fs)},
            )
            self.assertEqual(plan['resolved_layers'][s_nh], ('ai_tm', '一条没有词典命中的普通句子。'))
            self.assertNotIn(s_bc, plan['resolved_layers'])
            self.assertIn(f'FTS_OEBB5022::{s_fs}', plan['required_mandatory'])
            self.assertEqual(plan['resolved_layers'][s_lg][0], 'dict_exact')
            self.assertEqual(select_long_prose_polish_candidates(plan, storage=st, rules=self.rules), [])

        # Regional difference preserved for Conductor
        self.assertEqual(self.eff['tiered_dicts']['L2']['us']['Conductor'], '车长')
        self.assertEqual(self.eff['tiered_dicts']['L3']['BirminghamShrewsbury']['Conductor'], '列车长')

    def test_wave2_l1_boundaries_and_l3_isolation(self) -> None:
        uk_d = {**self.eff['tiered_dicts']['L1'], **self.eff['tiered_dicts']['L2']['uk']}
        us_d = {**self.eff['tiered_dicts']['L1'], **self.eff['tiered_dicts']['L2']['us']}
        de_d = {**self.eff['tiered_dicts']['L1'], **self.eff['tiered_dicts']['L2']['de_at']}

        # Possession: UK railway positive vs personal English negatives & non-UK isolation
        self.assertEqual({s.term for s in match_term_spans('The route into the possession is now clear.', uk_d)}, {'Possession'})
        self.assertEqual({s.term for s in match_term_spans('engineering possessions', uk_d)}, {'Possession'})
        for neg in (
            'Keep the ticket in your possession.',
            'items in my possession',
            'take possession of the cab',
            'in possession of a key',
        ):
            self.assertNotIn('Possession', {s.term for s in match_term_spans(neg, uk_d)}, neg)
        self.assertNotIn('Possession', {s.term for s in match_term_spans('engineering possession', us_d)})
        self.assertNotIn('Possession', {s.term for s in match_term_spans('engineering possession', de_d)})

        # Tunnel Portal shadows Portal in singular & plural
        self.assertEqual(match_term_spans('Portal - Ashburys In', uk_d)[0].zh, '地图边界')
        tp_s = match_term_spans('Enter the tunnel portal', uk_d)
        tp_p = match_term_spans('Pass through both tunnel portals', uk_d)
        self.assertEqual([(s.term, s.zh) for s in tp_s], [('Tunnel Portal', '隧道洞门')])
        self.assertEqual([(s.term, s.zh) for s in tp_p], [('Tunnel Portal', '隧道洞门')])
        self.assertEqual(self.rules.find_glossary_violations('Pass through both tunnel portals', '穿过两侧隧道洞门。', uk_d), [])

        # Head Shunt & British Rail in non-UK lore
        self.assertEqual({s.term for s in match_term_spans('Switch Line Head Shunt ', uk_d)}, {'Head Shunt'})
        self.assertEqual({s.term: s.zh for s in match_term_spans('A British Rail heritage coach', us_d)}['British Rail'], '英国铁路')

        # L3 package isolation (PrestonCrewe vs CreweManchester) + WCMLSouth forced station check
        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='l3-iso', input_sha='0000000000000000')
            s_sb = text_sha16('1A01: Springs Branch TMD to Crewe')
            s_ls = text_sha16('1B01: Longsight Depot to Crewe')
            s_pc = text_sha16('Pass Comm Override')
            s_wc = text_sha16('1W01: Crewe to Tring')
            strings = {
                s_sb: {'s': '1A01: Springs Branch TMD to Crewe', 'paks': ['PrestonCrewe', 'CreweManchester'], 'scopes': ['dlc']},
                s_ls: {'s': '1B01: Longsight Depot to Crewe', 'paks': ['PrestonCrewe', 'CreweManchester'], 'scopes': ['dlc']},
                s_pc: {'s': 'Pass Comm Override', 'paks': ['PrestonCrewe', 'CreweManchester'], 'scopes': ['dlc'], 'role': 'cab_ui'},
                s_wc: {'s': '1W01: Crewe to Tring', 'paks': ['WCMLSouth'], 'scopes': ['dlc']},
            }
            dlc_tables = {
                'PC.locres': {'pak': 'PrestonCrewe', 'entries': [['k1', 1, None, s_sb], ['k2', 2, None, s_ls], ['k3', 3, None, s_pc]]},
                'CM.locres': {'pak': 'CreweManchester', 'entries': [['k1', 1, None, s_sb], ['k2', 2, None, s_ls], ['k3', 3, None, s_pc]]},
                'WC.locres': {'pak': 'WCMLSouth', 'entries': [['k1', 1, None, s_wc]]},
            }
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=self.eff['tiered_dicts'], curated_overrides=self.eff['curated_overrides'],
                routes=self.eff['routes'], audit_force_pairs={('WCMLSouth', s_wc)},
            )
            self.assertIn('斯普林斯布兰奇机务检修段', plan['locked_stations'].values())
            self.assertIn('朗赛特车辆段', plan['locked_stations'].values())
            # Springs Branch TMD locks ONLY in PrestonCrewe, stays pending in CreweManchester
            self.assertTrue(any(plan['station_texts'][sk] == 'Springs Branch TMD' and not plan['station_paks'].get(sk) for sk in plan['station_queue']))
            # Longsight Depot locks ONLY in CreweManchester, stays pending in PrestonCrewe
            self.assertTrue(any(plan['station_texts'][sk] == 'Longsight Depot' and not plan['station_paks'].get(sk) for sk in plan['station_queue']))
            # Pass Comm Override resolves ONLY in CreweManchester
            self.assertEqual(plan['resolved_scoped'][('CreweManchester', s_pc)], '乘客紧急通讯超控')
            self.assertNotIn(('PrestonCrewe', s_pc), plan['resolved_scoped'])
            # Forced WCMLSouth service bypasses locked stations (single-owner wid == sid)
            wc_meta = plan['item_meta'][s_wc]
            self.assertTrue(all(sk not in plan['locked_stations'] for sk in wc_meta['station_keys'].values()))

    def test_wave2_non_han_denominators_and_gbrf(self) -> None:
        for src, tgt in (
            ('GB Railfreight', 'GBRf'), ('Drs', 'DRS'), ('Gbrf', 'GBRf'),
            ('AWS', 'AWS'), ('BP', 'BP'), ('DRA', 'DRA'), ('GSMR', 'GSM-R'),
            ('18c', '18℃'), ('Vectron', 'Vectron'), ('Railjet', 'Railjet'),
        ):
            self.assertTrue(self.rules.is_valid_non_han_override(src, tgt), (src, tgt))
            self.assertEqual(self.rules.translation_blockers(src, tgt), [], (src, tgt))
            self.assertEqual(self.rules.audit_translation(src, tgt), [], (src, tgt))
        self.assertIn('missing_han', self.rules.translation_blockers('GB Railfreight service to Crewe', 'GBRf'))
        self.assertTrue(self.rules.audit_translation('STOP', 'STOP'))

    def test_extract_partial_german_preserves_slot_de_and_packer_per_key_service_gate(self) -> None:
        import extract_pack
        from tswloc.locres import native_hash, save as save_locres
        from tswloc.packer import ensure_repak, pack_and_archive
        from tswloc.text_utils import load_routes_countries_from_dict

        # 1. All dead ambiguous short control words removed from glossary.csv
        glossary = self.eff['glossary']
        for dead in ('Active', 'Blind', 'Both', 'Couple', 'Fast', 'Hold', 'Horn', 'Slow', 'Volume'):
            self.assertNotIn(dead, glossary)

        # 2. Newly added DLCs resolve to explicit countries (no 'global' fallback)
        rc = load_routes_countries_from_dict(self.eff['routes'])
        self.assertEqual(infer_pak_region_context(['Artemis'], '', rc)[0], 'uk')
        self.assertEqual(infer_pak_region_context(['ArtemisBirthdayPack'], '', rc)[0], 'uk')
        self.assertEqual(infer_pak_region_context(['TrainingCentre-coredata'], '', rc)[0], 'uk')
        self.assertEqual(infer_pak_region_context(['HolidayExpress'], '', rc)[0], 'us')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repak_bin = REPAK if REPAK.is_file() else ensure_repak(root / 'repak_cache')

            # 3. Packer per-key loc_key gate on conflicted Service {Service} table (DSNClass31)
            st = RunStorage(root / 'work', run_tag='dsn31-pack', input_sha='0000000000000000')
            src = 'Service {Service}'
            sid = text_sha16(src)
            slot_31 = 'TS2Prototype/Plugins/DLC/DSN_BR_Class31-1/Content/DSN_BR_Class31-1.locres'
            k_brake = '/CE6416CB45E2BE9862D5EABAA9381DC3'
            k_leist = '/EA3B39524785307E48463AA5B64BEB23'
            strings = {
                sid: {
                    's': src, 'paks': ['DSNClass31'], 'scopes': ['dlc'], 'role': 'cab_ui',
                    'slot_ctx': {
                        'DSNClass31::DSN_BR_Class31-1': {
                            'de': '', 'de_conflict': True, 'role': 'cab_ui',
                            'key_de': {
                                k_brake: 'Bremsen {Service}',
                                k_leist: 'Leistung {Service}',
                            },
                        },
                    },
                },
            }
            dlc_tables = {
                slot_31: {
                    'pak': 'DSNClass31',
                    'entries': [
                        [k_brake, 1463860688, None, sid],
                        [k_leist, 1463860688, None, sid],
                    ],
                },
            }
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=self.eff['tiered_dicts'], routes=self.eff['routes'],
            )
            # Inject bad '班次 {Service}' and bypass mandatory audit via diagnostic_only or reviewed state:
            # strict_p1_gate MUST block because k_brake has German 'Bremsen {Service}'!
            bad_zh = '班次 {Service}'
            plan['resolved_layers'][sid] = ('ai_llm', bad_zh)
            plan['resolved_scoped'][('DSNClass31', sid)] = bad_zh
            st.merge_mandatory_audit_state(upserts=[], resolved_keys=[f'DSNClass31::{sid}'])
            st.append_review_done([{'k': f'DSNClass31::{sid}', 'status': 'OK', 'zh_hash': text_sha16(bad_zh)}])
            with self.assertRaisesRegex(RuntimeError, 'P1 硬 QA 门禁拦截'):
                pack_and_archive(
                    plan, strings, dlc_tables, {'mods': {}},
                    rules=self.rules, storage=st, repak_bin=repak_bin,
                )
            p1_csv = st.p1_blockers_csv_path.read_text(encoding='utf-8-sig')
            self.assertIn(k_brake, p1_csv)
            self.assertIn('domain_bad_116', p1_csv)

            # Whereas '常用制动 {Service}' passes cleanly on both keys and packs round-trip!
            good_zh = '常用制动 {Service}'
            plan['resolved_layers'][sid] = ('ai_llm', good_zh)
            plan['resolved_scoped'][('DSNClass31', sid)] = good_zh
            st.append_review_done([{'k': f'DSNClass31::{sid}', 'status': 'OK', 'zh_hash': text_sha16(good_zh)}])
            pack_res = pack_and_archive(
                plan, strings, dlc_tables, {'mods': {}},
                rules=self.rules, storage=st, repak_bin=repak_bin,
            )
            self.assertEqual(len(pack_res['built_paks']), 1)

            # 4. extract_pack: 1 key with German + 1 key missing German in same slot must NOT trigger false de_conflict
            core_dir = root / 'core'
            dlc_dir = root / 'dlc'
            core_dir.mkdir()
            dlc_dir.mkdir()

            def _pack(src_d: Path, dst_pak: Path) -> None:
                subprocess.run(
                    [str(repak_bin), 'pack', str(src_d), str(dst_pak), '--version', 'V11', '--compression', 'Zlib', '-q'],
                    check=True,
                )

            c_stage = root / '_core_stage'
            save_locres(c_stage / 'TS2Prototype/Content/Localization/CSXHeavyHaul/en/CSXHeavyHaul.locres',
                        {'UI/CORE': (native_hash('Core'), 'Core')})
            _pack(c_stage, core_dir / 'TS2Prototype-WindowsNoEditor.pak')

            d_stage = root / '_dlc_stage'
            en_rel = 'TS2Prototype/Plugins/DLC/TestCab/Content/Localization/TestCab/en/TestCab.locres'
            de_rel = 'TS2Prototype/Plugins/DLC/TestCab/Content/Localization/TestCab/de/TestCab.locres'
            h_pressed = native_hash('Pressed')
            h_open = native_hash('Open')
            save_locres(d_stage / en_rel, {
                'K/P1': (h_pressed, 'Pressed'),
                'K/P2': (h_pressed, 'Pressed'),
                'K/O1': (h_open, 'Open'),
                'K/O2': (h_open, 'Open'),
            })
            # K/P1 has German 'Gedrückt', K/P2 is missing from de table; K/O1 & K/O2 have genuinely distinct German
            save_locres(d_stage / de_rel, {
                'K/P1': (h_pressed, 'Gedrückt'),
                'K/O1': (h_open, 'Offen'),
                'K/O2': (h_open, 'Geöffnet'),
            })
            _pack(d_stage, dlc_dir / 'TS2Prototype-WindowsNoEditor-TestCab.pak')

            out_zip = root / 'out.zip'
            old_state = (
                extract_pack.REPAK, extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH,
                extract_pack.MOD_SNAPSHOT_PATH, extract_pack.MOD_KEY_REGISTRY_PATH, extract_pack.OUTPUT_DIR,
            )
            try:
                extract_pack.REPAK = repak_bin
                extract_pack.CACHE_DIR = root / 'ext_cache'
                extract_pack.INDEX_CACHE_PATH = extract_pack.CACHE_DIR / 'idx.json'
                extract_pack.MOD_SNAPSHOT_PATH = extract_pack.CACHE_DIR / 'mod_snap.json'
                extract_pack.MOD_KEY_REGISTRY_PATH = extract_pack.CACHE_DIR / 'mod_reg.json'
                extract_pack.OUTPUT_DIR = root / 'ext_out'
                extract_pack.main([
                    '--mode', 'dlc', '--core-dir', str(core_dir), '--dlc-dir', str(dlc_dir),
                    '--out', str(out_zip), '--no-binary-patches',
                ])
            finally:
                (
                    extract_pack.REPAK, extract_pack.CACHE_DIR, extract_pack.INDEX_CACHE_PATH,
                    extract_pack.MOD_SNAPSHOT_PATH, extract_pack.MOD_KEY_REGISTRY_PATH, extract_pack.OUTPUT_DIR,
                ) = old_state

            with ZipFile(out_zip) as zf:
                ext_strings = json.loads(zf.read('strings.json'))
            sc_pressed = ext_strings[text_sha16('Pressed')]['slot_ctx']['TestCab::TestCab']
            self.assertEqual(sc_pressed['de'], 'Gedrückt')
            self.assertFalse(sc_pressed.get('de_conflict', False))
            self.assertNotIn('key_de', sc_pressed)

            sc_open = ext_strings[text_sha16('Open')]['slot_ctx']['TestCab::TestCab']
            self.assertEqual(sc_open['de'], '')
            self.assertTrue(sc_open.get('de_conflict'))
            self.assertEqual(sc_open['key_de'], {'K/O1': 'Offen', 'K/O2': 'Geöffnet'})

    def test_p0_key_ref_compaction_dsn31_5stage_symmetry_and_t4_gemma12b_spec(self) -> None:
        from tswloc.llm_client import MODEL_GGUF_SPECS, TranslationBudget, estimate_tokens
        from tswloc.planner import model_context
        from tswloc.reviewer import run_review_stage

        # 1. T4 review model gemma4-12b exact HuggingFace lowercase 12b repo & filename
        g12_spec = MODEL_GGUF_SPECS['gemma4-12b']['Q4_K_M']
        self.assertEqual(g12_spec['repo'], 'unsloth/gemma-4-12b-it-GGUF')
        self.assertEqual(g12_spec['file'], 'gemma-4-12b-it-Q4_K_M.gguf')

        # 2. P0: 208 loc_keys with 2 distinct German values must compact to 2 strings without UUID bloat
        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='p0-208', input_sha='0000000000000000')
            sid_open = text_sha16('Open')
            huge_key_de = {
                f'/A{i:07X}4FE4330F5A7BF6BB9CEB6595': ('Offen' if i % 2 == 0 else 'Geöffnet')
                for i in range(208)
            }
            strings = {
                sid_open: {
                    's': 'Open', 'paks': ['PakDE'], 'scopes': ['dlc'], 'role': 'cab_ui',
                    'slot_ctx': {
                        'PakDE::BigCab': {'de': '', 'de_conflict': True, 'role': 'cab_ui', 'key_de': huge_key_de},
                    },
                },
            }
            dlc_tables = {
                'TS2Prototype/Plugins/DLC/PakDE/Content/BigCab.locres': {
                    'pak': 'PakDE',
                    'entries': [[k, 1, None, sid_open] for k in huge_key_de],
                },
            }
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=self.eff['tiered_dicts'], routes={'countries': {'PakDE': 'de'}},
            )
            meta = plan['item_meta'][sid_open]
            ctx_payload = model_context(meta, plan['match_terms_for'])
            self.assertEqual(ctx_payload['key_ref'], ['Offen', 'Geöffnet'])
            wire_json = json.dumps([{'id': sid_open, 'src': 'Open', **ctx_payload}], ensure_ascii=False)
            self.assertNotIn('4FE4330F5A7BF6BB9CEB6595', wire_json)
            self.assertLess(estimate_tokens(wire_json), 150)

            # TranslationBudget.variants also strips key_ref when shrinking extreme rows
            budget = TranslationBudget(8192, 3800)
            lean_variants = [r for _p, r in budget.variants('sys', 'sys', {'id': '1', 'src': 'Open', **ctx_payload})]
            self.assertTrue(any('key_ref' not in r for r in lean_variants))

        # 3. P1: DSNClass31 conflicted Service {Service} must reject '班次 {Service}' across TM resume, Stage 2, and Stage 3 writeback
        with tempfile.TemporaryDirectory() as tmp:
            st = RunStorage(Path(tmp), run_tag='p1-dsn31', input_sha='0000000000000000')
            src = 'Service {Service}'
            sid = text_sha16(src)
            k_brake = '/CE6416CB45E2BE9862D5EABAA9381DC3'
            k_leist = '/EA3B39524785307E48463AA5B64BEB23'
            strings = {
                sid: {
                    's': src, 'paks': ['DSNClass31'], 'scopes': ['dlc'], 'role': 'cab_ui',
                    'slot_ctx': {
                        'DSNClass31::DSN_BR_Class31-1': {
                            'de': '', 'de_conflict': True, 'role': 'cab_ui',
                            'key_de': {k_brake: 'Bremsen {Service}', k_leist: 'Leistung {Service}'},
                        },
                    },
                },
            }
            dlc_tables = {
                'TS2Prototype/Plugins/DLC/DSN_BR_Class31-1/Content/DSN_BR_Class31-1.locres': {
                    'pak': 'DSNClass31',
                    'entries': [[k_brake, 1463860688, None, sid], [k_leist, 1463860688, None, sid]],
                },
            }
            # (a) Bad cached '班次 {Service}' in current-run TM must be rejected on resume!
            st.append_ai_tm([{'k': f'DSNClass31::{sid}', 'sid': sid, 's': src, 'zh': '班次 {Service}', 'pak': 'DSNClass31', 'role': 'cab_ui', 'layer': 'ai_llm'}])
            plan = build_work_plan(
                strings, dlc_tables, {'mods': {}}, storage=st, rules=self.rules,
                tiered_dicts=self.eff['tiered_dicts'], routes=self.eff['routes'],
                audit_force_pairs={('DSNClass31', sid)},
                audit_force_meta={f'DSNClass31::{sid}': {'reason': '语义错误，Service在此指服务/班次而非制动', 'prev_bad': '常用制动 {Service}'}},
            )
            self.assertNotIn(sid, plan['resolved_layers'])
            self.assertNotIn('audit_force_meta', plan['item_meta'][sid]['references'])
            self.assertEqual(plan['item_meta'][sid]['references']['key_ref'], ['Bremsen {Service}', 'Leistung {Service}'])

            # (b) Stage 2 translator must reject '班次 {Service}' immediately (never persist to ai_tm)
            bad_cli = OpenAICompatClient(
                '', 'mock',
                transport=lambda _s, u, _p: json.dumps({'rows': [{'id': r['id'], 'zh': r['src'].replace('Service', '班次')} for r in json.loads(u)]}, ensure_ascii=False),
            )
            tr_bad = run_stage2_translate(plan, kb=self.kb, rules=self.rules, storage=st, client=bad_cli)
            self.assertNotIn(sid, plan['resolved_layers'])
            self.assertTrue(tr_bad['failed'])
            self.assertTrue(any('domain_bad_116' in f.get('defect', '') for f in tr_bad['failed']))

            # (c) Stage 2 translator accepts '常用制动 {Service}', and Stage 3 review writeback rejects rewriting back to '班次 {Service}'
            good_cli = OpenAICompatClient(
                '', 'mock',
                transport=lambda _s, u, _p: json.dumps({'rows': [{'id': r['id'], 'zh': r['src'].replace('Service', '常用制动')} for r in json.loads(u)]}, ensure_ascii=False),
            )
            tr_good = run_stage2_translate(plan, kb=self.kb, rules=self.rules, storage=st, client=good_cli)
            self.assertEqual(tr_good['translated'], 1)
            self.assertEqual(plan['resolved_layers'][sid][1], '常用制动 {Service}')

            rev_bad_cli = OpenAICompatClient(
                '', 'mock',
                transport=lambda _s, u, _p: json.dumps({r['id']: ['班次 {Service}', '误改班次'] for r in json.loads(u)}, ensure_ascii=False),
            )
            rev_res = run_review_stage(plan, kb=self.kb, rules=self.rules, storage=st, client=rev_bad_cli)
            self.assertEqual(rev_res['direct_commits'], 0)
            self.assertEqual(plan['resolved_layers'][sid][1], '常用制动 {Service}')


if __name__ == '__main__':
    unittest.main()
