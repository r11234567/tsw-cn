import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import audit_repair
import benchmark
import build_notebook
import commercial_api
import locres
import qa_check
import rail_terms
import studio
import text_ops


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
        self.assertTrue(100<=len(selected)<=180)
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
        opts = ['--input',str(zpath),'--work',str(self.root),'--scope','dlc']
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
        rt = build_notebook.load_sections(studio.ROOT/'colab_runtime.py')
        ns = {}
        exec(rt['config'],ns)
        exec(rt['load'].split('import csv')[0],ns)
        self.assertEqual(ns['MODEL'],studio.PRESETS['l4']['model'])
        self.assertFalse(ns['AI_REVIEW_ENABLED'])
        self.assertEqual(ns['PARALLEL_SLOTS'],3)
        self.assertIn('qwen3-14b',rt['backend'])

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
