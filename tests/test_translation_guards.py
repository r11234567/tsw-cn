"""End-to-end regression checks for scoped plans and final translation gates."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tswloc.kb_loader import load_kb
from tswloc.llm_client import OpenAICompatClient
from tswloc.packer import pack_and_archive
from tswloc.planner import build_work_plan
from tswloc.rules_engine import RulesEngine
from tswloc.storage import RunStorage
from tswloc.text_utils import text_sha16
from tswloc.translator import run_stage1_stations, run_stage2_translate


class TranslationGuards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = RunStorage(Path(tmp.name), run_tag='guard', input_sha='a' * 16)
        self.kb = load_kb()
        self.rules = RulesEngine(self.kb)

    def plan(self, source, paks, **kwargs):
        sid = text_sha16(source)
        self.strings = {sid: {'s': source, 'paks': paks, 'scopes': ['dlc']}}
        self.tables = {pk: {'pak': pk, 'entries': [['/key', 1, None, sid]]} for pk in paks}
        return build_work_plan(
            self.strings, self.tables, {}, storage=self.store, rules=self.rules,
            routes={'countries': {pk: 'us' if pk == 'US' else 'uk' for pk in paks}}, **kwargs,
        )

    def client(self, answer):
        def respond(system, body, opts):
            return json.dumps({'rows': [{'id': r['id'], 'zh': answer} for r in json.loads(body)]})
        return OpenAICompatClient('', 'mock', transport=respond)

    def test_mixed_actions_and_precise_review(self):
        src = 'Release the brakes and then release the doors.'
        good = '先缓解制动，然后解锁车门。'
        self.assertFalse(self.rules.fixed_review_tags(src, good))
        self.assertFalse(self.rules.check_fixed_text_domain_issues(src, good))
        self.assertNotIn('domain_mistranslation', self.rules.hard_rejection_reasons(src, good))
        self.assertIn('domain_bad_111', self.rules.fixed_review_tags(src, '先缓解制动，然后缓解车门。'))
        self.assertIn('domain_bad_062', self.rules.fixed_review_tags('Reverser', '换向器'))
        self.assertFalse(self.rules.fixed_review_tags('Example Platform', '示例站站台'))
        self.assertFalse(self.rules.fixed_review_tags('ÖBB 4024 x2 [Loaded]', '奥铁 4024 型动车组（重联）[载客]'))
        self.assertTrue(self.rules.fixed_review_tags('ÖBB 4024 [Loaded]', '奥铁 4024 型动车组[重联]'))
        self.assertTrue(self.rules.fixed_review_tags('Full Service', '完整服务'))
        self.assertFalse(self.rules.fixed_review_tags('SEP', '九月'))
        self.assertTrue(self.rules.fixed_review_tags('SEP', '八月'))

    def test_legacy_fixed_values_block_before_pak_creation(self):
        bad = [('Door Release', '缓解车门'), ('Press Left Bumper', '按左缓冲键'),
               ('Grain Oil Terminal', '谷物油终点站'), ('Upperby TMD', '上村机务检修段'),
               ('Reverser', '换向器')]
        self.tables = {'a': {'pak': 'A', 'entries': [[str(i), 1, zh, None, src]
                                                      for i, (src, zh) in enumerate(bad)]}}
        self.strings = {}
        plan = build_work_plan({}, self.tables, {}, storage=self.store, rules=self.rules)
        self.assert_blocked(plan)
        report = self.store.p1_blockers_csv_path.read_text(encoding='utf-8-sig')
        for src, zh in bad:
            self.assertIn(zh, report)

    def assert_blocked(self, plan):
        with patch('tswloc.packer._build_verified_pak') as build:
            with self.assertRaisesRegex(RuntimeError, 'P1'):
                pack_and_archive(plan, self.strings, self.tables, {}, storage=self.store, rules=self.rules,
                                 repak_bin=Path('unused'), require_audit_file=False, strict_p1_gate=False)
            build.assert_not_called()

    def test_code_only_reply_rejected_at_translation_resume_review_and_pack(self):
        src = 'BNSF Original GP60M Tutorial'
        sid = text_sha16(src)
        terms = {'BNSF': 'BNSF'}
        args = dict(tiered_dicts={'L1': terms})
        p = self.plan(src, ['A'], **args)
        self.assertEqual(p['match_terms_for'](src, 'uk', 'A'), terms)
        result = run_stage2_translate(p, kb=self.kb, rules=self.rules, storage=self.store, client=self.client('BNSF'))
        self.assertEqual(result['translated'], 0)
        self.assertTrue(result['failed'])
        self.assertEqual(self.rules.evaluate_writeback(src, 'BNSF 原版教程', 'BNSF', row_terms=terms,
                                                       stage_semantic=False)[0], 'reject')
        self.store.append_ai_tm([{'k': p['item_meta'][sid]['tm_key'], 's': src, 'zh': 'BNSF'}])
        p = self.plan(src, ['A'], **args)
        self.assertNotIn(sid, p['resolved_layers'])
        p['resolved_scoped']['A', sid] = 'BNSF'
        self.assert_blocked(p)

    def test_whole_codes_and_temperatures_still_allowed(self):
        for src, zh in [('GB Railfreight', 'GBRf'), ('AWS', 'AWS'), ('18c', '18℃'), ('Vectron', 'Vectron')]:
            self.assertFalse(self.rules.missing_han(src, zh, {src: zh}))
        self.assertTrue(self.rules.missing_han('Press ATS confirm button when alarm sounds', 'ATS', {'ATS': 'ATS'}))
        self.assertFalse(self.rules.is_valid_non_han_override('BNSF Original GP60M Tutorial', 'BNSF'))
        self.assertTrue(self.rules.missing_han('18c', '19℃'))

    def test_delta_does_not_republish_unchecked_cached_rows(self):
        self.store.save_mod_state({'mods': {'Old': {
            'native_tables': {'slot': [['k', 1, None, 'Door Release', '缓解车门']]},
            'core_additions': [['k2', 2, 'sid', 'BNSF Original GP60M Tutorial', 'BNSF']],
        }}})
        plan = build_work_plan({}, {}, {}, storage=self.store, rules=self.rules)
        with self.assertRaisesRegex(RuntimeError, 'P1'):
            pack_and_archive(plan, {}, {}, {}, storage=self.store, rules=self.rules,
                             repak_bin=Path('unused'), bundle_mode='mods_delta', require_audit_file=False)
        report = self.store.p1_blockers_csv_path.read_text(encoding='utf-8-sig')
        self.assertIn('domain_bad_111', report)
        self.assertIn('missing_han', report)

    def test_package_keys_stable_across_pilots_and_regions(self):
        src = 'Operate the train from Nottingham before noon.'
        sid = text_sha16(src)
        for owners in (['A', 'B'], ['A', 'B', 'US']):
            opts = dict(tiered_dicts={'L3': {'A': {'Nottingham': '诺丁汉'}}})
            full = self.plan(src, owners, **opts)
            for pk in owners:
                pilot = self.plan(src, owners, pilot_paks=[pk], **opts)
                wid, = pilot['item_meta']
                self.assertEqual(pilot['item_meta'][wid]['tm_key'], full['item_meta'][wid]['tm_key'])
                if pk != 'US':
                    self.assertEqual(wid, f'{pk}::{sid}')
            self.store.append_ai_tm([{'k': f'A::{sid}', 'sid': sid, 's': src, 'zh': '从诺丁汉发车。'}])
            resumed = self.plan(src, owners, **opts)
            self.assertIn(('A', sid), resumed['resolved_scoped'])
            self.assertNotIn(('B', sid), resumed['resolved_scoped'])

    def test_scoped_station_locks_persist_through_assembly_and_restart(self):
        src = '1A23 Exampleton to Ridgeford'
        sid = text_sha16(src)
        opts = dict(tiered_dicts={'L2': {'uk': {'Ridgeford': '乙地'}}},
                    curated_overrides={'by_pak': {'A': {'Exampleton': '甲地'}}})
        self.store.append_station_tm([{'k': text_sha16('uk::Exampleton'), 's': 'Exampleton',
                                       'zh': '旧串包译名', 'source': 'locked_dict'}])
        full = self.plan(src, ['A', 'B'], **opts)
        a, b = (full['item_meta'][f'{pk}::{sid}']['station_keys'] for pk in ('A', 'B'))
        self.assertEqual(a['Ridgeford'], b['Ridgeford'])
        self.assertNotEqual(a['Exampleton'], b['Exampleton'])
        self.assertEqual(full['station_queue'], [b['Exampleton']])
        client = self.client('丙地')
        stations, _ = run_stage1_stations(full, kb=self.kb, rules=self.rules, storage=self.store, client=client)
        result = run_stage2_translate(full, kb=self.kb, rules=self.rules, storage=self.store,
                                      client=client, station_zh=stations)
        self.assertEqual(result['assembled'], 2)
        for pk, place in [('A', '甲地'), ('B', '丙地')]:
            pilot = self.plan(src, ['A', 'B'], pilot_paks=[pk], **opts)
            self.assertIn(place, pilot['resolved_scoped'][pk, sid])

    def test_forced_station_cannot_inherit_an_ordinary_lock(self):
        src = '1A23 Exampleton to Ridgeford'
        p = self.plan(src, ['A', 'B'], tiered_dicts={'L2': {'uk': {'Exampleton': '甲地'}}},
                      audit_force_pairs={('B', text_sha16(src))})
        for meta in p['item_meta'].values():
            key = meta['station_keys']['Exampleton']
            self.assertEqual(key in p['locked_stations'], meta['pak'] == 'A')
            self.assertEqual(key in p['station_queue'], meta['pak'] == 'B')
