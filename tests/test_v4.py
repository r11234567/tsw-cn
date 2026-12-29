import csv
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from archive_legacy import audit_repair
from tools import locres
from tools import official_sources as official
from archive_legacy import pack_from_txt
from tools import qa_check
from extract_pack import LOCALES
from tools.text_ops import text_sha16


class V4Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_fix_requires_owner_native_and_previous(self):
        source = 'Set the Master Key'
        h = locres.native_hash(source)
        path = self.root/'fix.json'
        group = dict(pak='T',slot='S',source=source,native_hash=h,keys=['K'],
                     previous='设置主密钥',translation='设置主控钥匙',reason='test')
        path.write_text(json.dumps([group]),encoding='utf-8')
        for owner, en, zh, expected in [
            (['T'],(h,source),(h,group['previous']),'apply'),
            (['Q'],(h,source),(h,group['previous']),'absent'),
            (['T','Q'],(h,source),(h,group['previous']),'shared_table'),
            (['T'],(h+1,source),(h,group['previous']),'changed'),
            (['T'],(h,source),(h,'新官中'),'changed'),
            (['T'],(h,source),(h,group['translation']),'already_fixed'),
        ]:
            with self.subTest(expected=expected):
                fixes, report = official.resolve_fixes(path,{'S':{'en':{'K':en},'zh':{'K':zh}}},
                                                        {'S':owner},LOCALES)
                self.assertEqual(report[0][0],expected)
                self.assertEqual(bool(fixes),expected=='apply')

    def test_known_bad_pair_blocked_in_old_memory_glossary_manual_and_pak(self):
        ns = audit_repair._load_colab_namespace(self.root,'test.zip','test')
        s, bad = 'Set the Master Key', '设置主密钥'
        sid, h = text_sha16(s),locres.native_hash(s)
        strings = {sid:dict(s=s,de='',scopes=['dlc'],paks=['A'])}
        d = {'A.locres':dict(pak='A',entries=[['N/K',h,None,sid]])}
        ns['MANUAL_CSV'].write_text('source,zh\n'+s+','+bad+'\n',encoding='utf-8')
        if not qa_check.REPAK.is_file():
            self.skipTest('tools/repak.exe not present')
        prior = ns['build_pak_from_resources']('old.pak',{'A.locres':{'N/K':(h,bad)}},qa_check.REPAK)
        prior.replace(self.root/'imports'/'old.pak')
        plan = ns['compute_work_plan'](strings,d,{'mods':{}},{sid:bad},{s:bad},
            term_overrides={s:bad},use_imported_paks=True,repak_bin=qa_check.REPAK)
        self.assertNotIn(s,plan['manual_map'])
        self.assertNotIn(s,plan['glossary_exact_map'])
        self.assertNotIn(('A.locres','N/K'),plan['imported_slot_key'])
        self.assertNotEqual(plan['resolved'].get(sid),bad)

    def test_long_txt_keys_stale_control_characters_and_assets(self):
        archive, edits = self.root/'input.zip', self.root/'edits.csv'
        s = 'You can also hold Left Bumper to release the brakes'
        t = 'Observe Brake Pipe pressure reduction\t\t\t'
        sid, tid = text_sha16(s),text_sha16(t)
        h = locres.native_hash(s)
        data = dict(meta={'bundle_mode':'full','binary_mode':'separate'},
                    strings={sid:dict(s=s,de='',paks=['A','B'],scopes=['dlc']),
                             tid:dict(s=t,de='',paks=['A'],scopes=['dlc'])},
                    dlc_tables={'A.locres':dict(pak='A',entries=[['A/1',h,None,sid],['A/2',h,None,sid],
                                                               ['A/3',locres.native_hash(t),None,tid]]),
                                'B.locres':dict(pak='B',entries=[['B/1',h,None,sid]])},
                    glossary={},curated_overrides={},official_memory={},mod_tables={'mods':{}})
        with ZipFile(archive,'w') as z:
            for name,payload in data.items():
                z.writestr(name+'.json',json.dumps(payload))
            z.writestr('binary_patches/Title.uexp',b'example')
        folder = self.root/'txt_by_dlc'
        folder.mkdir()
        (folder/'A.txt').write_text(f'EN: {s}\nZH: 甲包译文\nEN: {t}\nZH: 观察列车管压力下降\n', encoding='utf-8')
        (folder/'B.txt').write_text(f'EN: {s}\nZH: 乙包译文\n',encoding='utf-8')
        with edits.open('w',encoding='utf-8',newline='') as f:
            w = csv.writer(f)
            w.writerow('scope pak slot key hash source zh'.split())
            w.writerow(['dlc','A','A.locres','A/1',h,s,'逐键定稿'])
            w.writerow(['dlc','A','A.locres','A/2',h+1,s,'过期定稿'])
        out = self.root/'result'
        pack_from_txt.pack_from_txt(archive,self.root,out,scope='dlc',overrides=edits)
        packed = qa_check.unpack_locres_map(out/'TSW7-ZH-DLC.pak')
        self.assertTrue((out/'TSW7-ZH-Assets.pak').is_file())
        self.assertEqual(packed['A.locres']['A/1'],(h,'逐键定稿'))
        self.assertEqual(packed['A.locres']['A/2'],(h,'甲包译文'))
        self.assertEqual(packed['B.locres']['B/1'],(h,'乙包译文'))
        self.assertEqual(packed['A.locres']['A/3'][1],'观察列车管压力下降\t\t\t')

    def test_scoped_long_approval_never_fills_other_pak(self):
        ns = audit_repair._load_colab_namespace(self.root,'test.zip','test')
        s = 'Check the equipment in the rear vehicle before proceeding'
        sid,h = text_sha16(s),locres.native_hash(s)
        strings = {sid:dict(s=s,de='',scopes=['dlc'],paks=['A','B'])}
        d = {p+'.locres':dict(pak=p,entries=[['N/K',h,None,sid]]) for p in ('A','B')}
        ns['MANUAL_CSV'].write_text('scope,pak,source,zh\ndlc,A,'+s+',甲包限定\n',encoding='utf-8')
        pak, = ns['pack_outputs'](strings,d,{'mods':{}},{},{},bundle_mode='dlc',scope='dlc',
                                  allow_partial=True,repak_bin=qa_check.REPAK)
        tables = qa_check.unpack_locres_map(pak)
        self.assertEqual(tables['A.locres']['N/K'],(h,'甲包限定'))
        self.assertEqual(tables['B.locres']['N/K'],(h,s))
        with (pak.parent/'fallback.csv').open(encoding='utf-8-sig',newline='') as f:
            self.assertEqual([row['pak'] for row in csv.DictReader(f)],['B'])
