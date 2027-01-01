"""Small, reviewed railway vocabulary. Only the approved view can supply evidence."""
import csv
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from tools.filter_official import dump_csv
from tools.text_ops import decompose_service, is_polysemous_ctx_term, is_valid_translation

SOURCE = Path(__file__).resolve().parents[1]/'kb/dictionaries'/'rail_terms.tsv'
ALIASES = {'Manchester Picc':'Manchester Piccadilly', 'Birmingham NS':'Birmingham New Street'}


def terms(path=SOURCE):
    with path.open(encoding='utf-8-sig',newline='') as stream:
        result = {}
        for item in csv.DictReader(stream, delimiter='\t'):
            domain,en,zh = (item[k].strip() for k in ('domain','en','zh'))
            if (en.casefold() in result or not is_valid_translation(en,zh)
                    or domain not in {'station','operation','cab','traction','brake'}
                    or (domain != 'station' and is_polysemous_ctx_term(en))):
                raise ValueError(f'重复、歧义或无效术语 {en}')
            result[en.casefold()] = (domain,en,zh)
        general_count = sum(1 for dom, _en, _zh in result.values() if dom != 'station')
        station_count = len(result) - general_count
        if general_count > 180:
            raise ValueError('新增通用铁路术语超过 180 条，请先审查重叠和适用范围')
        if station_count > 1000:
            raise ValueError('新增专用站名超过 1000 条，请先审查重叠和适用范围')
        return result


def build_terms(folder, strings, dictionaries, with_db):
    selected = terms()
    records = defaultdict(list)
    priorities = Counter()
    holdout = set()
    for sid,r in strings.items():
        d = decompose_service(r['s'])
        if d:
            priorities.update([d['origin'],d['destination']])
    # A reproducible acceptance set, never mined as examples or added to the glossary.
    groups = defaultdict(list)
    for sid,r in sorted(strings.items()):
        s = r['s']
        if s.strip().casefold() in selected or len(s)<8:
            continue
        group = ('service' if decompose_service(s) else 'mod' if 'mod' in r['scopes']
                 else 'operation' if re.search(r'brake|power|door|lever|switch|cab|signal|reverser',s,re.I)
                 else 'prose' if len(s)>100 else 'other')
        if len(groups[group]) < 60:
            groups[group].append([group,sid,r['paks'][0],s,'',''])
            holdout.add(s)
    dump_csv(folder/'blind_300.csv',['group','sid','pak','source','reference','notes'],
             [r for group in sorted(groups) for r in groups[group]])
    dump_csv(folder/'top_endpoints.csv',['source','services','decision'],
             ([s,n,'station' if s.casefold() in selected and selected[s.casefold()][0]=='station'
               else 'existing_or_review'] for s,n in priorities.most_common(100)))
    with_db = bool(with_db and (folder / 'official_evidence.sqlite').is_file())
    if with_db:
        words = defaultdict(list)
        station_keys = {k for k, (dom, _en, _zh) in selected.items() if dom == 'station'}
        for key in selected:
            words[ALIASES.get(selected[key][1],key).casefold()].append(key)
        pattern = re.compile(r'(?<!\w)(?:'+'|'.join(re.escape(k) for k in sorted(words,key=len,reverse=True))+r')(?!\w)',re.I)
        with closing(sqlite3.connect((folder/'official_evidence.sqlite').resolve().as_uri()+'?mode=ro',uri=True)) as db:
            for en,zh,de,pak,slot,key in db.execute('SELECT source,zh,de,pak,slot,loc_key FROM approved ORDER BY id'):
                if en in holdout:
                    continue
                for m in pattern.finditer(en):
                    matched_text = m[0]
                    for term in words.get(matched_text.casefold(),()):
                        if term in station_keys:
                            canonical = ALIASES.get(selected[term][1], selected[term][1])
                            if matched_text != canonical:
                                continue
                            # Skip ordinary English phrase like "Reading Light"
                            if canonical == 'Reading' and re.search(r'\bReading\s+(?:Light|Lamp|Gauge|Indicator)\b', en):
                                continue
                        records[term].append((en,zh,de,pak,slot,key))

    evidence = []
    active = defaultdict(dict)
    for token,(domain,en,zh) in selected.items():
        examples = records.get(token,[])
        # Always include curated rail_terms deterministically across DLC & Mod extraction modes.
        active[domain][en] = zh
        ex = min(examples,key=lambda r:(zh not in r[1],r[0].casefold()!=token,len(r[0]))) if examples else ('',)*6
        state = ('reference' if zh in ex[1] else 'editorial') if examples else ('pending' if with_db else 'curated')
        alt = next((r[1] for r in examples if r[0].casefold()==token and r[1]!=zh),'')
        evidence.append([domain,en,zh,state,len({r[3] for r in examples}),*ex,alt])
    dump_csv(folder/'terms.csv','domain en zh state pak_count example original_zh de pak slot key variant'.split(),evidence)
    dictionaries['stations'] = active.pop('station',{})
    # Explicit assignments only. Newly curated stations need a country before reuse.
    countries = json.loads((SOURCE.parent/'routes.json').read_text(encoding='utf8'))
    dictionaries['station_countries'] = countries.get('stations', {})
    for group in active.values():
        for en,zh in group.items():
            dictionaries['L1'].setdefault(en,zh)
    return dict(count=sum(map(len,active.values()))+len(dictionaries['stations']),
                stations=len(dictionaries['stations']), status=dict(Counter(row[3] for row in evidence)))
