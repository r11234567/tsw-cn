import json
import sqlite3
import unittest

from tools.filter_official import ROOT, assess, text_sha16
from tools.locres import native_hash


class OfficialFilterTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE evidence(kind,pak,slot,loc_key,native_hash,src_lang,source,de,zh,format_ok)')
        self.tables = {}
        self.policy = json.loads((ROOT / 'data/reference_policy.json').read_text(encoding='utf-8'))
        self.src = 'Cab light'
        self.zh = '驾驶室照明'

    def add(self, pak, state='official_ok', zh=None):
        self.tables[pak, 'slot'] = state
        self.db.execute("INSERT INTO evidence VALUES ('DLC',?,'slot','k',?,'en',?,'',?,1)",
                        (pak, native_hash(self.src), self.src, zh or self.zh))

    def test_shared_but_incorrect_native_hash_is_not_evidence(self):
        self.add('a')
        self.db.execute('UPDATE evidence SET native_hash=1')
        self.assertFalse(self.assess()[0])
        self.add('b')
        self.assertEqual(self.assess()[-1][text_sha16(self.src)], {'b'})

    def assess(self, old=None):
        if old is None:
            old = {text_sha16(self.src):self.zh}
        return assess(self.db, self.tables, old, self.policy)

    def test_hold_does_not_prevent_other_sources(self):
        self.add('RivieraLine')
        self.add('TSW2PaddingtonReading')
        self.add('gap', 'unlocalized')
        self.add('stale', 'official_stale')
        self.assertFalse(self.assess()[0])
        self.add('other')
        self.assertTrue(self.assess()[0])
        self.policy['min_paks'] = 2
        self.assertFalse(self.assess()[0])
        self.add('second')
        self.assertTrue(self.assess()[0])

    def test_duplicate_errors_do_not_pass(self):
        for self.src, self.zh in [('1B05 London Paddington to Swansea','1B05 伦敦帕丁顿到梅登黑德'),
                                  ('Drive this HC service from A to B','驾驶遗产列车'),
                                  ('Insert master key','插入主密钥')]:
            self.add('a')
            self.add('b')
            self.assertFalse(self.assess()[0])

    def test_disputed_text_never_promoted_by_elimination(self):
        self.add('a')
        self.add('RivieraLine', zh='驾驶室灯')
        self.assertFalse(self.assess({})[0])
        with self.assertRaises(ValueError):
            self.assess()

    def test_unknown_table_fails_closed(self):
        self.add('a')
        self.tables.clear()
        self.assertFalse(self.assess()[0])
