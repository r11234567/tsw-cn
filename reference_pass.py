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
    'Relief Line': ('缓行线（英国四线铁路慢线，非制动缓解）', NETWORK_RAIL+'wp-content/uploads/2025/02/Anglia-Sectional-Appendix-December-2024.pdf#page=57'),
    'Up Relief': ('上行缓行线（英国慢线，非制动缓解）', NETWORK_RAIL+'wp-content/uploads/2025/02/Anglia-Sectional-Appendix-December-2024.pdf#page=57'),
    'Down Relief': ('下行缓行线（英国慢线，非制动缓解）', NETWORK_RAIL+'wp-content/uploads/2025/02/Anglia-Sectional-Appendix-December-2024.pdf#page=57'),
    'DSD': ('司机安全装置，保留 DSD','https://assets.publishing.service.gov.uk/media/69415e1c1d8a56d23b7f0aec/R092025_251217_London_Bridge_v2.pdf#page=35'),
    'TPWS': ('列车防护与警告系统，保留 TPWS',NETWORK_RAIL+'wp-content/uploads/2022/01/Network-Statement-2023.pdf#page=34'),
    'AWS Plunger': ('AWS 确认按钮（非塞钉）', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/signalling/'),
    'AWS Ramp': ('AWS 地面感应磁铁（非斜坡）', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/signalling/'),
    'turnback': ('折返', NETWORK_RAIL+'wp-content/uploads/2019/05/2003-annual-return.pdf#page=171'),
    'stabling': ('停放列车', NETWORK_RAIL+'wp-content/uploads/2025/02/Anglia-Sectional-Appendix-December-2024.pdf#page=53'),
    'ECS': ('空车回送，保留 ECS', NETWORK_RAIL+'wp-content/uploads/2026/05/Congested-Infrastructure-Report-Willenhall.pdf#page=5'),
    'OLE': ('架空接触网设备（译为中文）', NETWORK_RAIL+'rail-travel/delays-explained/overhead-line-equipment-failures/'),
    'RHTT': ('轨面处理列车（译为中文）', NETWORK_RAIL+'wp-content/uploads/2019/05/Western-Route-WRCCA-Plan.pdf#page=34'),
    'Right Away': ('准许发车/发车信号', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/signalling/'),
    'TRTS': ('列车准备发车按钮', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/signalling/'),
    'TDEU': ('列车发车设备单元', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/signalling/'),
    'PICOP': ('封锁施工负责人（译为中文，不留英文缩写）', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/'),
    'MOM': ('现场运营主管（译为中文，不留英文缩写）', NETWORK_RAIL+'running-the-railway/'),
    'COSS': ('现场安全负责人（译为中文，不留英文缩写）', NETWORK_RAIL+'running-the-railway/'),
    'Feather': ('羽状进路表示器', NETWORK_RAIL+'running-the-railway/looking-after-the-railway/signalling/'),
    'The Flying Scotsman': ('“苏格兰飞人”号', NETWORK_RAIL+'running-the-railway/'),
    'Pantograph': ('受电弓（统一用受电弓，勿用集电弓）', NETWORK_RAIL+'running-the-railway/'),
}
# Curated research allowlist for lookup_terms().
RESEARCH = ('AWS','DRA','ETCS','TMD','CSD','PIS','DOO','TASS','PZB',
            'LZB','SIFA','GSM-R','HST','shunting','headshunt','run round',
            'permissive working','rail replacement','stop marker',
            'guard panel','master controller','vacuum brake','pantograph','reverser',
            'Sperrfahrt','Vlečka','Datacord','FLINER','NBÜ','TDEU','TRTS','PICOP','MOM','COSS','Right Away')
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
            data_json = response.json()
            if not isinstance(data_json, dict) or 'error' in data_json:
                err_info = (data_json.get('error') or {}).get('code', 'bad_payload') if isinstance(data_json, dict) else type(data_json).__name__
                print('联网检索暂停，继续使用离线资料', err_info)
                break
            hits = [h for h in ((data_json.get('query') or {}).get('search') or []) if isinstance(h, dict) and h.get('pageid')]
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
                if (term not in RESEARCH or region not in ('uk', 'us', 'de_at', 'cz', 'ch', 'nl', 'fr', 'jp', 'ca')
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
    'CAB','MAX','MIN','MPH','KPH','KMH','HUD','DLC','MOD','TSW','USA','UK','AI','OK','ON','TO','IN',
    'BR','DB','GB','US','AT','DE','CZ','EU','AC','DC','HP','KW','KV','HZ','MM','KM','AM','PM',
    'FULL','TAIL','SEAT','TRAIN','BACK','STOP','START','GET','MENU','OPEN','LOCK','LEFT','HIGH',
    'LOW','AUTO','TEST','MAIN','AUX','PARK','IDLE','FAST','SLOW','SAFE','FREE','BUSY','LINE','YARD',
    'PORT','EAST','WEST','PASS','FAIL','WAIT','HOLD','PUSH','PULL','MOVE','TURN','NEXT','PREV','DONE',
    'PLAY','HELP','EXIT','QUIT','SAVE','LOAD','INFO','NOTE','WARN','LAMP','MODE','STEP','HORN','BELL',
    'SAND','DOOR','GEAR','FUEL','TEMP','TIME','DATE','NAME','CODE','TYPE','SIZE','LIST','VIEW','SHOW',
    'HIDE','EDIT','COPY','NONE','BOTH','EACH','MORE','LESS','ONLY','JUST','ALSO','THEN','WHEN','WITH',
    'FROM','INTO','ONTO','OVER','DOWN','HERE','NEAR','SIDE','HEAD','REAR','LAST','NEXT','GOOD','BEST',
    'PBC','AWS','TPWS','PZB','LZB','SIFA','ETCS','AFB','DRA','DSD','MCB','GSM','LED','LCD','GPS',
    'USB','RPM','PSI','BAR','TOC','FOC','DMU','EMU','HST','ECS','FKA','FCA','FNA','HOA','JNA','HKA',
    'FWD','REV','ENG','BRK','TRK','SIG','SW','PWR','BAT','FAN','AIR','OIL','EXT','INT','STD','PRO',
    'BRAKE','CAMERA','HANDLE','COUPLE','DOORS','PAUSE','SPEED','STOPPED','LIGHTS','POWER','SWITCH',
    'SIGNAL','ROUTE','TRACK','CHECK','READY','ENTER','PRESS','RELEASE','APPLY','CLOSE','RIGHT',
    'FRONT','MOTOR','PANEL','RESET','ALERT','SOUND','AUDIO','VIDEO','SETUP','DRIVE','LEVEL','LIMIT','ALARM',
    'START','STOP','OPEN','HOLD','LOCK','NEXT','MENU','AUTO','MANUAL','WARN','TEST','OFF','ON',
    'BACK','EXIT','SAVE','LOAD','PLAY','PAUSE','SKIP','DONE','VIEW','HELP','INFO','SHOW','HIDE',
    'MOVE','TURN','PUSH','PULL','LEFT','DOWN','FULL','HALF','FAST','SLOW','HIGH','LOW','MAIN',
    'MODE','TYPE','NAME','TIME','DATE','PAGE','LIST','ITEM','TEXT','LINE','DOOR','LAMP','BELL',
    'HORN','GEAR','CREW','RAIL','YARD','PORT','WEST','EAST','NORTH','SOUTH','CANCEL',
}
_DOSSIER_TERM_STOPWORDS = {
    'on', 'off', 'set', 'high', 'low', 'fast', 'slow', 'hold', 'both', 'normal',
    'active', 'bright', 'neutral', 'volume', 'forward', 'reverse', 'open', 'close', 'couple',
    'may', 'mar', 'apr', 'lap', 'junction', 'proceed', 'approach', 'clearance', 'northern',
    'guard', 'summit', 'jan', 'feb', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec',
}
_WIKI_RAIL_RE = re.compile(
    r'\b(?:rail|railway|railroad|train|locomotive|station|depot|yard|siding|junction|signal|signalling|'
    r'freight|passenger|traction|pantograph|bogie|coupler|brake|tram|metro|underground|subway|'
    r'british\s+rail|deutsche\s+bahn|ceske\s+drahy|české\s+dráhy|obb|öbb|amtrak|sncf|class\s+\d+|br\s+\d+|'
    r'eisenbahn|bahnhof|bahnstrecke|betriebsbahnhof|lokomotive|triebzug|gleis|stellwerk|notbremse|'
    r'železnic[eí]|nádraží|trať|lokomotiva|vlečka|motorový|dopravna|výhybna|'
    r'chemin\s+de\s+fer|gare|ligne\s+ferroviaire|motrice)\b',
    re.I,
)
_WIKI_NOISE_RE = re.compile(
    r'\b(?:secondary\s+school|high\s+school|college|university|football|soccer|basketball|baseball|'
    r'cricket|rugby|album|singer|musician|actor|actress|film|movie|television|novel|politician|'
    r'bishop|genus\s+of|species\s+of|asteroid|video\s+game\s+character|fictional|'
    r'fußball|sänger|schauspieler|fotbal|zpěvák|herec|chanteur|acteur)\b',
    re.I,
)
_WIKI_DISAMBIG_RE = re.compile(
    r'\((?:disambiguation|begriffsklärung|homonymie|rozcestník|曖昧さ回避)\)'
    r'|\b(?:may\s+refer\s+to|can\s+refer\s+to|steht\s+für|bezeichnet\s+folgende|désigne\s+notamment|může\s+označovat)\b',
    re.I,
)
_REGION_WIKI = {
    'de_at': ('de', 'Eisenbahn'),
    'ch': ('de', 'Eisenbahn Schweiz'),
    'cz': ('cs', 'železnice'),
    'nl': ('nl', 'spoorweg'),
    'fr': ('fr', 'chemin de fer'),
    'jp': ('ja', '鉄道'),
    'ca': ('en', 'Canadian railway'),
    'uk': ('en', 'UK railway'),
    'us': ('en', 'railroad'),
}
_UNTRUSTED_CTRL_RE = re.compile(
    r'<\|[^|<>]{1,32}\|?>|\[/?INST\]|</?(?:think|thought|system|user|assistant|wiki_context|recent_module_translations|start_of_turn|end_of_turn)[^>]*>',
    re.I,
)
DOSSIER_SCHEMA_VERSION = 2
_COMMON_DIACRITIC_STOPWORDS = {
    'über', 'für', 'zurück', 'prüfung', 'überwachung', 'führerstand', 'straße', 'größe', 'höhe',
    'länge', 'nähe', 'während', 'können', 'müssen', 'drücken', 'öffnen', 'schließen', 'lösen',
    'störung', 'türen', 'übergang', 'gültig', 'möglich', 'nächste', 'nächster', 'nächstes',
    'später', 'früher', 'höher', 'größer', 'vollständig', 'zusätzlich', 'überbrückung',
    'très', 'après', 'départ', 'arrêt', 'fermé', 'système', 'sécurité', 'électrique',
    'vérifier', 'régulateur', 'accélération', 'décélération', 'numéro', 'général', 'spécial',
}
_GENERIC_FACILITY_PREFIX_STOP = {
    'north', 'south', 'east', 'west', 'up', 'down', 'main', 'old', 'new', 'upper', 'lower',
    'inner', 'outer', 'fast', 'slow', 'relief', 'goods', 'freight', 'passenger', 'carriage',
    'loco', 'engine', 'train', 'branch', 'line', 'track', 'platform', 'central', 'high', 'low',
}
_PAK_SUFFIX_STRIP_RE = re.compile(
    r'(?:[_-]+(?:route|gameplay|locomotive|loco|rollingstock|scenarios|timetable|audio|core|dlc|pack|v\d+))+$',
    re.I,
)
_PAK_INTERNAL_PREFIX_RE = re.compile(
    r'^[A-Z]{2,5}[_-]+(?=(?:DBB?|OBB|ÖBB|SBB|SNCF|BR|GWR|LNER|LMS|LIRR|NJ|CSX|UP|BNSF|NS|CN|CP|Amtrak|Class|ICE|TGV|Vectron|Taurus|Talent|Flirt|Desiro|Doppelstock|BR\d))',
)
_TITLE_GENERIC_STOP = {
    'the', 'of', 'and', 'to', 'in', 'on', 'at', 'by', 'for', 'a', 'an', 'der', 'die', 'das', 'und',
    'de', 'la', 'le', 'les', 'du', 'des', 'railway', 'railroad', 'rail', 'line', 'station', 'class',
    'br', 'baureihe', 'reihe', 'rh', 'serie', 'série', 'bahnstrecke', 'bahnhof', 'gare', 'ligne',
    'uk', 'us', 'british', 'deutsche', 'bahn',
}


def _clean_pak_query(pak: str) -> str:
    """Strip internal DLC prefixes/suffixes and convert CamelCase/underscores to a clean railway/loco query."""
    s = (pak or '').strip()
    s = re.sub(r'^TS2Prototype-WindowsNoEditor-', '', s, flags=re.I)
    s = _PAK_SUFFIX_STRIP_RE.sub('', s)
    s = _PAK_INTERNAL_PREFIX_RE.sub('', s)
    s = re.sub(r'^DBB[_-]', 'DB ', s)
    s = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', s)
    s = re.sub(r'([a-z])([A-Z])', r'\1 \2', s)
    s = re.sub(r'([A-Za-z])(\d)', r'\1 \2', s)
    s = re.sub(r'(?<=\d)[_-]\d+$', '', s)
    s = re.sub(r'[_-]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def _is_generic_facility_phrase(phrase: str) -> bool:
    parts = [p.lower() for p in re.findall(r'[A-Za-z]+', phrase)]
    if len(parts) <= 1:
        return True
    return all(p in _GENERIC_FACILITY_PREFIX_STOP for p in parts[:-1])


def _norm_wiki_tokens(text: str) -> list[str]:
    cleaned = re.sub(r'\([^)]*\)', ' ', (text or '').casefold())
    return [t for t in re.findall(r'[a-z0-9äöüßáéíóúýčďěňřšťůžàâæçéèêëîïôœùûüÿ]+', cleaned) if len(t) >= 2 or t.isdigit()]


def _title_matches_term(term: str, title: str, *, redirected_from: str = '') -> bool:
    """Verify that a Wikipedia page title (or its redirect source) genuinely refers to the queried term."""
    if not term or not title:
        return False
    term_toks = _norm_wiki_tokens(term)
    title_tok_list = _norm_wiki_tokens(title)
    if not term_toks or not title_tok_list:
        return False
    t_norm = ' '.join(term_toks)
    ti_norm = ' '.join(title_tok_list)
    if t_norm == ti_norm:
        return True
    if redirected_from:
        r_toks = _norm_wiki_tokens(redirected_from)
        if r_toks and ' '.join(r_toks) == t_norm:
            return True
    title_toks = set(title_tok_list)
    # Every numeric model/class identifier (e.g. 15 vs 150, 146 vs 185) must match as a WHOLE token
    term_nums = [tok for tok in term_toks if tok.isdigit()]
    if term_nums and not all(n in title_toks for n in term_nums):
        return False
    core_toks = [tok for tok in term_toks if tok not in _TITLE_GENERIC_STOP]
    if not core_toks:
        core_toks = term_toks
    if len(core_toks) == 1:
        c0 = core_toks[0]
        # Reject prefix/modifier collisions such as 'York' matching 'New York railway station'
        extra_non_generic = [tok for tok in title_tok_list if tok != c0 and tok not in _TITLE_GENERIC_STOP]
        if c0 in title_toks:
            return len(extra_non_generic) == 0
        # Allow compound German/Czech railway names like 'Mittenwaldbahn' containing 'mittenwald'
        if len(c0) >= 5 and any((tok.startswith(c0) or tok.endswith(c0)) for tok in title_tok_list):
            return len(extra_non_generic) <= 1
        return False
    hits = sum(1 for tok in core_toks if tok in title_toks or (len(tok) >= 5 and any(t.startswith(tok) or t.endswith(tok) for t in title_tok_list)))
    # Require all distinctive tokens for 2-token queries, and >=75% for 3+ token queries
    if len(core_toks) == 2:
        return hits == 2
    return hits >= max(2, (len(core_toks) * 3 + 3) // 4)


def _sanitize_untrusted_text(text: str, max_len: int = 220) -> str:
    """Strip LLM control tokens, XML/heading spoofing, and newlines from untrusted external text."""
    s = _UNTRUSTED_CTRL_RE.sub(' ', str(text or ''))
    s = re.sub(r'[【】<>\r\n\t]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()[:max_len]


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
        allow_acronym_lookup = (region or '').lower() in ('de_at', 'cz', 'fr', 'ch', 'nl')
        if allow_acronym_lookup:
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


def _wiki_extract_page(api_url: str, pageid: int, lang: str, headers: dict, get) -> str:
    try:
        r_ex = get(
            api_url,
            params=dict(
                action='query', pageids=str(pageid), prop='extracts',
                exintro='1', explaintext='1', exsentences='4', exchars='520', format='json',
            ),
            headers=headers,
            timeout=(3, 6),
            allow_redirects=False,
        )
        r_ex.raise_for_status()
        pages = r_ex.json().get('query', {}).get('pages', {})
        raw_ex = (pages.get(str(pageid), {}).get('extract') or '').strip()
        if _WIKI_DISAMBIG_RE.search(raw_ex):
            return ''
        return _sanitize_untrusted_text(raw_ex, max_len=480)
    except Exception:
        return ''


def _wiki_lookup_single_lang(term: str, lang: str, q_ctx: str, get) -> dict:
    """Multi-strategy Wikipedia lookup for a single language: exact title (+redirects) -> intitle -> contextual search."""
    empty = {'lang': lang, 'title': '', 'summary': '', 'url': '', 'snippet': ''}
    clean_term = re.sub(r'\s+', ' ', (term or '').strip())
    if not clean_term:
        return empty
    api_url = 'https://' + lang + '.wikipedia.org/w/api.php'
    headers = {'User-Agent': 'TSWLocStudio/7 (https://github.com/r11234567/tsw-cn)'}

    # Strategy 1: Direct title + redirect resolution (zero full-text false matches)
    try:
        r_dir = get(
            api_url,
            params=dict(
                action='query', titles=clean_term, redirects='1', prop='extracts',
                exintro='1', explaintext='1', exsentences='4', exchars='520', format='json',
            ),
            headers=headers,
            timeout=(3, 6),
            allow_redirects=False,
        )
        r_dir.raise_for_status()
        q_obj = r_dir.json().get('query', {})
        pages = q_obj.get('pages', {})
        redirects = q_obj.get('redirects') or []
        redir_from = redirects[0].get('from', '') if redirects else ''
        for pid_s, pdata in pages.items():
            if str(pid_s).startswith('-') or not isinstance(pdata, dict) or 'missing' in pdata:
                continue
            title_s = (pdata.get('title') or '').strip()
            raw_ex = (pdata.get('extract') or '').strip()
            comb = f'{title_s} {raw_ex}'
            if not raw_ex or _WIKI_DISAMBIG_RE.search(comb):
                continue
            if _WIKI_NOISE_RE.search(comb) and not _WIKI_RAIL_RE.search(comb):
                continue
            if _WIKI_RAIL_RE.search(comb) and _title_matches_term(clean_term, title_s, redirected_from=redir_from):
                summary = _sanitize_untrusted_text(raw_ex, max_len=480)
                title = _sanitize_untrusted_text(title_s, max_len=120)
                url = 'https://' + lang + '.wikipedia.org/?curid=' + str(int(pid_s))
                return {'lang': lang, 'title': title, 'summary': summary, 'url': url, 'snippet': summary}
    except Exception:
        pass

    # Strategy 2 & 3: intitle search first, then contextual full-text search — both strictly enforce title overlap
    for srsearch in (f'intitle:"{clean_term}" {q_ctx}', f'"{clean_term}" {q_ctx}'):
        resp = get(
            api_url,
            params=dict(action='query', list='search', srsearch=srsearch, srlimit=5, srprop='snippet', format='json'),
            headers=headers,
            timeout=(3, 6),
            allow_redirects=False,
        )
        resp.raise_for_status()
        hits = resp.json().get('query', {}).get('search', [])
        for cand in hits:
            title_s = (cand.get('title') or '').strip()
            snip_s = re.sub(r'<[^>]+>', '', cand.get('snippet', '')).strip()
            comb = f'{title_s} {snip_s}'
            if _WIKI_DISAMBIG_RE.search(comb):
                continue
            if _WIKI_NOISE_RE.search(comb) and not _WIKI_RAIL_RE.search(comb):
                continue
            if not _title_matches_term(clean_term, title_s):
                continue
            if not (_WIKI_RAIL_RE.search(comb) or title_s.casefold() == clean_term.casefold()):
                continue
            pageid = int(cand['pageid'])
            title = _sanitize_untrusted_text(title_s, max_len=120)
            url = 'https://' + lang + '.wikipedia.org/?curid=' + str(pageid)
            snippet = _sanitize_untrusted_text(snip_s, max_len=240)
            summary = _wiki_extract_page(api_url, pageid, lang, headers, get)
            if not summary:
                if _WIKI_DISAMBIG_RE.search(snippet):
                    continue
                summary = snippet
            if summary and (_WIKI_RAIL_RE.search(f'{title} {summary}') or title_s.casefold() == clean_term.casefold()):
                return {'lang': lang, 'title': title, 'summary': summary, 'url': url, 'snippet': summary}
    return empty


def _wiki_lookup_local(term: str, region: str, get) -> dict:
    """Query local-language Wikipedia (de/cs/fr/ja/en) with strict title validation and English fallback enrichment."""
    lang, q_ctx = _REGION_WIKI.get((region or '').lower(), ('en', 'railway'))
    primary = _wiki_lookup_single_lang(term, lang, q_ctx, get)
    if lang != 'en' and len(primary.get('summary') or '') < 80:
        try:
            en_fallback = _wiki_lookup_single_lang(term, 'en', 'railway', get)
            if len(en_fallback.get('summary') or '') > len(primary.get('summary') or ''):
                return en_fallback
        except Exception:
            pass
    return primary


_wiki_lookup_with_zh = _wiki_lookup_local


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
                    info = _wiki_lookup_local(term, region, get)
                    cache[ck] = info
                    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding='utf8')
                except (requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
                    print('未知专名联网预研暂停，继续离线生成草案:', type(exc).__name__)
                    budget = 0
                    info = {'lang': '', 'title': '', 'summary': '', 'url': '', 'snippet': ''}
                if get is requests.get:
                    time.sleep(0.5)
            info = info or {'lang': '', 'title': '', 'summary': '', 'url': '', 'snippet': ''}
            summary_s = info.get('summary') or info.get('snippet', '')
            draft_obj[term] = {
                'wiki_lang': info.get('lang', ''),
                'wiki_title': info.get('title', ''),
                'summary': summary_s,
                'kind': item['kind'],
                'count': item['count'],
                'url': info.get('url', ''),
                'sample': item['sample'],
            }
            csv_rows.append((pak, region, item['kind'], term, item['count'], info.get('lang', ''), info.get('url', ''), summary_s))
        if draft_obj:
            draft_dir.mkdir(parents=True, exist_ok=True)
            dp = draft_dir / f'{pak}_draft.json'
            dp.write_text(json.dumps(draft_obj, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
            draft_files[pak] = dp

    if csv_rows:
        with (out_dir / 'unknown_terms_draft.csv').open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f)
            w.writerow(('pak', 'region', 'kind', 'term', 'count', 'wiki_lang', 'url', 'snippet'))
            w.writerows(csv_rows)
    return draft_files


def build_pak_dossier(
    pak: str,
    region: str,
    sources: list[str],
    *,
    station_map: dict[str, str] | None = None,
    locked_terms: dict[str, str] | None = None,
    bypass_stopwords: set[str] | None = None,
    cache_dir: Path | None = None,
    online: bool = False,
    use_web_context: bool = True,
    limit: int = 12,
    get=None,
    save_cache: bool = True,
    llm_plan_fn=None,
    llm_verify_fn=None,
) -> dict:
    """Build or load a v2 per-pak terminology & background dossier (with cleaned search + strict AI/code verification)."""
    import requests
    get = get or requests.get
    safe_pak = re.sub(r'[^A-Za-z0-9._-]+', '_', pak).strip('_') or 'global'
    dossier_path = (cache_dir / f'{safe_pak}.json') if cache_dir is not None else None
    cached: dict = {}
    if dossier_path is not None and dossier_path.is_file():
        try:
            loaded = json.loads(dossier_path.read_text(encoding='utf8'))
            if isinstance(loaded, dict):
                cached = loaded
        except (OSError, ValueError):
            cached = {}

    def _filter_route_brief(raw_brief: str) -> str:
        if not raw_brief:
            return ''
        kept_lines = []
        for ln in str(raw_brief).splitlines():
            ln_s = _sanitize_untrusted_text(ln, max_len=320)
            if not ln_s:
                continue
            if _WIKI_DISAMBIG_RE.search(ln_s) or (_WIKI_NOISE_RE.search(ln_s) and not _WIKI_RAIL_RE.search(ln_s)):
                continue
            kept_lines.append(ln_s)
        return '\n'.join(kept_lines)[:640].strip()

    cached_ver = int(cached.get('schema_version') or 0)
    verify_status = str(cached.get('verify_status') or '')
    raw_unverified_wiki: dict[str, dict] = dict(cached.get('raw_unverified_wiki') or {}) if cached_ver >= DOSSIER_SCHEMA_VERSION else {}
    route_brief = ''
    wiki_notes: dict[str, dict] = {}
    # Only trust cached wiki_notes / route_brief from schema v2+ with explicit verified status & use_web_context=True
    if use_web_context and cached_ver >= DOSSIER_SCHEMA_VERSION and verify_status in ('ai_verified', 'code_only'):
        for k, v in (cached.get('wiki_notes') or {}).items():
            if not isinstance(v, dict) or k in _ACRONYM_STOP or not v.get('summary') or v.get('verified') is not True:
                continue
            clean_sum = _sanitize_untrusted_text(v.get('summary', ''), max_len=480)
            clean_title = _sanitize_untrusted_text(v.get('title', ''), max_len=120)
            comb = f'{k} {clean_title} {clean_sum}'
            if not clean_sum or _WIKI_DISAMBIG_RE.search(comb) or (_WIKI_NOISE_RE.search(comb) and not _WIKI_RAIL_RE.search(comb)):
                continue
            wiki_notes[k] = {**v, 'title': clean_title, 'summary': clean_sum, 'snippet': clean_sum, 'verified': True}
        if wiki_notes:
            route_brief = _filter_route_brief(cached.get('route_brief') or '')

    # Filter locked_terms + UK-only VERIFIED strictly to terms that actually hit this pak's texts, ranked by frequency
    region_l = (region or '').lower()
    term_pool: dict[str, tuple[str, str]] = {}
    if region_l == 'uk':
        for orig_k, val in VERIFIED.items():
            clean_val = re.sub(r'[（(][^（）()]*[）)]$', '', val[0]).strip()
            if clean_val:
                term_pool[orig_k.casefold()] = (orig_k, clean_val)
    _bypass_cf = {str(x).strip().casefold() for x in (bypass_stopwords or ()) if str(x).strip()}
    if locked_terms:
        for k, v in locked_terms.items():
            k_cf = k.strip().casefold() if isinstance(k, str) else ''
            if k and v and (k_cf not in _DOSSIER_TERM_STOPWORDS or k_cf in _bypass_cf):
                term_pool[k.casefold()] = (k, v)
    term_pats = [
        (orig_k, meaning, re.compile(r'(?<!\w)' + re.escape(orig_k) + r'(?!\w)', re.I))
        for orig_k, meaning in term_pool.values()
    ]
    term_hits: Counter = Counter()
    term_val: dict[str, str] = {}
    allow_acronym_lookup = region_l in ('de_at', 'cz', 'fr', 'ch', 'nl')
    cand_counts: Counter = Counter()
    for src in sources:
        if not src:
            continue
        for orig_k, meaning, pat in term_pats:
            if pat.search(src):
                term_hits[orig_k] += 1
                term_val[orig_k] = meaning
        for phrase in set(_PLACE_PHRASE_RE.findall(src)):
            if not _is_generic_facility_phrase(phrase):
                cand_counts[phrase] += 1
        for tok in set(_DIACRITIC_CAND_RE.findall(src)):
            if tok.casefold() not in _COMMON_DIACRITIC_STOPWORDS:
                cand_counts[tok] += 1
        if allow_acronym_lookup:
            for tok in set(_ACRONYM_CAND_RE.findall(src)):
                if tok not in _ACRONYM_STOP and not tok.isdigit() and not re.fullmatch(r'\d[A-Z]\d{2}', tok):
                    cand_counts[tok] += 1

    terms_out: dict[str, str] = {k: term_val[k] for k, _ in term_hits.most_common(60)}
    if not save_cache and isinstance(cached.get('terms'), dict):
        merged_terms = dict(cached['terms'])
        merged_terms.update(terms_out)
        terms_out = dict(list(merged_terms.items())[:60])
    known_terms_cf = {k.casefold() for k in term_pool}

    stations_out = dict(cached.get('stations') or {})
    if station_map:
        for k, v in station_map.items():
            if k and v:
                stations_out[k] = v
    if stations_out and sources and (save_cache or not cached.get('stations')):
        sta_hits: Counter = Counter()
        sta_pats = [(k, re.compile(r'(?<!\w)' + re.escape(k) + r'(?!\w)', re.I)) for k in stations_out]
        for src in sources:
            if not src:
                continue
            for k, pat in sta_pats:
                if pat.search(src):
                    sta_hits[k] += 1
        ranked_stations = dict(
            sorted(stations_out.items(), key=lambda kv: (-sta_hits.get(kv[0], 0), kv[0]))[:80]
        )
    else:
        ranked_stations = dict(list(stations_out.items())[:80])

    budget = max(0, min(20, int(limit))) if (online and use_web_context) else 0
    need_web_build = budget > 0 and not (cached_ver >= DOSSIER_SCHEMA_VERSION and (route_brief or wiki_notes))
    if need_web_build:
        pak_query = _clean_pak_query(pak)
        raw_cands = [t for t, _ in cand_counts.most_common(max(budget, 15)) if t.casefold() not in known_terms_cf]
        planned_bg: list[str] = []
        planned_terms: list[str] = []
        used_ai_plan = False
        if callable(llm_plan_fn):
            try:
                plan_res = llm_plan_fn(
                    pak, region, pak_query,
                    list(ranked_stations.keys())[:25],
                    raw_cands[:20],
                    [s[:140] for s in sources[:12] if s],
                )
                if isinstance(plan_res, dict):
                    for k_bg in ('route_queries', 'rolling_stock_queries'):
                        for q in (plan_res.get(k_bg) or ()):
                            if isinstance(q, str) and q.strip():
                                planned_bg.append(q.strip())
                    for q in (plan_res.get('term_queries') or ()):
                        if isinstance(q, str) and q.strip() and q.strip().casefold() not in known_terms_cf:
                            planned_terms.append(q.strip())
                    used_ai_plan = True
            except Exception:
                used_ai_plan = False
        if not used_ai_plan:
            if pak_query:
                planned_bg = [pak_query]
            planned_terms = raw_cands[:budget]

        fetched_bg: dict[str, dict] = {}
        fetched_terms: dict[str, dict] = {}
        seen_q: set[str] = set()
        for is_bg, q_list in ((True, planned_bg), (False, planned_terms)):
            for q in q_list:
                q_cf = q.casefold()
                if not q or q_cf in seen_q or budget <= 0:
                    continue
                seen_q.add(q_cf)
                budget -= 1
                try:
                    info = _wiki_lookup_local(q, region, get)
                    if info.get('summary'):
                        if is_bg:
                            fetched_bg[q] = info
                        else:
                            fetched_terms[q] = info
                except (requests.RequestException, ValueError, KeyError, TypeError, OSError):
                    budget = 0
                    break
                if get is requests.get:
                    time.sleep(0.35)

        all_fetched = {**fetched_bg, **fetched_terms}
        if callable(llm_verify_fn):
            if all_fetched:
                try:
                    ver_res = llm_verify_fn(pak, region, list(ranked_stations.keys())[:25], all_fetched)
                except Exception:
                    ver_res = None
                if not isinstance(ver_res, dict):
                    # Verification failed: NEVER promote unverified raw wiki into verified wiki_notes or route_brief
                    verify_status = 'verify_failed'
                    raw_unverified_wiki = {k: {**v, 'verified': False} for k, v in all_fetched.items()}
                    wiki_notes = {}
                    route_brief = ''
                else:
                    ver_notes = ver_res.get('verified_notes') or {}
                    accepted_notes: dict[str, dict] = {}
                    if isinstance(ver_notes, dict):
                        for q, info in all_fetched.items():
                            v_entry = ver_notes.get(q)
                            if isinstance(v_entry, dict) and v_entry.get('usable') is True:
                                refined = _sanitize_untrusted_text(v_entry.get('summary') or info.get('summary') or '', max_len=360)
                                if refined:
                                    accepted_notes[q] = {**info, 'summary': refined, 'snippet': refined, 'verified': True}
                    if accepted_notes:
                        wiki_notes = accepted_notes
                        route_brief = _filter_route_brief(ver_res.get('route_brief') or '')
                        verify_status = 'ai_verified'
                        raw_unverified_wiki = {}
                    else:
                        # All candidates rejected -> route_brief has zero grounded sources and MUST stay empty
                        wiki_notes = {}
                        route_brief = ''
                        verify_status = 'ai_rejected_all'
                        raw_unverified_wiki = {k: {**v, 'verified': False} for k, v in all_fetched.items()}
            else:
                verify_status = 'no_wiki_hits'
        else:
            # No LLM verifier configured (code-only mode): keep strictly rail/non-disambig title-matched results
            if all_fetched:
                for q, info in list(fetched_terms.items()) + list(fetched_bg.items()):
                    clean_sum = _sanitize_untrusted_text(info.get('summary') or '', max_len=480)
                    clean_title = _sanitize_untrusted_text(info.get('title') or '', max_len=120)
                    comb = f'{q} {clean_title} {clean_sum}'
                    if not clean_sum or _WIKI_DISAMBIG_RE.search(comb) or (_WIKI_NOISE_RE.search(comb) and not _WIKI_RAIL_RE.search(comb)):
                        continue
                    wiki_notes.setdefault(q, {**info, 'title': clean_title, 'summary': clean_sum, 'snippet': clean_sum, 'verified': True})
                if wiki_notes:
                    verify_status = 'code_only'
                    if fetched_bg and not route_brief:
                        brief_lines = []
                        for q, info in list(fetched_bg.items())[:3]:
                            if q not in wiki_notes:
                                continue
                            t_lbl = wiki_notes[q].get('title') or q
                            s_txt = _sanitize_untrusted_text(wiki_notes[q].get('summary') or '', max_len=200)
                            if s_txt:
                                brief_lines.append(f'{t_lbl}: {s_txt}')
                        route_brief = _filter_route_brief('\n'.join(brief_lines))
                else:
                    verify_status = 'ai_rejected_all'
                    route_brief = ''
            else:
                verify_status = 'no_wiki_hits'

    dossier = {
        'schema_version': DOSSIER_SCHEMA_VERSION,
        'verify_status': verify_status,
        'pak': pak,
        'region': region,
        'route_brief': route_brief if (use_web_context and wiki_notes) else '',
        'stations': ranked_stations,
        'terms': terms_out,
        'wiki_notes': ({k: v for k, v in list(wiki_notes.items())[:18]} if use_web_context else {}),
        'raw_unverified_wiki': raw_unverified_wiki,
    }
    if dossier_path is not None and save_cache:
        try:
            dossier_path.parent.mkdir(parents=True, exist_ok=True)
            dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
        except OSError:
            pass
    return dossier


def _term_in_batch_text(term: str, joined_src: str, joined_low: str) -> bool:
    q_s = str(term or '').strip()
    if not q_s:
        return False
    q_low = q_s.lower()
    if q_low in joined_low and re.search(r'(?<!\w)' + re.escape(q_s) + r'(?!\w)', joined_src, re.I):
        return True
    # Also match normalized spacing/hyphen variants (e.g. 'BR 146' <-> 'BR146' or 'BR 146-2')
    q_compact = re.sub(r'[\s_-]+', '', q_low)
    if len(q_compact) >= 4 and q_compact in re.sub(r'[\s_-]+', '', joined_low):
        return True
    return False


def format_pak_wiki_context(dossier: dict | None, batch_sources: list[str] | None = None) -> str:
    """Render verified per-term Wikipedia summaries fenced in <wiki_context> for user-side injection.

    When batch_sources is provided, only include entries whose term actually appears in the batch.
    """
    if not dossier:
        return ''
    wiki_notes = dossier.get('wiki_notes') or {}
    joined_src = '\n'.join(s for s in (batch_sources or ()) if s) if batch_sources is not None else None
    joined_low = joined_src.lower() if joined_src is not None else None
    lines: list[str] = []
    for q, info in wiki_notes.items():
        if not isinstance(info, dict):
            continue
        if joined_low is not None and not _term_in_batch_text(q, joined_src, joined_low):
            continue
        summary = _sanitize_untrusted_text(info.get('summary') or info.get('snippet') or '', max_len=220)
        lang = _sanitize_untrusted_text(info.get('lang') or '', max_len=8)
        q_clean = _sanitize_untrusted_text(q, max_len=60)
        if summary and q_clean:
            tag = f'[{lang}] ' if lang else ''
            lines.append(f'{q_clean}: {tag}{summary}')
            if len(lines) >= 6:
                break
    if not lines:
        return ''
    return '<wiki_context>\n' + '\n'.join(lines) + '\n</wiki_context>'


def format_pak_dossier_prompt(
    dossier: dict | None,
    *,
    prev_pairs: list[tuple[str, str]] | None = None,
    include_wiki: bool = False,
    include_route_brief: bool = True,
) -> str:
    """Render a trusted per-pak dossier block for System Prompt injection."""
    if not dossier and not prev_pairs:
        return ''
    parts: list[str] = []
    if dossier:
        pak = dossier.get('pak', '')
        region = dossier.get('region', '')
        if pak:
            parts.append(f'【当前独立包】{pak}（区域：{region or "global"}）。本包内译名必须前后完全一致，跨包不沿用。')
        if include_route_brief:
            route_brief = _sanitize_untrusted_text(dossier.get('route_brief') or '', max_len=640)
            if route_brief:
                parts.append('【本包线路与车型背景】\n' + route_brief)
        stations = dossier.get('stations') or {}
        if stations:
            st_items = [f'{k}={v}' for k, v in list(stations.items())[:45]]
            parts.append('【本线锁定站名/地点】' + '；'.join(st_items))
        terms = dossier.get('terms') or {}
        if terms:
            tm_items = [f'{k}={v}' for k, v in list(terms.items())[:35]]
            parts.append('【本包锁定术语】' + '；'.join(tm_items))
        if include_wiki:
            wiki_blk = format_pak_wiki_context(dossier)
            if wiki_blk:
                parts.append(wiki_blk)
    if prev_pairs:
        recent = [{'en': en[:120], 'zh': zh[:120]} for en, zh in prev_pairs[-10:]]
        parts.append('<recent_module_translations>\n' + json.dumps(recent, ensure_ascii=False, separators=(',', ':')) + '\n</recent_module_translations>')
    return ('\n' + '\n'.join(parts)) if parts else ''


def lookup_station_wiki_hints(
    station_items: list[tuple[str, str]],
    *,
    cache_path: Path | None = None,
    online: bool = False,
    limit: int = 30,
    get=None,
) -> dict[tuple[str, str], dict]:
    """Batch-lookup geographic/station Wikipedia hints for Stage-1 stations with persistent disk cache."""
    import requests
    get = get or requests.get
    cache: dict[str, dict] = {}
    if cache_path is not None and cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding='utf8'))
            if isinstance(loaded, dict):
                cache = loaded
        except (OSError, ValueError):
            cache = {}

    budget = max(0, min(60, int(limit))) if online else 0
    results: dict[tuple[str, str], dict] = {}
    dirty = False

    def _station_queries(region: str, name: str) -> list[str]:
        r = (region or '').lower()
        n = name.strip()
        if not n:
            return []
        if r in ('de_at', 'ch'):
            return [f'Bahnhof {n}', n]
        if r == 'fr':
            return [f'Gare de {n}', n]
        if r == 'cz':
            return [f'{n} (nádraží)', n]
        return [f'{n} railway station', f'{n} station', n]

    for region, name in station_items:
        ep = (name or '').strip()
        reg = (region or 'global').lower()
        if not ep or len(ep) < 3:
            continue
        ck = f'{reg}::{ep}'
        info = cache.get(ck)
        if info is None and budget > 0:
            budget -= 1
            found = {'lang': '', 'title': '', 'summary': '', 'url': '', 'snippet': ''}
            try:
                for q in _station_queries(reg, ep):
                    cand = _wiki_lookup_local(q, reg, get)
                    if cand.get('summary'):
                        found = cand
                        break
            except (requests.RequestException, ValueError, KeyError, TypeError, OSError):
                budget = 0
            cache[ck] = found
            info = found
            dirty = True
            if get is requests.get:
                time.sleep(0.25)
        if isinstance(info, dict) and info.get('summary'):
            results[(reg, ep)] = info

    if dirty and cache_path is not None:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
        except OSError:
            pass
    return results
