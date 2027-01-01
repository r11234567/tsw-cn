import json
import os
import tempfile
import threading
import types
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from archive_legacy import audit_repair
from tools import benchmark
from tests import legacy_notebook as build_notebook
import commercial_api
from tools import locres
from tools import qa_check
from tools import rail_terms
import studio
from tools import text_ops


def reply(content, prompt=12, completion=6):
    return {'choices':[{'message':{'content':content}}],
            'usage':dict(prompt_tokens=prompt,completion_tokens=completion)}


class Response:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class Modes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ns = audit_repair._load_colab_namespace(self.root,'in.zip','v5',reuse_drive_tm=False)
        self.rows = json.dumps({'rows':[{'id':0,'zh':'已翻译'}]})
        self.payload = {'messages':[{'content':'Translate'},{'content':'[]'}],
                        'temperature':0.2,'max_tokens':512}
        # Test transports receive placeholders only.
        env = patch.dict(os.environ,{k:'dummy' for k in ['OPENAI_API_KEY','GEMINI_API_KEY','ANTHROPIC_API_KEY','TSW_API_KEY']})
        env.start()
        self.addCleanup(env.stop)

    def client(self,provider,post,budget=1,base=None):
        return commercial_api.CommercialClient(provider,'test-model',budget=budget,
            prices=(1,2),max_calls=1,post=post,base=base)

    def test_protocols_and_request_limit(self):
        for provider,ending,data in [
            ('openai','/chat/completions',reply(self.rows)),
            ('gemini',':generateContent',dict(candidates=[{'content':{'parts':[{'text':self.rows}]}}],
                usageMetadata={'promptTokenCount':12,'candidatesTokenCount':6})),
            ('anthropic','/messages',dict(content=[{'type':'text','text':self.rows}],
                usage={'input_tokens':12,'output_tokens':6})),
        ]:
            def post(url,**kw):
                self.assertTrue(url.endswith(ending))
                self.assertFalse(kw['allow_redirects'])
                self.assertNotIn('chat_template_kwargs',kw['json'])
                return Response(data)
            client = self.client(provider,post)
            self.ns['API_CLIENT'] = client
            self.assertEqual(self.ns['llm_translate_batch']([{'id':0,'src':'example'}],'sys','','test',{}),{0:'已翻译'})
            self.assertEqual(client.summary()['estimated_cost'],0.000024)
            with self.assertRaises(commercial_api.BudgetStop):
                client.complete(self.payload,{})
            self.assertEqual(client.calls,1)

    def test_explicit_send_and_budget(self):
        with redirect_stderr(StringIO()),self.assertRaises(SystemExit):
            studio.arguments(['run','--mode','api','--pak','A','--model','m'])
        with self.assertRaises(ValueError):
            self.client('openai',None,base='http://example.com/v1')
        with self.assertRaises(commercial_api.BudgetStop):
            self.client('openai',lambda *x:self.fail(),budget=0.000001).complete(self.payload,{})

    def test_duplicate_repair_budget_and_partial_results(self):
        rows = [{'id':0},{'id':0},{'id':1},{'id':False},{'id':7},None]
        self.assertEqual(self.ns['unique_rows'](rows,2),[{'id':1}])
        calls = []
        def broken(items,*args,**kwargs):
            calls.append(items)
            return {0:'保留'} if len(calls)==1 else {}
        self.ns.update(llm_translate_batch=broken,MAX_RETRY_DEPTH=1)
        ans = self.ns['translate_with_bisect'](list('abcdef'),lambda k,i:({'id':i},None),
                                               lambda k,z,t:z,'sys','','',{})
        self.assertEqual(ans,{'a':'保留'})
        self.assertEqual(len(calls),3)

    def test_profiling_ignores_mock_and_failures(self):
        dirs = []
        for i,(mock,passed,elapsed) in enumerate([(True,10,1),(False,6,1),(False,10,5),(False,10,3)]):
            d = self.root/str(i)
            dirs.append(d)
            d.mkdir()
            (d/'station-summary.json').write_text(json.dumps(dict(mock=mock,passed=passed,n=10,model='a',
                    elapsed_s=elapsed,inputs_sha='sample',slots=i+1,chars=1200)),encoding='utf8')
        self.assertEqual(benchmark.best_profile(dirs)['slots'],4)

    def test_dictionary_and_station_scope(self):
        selected = rail_terms.terms()
        general_n = sum(1 for dom, _en, _zh in selected.values() if dom != 'station')
        station_n = len(selected) - general_n
        self.assertTrue(100 <= general_n <= 180)
        self.assertTrue(50 <= station_n <= 1000)
        self.ns['ZIP_DICTIONARIES'] = {'stations':{'Reading':'雷丁'}}
        src = '1A01 London Paddington to Reading'
        sid = text_ops.text_sha16(src)
        strings = {sid:dict(s=src,paks=['BRClass805'],scopes=['dlc'])}
        plan = self.ns['compute_work_plan'](strings,{}, {'mods':{}},{},{})
        self.assertEqual(plan['station_resolved'][text_ops.text_sha16('Reading')],'雷丁')
        self.assertNotIn('Reading',plan['match_terms_for']('Reading the brake gauge'))

    def test_three_modes_resume_and_roundtrip(self):
        srcs = {'A':'Look out for the depot entrance','B':'Check the lights near the platform'}
        strings,dlc = {},{}
        for pak,src in srcs.items():
            sid = text_ops.text_sha16(src)
            strings[sid] = dict(s=src,de='',scopes=['dlc'],paks=[pak])
            dlc[pak+'.locres'] = dict(pak=pak,entries=[['N/K',locres.native_hash(src),None,sid]])
        zpath = self.root/'in.zip'
        with ZipFile(zpath,'w') as z:
            for name,items in dict(meta=dict(reference_v4={'policy':{}},bundle_mode='dlc'),
                    strings=strings,dlc_tables=dlc,mod_tables={'mods':{}},official_memory={},
                    glossary={},curated_overrides={},dictionaries={}).items():
                z.writestr(name+'.json',json.dumps(items))
        opts = ['--input',str(zpath),'--work',str(self.root),'--scope','dlc','--run-tag','shared']
        def post(url,**kw):
            content = kw['json']['messages'][1]['content']
            self.assertIn(srcs['A'],content)
            self.assertNotIn(srcs['B'],content)
            return Response(reply(json.dumps({'rows':[{'id':0,'zh':'注意车辆段入口'}]})))
        with patch.object(commercial_api.requests,'post',post):
            studio.main(['run','--mode','api','--model','mock','--pak','A','--send','--budget','1','--prices','1','2',*opts])
        for mode in ('4060','l4','api'):
            self.assertEqual(studio.main(['plan','--mode',mode,*opts])['individual'],1)
        packed, = studio.main(['pack','--partial',*opts])
        actual = qa_check.unpack_locres_map(packed)
        self.assertEqual(actual['A.locres']['N/K'][1],'注意车辆段入口')
        self.assertEqual(actual['B.locres']['N/K'][1],srcs['B'])

    def test_l4_generated_configuration(self):
        rt = build_notebook.load_sections(studio.ROOT/'archive_legacy'/'colab_runtime.py')
        ns = {}
        exec(rt['config'],ns)
        exec(rt['load'].split('import csv')[0],ns)
        self.assertEqual(ns['MODEL'],studio.PRESETS['l4']['model'])
        self.assertTrue(ns['AI_REVIEW_ENABLED'])
        self.assertEqual(ns['AI_REVIEW_MODEL'],'gemma4-31b')
        self.assertEqual(ns['L4_QUANT'],'Q5_K_M')
        self.assertEqual(ns['PARALLEL_SLOTS'],6)
        self.assertIn('qwen3-14b',rt['backend'])
        self.assertEqual(ns['MODEL'],'qwen3.8-27b')
        self.assertEqual(ns['AI_REVIEW_REASONING_EFFORT'],'low')
        self.assertEqual(ns['RUN_TAG'],studio.arguments(['--mode','l4']).run_tag)
        fast = {}
        exec(rt['config'].replace("L4_PROFILE = 'quality'", "L4_PROFILE = 'balanced'"),fast)
        exec(rt['load'].split('import csv')[0],fast)
        self.assertEqual(fast['MODEL'],'qwen3-14b')
        self.assertNotEqual(ns['RUN_TAG'],fast['RUN_TAG'])
        self.assertEqual(fast['RUN_TAG'],studio.arguments(['--mode','l4','--model','qwen3-14b']).run_tag)

    def test_tm_compaction_keeps_profile_history(self):
        src = 'Turn on the lights'
        sid = text_ops.text_sha16(src)
        path = self.ns['AI_TM_PATH']
        self.ns['append_jsonl_tm'](path,[
            dict(s=src,k=sid,zh=zh,run=run) for run,zh in
            [('quality','打开灯光'),('balanced','开灯'),('quality','开启灯光')]])
        out = self.ns['compact_and_purge_tm']({sid:dict(s=src)})
        self.assertEqual(out['ai_tm'],1)
        hist,fast,_ = self.ns['load_jsonl_tm'](path,'balanced','other')
        self.assertEqual((hist[sid],fast[sid]),('开启灯光','开灯'))

    def test_l4_oom_retries_same_27b_before_smaller_quant(self):
        rt = build_notebook.load_sections(studio.ROOT/'archive_legacy'/'colab_runtime.py')
        ns = self.ns
        exec(rt['config'],ns)
        exec(rt['load'].split('import csv')[0],ns)
        ns['CONTEXT_FIRST_MODE'] = False
        commands = []
        def launch(cmd, stdout, **kwargs):
            commands.append(cmd)
            proc = Mock()
            if len(commands) < 3:
                stdout.write('CUDA error: out of memory')
                proc.poll.return_value = 1
            else:
                proc.poll.return_value = None
            return proc
        sub = Mock()
        sub.check_output.return_value = '22400'
        sub.Popen.side_effect = launch
        ns.update(subprocess=sub, socket=studio.socket, binary=['llama-server'], env={}, LOCAL_CACHE=self.root,
                  gpu_name='L4', requests=Mock(), stop_server=lambda:None)
        src = rt['backend']
        exec(src[src.index('def start_llama_server('):src.index('def run_secondary_review(')],ns)
        ns.update(_detect_host_ram_mib=lambda:32000,_ensure_hf_gguf=Mock(return_value='local.gguf'))
        name, slots = ns['start_llama_server'](ns['MODEL'])
        self.assertIn('Qwen3.8-27B-UD-Q5_K_M.gguf', name)
        self.assertEqual(slots,4)
        self.assertEqual(ns['_ensure_hf_gguf'].call_count,1)
        self.assertEqual([(cmd[cmd.index('-np')+1],cmd[cmd.index('-c')+1]) for cmd in commands],
                         [('6','24576'), ('5','20480'), ('4','16384')])
        for cmd in commands:
            self.assertEqual(cmd[cmd.index('--reasoning')+1],'auto')
            self.assertEqual(cmd[cmd.index('-ngl')+1],'999')
            self.assertIn('--no-mmproj',cmd)
        commands.clear()
        name, slots = ns['start_llama_server']('gemma4-31b', parallel_slots=6)
        self.assertIn('gemma-4-31B-it-IQ4_XS.gguf', name)
        self.assertEqual(slots, 2)
        self.assertEqual([(cmd[cmd.index('-np')+1],cmd[cmd.index('-c')+1]) for cmd in commands],
                         [('4','16384'), ('3','12288'), ('2','8192')])
        self.assertEqual(ns['_ensure_hf_gguf'].call_count,2)

    def test_titles_across_packages_and_context(self):
        title = '2Z36 - A Night Crawl'
        ref = f'the {title} scenario'
        note = 'Tonight you are driving 2Z36 on the slow lines due to engineering work.'
        other = '2Z36 - Different Title'
        strings = {s:dict(s=s,paks=['A'],scopes=['dlc']) for s in [title,title.upper(),ref,note]}
        strings[title].update(paks=['A','B'],de='2Z36 – Eine langsame Fahrt')
        ns = self.ns
        ns['USE_GERMAN_REF']='auto'
        def plan(**kw):
            return ns['compute_work_plan'](strings,{}, {}, {}, {}, **kw)
        p = plan()
        self.assertEqual(set(p['individual_queue']),{title,'B::'+title,note})
        row = ns['general_row'](p,strings,title,1)[0]
        self.assertIn(note,row['ctx'])
        self.assertEqual(row['ref'],strings[title]['de'])
        self.assertNotIn(note,ns['general_row'](p,strings,'B::'+title,1)[0]['ctx'])
        self.assertFalse(ns['_reference'](dict(s='Open the door',de='Tür öffnen')))
        self.assertFalse(ns['_reference'](dict(s=title,de='2Y36 – Eine andere Fahrt')))
        self.assertFalse(text_ops.is_acceptable_translation(title,'2Y36 - 夜间缓行'))
        self.assertFalse(text_ops.is_acceptable_translation(title.upper(),title.upper()))
        strings[other]=dict(s=other,paks=['A'],scopes=['dlc'])
        p = plan()
        self.assertNotIn(title,p['scene_notes'])
        self.assertIn(other,p['individual_queue'])
        key = p['item_meta'][title][4]
        zh = '2Z36 - 夜间缓行'
        ns['append_jsonl_tm'](ns['AI_TM_PATH'],[dict(k=key,sid=title,s=title,zh=zh,run='v5')])
        p = plan()
        self.assertEqual(p['resolved'][title.upper()],zh)
        self.assertEqual(p['resolved'][ref],f'“{zh}”场景')
        self.assertNotIn(('B',title),p['resolved_scoped'])
        manual = '2Z36 - 午夜缓行'
        self.assertEqual(plan(term_overrides={title.upper():manual})['resolved'][title],manual)

    def test_screenshot_titles_and_depot(self):
        ns = self.ns
        ns['ZIP_DICTIONARIES']={'stations':{'Wembley Inter City Depot':'温布利城际车辆段'}}
        depot = '5G06 - Wembley Inter City Depot to London Euston.'
        cases = {'1P07 - Saturday Night Crawl':'周六夜间缓行',
                 '1Z47 - Wembley Final Special':'温布利决赛专列',
                 '1A26 - Blocked at Camden':'卡姆登受阻',
                 'Cargoline HOA':'Cargoline HOA'}
        strings={s:dict(s=s,paks=['BRClass805'],scopes=['dlc'])
                 for s in [depot,*cases,*(t.upper() for t in cases)]}
        p = ns['compute_work_plan'](strings,{}, {}, {}, {'London Euston':'伦敦尤斯顿'})
        for src,body in list(cases.items())[:3]:
            self.assertEqual(p['resolved'][src],src[:7]+body)
            self.assertEqual(p['resolved'][src.upper()],p['resolved'][src])
        self.assertEqual(p['resolved'][depot],'5G06 - 温布利城际车辆段—伦敦尤斯顿。')
        self.assertEqual(p['resolved']['Cargoline HOA'],'Cargoline HOA')
        self.assertNotIn('Cargoline',p['match_terms_for']('Cargoline HOA','uk','BRClass805'))
        self.assertIsNone(text_ops.decompose_service('5G06 - Move the train to London Euston.'))
        self.assertEqual(text_ops.try_compose_formation('AWC Class 805/0 10 Car [Loaded]',
                         {'AWC Class 805':'阿万蒂西海岸 805 型动车组'}),
                         '阿万蒂西海岸 805/0 型动车组 10 节编组 [载客]')
        self.assertIsNone(text_ops.try_compose_formation('AWC Class 805/0 10 Car [Loaded]',{}))
        phrase = 'Before we can move anywhere, the cab needs to be set up correctly.'
        self.assertEqual(p['match_terms_for'](phrase,'uk','FreightlinerBRClass70')['Before we can move anywhere'],'列车起步前')
        self.assertNotIn('Before we can move anywhere',p['match_terms_for'](phrase,'uk','Other'))

    def test_reviewed_railway_labels_and_sentence_final_decimals(self):
        cases = [
            ('Stop at kilometer 192.4.', '请在 192.4 公里处停车。', '请在 192.5 公里处停车。', 'number_dropped'),
            ('This completes the basic introduction for the BR 628.2.',
             'BR 628.2 型动车组的基础介绍到此结束。',
             'BR 628.3 型动车组的基础介绍到此结束。', 'number_dropped'),
            ('KWA Well Wagon x10 [Loaded] Tanks', 'KWA 凹底平车 ×10 [装载坦克]',
             'KWA 凹底平车 ×10', 'tag_dropped'),
            ('DB BR 101 + 7x MüNeX [Loaded]', 'DB BR 101 + 7 节 MüNeX 客车 [载客]',
             'DB BR 101 + 7 节 ÚTD 客车 [载客]', 'untranslated_foreign_place'),
            ('Jízda dle rozhledových poměrů / Driving according to visibility conditions',
             '按瞭望条件行车', '行车', 'truncated_short'),
        ]
        for source, correct, wrong, defect in cases:
            with self.subTest(source=source):
                self.assertEqual(text_ops.hard_rejection_reasons(source, correct), [])
                self.assertIn(defect, text_ops.hard_rejection_reasons(source, wrong))

    def test_unstick_is_not_unlock(self):
        source='Indetify and manually operate the door to unstick it.'
        self.assertIn('domain_mistranslation',
                      text_ops.hard_rejection_reasons(source,'请找到该车门并手动操作以将其解锁。'))
        self.assertTrue(text_ops.is_acceptable_translation(source,'请找到该车门并手动操作，以解除卡滞。'))

    def test_preview_parallel_and_read_only(self):
        ns = self.ns
        strings={str(i):dict(s=f'Check button {i}',paks=['D'],scopes=['dlc']) for i in range(12)}
        barrier = threading.Barrier(3,timeout=5)
        batches=[]
        def worker(ids,*args,**kwargs):
            batches.append(len(ids))
            barrier.wait()
            return {wid:'按钮'+wid for wid in ids}
        ns.update(STRINGS=strings,DLC_TABLES={},MOD_TABLES={},OFFICIAL_MEM={},GLOSSARY={},
                  PREVIEW_ROWS=12,active_slots=3,chosen='mock',base_url='http://localhost',headers={},
                  translate_with_bisect=worker)
        with patch.dict('sys.modules',{'IPython.display':types.SimpleNamespace(display=lambda t:None),
                                      'pandas':types.SimpleNamespace(DataFrame=list)}):
            exec(build_notebook.load_sections(studio.ROOT/'archive_legacy'/'colab_runtime.py')['preview'],ns)
        self.assertEqual(batches,[4,4,4])
        self.assertEqual([v['简体中文'] for v in ns['preview_rows_out']],['按钮'+i for i in strings])
        ns['flush_jsonl_tm']()
        self.assertFalse(ns['AI_TM_PATH'].exists())

    def test_small_model_excludes_context_and_rejects_echoes(self):
        rows, prompt = self.ns['compact_local_rows'](
            [{'id':0,'src':'Crewe and Chester','ctx':'GB | SomePak','terms':{'Crewe':'克鲁'}}],
            self.ns['SYSTEM_STATION'])
        self.assertEqual(rows,[{'id':0,'src':'Crewe and Chester'}])
        self.assertNotIn('SomePak',prompt)
        self.assertIn('克鲁',prompt)
        self.assertFalse(text_ops.is_acceptable_translation('Crewe and Chester','克鲁',mode='station'))
        self.assertFalse(text_ops.is_acceptable_translation('Crewe','英国 | 克鲁'))
        self.assertFalse(text_ops.is_acceptable_translation('Crewe','克鲁和切斯特',mode='station'))
        self.assertFalse(text_ops.is_acceptable_translation('Crewe Part 1','Crewe 第1部分',mode='station'))
        self.assertTrue(text_ops.is_acceptable_translation('Crewe and Chester','克鲁和切斯特',mode='station'))

    def test_paid_missing_rows_are_not_automatically_retried(self):
        calls = []
        def post(url,**kw):
            calls.append(url)
            return Response(reply(self.rows))
        self.ns['API_CLIENT'] = self.client('openai',post)
        result = self.ns['translate_with_bisect'](['a','b'],lambda key,i:({'id':i,'src':key},None),
                                                lambda k,z,s:z,'sys','','',{})
        self.assertEqual(result,{'a':'已翻译'})
        self.assertEqual(len(calls),1)
