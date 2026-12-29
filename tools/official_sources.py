"""Versioned reference snapshots and exact, reversible corrections for stock tables."""
import csv
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from tools.filter_official import assess, dump_csv
from tools.locres import native_hash
from tools.text_ops import TOKEN, HAN, check_fixed_text_domain_issues, check_hard_p1_issues, text_sha16

ROOT = Path(__file__).resolve().parents[1]
PREFIX = 'TS2Prototype-WindowsNoEditor-'


def resolve_fixes(path, catalog, owners, locales):
    """Apply only against an exact source/target snapshot. Never search by SID alone."""
    results = {}
    audit = []
    seen = set()
    for group in json.loads(path.read_text(encoding='utf-8')):
        pak, slot = group['pak'], group['slot']
        src, old, new = group['source'], group['previous'], group['translation']
        h = group['native_hash']
        p1_bad = check_hard_p1_issues(src, new)
        dom_bad = check_fixed_text_domain_issues(src, new, stage='extract_official')
        if not new.strip() or TOKEN.findall(src) != TOKEN.findall(new) or native_hash(src) != h or p1_bad or dom_bad:
            raise ValueError(f'无效修复项 {slot}: {src!r} (p1={p1_bad}, domain={dom_bad})')
        tables = catalog.get(slot, {})
        for key in group['keys']:
            uid = (slot, key)
            if uid in seen:
                raise ValueError(f'重复修复键 {uid}')
            seen.add(uid)
            source = next((tables[l][key] for l in locales[:3] if key in tables.get(l, {})), None)
            current = next((tables[l][key] for l in locales[3:] if key in tables.get(l, {})), None)
            if len(owners.get(slot, ())) > 1:
                state = 'shared_table'
            elif pak not in {name.removeprefix(PREFIX) for name in owners.get(slot, ())}:
                state = 'absent'
            elif source != (h, src) or current != (h, old):
                state = 'already_fixed' if source == (h, src) and current == (h, new) else 'changed'
            else:
                state = 'apply'
                results[uid] = new
            audit.append([state,pak,slot,key,h,src,old,new,group['reason']])
    return results, audit


def evidence_rows(catalog, core, owners, select, locales):
    for category, tables_by_slot in (('DLC',catalog), ('core',core)):
        for slot, tables in sorted(tables_by_slot.items()):
            names = owners.get(slot, ())
            # Shared slots are excluded by assess (no single-owner table state).
            pak = '|'.join(sorted(name.removeprefix(PREFIX) for name in names)) if names else 'TS2Prototype-WindowsNoEditor'
            zh = select(tables, locales[3:])
            for key, (h, src) in select(tables, locales[:3]).items():
                candidate = zh.get(key)
                if not candidate or candidate[0] != h or not HAN.search(candidate[1]) or not src.strip():
                    continue
                de = tables.get('de', {}).get(key)
                yield (category,pak,slot,key,h,
                       next(l for l in locales[:3] if key in tables.get(l, {})),
                       next(l for l in locales[3:] if key in tables.get(l, {})),
                       src,de[1] if de and de[0] == h else '',candidate[1],
                       int(TOKEN.findall(src) == TOKEN.findall(candidate[1])))


def build_reference(folder, catalog, core, owners, select, locales, classification,
                    memory, applied, policy, keep_db=True, donors=None):
    folder.mkdir(parents=True, exist_ok=True)
    states = {}
    corrected_slots = {slot for slot, _ in applied}
    for slot, tables in catalog.items():
        if len(owners[slot]) != 1:
            continue
        pak = next(iter(owners[slot])).removeprefix(PREFIX)
        missing, fixes = classification[slot]
        zh = select(tables, locales[3:])
        stale = any(k in zh and zh[k][0] != h for k,(h,_) in select(tables, locales[:3]).items())
        states[pak, slot] = ('unlocalized' if missing else 'official_fix' if fixes or slot in corrected_slots
                             else 'official_stale' if stale else 'official_ok')
    tmp = folder / 'official_evidence.tmp'
    with closing(sqlite3.connect(tmp if keep_db else ':memory:')) as db:
        db.execute('DROP TABLE IF EXISTS evidence')
        db.execute('CREATE TABLE evidence(id INTEGER PRIMARY KEY,kind,pak,slot,loc_key,native_hash,src_lang,zh_lang,source,de,zh,format_ok)')
        db.executemany('INSERT INTO evidence VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?)',
                       evidence_rows(catalog, core, owners, select, locales))
        decisions = [] if keep_db else None
        kept, reasons, counts, detail, bad, eligible = assess(db, states, memory, policy, decisions)
        if donors is not None:
            donors.update({sid: sorted(eligible[sid]) for sid in kept})
        if keep_db:
            db.execute('CREATE TABLE decisions(id INTEGER PRIMARY KEY,sid,status)')
            db.executemany('INSERT INTO decisions VALUES (?,?,?)',
                           ((idx,sid,reasons[sid] if status=='candidate' else status)
                            for idx,sid,status in decisions))
            db.execute("CREATE VIEW approved AS SELECT d.sid,e.* FROM evidence e JOIN decisions d "
                       "ON e.id=d.id WHERE d.status='keep'")
            db.execute('CREATE INDEX by_source ON evidence(source,zh,pak)')
            db.execute('CREATE TABLE origins(sid,source,zh,pak,PRIMARY KEY(sid,pak))')
            db.executemany('INSERT INTO origins VALUES (?,?,?,?)',
                           ((sid,src,kept[sid],p) for (src,) in db.execute('SELECT DISTINCT source FROM evidence')
                            for sid in [text_sha16(src)] if sid in kept for p in sorted(eligible[sid])))
            db.execute('CREATE VIEW valid AS SELECT * FROM evidence WHERE format_ok=1')
            db.commit()
            if db.execute('PRAGMA quick_check').fetchone() != ('ok',):
                raise RuntimeError('官中数据库校验失败')
    if keep_db:
        tmp.replace(folder / 'official_evidence.sqlite')
    dump_csv(folder/'blocked_keys.csv', ['pak','slot','key','hash','source','de','zh','reason'], sorted(bad))
    dump_csv(folder/'sources.csv', ['pak','state','keys'], ([p,s,c] for (p,s),c in sorted(detail.items())))
    return kept, dict(evidence=dict(counts), memory=dict(Counter(reasons.values())), policy=policy)
