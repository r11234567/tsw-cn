import json
import tempfile
import unittest
from pathlib import Path

from archive_legacy import audit_repair
from tools import baseline
import extract_pack
from tools import locres
from tools import text_ops


class RouteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ns = audit_repair._load_colab_namespace(Path(temp.name), 'test.zip', 'test', reuse_drive_tm=False)
        self.ns['META'] = dict(reference_v4={'policy':{}}, routes={
            'countries':{'Route1':'uk','Route2':'us','Donor':'uk'},
            'profiles':{'Route1':dict(line='铁路甲',era='1986',operator='BR')}})

    def plan(self, src, official=False):
        sid = text_ops.text_sha16(src)
        strings = {sid:dict(s=src,scopes=['dlc'],paks=['Route1','Route2'])}
        memory = {sid:'请将手柄置于中间位置。'} if official else {}
        p = self.ns['compute_work_plan'](strings,{},{},memory,{})
        return p, sid

    def test_approved_donor_only(self):
        src = 'Move the lever to its middle position.'
        p, sid = self.plan(src, True)
        self.assertEqual(p['resolved_scoped'],{})
        self.ns['META']['official_donors'] = {sid:['Donor']}
        p, sid = self.plan(src, True)
        self.assertEqual(p['resolved_scoped'],{('Route1',sid):'请将手柄置于中间位置。'})
        self.assertEqual(p['individual_queue'],['Route2::'+sid])

    def test_no_global_tm_even_for_long_sentences(self):
        src = 'Allow the crew to prepare the train before departure.'
        sid = text_ops.text_sha16(src)
        self.ns['append_jsonl_tm'](self.ns['AI_TM_PATH'], [
            dict(k=sid,s=src,zh='全局旧译',run='test'),
            dict(k='Route2::'+sid,s=src,zh='等待乘务组做好发车准备。',run='test')])
        p, _ = self.plan(src)
        self.assertEqual(p['resolved_scoped'],{('Route2',sid):'等待乘务组做好发车准备。'})
        self.assertEqual(p['individual_queue'],[sid])

    def test_endpoint_assembly_and_no_machine_hint(self):
        src = '1A23 Exampleton to Ridgeford'
        p, sid = self.plan(src)
        self.assertEqual(len(p['station_queue']),4)
        self.ns['append_jsonl_tm'](self.ns['STATION_TM_PATH'], [
            dict(k=k,s=x,zh='甲地' if x=='Exampleton' else '乙地',run='test')
            for k,x in p['station_texts'].items() if k.startswith('Route1::')])
        p, sid = self.plan(src)
        self.assertEqual(len(p['station_queue']),2)
        self.assertIn(('Route1',sid),p['resolved_scoped'])
        self.assertNotIn(('Route2',sid),p['resolved_scoped'])
        self.assertEqual(p['match_terms_for']('Wait at Exampleton.', 'uk', 'Route1').get('Exampleton'), '甲地')
        self.assertNotIn('Exampleton', p['match_terms_for']('Wait at Exampleton.', 'uk', 'Route2'))

    def test_batch_boundaries_and_compact_profile(self):
        rows = [dict(ctx=self.ns['route_context'](p)[2],src='Test')
                for p in ('Route1','Route1','Route2')]
        rows.append(dict(ctx=rows[-1]['ctx'],src='I read back: stop at P42'))
        batches = list(self.ns['make_batches'](range(4),lambda k,pos:(rows[k],None),12))
        self.assertEqual(batches,[[0,1],[2],[3]])
        _,prompt = self.ns['compact_local_rows']([dict(rows[0],id=0)],'')
        self.assertIn('UK | 铁路甲 | 1986 | BR',prompt)
        self.assertNotIn('Route1',prompt)

    def test_failure_event_after_truncation(self):
        def answer(*args,**kwargs):
            self.ns['_response_status']('{"rows":[','length')
            return {}
        self.ns['llm_translate_batch'] = answer
        self.ns['MAX_RETRY_DEPTH'] = 0
        self.ns['translate_with_bisect'](['k'], lambda k,i:({'src':'A','ctx':'UK | Route1'},[]),
                                         lambda *a:None,'prompt','','model',{})
        row = json.loads((self.ns['OUTPUT_DIR']/'failure_events.jsonl').read_text(encoding='utf8'))
        self.assertEqual((row['key'],row['reason']),('k','truncated'))

    def test_stale_key_cannot_silently_disappear(self):
        src='Example'
        sid=text_ops.text_sha16(src)
        self.ns['BASELINE']=[['dlc','Route1',sid,'slot','key',1,'示例',True]]
        with self.assertRaisesRegex(ValueError,'未命中'):
            self.ns['compute_work_plan']({sid:dict(s=src,paks=['Route1'],scopes=['dlc'])},
                {'slot':dict(pak='Route1',entries=[['key',2,None,sid]])},{},{},{})

    def test_service_and_formation(self):
        phrase = 'Drive this Stopping service from A to B. Service calls at C and D.'
        result=self.ns['compose_service_description'](phrase,dict(A='甲',B='乙',C='丙',D='丁'))
        self.assertEqual(result,'驾驶各站停车列车从甲开往乙。沿途停靠丙、丁。')
        self.assertIsNone(self.ns['compose_service_description'](phrase,{}))
        for src,target in [('KWA Well Wagon x10 [Loaded] Tanks','KWA 凹底平车 ×10 [装载坦克]'),
                           ('ÖBB 4024 CityShuttle x2 [Loaded]','奥铁 4024 型动车组 CityShuttle ×2 [载客]')]:
            self.assertEqual(text_ops.try_compose_formation(src,{}),target)
            self.assertFalse(text_ops.hard_rejection_reasons(src,target))

    def test_timetable_context_and_batch_separation(self):
        pak = 'BirminghamShrewsbury'
        self.ns['META']['routes']['profiles'][pak] = {'line':'伯明翰—什鲁斯伯里','era':'2018 / 2019'}
        labels = [self.ns['route_context'](pak,'',s)[2] for s in ('2018 Sunday','2019 Weekday')]
        self.assertIn('2018 周日',labels[0])
        self.assertIn('2019 工作日',labels[1])
        batches = list(self.ns['make_batches']([0,1], lambda k,i:({'ctx':labels[k]},[]), 12))
        self.assertEqual(batches,[[0],[1]])

    def test_unlisted_vehicle_menu_needs_same_plugin_source_and_hash(self):
        slot = 'DLC/Train/Content/Localization/Train/zh/Train.locres'
        label = 'Class 805 AWC'
        h = locres.native_hash(label)
        catalog = {slot:{'en-GB':{'/old':(h,label),'/stale':(h+1,label)}}}
        for path in ('Data/RVD/Cab','Data/FRM/Unit','Data/Livery/RF_Livery'):
            asset = 'DLC/Train/Content/' + path + '.uexp'
            found = extract_pack.menu_donors(asset,[slot],catalog,label)
            self.assertEqual(found,(slot,['/old']))
            self.assertIsNone(extract_pack.menu_donors(asset.replace('/Train/','/Other/'),[slot],catalog,label))
            self.assertIsNone(extract_pack.menu_donors(asset,[slot],catalog,label+' X'))

    def test_menu_alias_does_not_override_or_resolve_ambiguity(self):
        def key(k):
            return ('dlc','A','Text','S',k,17)
        held = {key('a'):'甲',key('b'):'乙',key('edited'):'定稿'}
        aliases = {'S':{'new':['a'],'edited':['a'],'mixed':['a','b'],'unknown':['a','other']}}
        items = [key(k) for k in aliases['S']]
        self.assertEqual(baseline.add_vehicle_aliases(items,held,aliases),1)
        self.assertEqual(held[key('new')],'甲')
        self.assertEqual(held[key('edited')],'定稿')
        self.assertNotIn(key('mixed'),held)
        self.assertNotIn(key('unknown'),held)

    def test_narrow_qa_exceptions(self):
        for src,zh in [('Esc','Esc'),('BP','BP'),('DSD','DSD'),('20 C','20℃')]:
            self.assertEqual(text_ops.audit_translation(src,zh),[])
        self.assertIn('number_mismatch',text_ops.audit_translation('20 C','30℃'))
        self.assertIn('untranslated',text_ops.audit_translation('open window','open window'))
