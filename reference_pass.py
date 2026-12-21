"""Offline DTG example selection and optional terminology research for Studio."""
import csv
import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path

# Manually checked against official_evidence.sqlite / approved. Only store
# source SID, translation digest and a donor, never the exported translations.
EXAMPLES = {
    '16c7f45d5bf3e33a': ('f14ef9d71f40f0c7', 'AiredaleWharfedaleLines'),
    'abd225234098c092': ('2ea03bf8d0f71b36', 'AiredaleWharfedaleLines'),
    '92622a74d028da67': ('d4a2d94f9f1c6cb7', 'BR101Expert'),
    '5cbeabf21a29df21': ('1d9c4c24d6733482', 'AiredaleWharfedaleLines'),
    'e8d3175455c13660': ('ed7de1289388a2d7', 'AiredaleWharfedaleLines'),
    'd513bf2c0633d566': ('c996642c09fd4186', 'Artemis'),
    '633133ab3f470d59': ('9d5be5f20e6757e7', 'BRHeavyFreightPack'),
    '6a9a60f20ddd50cd': ('77b164df47edf860', 'BRClass333'),
    'b61fe69d9ab50321': ('5cf6da4cef690594', 'GreatWesternBlue'),
    '40f3d4b97a3d38ff': ('b7c317b44e7c98a9', 'BR101Expert'),
    '61cf6ffdce4796eb': ('29691b347bffb76c', 'BRHeavyFreightPack'),
    '87ea24c7ce1e520f': ('e88550cc56f884ce', 'DarlingtonSaltburn'),
    '1a3e2b56512c128f': ('2add0b62f5237be9', 'BRClass220'),
    '67bbf114a87b47d2': ('a5559620dc53d858', 'ClinchfieldRailroad'),
    '9de5ea817fdc6da5': ('a1d17c905f4125ec', 'BRClass220'),
    'ede2aa7b77026f5b': ('c0d595946eaa1b70', 'DresdenChemnitz'),
    '0635420bf63bcc4a': ('548f30d86f777ea1', 'DresdenLeipzig'),
    '4d3f00fef9496d8a': ('379fcd2e56fa4b1f', 'BremenOldenburg'),
    'c5db74dd262d2d05': ('abd38c24ba9d0e3b', 'BR101Expert'),
    '0b60e173ff4515e9': ('a930a780a83fdace', 'FlyingScotsman'),
    '5825ddc7667a85d6': ('5ec7a3fbdb632543', 'Mittenwaldbahn'),
    '60c63e5eff3d0c71': ('6f364a9a120b0c4b', 'BRHeavyFreightPack'),
    '9809802859d91807': ('8cd23770a0b786fb', 'EastCoastMainline'),
    'bd5579b6c01364d8': ('1b14fd22f3160237', 'BRHeavyFreightPack'),
    'ddf2a0aa59a563cd': ('dd617c00839e0747', 'DresdenLeipzig'),
    '83b5d38eadbd0516': ('d76dc8ea986d0a55', 'FlixTrain'),
    'f7de25f155ab763e': ('876dd02c8d7ce12c', 'BremenOldenburg'),
    '1bba0ab94130366b': ('6caf043651ac78dc', 'BRClass333'),
    'ce3a5e0c46205330': ('1423effd6a1ca5c8', 'DresdenLeipzig'),
    'd54630c2aaba098e': ('c5293079cbbba364', 'DresdenLeipzig'),
    '0b79d2d353e54aec': ('d0d1c6e47f9c7b97', 'NewJourneysKasselWurzburg'),
    '5fce5ad31a500e33': ('f22146c4a49d8c68', 'NewJourneysKasselWurzburg'),
    '86c8f6b54fffada4': ('8cd23770a0b786fb', 'GlossopLine'),
    'ca9264c026752c41': ('80f60aaa6d85ac4b', 'PrestonBlackpool'),
    '01001e7efd577414': ('57289b6896fc2aaf', 'CrossCityLine'),
    '03b82d442f7d5f3e': ('5f5b622cdb12ac79', 'PrestonCarlisle'),
    '04066e3bdaf797a2': ('9837d5387a1f2b38', 'DresdenLeipzig'),
    '434af1dcb0ae6b5e': ('68ce1713aed775ad', 'WCMLSouth'),
    '601886abf2778de1': ('e14fd7173fefed05', 'WCMLSouth'),
    '70e608d44f73fb0d': ('80cb7e5184b9f04f', 'WCMLSouth'),
    '7f45aedfe2fcf23b': ('fd6fb3e1435feb0c', 'BR101Expert'),
    '48f8eaab84fb8438': ('85fa4a889e408f11', 'NewJourneysKasselWurzburg'),
}

