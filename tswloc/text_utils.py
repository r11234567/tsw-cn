"""Pure text utilities for TSW7 localization (no rules, no KB, no I/O).

Layer 1 (L1): depends only on Python stdlib.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path

HAN = re.compile(r'[\u3400-\u9fff]')

TOKEN = re.compile(
    r'^\d[A-Z]\d{2} \d{2}:?\d{2}(?= )|'
    r'<\|[^|<>]{1,32}\|?>|'
    r'\[/?INST\]|'
    r'=\{[^{}\r\n]+\}|'
    r'\{[^{}\r\n]+\}\|(?:plural|ordinal|gender|hpp)\(|'
    r'\{[^{}\r\n]+\}|'
    r'</>|'
    r'</?[A-Za-z][^<>\r\n]*>|'
    r'&(?:[A-Za-z]+|#\d+|#x[0-9A-Fa-f]+);|'
    r'\\[nrt]|'
    r'%%|(?<!\d)%(?:\d+\$)?[-+#0 ]*\d*(?:\.\d+)?[sdifux](?![A-Za-z])|'
    r'\r\n|\r|\n|\t'
)

MARKER = re.compile(r'⟦T\d+⟧')
NUMBER = re.compile(r'[0-9]+')
_NAMED_PLACEHOLDER_RE = re.compile(r'^\{[^{}\r\n]+\}$')

MOD_ID = re.compile(
    r'^(?:[A-Za-z0-9]+_){2,}[A-Za-z0-9_]+$|'
    r'\b(?:FRM|RVD|BP|WBP|DT|TT|SC)_[A-Za-z0-9_]+\b|'
    r'^(?:ItemName|StationName[A-Z0-9]?|PortalOut|WCML(?:CrePres|PresCar|TrentValley)|FreddieTheShepherd)$|'
    r'^(?:/Game/|/Script/|Default__|None$)'
)

NOISE = re.compile(
    r'^(?:'
    r'ItemName|StationName[A-Z0-9]?|'
    r'[a-z]{1,2}\.?|'
    r'[A-Za-z][+-]|'
    r'[A-Za-z]\.|'
    r'\d[A-Z]\d{2}|'
    r'[A-Z]{1,4}\s*\d+[A-Za-z]?|'
    r'\d+[A-Z]?|'
    r'[A-Za-z0-9]+_[A-Za-z0-9_]+|'
    r'[A-Z0-9]*\d[A-Z0-9]*(?:[/_-][A-Z0-9]+)+|'
    r'[A-Z]{1,2}(?:[/_-][A-Z0-9]{1,2})+'
    r')$'
)

RAIL_CODE_RE = re.compile(
    r'\b[GHMQSVZ]-[A-Z]{6}\b|'
    r'\b[GHMQSVZ](?:[A-Z]{3}(?:BAR|WAT|SDG|LAC|SBD|KAI|LBE|CHI|WSP|ELP|LPK|VEC|ALT|ATG|MEM|KCK|BAK|STK|PHX|DEN|BEL|DAL|HOU|STL)|'
    r'(?:BAR|WAT|SDG|LAC|SBD|KAI|LBE|CHI|WSP|ELP|LPK|AXT|HER|RAV|ALT|ATG|MEM|KCK)[A-Z]{3})\b|'
    r'(?<=[Ss]ignal\s)[A-Z]{1,3}\d{2,5}[A-Z]?\b|'
    r'\b(?:Bpmmbdzf|Bdmpee|BDmpsz|WLABmz|Bmpz|Bcmz|Ampz|WRmz|ABmz|Bmz|Amz|Da-k|Eanos|Shimmns|'
    r'Habbiins|Habbins|Sdggmrss|Sdgkkmss|Sggmrss|Laaers|Tadgs|Falns|Uacns|Uagps|Zacns|Zaes|Zans|'
    r'Roos|Eas|Fals|Rils|Hbis|Hbillns|FKA|FCA|FNA|HKA|HOA|IZA|MLA|HYA|JNA|KWA|HAA|HEA|TTA|TEA|FEA|'
    r'FSA|VGA|PCA|JHA|IOA|MBA|MFA|BBA|PGA|BFK|BSO|TSO|DVT|DMSL|DMCL)\b'
)

_KEY_SYMBOL_RE = re.compile(
    r'(?<=\b[Hh]old )[\[\]\\;\'`=](?=\s|$)|'
    r'(?<=\b[Pp]ress )[\[\]\\;\'`=](?=\s|$)|'
    r'(?<=\b[Tt]ap )[\[\]\\;\'`=](?=\s|$)'
)
MASK_TOKEN_RE = re.compile(f'(?:{TOKEN.pattern})|(?:{RAIL_CODE_RE.pattern})|(?:{_KEY_SYMBOL_RE.pattern})')

_PREFIX_RE = re.compile(
    r'^(?:'
    r'\d[A-Z]\d{2}(?:\s+\d{2}:?\d{2})?(?:\s*[:\-]\s*|\s+)|'
    r'\d{2,4}[A-Z]?-\d{2,4}[A-Z]?(?:\s*[:\-]\s*|\s+)|'
    r'(?:ICE|IC|EC|RE|RB|REX|CJX|RJ|RJX|S|R|OS|Os|Sp|EN|NJ|D|IR|IRE|MEX|FEX|WB|TLX|TGV|AVE)\s*\d+[A-Za-z]?(?:\s*\(\d+\))?(?:\s*[:\-]\s*|\s+)|'
    r'\d{2}:\d{2}\s+'
    r')'
)

_SENTENCE_WORD_RE = re.compile(
    r'\b(?:the|this|that|your|click|press|set|move|begin|continue|drive|open|close|check)\b',
    re.I,
)
_SUFFIX_PART_RE = re.compile(r'(?P<sep>\s*-\s*|\s*,\s*|\s+\()(?:Part)\s*(?P<num>\d+)(?P<close>\)?)$', re.I)
_SUFFIX_WORD_RE = re.compile(
    r'(?P<sep>\s*-\s*|\s+\()(?:January|February|March|April|May|June|July|August|September|October|November|December|'
    r'Spring|Summer|Autumn|Winter)(?P<close>\)?)$'
)
_SPLIT_RE = re.compile(r'\s+(?:to|->|—|–|-)\s+')

_WORD_ZH = {
    'January': '1月', 'February': '2月', 'March': '3月', 'April': '4月',
    'May': '5月', 'June': '6月', 'July': '7月', 'August': '8月',
    'September': '9月', 'October': '10月', 'November': '11月', 'December': '12月',
    'Spring': '春季', 'Summer': '夏季', 'Autumn': '秋季', 'Winter': '冬季',
}

_PASSTHROUGH_STATIC_RE = re.compile(r'^Static(?:Text|\d+)[A-Za-z0-9_]*$')
_PASSTHROUGH_BERTH_RE = re.compile(r'^\d{1,3}[A-Z]?\r?\n[A-Z]{2,4}\d{3,5}$')
_PASSTHROUGH_MM_RE = re.compile(r'^\d{1,4}\s*MM$')
_PASSTHROUGH_ENGINE_RE = re.compile(
    r'^(?:MTU|GEC|GM|LIAZ|MAN|CAT|Voith|Perkins|Cummins|Deutz|Sulzer|Paxman)\s+[A-Z0-9][A-Z0-9./ -]{3,}$'
)
_PASSTHROUGH_TECH_CODE_RE = re.compile(r'^(?:MeS-[A-Z]\d+|DPTF-[A-Za-z0-9]+|UIC[- ]?NB[ÜU](?:-ep)?|DB-NBU-ep|UIC-ep|el/pn)$')
_PASSTHROUGH_WEATHERED_GAP_RE = re.compile(r'[A-Za-z]\s{2,}[a-z]{1,2}(?:\b|\s|$)')
_PASSTHROUGH_MIXED_TOKEN_RE = re.compile(r'^[A-Z0-9]+(?:[-_/][A-Z0-9]+)+$')


def text_sha16(source: str) -> str:
    return hashlib.sha256(source.encode('utf-8')).hexdigest()[:16]


def fold_diacritics(text: str) -> str:
    """Fold Latin diacritics to ASCII while preserving CJK/punctuation."""
    nfd = unicodedata.normalize('NFD', text or '')
    return ''.join(ch for ch in nfd if unicodedata.category(ch) != 'Mn')


def is_passthrough_code(text: str) -> bool:
    s = (text or '').strip()
    if not s:
        return True
    if _PASSTHROUGH_STATIC_RE.match(s):
        return True
    if _PASSTHROUGH_BERTH_RE.match(s):
        return True
    if _PASSTHROUGH_MM_RE.match(s):
        return True
    if _PASSTHROUGH_ENGINE_RE.match(s):
        return True
    if _PASSTHROUGH_TECH_CODE_RE.match(s):
        return True
    if _PASSTHROUGH_MIXED_TOKEN_RE.match(s) and re.search(r'\d', s):
        return True
    if _PASSTHROUGH_WEATHERED_GAP_RE.search(s):
        return False
    return False


def is_translatable(text: str, is_mod: bool = False) -> bool:
    if not text:
        return False
    s = TOKEN.sub(' ', text).strip()
    if not s or not re.search(r'[A-Za-z]{2,}', s):
        return False
    if is_passthrough_code(s):
        return False
    if is_mod and MOD_ID.search(text.strip()):
        return False
    if NOISE.fullmatch(s):
        return False
    if re.fullmatch(r'[\d\s.,:/+\-()\[\]{}%°kmhMPHKGBbsVAWΩ]+', s):
        return False
    return True


def restore_line_endings(source: str, translated: str) -> str:
    """Preserve trailing/leading newlines and CRLF vs LF style from source."""
    if not source or not translated:
        return translated
    out = translated
    if '\r\n' in source and '\r\n' not in out and '\n' in out:
        out = out.replace('\n', '\r\n')
    lead_ws = re.match(r'^[\r\n]+', source)
    if lead_ws and not out.startswith(lead_ws.group(0)):
        out = lead_ws.group(0) + out.lstrip('\r\n')
    trail_ws = re.search(r'[\r\n]+$', source)
    if trail_ws and not out.endswith(trail_ws.group(0)):
        out = out.rstrip('\r\n') + trail_ws.group(0)
    return out


def mask_protected(text: str) -> tuple[str, list[str]]:
    """Replace engine tokens, rail codes, and key symbols with ⟦T0⟧ placeholders."""
    tokens: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        idx = len(tokens)
        tokens.append(match.group(0))
        return f'⟦T{idx}⟧'

    return MASK_TOKEN_RE.sub(_repl, text), tokens


def unmask_protected(text: str, tokens: list[str]) -> str:
    """Restore ⟦T0⟧ placeholders back to their exact original strings."""
    if not tokens:
        return text
    out = text
    for idx, tok in enumerate(tokens):
        out = out.replace(f'⟦T{idx}⟧', tok)
    return out


def normalize_zh_punctuation(source: str, zh: str) -> str:
    """Normalize ASCII punctuation to Chinese fullwidth only outside placeholders."""
    if not zh or not HAN.search(zh):
        return zh
    masked, tokens = mask_protected(zh)
    if ',' in masked and not re.search(r'\d,\d', masked):
        masked = masked.replace(', ', '，').replace(',', '，')
    if ';' in masked:
        masked = masked.replace('; ', '；').replace(';', '；')
    if '?' in masked and not source.strip().endswith((')', ']')):
        masked = masked.replace('?', '？')
    if '!' in masked:
        masked = masked.replace('!', '！')
    if re.search(r'[\u3400-\u9fff]\.\s*$', masked) and not re.search(r'\.\.\.$', masked):
        masked = re.sub(r'\.\s*$', '。', masked)
    masked = re.sub(r'([。！？，；])\s+', r'\1', masked)
    return unmask_protected(masked, tokens)


def _is_valid_place_atom(atom: str) -> bool:
    s = (atom or '').strip()
    if len(s) < 2 or len(s) > 64:
        return False
    if _SENTENCE_WORD_RE.search(s):
        return False
    if not re.search(r'[A-Za-z]', s):
        return False
    return True


def decompose_service(source: str) -> dict | None:
    """Parse '<prefix><origin> to/- <dest><suffix>' timetable service names."""
    s = (source or '').strip()
    if not s or len(s) > 140 or '\n' in s:
        return None
    if _SENTENCE_WORD_RE.search(s):
        return None
    prefix = ''
    body = s
    mp = _PREFIX_RE.match(body)
    if mp:
        prefix = mp.group(0)
        body = body[len(prefix):].strip()
    suffix = ''
    m_part = _SUFFIX_PART_RE.search(body)
    if m_part:
        num = m_part.group('num')
        # Locked Decision 2 terminology: Part N -> （第N部分）
        suffix = f'（第{num}部分）'
        body = body[:m_part.start()].strip()
    else:
        m_word = _SUFFIX_WORD_RE.search(body)
        if m_word:
            word = re.sub(r'^\s*(?:-|to|\()\s*|\)$', '', m_word.group(0)).strip()
            zh_word = _WORD_ZH.get(word, word)
            suffix = f'（{zh_word}）'
            body = body[:m_word.start()].strip()
    parts = _SPLIT_RE.split(body, maxsplit=1)
    if len(parts) != 2:
        return None
    left, right = parts[0].strip(), parts[1].strip()
    if not (_is_valid_place_atom(left) and _is_valid_place_atom(right)):
        return None
    return {'prefix': prefix, 'origin': left, 'dest': right, 'suffix': suffix}


def assemble_service(parsed: dict, origin_zh: str, dest_zh: str) -> str:
    prefix = parsed.get('prefix', '')
    suffix = parsed.get('suffix', '')
    return f'{prefix}{origin_zh}—{dest_zh}{suffix}'


_LOC_TRACK_RE = re.compile(
    r'^(?P<place>[A-Za-z][A-Za-z0-9.\'\-/ ]{1,56}?)\s+'
    r'(?P<kind>Platform|Track|Bay|Siding|Loop|Gleis|Steig|Bahnsteig|Line|Road|Depot)\s+'
    r'(?P<num>\d+[A-Za-z]?|[A-Z]\d*)$',
    re.I,
)
_LOC_KIND_ZH = {
    'platform': '站台',
    'track': '股道',
    'bay': '尽头站台',
    'siding': '存车线',
    'loop': '避让线',
    'gleis': '股道',
    'steig': '站台',
    'bahnsteig': '站台',
    'line': '线',
    'road': '道',
    'depot': '机务段',
}


def decompose_location_track(source: str) -> dict | None:
    s = (source or '').strip()
    if not s or '\n' in s or len(s) > 80:
        return None
    m = _LOC_TRACK_RE.match(s)
    if not m:
        return None
    place = m.group('place').strip()
    if not _is_valid_place_atom(place):
        return None
    return {'place': place, 'kind': m.group('kind'), 'num': m.group('num')}


def assemble_location_track(parsed: dict, place_zh: str) -> str:
    kind_zh = _LOC_KIND_ZH.get(parsed['kind'].lower(), parsed['kind'])
    return f'{place_zh} {parsed["num"]}号{kind_zh}'


_FORMATION_TAG_ZH = {
    'empty': '空车',
    'loaded': '载货',
    'light': '单机',
    'ai': 'AI',
    'reduced': '减编',
    'hauled': '牵引',
}
_FORMATION_RE = re.compile(
    r'^(?P<count>\d{1,2})\s*[x×]\s*(?P<unit>[A-Za-z0-9.\-/ ]+?)(?:\s*[\[(](?P<tag>Empty|Loaded|Light|AI|Reduced|Hauled)[\])])?$',
    re.I,
)


def try_compose_formation(source: str, unit_zh_map: dict[str, str] | None = None) -> str | None:
    s = (source or '').strip()
    m = _FORMATION_RE.match(s)
    if not m:
        return None
    cnt = m.group('count')
    unit = m.group('unit').strip()
    tag = m.group('tag')
    if unit_zh_map and unit in unit_zh_map:
        u_zh = unit_zh_map[unit]
    else:
        return None
    tag_zh = f'（{_FORMATION_TAG_ZH[tag.lower()]}）' if tag else ''
    return f'{cnt}×{u_zh}{tag_zh}'


def is_vehicle_card(source: str, slot_tag: str = '') -> bool:
    s = (source or '').strip()
    st = (slot_tag or '').lower()
    if any(k in st for k in ('rvd', 'rollingstock', 'formation', 'vehicle')):
        return True
    return bool(re.match(r'^(?:\d+x\s*)?(?:Class\s+\d+|BR\s+\d+|DB\s+BR\s+\d+|GP\d+|SD\d+|ES\d+|AC\d+)', s, re.I))


def clustering_stem_key(source: str) -> str:
    """Group siblings sharing structural wording after stripping numbers and Part suffixes."""
    s = fold_diacritics((source or '').strip().lower())
    s = re.sub(r'\bpart\s*\d+\b', 'part #', s)
    s = re.sub(r'\d+', '#', s)
    s = re.sub(r'\s+', ' ', s)
    return s


def infer_text_role(source: str, slot_tag: str = '', namespace: str = '') -> str:
    """Classify a string into cab_ui | timetable | objective | dialogue | lore | general."""
    s = (source or '').strip()
    tag = f'{slot_tag} {namespace}'.lower()
    if any(k in tag for k in ('dialogue', 'vo_', 'voice', 'speech', 'radio')):
        return 'dialogue'
    if any(k in tag for k in ('objective', 'hud', 'goal', 'instruction')):
        return 'objective'
    if any(k in tag for k in ('timetable', 'servicemode', '_tt', 'destination', 'pis')):
        return 'timetable'
    if any(k in tag for k in ('cab', 'control', 'switch', 'lever', 'brake', 'button', 'hud')):
        return 'cab_ui'
    if any(k in tag for k in ('description', 'lore', 'intro', 'summary', 'theme', 'route', 'tutorial')):
        if len(s) >= 80 or '\n' in s:
            return 'lore'
    if len(s) >= 160:
        return 'lore'
    if len(s) <= 32 and not re.search(r'[.!?]$', s):
        if re.search(r'\b(?:brake|reverser|throttle|pantograph|wiper|horn|light|door|switch|valve|notch|cutoff|regulator|sand|bell)\b', s, re.I):
            return 'cab_ui'
    if decompose_service(s) is not None or decompose_location_track(s) is not None:
        return 'timetable'
    return 'general'


_REGION_BADGE = {
    'uk': '英国(UK)',
    'de_at': '德国/奥地利(DE/AT)',
    'ch': '瑞士(CH)',
    'fr': '法国(FR)',
    'nl': '荷兰(NL)',
    'cz': '捷克(CZ)',
    'us': '美国(US)',
    'ca': '加拿大(CA)',
    'jp': '日本(JP)',
    'global': '通用(GLOBAL)',
}
_REGION_RES = (
    ('cz', re.compile(r'Liberec|StaraPaka|Class843|Class750|CD_', re.I)),
    ('ch', re.compile(r'SBB|Luzern|Sursee|Bernina|Arosa|RhB|Swiss', re.I)),
    ('nl', re.compile(r'Spoorlijn|Zwolle|Groningen|NS_|VIRM|ICM|FLIRT', re.I)),
    ('fr', re.compile(r'SNCF|LGV|TGV|Marseille|Avignon|Paris', re.I)),
    ('jp', re.compile(r'Tadami|JNR|JR_|Kiha|Tokyo|Japan', re.I)),
    ('ca', re.compile(r'CN_|Oakville|Cana(?:da|dian)', re.I)),
    ('us', re.compile(r'Cajon|SanBernardino|SandPatch|Horseshoe|Acela|LIRR|MBTA|NJT|Metrolink|Caltrain|CSX|BNSF|SantaFe|ShermanHill|Harlem|Boston', re.I)),
    ('de_at', re.compile(r'DBB?|BR\d{3}|Neckartal|Almtal|Salzburg|Dresden|Leipzig|Kassel|Wurzburg|Frankfurt|Munich|Mainz|Koblenz|Ruhr|Cologne|Aachen|Tharandter|S-Bahn|OBB|Wels', re.I)),
    ('uk', re.compile(r'WCML|ECML|GWML|ECW|GWR|LNER|LNWR|Goblin|Somerset|Medway|Southeastern|Bakerloo|Brighton|Cathcart|Fife|Riviera|ScotRail|Class\d{2,3}|HST|Airedale|Wharfedale|Blackpool|Preston|Carlisle', re.I)),
)


def _normalize_pak_lookup_key(pak_name: str) -> str:
    s = (pak_name or '').strip().lower()
    if s.startswith('ts2prototype-windowsnoeditor-'):
        s = s[len('ts2prototype-windowsnoeditor-'):]
    if s.endswith('.pak'):
        s = s[:-4]
    return s


def infer_pak_region_context(
    paks: list[str],
    namespace: str = '',
    routes_countries: dict[str, str] | None = None,
) -> tuple[str, str, str]:
    """Infer (region, ctx_domain, ctx_label) from pak names and optional routes map."""
    routes_map = routes_countries or {}
    region = ''
    for pk in (paks or ()):
        hit = routes_map.get(_normalize_pak_lookup_key(pk))
        if hit:
            region = hit
            break
    if not region:
        joined = ' '.join(paks or ())
        for code, pat in _REGION_RES:
            if pat.search(joined):
                region = code
                break
    region = region or 'global'
    ctx_domain = paks[0] if paks else region
    badge = _REGION_BADGE.get(region, _REGION_BADGE['global'])
    ns_s = (namespace or '').strip()
    if ns_s and ns_s.lower() not in ctx_domain.lower() and len(ns_s) <= 32:
        ctx_label = f'{badge} | {ctx_domain} | {ns_s}'
    else:
        ctx_label = f'{badge} | {ctx_domain}'
    return region, ctx_domain, ctx_label


_CTRL_PROMPT_EN_RE = re.compile(
    r'\b(?i:press|push|hold|release|set|turn|flip|toggle)\s+(?:(?i:the)\s+)?([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){1,2})\b[^\n]{0,24}\b(?i:button|switch|lever|key|valve)\b',
)
_CTRL_ZH_STOP_RE = re.compile(r'请|按下|按住|按|松开|切换|打开|关闭|取消|按钮|开关|按键|手柄|键|的|将|至|到|。|，|\s+')


def check_table_term_consistency(slot: str, rows: list[tuple[str, str, str]]) -> list[dict]:
    """Generic within-table consistency detector: flags exact-EN splits and conflicting control-button terms."""
    warnings: list[dict] = []
    by_en: dict[str, dict[str, str]] = {}
    for key, src, zh in rows:
        s_en = (src or '').strip()
        s_zh = (zh or '').strip()
        if len(s_en) < 4 or not s_zh or not HAN.search(s_zh):
            continue
        by_en.setdefault(s_en, {})[s_zh] = key
    for s_en, zh_map in by_en.items():
        if len(zh_map) > 1:
            variants = sorted(zh_map.keys())
            warnings.append({
                'slot': slot,
                'key': zh_map[variants[0]],
                'issues': f'table_exact_en_split:{len(variants)}',
                'source': s_en,
                'zh': ' | '.join(variants[:3]),
            })

    by_ctrl: dict[str, list[tuple[str, str, str, str]]] = {}
    for key, src, zh in rows:
        if not src or not zh or not HAN.search(zh):
            continue
        m = _CTRL_PROMPT_EN_RE.search(src)
        if not m:
            continue
        phrase = m.group(1).strip()
        p_words = phrase.split()
        if len(p_words) >= 3 and p_words[-1].lower() in ('cancel', 'reset', 'release', 'on', 'off'):
            phrase = ' '.join(p_words[:-1])
        core = _CTRL_ZH_STOP_RE.sub('', zh)
        if len(core) >= 2:
            by_ctrl.setdefault(phrase, []).append((key, src, zh, core))
    for phrase, items in by_ctrl.items():
        cores = {it[3] for it in items}
        if len(cores) <= 1:
            continue
        core_list = sorted(cores)
        disjoint = any(
            core_list[i] not in core_list[j] and core_list[j] not in core_list[i]
            for i in range(len(core_list))
            for j in range(i + 1, len(core_list))
        )
        if disjoint:
            sample_key, sample_src, sample_zh, _ = items[0]
            warnings.append({
                'slot': slot,
                'key': sample_key,
                'issues': f'table_term_split:{phrase}:{" vs ".join(core_list[:3])}',
                'source': sample_src,
                'zh': sample_zh,
            })
    return warnings


def load_routes_countries_from_dict(routes: dict | None) -> dict[str, str]:
    """Build normalized pak -> region mapping from a routes.json dict."""
    if not isinstance(routes, dict):
        return {}
    out: dict[str, str] = {}
    countries = routes.get('countries')
    if isinstance(countries, dict):
        for k, v in countries.items():
            if isinstance(v, str) and v.strip():
                out[_normalize_pak_lookup_key(str(k))] = v.strip().lower()
    return out


def safe_json_loads(text: str):
    """Best-effort strict JSON parse stripping markdown code fences."""
    s = (text or '').strip()
    if s.startswith('```'):
        s = re.sub(r'^```[a-zA-Z]*\s*|\s*```$', '', s)
    return json.loads(s)