# Meanings checked against public railway sources. These are hints, never TM.
NETWORK_RAIL = 'https://www.networkrail.co.uk/'
VERIFIED = {
    'up slow': ('上行慢线', NETWORK_RAIL+'wp-content/uploads/2025/02/Anglia-Sectional-Appendix-December-2024.pdf#page=57'),
    'down fast': ('下行快线', NETWORK_RAIL+'wp-content/uploads/2025/02/Anglia-Sectional-Appendix-December-2024.pdf#page=57'),
    'up fast': ('上行快线', NETWORK_RAIL+'wp-content/uploads/2025/02/Anglia-Sectional-Appendix-December-2024.pdf#page=57'),
    'down slow': ('下行慢线', NETWORK_RAIL+'wp-content/uploads/2025/02/Anglia-Sectional-Appendix-December-2024.pdf#page=57'),
    'DSD': ('司机安全装置，保留 DSD','https://assets.publishing.service.gov.uk/media/69415e1c1d8a56d23b7f0aec/R092025_251217_London_Bridge_v2.pdf#page=35'),
    'TPWS': ('列车防护与警告系统，保留 TPWS',NETWORK_RAIL+'wp-content/uploads/2022/01/Network-Statement-2023.pdf#page=34'),
    'turnback': ('折返', NETWORK_RAIL+'wp-content/uploads/2019/05/2003-annual-return.pdf#page=171'),
    'stabling': ('停放列车', NETWORK_RAIL+'wp-content/uploads/2025/02/Anglia-Sectional-Appendix-December-2024.pdf#page=53'),
    'ECS': ('空车回送，保留 ECS', NETWORK_RAIL+'wp-content/uploads/2026/05/Congested-Infrastructure-Report-Willenhall.pdf#page=5'),
    'OLE': ('架空接触网设备，保留 OLE', NETWORK_RAIL+'rail-travel/delays-explained/overhead-line-equipment-failures/'),
    'RHTT': ('轨面处理列车，保留 RHTT', NETWORK_RAIL+'wp-content/uploads/2019/05/Western-Route-WRCCA-Plan.pdf#page=34'),
    'Right Away': ('准许发车/发车信号', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/signalling/'),
    'TRTS': ('列车准备发车按钮，保留 TRTS', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/signalling/'),
    'TDEU': ('列车发车设备单元，保留 TDEU', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/signalling/'),
    'PICOP': ('封锁区施工负责人，保留 PICOP', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/'),
    'MOM': ('移动运营经理，保留 MOM', NETWORK_RAIL+'running-the-railway/'),
    'Feather': ('羽状进路表示器', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/signalling/'),
}
# Curated research allowlist for lookup_terms().
RESEARCH = ('AWS','DRA','ETCS','TMD','CSD','PIS','DOO','TASS','PZB',
            'LZB','SIFA','GSM-R','HST','shunting','headshunt','run round',
            'permissive working','rail replacement','stop marker',
            'guard panel','master controller','vacuum brake','pantograph','reverser',
            'Sperrfahrt','Vlečka','Datacord','FLINER','NBÜ','TDEU','TRTS','PICOP','MOM','Right Away')
_TERM = re.compile(r'(?<!\w)(?:'+'|'.join(re.escape(t) if t.isupper() else '(?i:'+re.escape(t)+')'
                   for t in (*VERIFIED,*RESEARCH))+r')(?!\w)')
_WORDS = re.compile('[a-z]{3,}')
_COMMON = set('and this the you your while for with that will then now can has have are been its into from before after train service move drive this driving next please use set using all any not'.split())
_OPPOSITES = [('open','close'),('unlock','lock'),('release','apply'),('on','off'),
              ('raise','lower'),('forward','reverse'),('left','right'),('couple','uncouple')]


def _features(src):
    words = set(re.findall('[a-z]+',src.lower()))
    return words, (set(_WORDS.findall(src.lower())) - _COMMON)


def checked_examples(strings, memory, policy, blocked):
    pairs = []
    for sid,(digest,pak) in EXAMPLES.items():
        src = strings.get(sid,{}).get('s','')
        zh = memory.get(sid,'')
        if not src or not zh or pak in policy.get('hold_paks',{}) or blocked(src,zh):
            continue
        if any(hashlib.sha256(s.encode()).hexdigest()[:16]!=h for s,h in ((src,sid),(zh,digest))):
            continue
        words,features = _features(src)
        pairs.append((src,zh,pak,words,features))
    return pairs


def closest_example(source, pairs, terms):
    if not pairs or len(source)<35 or len(source)>500 or len(source.split())<6:
        return
    words, features = _features(source)
    winner, best = None, 0.0
    for src,zh,pak,other,tokens in pairs:
        # A style example naming a different destination can reverse a service.
        # Replace both endpoints before comparing and before sending it.
        route = re.fullmatch(r'((?:Drive|Operate)(?: part of)? this .+?) from (.+?) to (.+?)\.',src)
        if route:
            if not re.search(r'\bfrom\b.+\bto\b',source,re.I) or 'from' not in words:
                continue
            src = route[1]+' from A to B.'
            zh = re.sub(r'从.+?(开往|开到)[^，。]+',r'从A\1B',zh)
            if '从A' not in zh:
                continue
            other,tokens = _features(src)
        if any(k in other and k not in words for k in (
                'before','after','until','then','siding','depart','boarding','passenger','empty',
                'ballast','manifest','express','morning','freight','part','station','platform',
                'key','brake','brakes','doors','power','camera','speed','menu','switch',
                'headlights','denied','shutdown','restart','emergency','lock','control','direction',
                'auxiliary','charging','release','reverser','battery','drive','driving','activate')):
            continue
        common = features & tokens
        if (len(common)<2 and not (route and common)) or source.casefold()==src.casefold():
            continue
        score = 2*len(common)/(len(features)+len(tokens))
        if score < (0.22 if route else 0.42) or score<=best or (('not' in words)!=('not' in other)):
            continue
        if any((a in words and b in other and a not in other) or
               (b in words and a in other and b not in other) for a,b in _OPPOSITES):
            continue
        if any(en.lower() in src.lower() and val not in zh for en,val in terms.items()):
            continue
        best, winner = score, (src,zh,pak)
    return winner


def lookup_terms(terms, cache_path, limit, get=None):
    """Search links for review only. No snippets or page contents reach prompts."""
    import requests
    get = get or requests.get
    try:
        cache = json.loads(cache_path.read_text(encoding='utf8'))
        if not isinstance(cache,dict):
            cache = {}
    except (OSError,ValueError):
        cache = {}
    budget = max(0,min(20,int(limit)))
    cache = {key:[url for url in urls if isinstance(url,str) and re.fullmatch(
        r'https://en\.wikipedia\.org/\?curid=\d+',url)] for key,urls in cache.items()
        if key in RESEARCH and isinstance(urls,list)}
    for term in terms:
        if term not in RESEARCH or term in cache or budget==0:
            continue
        budget -= 1
        try:
            response = get('https://en.wikipedia.org/w/api.php',
                           params=dict(action='query',list='search',srsearch=f'"{term}" railway',
                                       srlimit=2,srprop='',format='json'),
                           headers={'User-Agent':'TSWLocStudio/7 (https://github.com/r11234567/tsw-cn)'},
                           timeout=(3,6),allow_redirects=False)
            response.raise_for_status()
            hits = response.json()['query']['search']
            cache[term] = ['https://en.wikipedia.org/?curid='+str(int(h['pageid'])) for h in hits[:2]]
            cache_path.write_text(json.dumps(cache,indent=2),encoding='utf8')
        except (requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
            print('联网检索暂停，继续使用离线资料',type(exc).__name__)
            break
        if get is requests.get:
            time.sleep(1)
    return cache


def prepare_references(runtime,data,*,online=False,limit=8):
    strings,dlc,mods,memory,glossary = data
    plan = runtime['compute_work_plan'](*data)
    root = Path(runtime['OUTPUT_DIR'])
    root.mkdir(parents=True,exist_ok=True)
    policy = runtime.get('META',{}).get('reference_v4',{}).get('policy',{})
    blocked = runtime['_blocked_pair']
    pairs = checked_examples(strings,memory,policy,blocked) if (
        runtime.get('USE_OFFICIAL_EXAMPLES',True) and runtime.get('REUSE_OFFICIAL_TM',True)) else []
    counts = Counter()
    per_route = Counter()
    normalized = {t.casefold():t for t in (*RESEARCH,*VERIFIED)}
    for wid in plan['individual_queue']:
        sid,pak,region,*_ = plan['item_meta'][wid]
        src = strings[sid]['s']
        for term in set(_TERM.findall(src)):
            name = normalized[term.casefold()]
            if name in VERIFIED and region!='uk':
                continue
            if not any(k.casefold()==term.casefold() for k in plan['match_terms_for'](src,region,pak)):
                counts[region,name] += 1
                per_route[pak,name] += 1
    profiles = runtime.get('META',{}).get('routes',{}).get('profiles',{})
    with (root/'route_research.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w = csv.writer(f)
        w.writerow(('pak','country','line','era','operator','source','term','count'))
        for (pak,term),n in per_route.most_common():
            p = profiles.get(pak,{})
            w.writerow((pak,runtime['route_country'](pak),*(p.get(k,'') for k in ('line','era','operator','source')),term,n))
    queries = list(dict.fromkeys(t for (reg,t),n in counts.most_common() if t in RESEARCH and (reg != 'uk' or t not in VERIFIED)))
    links = lookup_terms(queries,root/'search_cache.json',limit if online else 0)
    reviewed = {('uk',k):v for k,v in VERIFIED.items()}
    # Only explicit, region-specific approvals. Missing or conflicting records have no effect.
    path = Path(runtime['LIB_DIR'])/'reviewed_terms.csv'
    if path.is_file():
        conflicts = set()
        with path.open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f):
                region,term,zh,url = (row.get(k,'') or '' for k in ('region','term','zh','url'))
                key = region,term
                if (term not in RESEARCH or region not in ('uk','us','de_at','cz')
                        or row.get('approved')!='yes' or not url.startswith('https://')
                        or not re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9 （）/-]{2,24}',zh)
                        or not re.search(r'[\u3400-\u9fff]',zh) or blocked(term,zh)):
                    continue
                if key in reviewed and reviewed[key][0]!=zh:
                    conflicts.add(key)
                reviewed[key] = (zh,url)
        for key in conflicts:
            reviewed.pop(key,None)
    with (root/'term_research.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w = csv.writer(f)
        w.writerow(('region','term','count','zh','url','approved','search_links'))
        for key,n in counts.most_common():
            zh,url = reviewed.get(key,('',''))
            w.writerow((*key,n,zh,url,'yes' if zh else '',' '.join(links.get(key[1],[]))))
    with (root/'official_examples.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w = csv.writer(f)
        w.writerow(('source','zh','donor'))
        w.writerows(p[:3] for p in pairs)
    unknowns_by_pak = extract_unknown_route_terms(plan, strings)
    draft_files = research_route_unknowns(
        unknowns_by_pak, root/'unknown_search_cache.json', root, online=online, limit=limit
    )
    total_unknowns = sum(len(v) for v in unknowns_by_pak.values())
    print(f'预审完成 | 官中例句 {len(pairs)} | 术语候选 {len(counts)} | 已核实 {len(counts.keys() & reviewed.keys())} | 未知专名 {total_unknowns} ({len(draft_files)} 条线草案) | {root}')

    def enrich(row,src,region):
        terms = row.get('terms',{})
        for term in _TERM.findall(row['src']):
            key = region,normalized[term.casefold()]
            if key in reviewed and not any(term.casefold() in k.casefold() for k in terms):
                meaning = reviewed[key][0]
                if not blocked(term,meaning):
                    row.setdefault('rail_ref',{})[term] = meaning
        allowed = pairs
        if runtime.get('META',{}).get('reference_v4'):
            country = row.get('ctx','').split(' | ')[0].lower()
            donors = runtime['META'].get('official_donors', {})
            countries = runtime['META'].get('routes', {}).get('countries', {})
            allowed = [p for p in pairs if countries.get(p[2]) == country
                       and p[2] in donors.get(hashlib.sha256(p[0].encode()).hexdigest()[:16],())]
        ex = closest_example(src,allowed,terms) if not any(t in row['src'] for t in ('⟦','{','<')) else None
        if ex:
            row['style'] = {'en':ex[0],'zh':ex[1]}
    runtime['ENRICH_REFERENCE'] = enrich
    return plan


_ACRONYM_CAND_RE = re.compile(r'(?<![A-Za-z0-9])[A-Z][A-Z0-9-]{2,6}(?![A-Za-z0-9])')
_DIACRITIC_CAND_RE = re.compile(
    r'[A-Za-z]*[ÁÉÍÓÚÝáéíóúýČčĎďĚěŇňŘřŠšŤťŮůŽžÄÖÜäöüß][A-Za-zÁÉÍÓÚÝáéíóúýČčĎďĚěŇňŘřŠšŤťŮůŽžÄÖÜäöüß]{2,}'
)
_PLACE_PHRASE_RE = re.compile(
    r'\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){0,2}\s+(?:Siding|Sidings|Junction|Depot|Yard|Terminal|Portal|Loop|Crossing|Viaduct|Harbour|FLT|FLINER))\b'
)
_ACRONYM_STOP = {
    'THE','AND','FOR','YOU','ARE','NOT','ALL','OUT','OFF','SET','RUN','USE','NOW','ONE','TWO',
    'CAB','MAX','MIN','MPH','KPH','HUD','DLC','MOD','TSW','USA','UK','AI','OK','ON','TO','IN',
    'BR','DB','GB','US','AT','DE','CZ','EU','AC','DC','HP','KW','KV','HZ','MM','KM','AM','PM',
}
_REGION_QUERY_CTX = {
    'uk': 'UK railway',
    'de_at': 'Deutsche Bahn railway',
    'cz': 'Czech railway',
    'us': 'railroad',
}


def extract_unknown_route_terms(plan, strings, *, min_freq: int = 1, max_per_route: int = 40) -> dict[str, list[dict]]:
    """Dynamically extract per-route unknown acronyms, foreign rail words, and facility names not yet in dictionaries."""
    item_meta = plan.get('item_meta', {})
    match_fn = plan.get('match_terms_for')
    known_fixed = {t.casefold() for t in (*VERIFIED, *RESEARCH)}
    per_pak: dict[str, Counter] = {}
    meta_info: dict[tuple[str, str], dict] = {}

    for wid in plan.get('individual_queue', ()):
        if wid not in item_meta:
            continue
        sid, pak, region, *_ = item_meta[wid]
        src = (strings.get(sid) or {}).get('s', '')
        if not src:
            continue
        matched_lower = {k.casefold() for k in (match_fn(src, region, pak) if match_fn else {})}
        cands: list[tuple[str, str]] = []
        for tok in set(_ACRONYM_CAND_RE.findall(src)):
            if tok in _ACRONYM_STOP or tok.isdigit() or re.fullmatch(r'\d[A-Z]\d{2}', tok):
                continue
            if tok.casefold() not in known_fixed and tok.casefold() not in matched_lower:
                cands.append((tok, 'acronym'))
        for tok in set(_DIACRITIC_CAND_RE.findall(src)):
            if tok.casefold() not in known_fixed and tok.casefold() not in matched_lower:
                cands.append((tok, 'foreign'))
        for phrase in set(_PLACE_PHRASE_RE.findall(src)):
            if phrase.casefold() not in known_fixed and phrase.casefold() not in matched_lower:
                cands.append((phrase, 'facility'))
        for term, kind in cands:
            per_pak.setdefault(pak, Counter())[term] += 1
            meta_info.setdefault((pak, term), {'kind': kind, 'region': region, 'sample': src[:120]})

    out: dict[str, list[dict]] = {}
    for pak, cnt in sorted(per_pak.items()):
        rows = []
        for term, n in cnt.most_common(max_per_route):
            if n < min_freq:
                continue
            info = meta_info[(pak, term)]
            rows.append({'term': term, 'kind': info['kind'], 'region': info['region'], 'count': n, 'sample': info['sample']})
        if rows:
            out[pak] = rows
    return out


def _wiki_lookup_with_zh(term: str, region: str, get) -> dict:
    """Query Wikipedia search + Chinese langlink for a single railway term/facility."""
    q_ctx = _REGION_QUERY_CTX.get(region, 'railway')
    headers = {'User-Agent': 'TSWLocStudio/7 (https://github.com/r11234567/tsw-cn)'}
    resp = get(
        'https://en.wikipedia.org/w/api.php',
        params=dict(action='query', list='search', srsearch=f'"{term}" {q_ctx}', srlimit=2, srprop='snippet', format='json'),
        headers=headers,
        timeout=(3, 6),
        allow_redirects=False,
    )
    resp.raise_for_status()
    hits = resp.json().get('query', {}).get('search', [])
    if not hits:
        return {'zh_wiki': '', 'url': '', 'snippet': ''}
    top = hits[0]
    pageid = int(top['pageid'])
    url = f'https://en.wikipedia.org/?curid={pageid}'
    snippet = re.sub(r'<[^>]+>', '', top.get('snippet', '')).strip()[:160]
    zh_wiki = ''
    try:
        r_zh = get(
            'https://en.wikipedia.org/w/api.php',
            params=dict(action='query', pageids=str(pageid), prop='langlinks', lllang='zh', format='json'),
            headers=headers,
            timeout=(3, 6),
            allow_redirects=False,
        )
        r_zh.raise_for_status()
        pages = r_zh.json().get('query', {}).get('pages', {})
        ll = pages.get(str(pageid), {}).get('langlinks', [])
        if ll:
            zh_wiki = ll[0].get('*', '')
    except Exception:
        pass
    return {'zh_wiki': zh_wiki, 'url': url, 'snippet': snippet}


def research_route_unknowns(
    unknowns_by_pak: dict[str, list[dict]],
    cache_path: Path,
    out_dir: Path,
    *, 
    online: bool = False,
    limit: int = 15,
    get=None,
) -> dict[str, Path]:
    """Optionally web-ground unknown per-route terms via Wikipedia + zh langlinks and emit reviewable L3_dlc drafts."""
    import requests
    get = get or requests.get
    try:
        cache = json.loads(cache_path.read_text(encoding='utf8'))
        if not isinstance(cache, dict):
            cache = {}
    except (OSError, ValueError):
        cache = {}

    budget = max(0, min(40, int(limit))) if online else 0
    draft_dir = out_dir / 'l3_drafts'
    draft_files: dict[str, Path] = {}
    csv_rows: list[tuple] = []

    for pak, items in sorted(unknowns_by_pak.items()):
        draft_obj: dict[str, dict] = {}
        for item in items:
            term, region = item['term'], item['region']
            ck = f'{region}::{term}'
            info = cache.get(ck)
            if info is None and budget > 0:
                budget -= 1
                try:
                    info = _wiki_lookup_with_zh(term, region, get)
                    cache[ck] = info
                    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding='utf8')
                except (requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
                    print('未知专名联网预研暂停，继续离线生成草案:', type(exc).__name__)
                    budget = 0
                    info = {'zh_wiki': '', 'url': '', 'snippet': ''}
                if get is requests.get:
                    time.sleep(0.5)
            info = info or {'zh_wiki': '', 'url': '', 'snippet': ''}
            draft_obj[term] = {
                'zh_suggested': info.get('zh_wiki', ''),
                'kind': item['kind'],
                'count': item['count'],
                'url': info.get('url', ''),
                'snippet': info.get('snippet', ''),
                'sample': item['sample'],
            }
            csv_rows.append((pak, region, item['kind'], term, item['count'], info.get('zh_wiki', ''), info.get('url', ''), info.get('snippet', '')))
        if draft_obj:
            draft_dir.mkdir(parents=True, exist_ok=True)
            dp = draft_dir / f'{pak}_draft.json'
            dp.write_text(json.dumps(draft_obj, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
            draft_files[pak] = dp

    if csv_rows:
        with (out_dir / 'unknown_terms_draft.csv').open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f)
            w.writerow(('pak', 'region', 'kind', 'term', 'count', 'zh_suggested', 'url', 'snippet'))
            w.writerows(csv_rows)
    return draft_files
