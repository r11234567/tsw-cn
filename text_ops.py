from collections import Counter as _TokCounter
import hashlib
import json
import re
import unicodedata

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

MARKER = re.compile(r'⟦T\d+⟧')
NUMBER = re.compile(r'[0-9]+')
TEMPLATE_TOKEN = re.compile(
    '(?:' + TOKEN.pattern + r')|\b\d[A-Z]\d{2}\b|\b\d{2}:\d{2}\b|\b\d+\b'
)
VAR_TOKEN = re.compile(r'\b\d[A-Z]\d{2}\b|\b\d{2}:\d{2}\b|\b\d+\b')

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

_BOILERPLATE_DRIVE_RE = re.compile(r'^(?:Drive|Operate|Take)\s+this\b.+\b(?:from\b.+\bto|between\b.+\band)\b', re.I)
_ABBREV_DOT_RE = re.compile(
    r'\b(?:St|Mt|Dr|Mr|Mrs|Ms|No|Ltd|Inc|Jn|Jct|Rd|Ave|Sq|Hbf|Bf|N\.Y|F\.L\.T|R\.M\.T|E\.C\.S|C\.S|P\.S|T\.M\.D|M\.D|Car\.?\s*M\.D)\.',
    re.I,
)
_BOILERPLATE_TAIL_STOP_RE = re.compile(r'\s*\(\s*\d+\s+stops?\s*\)\s*$', re.I)
_PROSE_WORD_RE = re.compile(r'[A-Za-z]{2,}')
_SHUNT_TITLE_RE = re.compile(r'\bShunt(?:ing|\s+Move)\b', re.I)
_TO_WORD_RE = re.compile(r'\bto\b', re.I)

_WORD_ZH = {
    'January': '1月', 'February': '2月', 'March': '3月', 'April': '4月',
    'May': '5月', 'June': '6月', 'July': '7月', 'August': '8月',
    'September': '9月', 'October': '10月', 'November': '11月', 'December': '12月',
    'Spring': '春季', 'Summer': '夏季', 'Autumn': '秋季', 'Winter': '冬季',
}


def text_sha16(source: str) -> str:
    return hashlib.sha256(source.encode('utf-8')).hexdigest()[:16]


_PASSTHROUGH_STATIC_RE = re.compile(r'^Static(?:Text|\d+)[A-Za-z0-9_]*$')
_PASSTHROUGH_BERTH_RE = re.compile(r'^\d{1,3}[A-Z]?\r?\n[A-Z]{2,4}\d{3,5}$')
_PASSTHROUGH_MM_RE = re.compile(r'^\d{1,4}\s*MM$')
_PASSTHROUGH_ENGINE_RE = re.compile(
    r'^(?:MTU|GEC|GM|LIAZ|MAN|CAT|Voith|Perkins|Cummins|Deutz|Sulzer|Paxman)\s+[A-Z0-9][A-Z0-9./ -]{3,}$'
)
_PASSTHROUGH_TECH_CODE_RE = re.compile(r'^(?:MeS-[A-Z]\d+|DPTF-[A-Za-z0-9]+|UIC[- ]?NB[ÜU](?:-ep)?|DB-NBU-ep|UIC-ep|el/pn)$')
_PASSTHROUGH_WEATHERED_GAP_RE = re.compile(r'[A-Za-z]\s{2,}[a-z]{1,2}(?:\b|\s|$)')


def is_passthrough_code(source: str) -> bool:
    """Return True for pure internal layer IDs, signal berth plates, weathered signs, or engine/tech codes."""
    s = (source or '').strip()
    if not s or len(s) > 64:
        return False
    if (
        _PASSTHROUGH_STATIC_RE.fullmatch(s)
        or _PASSTHROUGH_BERTH_RE.fullmatch(s)
        or _PASSTHROUGH_MM_RE.fullmatch(s)
        or _PASSTHROUGH_TECH_CODE_RE.fullmatch(s)
    ):
        return True
    if len(s) <= 48 and _PASSTHROUGH_ENGINE_RE.fullmatch(s) and any(ch.isdigit() for ch in s):
        return True
    if len(_PASSTHROUGH_WEATHERED_GAP_RE.findall(s)) >= 2:
        return True
    return False


_UE_INTERNAL_ID_RE = re.compile(r'^(?:NewEnumerator\d+|(?:BP|Default__|ST|Enum)_[A-Za-z0-9_]+)$')


def is_translatable(source: str, is_mod: bool = False) -> bool:
    if not source:
        return False
    if len(source) > 3000:
        return False
    if _UE_INTERNAL_ID_RE.fullmatch(source.strip()):
        return False
    if is_mod and MOD_ID.search(source):
        return False
    if is_passthrough_code(source):
        return False
    bare = TOKEN.sub('', source).strip()
    if not bare or len(bare) <= 1:
        return False
    if HAN.search(bare):
        return False
    if not any(ch.isalpha() for ch in bare):
        return False
    if NOISE.fullmatch(bare):
        return False
    return True


_NAMED_PH_RE = re.compile(r'^\{[A-Za-z_][A-Za-z0-9_]*\}$')


def _normalize_token_seq(text: str) -> tuple[list[str], list[str]]:
    """Split TOKEN matches into order-sensitive tokens (with CRLF normalized) and order-free named {placeholders}."""
    ordered: list[str] = []
    named: list[str] = []
    for tok in TOKEN.findall(text):
        if _NAMED_PH_RE.fullmatch(tok):
            named.append(tok)
        elif tok in ('\r\n', '\r'):
            ordered.append('\n')
        else:
            ordered.append(tok)
    named.sort()
    return ordered, named


def restore_line_endings(source: str, target: str) -> str:
    """Restore CRLF line endings when source uses CRLF and target uses LF."""
    if '\r\n' in source and '\r\n' not in target and '\n' in target:
        return target.replace('\n', '\r\n')
    return target


def is_valid_translation(source: str, target: str) -> bool:
    if not isinstance(target, str):
        return False
    stripped = target.strip()
    if not stripped or stripped == 'TBT':
        return False
    return _normalize_token_seq(source) == _normalize_token_seq(target)


_UK_DOT_PREFIX_RE = re.compile(r'\d[A-Z]\d{2}\s*-\s*')
_UK_DOT_BODY_RE = re.compile(r"[A-Z][\w' &().-]+ to [A-Z][\w' &().-]+\.")
_PLACE_IMPERATIVE_LEAD_RE = re.compile(
    r'^(?:stop|proceed|wait|go|pull|head|arrive|depart|enter|exit|reverse|couple|uncouple|switch|change|load|unload|board)\b',
    re.I,
)


def _is_valid_place_atom(text: str, *, max_len: int = 60) -> bool:
    """Guard service/track endpoint extraction against prose fragments, unbalanced brackets, or imperative commands."""
    s = (text or '').strip()
    if not (2 <= len(s) <= max_len):
        return False
    if not any(c.isalpha() for c in s):
        return False
    if TOKEN.search(s) or _SENTENCE_WORD_RE.search(s):
        return False
    if _PLACE_IMPERATIVE_LEAD_RE.match(s):
        return False
    if any(ch in s for ch in (';', '?', '!')):
        return False
    if s.endswith((',', ':')) or (s.endswith('.') and not _ABBREV_END_RE.search(s)):
        return False
    if s.count('(') != s.count(')') or s.count('[') != s.count(']'):
        return False
    return True


def decompose_service(source: str):
    """
    Deterministically decompose a prefixed single-line timetable service title without backtracking.
    Requires a recognized train/service prefix to avoid misclassifying prose/UI sentences.
    """
    if not source or '\n' in source or '\r' in source or len(source) > 140:
        return None
    core = source.strip()
    if not core:
        return None

    lead_len = len(source) - len(source.lstrip())
    trail_len = len(source) - len(source.rstrip())
    lead_ws = source[:lead_len]
    trail_ws = source[len(source) - trail_len:] if trail_len else ''

    m_pre = _PREFIX_RE.match(core)
    if not m_pre:
        return None
    prefix = m_pre.group(0)
    body = core[len(prefix):]

    suffix_raw = ''
    suffix_zh = ''
    # Some UK timetable labels end in a full stop. Keep the sentence guard
    # for prose and preserve abbreviated destinations such as F.L.T.
    if (_UK_DOT_PREFIX_RE.fullmatch(prefix)
            and _UK_DOT_BODY_RE.fullmatch(body)
            and not _ABBREV_END_RE.search(body)):
        body = body[:-1]
        suffix_raw, suffix_zh = '.', '。'
    m_part = _SUFFIX_PART_RE.search(body)
    if m_part:
        suffix_raw = m_part.group(0)
        body = body[:m_part.start()]
        if m_part.group('close'):
            suffix_zh = f'（第 {m_part.group("num")} 部分）'
        elif ',' in m_part.group('sep'):
            suffix_zh = f'，第 {m_part.group("num")} 部分'
        else:
            suffix_zh = f' - 第 {m_part.group("num")} 部分'
    else:
        m_word = _SUFFIX_WORD_RE.search(body)
        if m_word:
            suffix_raw = m_word.group(0)
            word = suffix_raw.strip(' -()')
            body = body[:m_word.start()]
            if m_word.group('close'):
                suffix_zh = f'（{_WORD_ZH[word]}）'
            else:
                suffix_zh = f' - {_WORD_ZH[word]}'

    if body.endswith(('.', '!', '?')) and not _ABBREV_END_RE.search(body):
        return None

    parts = _SPLIT_RE.split(body)
    if len(parts) != 2:
        return None
    orig, dest = parts[0].strip(), parts[1].strip()
    if not _is_valid_place_atom(orig, max_len=60) or not _is_valid_place_atom(dest, max_len=60):
        return None

    return {
        'lead_ws': lead_ws,
        'trail_ws': trail_ws,
        'prefix': prefix,
        'origin': orig,
        'destination': dest,
        'suffix_raw': suffix_raw,
        'suffix_zh': suffix_zh,
    }


def assemble_service(source: str, parts: dict, origin_zh: str, dest_zh: str):
    if not origin_zh or not dest_zh:
        return None
    result = f"{parts.get('lead_ws', '')}{parts['prefix']}{origin_zh.strip()}—{dest_zh.strip()}{parts['suffix_zh']}{parts.get('trail_ws', '')}"
    if not is_valid_translation(source, result):
        return None
    return result


_TEA_DRINK_RE = re.compile(
    r'\b(?:AFTERNOON|CREAM|MORNING|HIGH|GREEN|BLACK|HERBAL|ENGLISH)\s+TEA\b|\bTEA\s+(?:TIME|ROOM|SHOP|PARTY)\b',
    re.I,
)


def _split_ftext_icu_branch_spans(body: str) -> list[tuple[str, str]]:
    """Split an ICU block body into (raw_prefix_with_key_eq, branch_value) pairs at top-level depth."""
    spans: list[tuple[str, str]] = []
    start = 0
    paren_depth = 0
    brace_depth = 0
    cuts: list[int] = []
    for i, ch in enumerate(body):
        if ch == '{':
            brace_depth += 1
        elif ch == '}' and brace_depth > 0:
            brace_depth -= 1
        elif brace_depth == 0:
            if ch == '(':
                paren_depth += 1
            elif ch == ')' and paren_depth > 0:
                paren_depth -= 1
            elif ch == ',' and paren_depth == 0:
                cuts.append(i)
    cuts.append(len(body))
    for end_idx in cuts:
        seg = body[start:end_idx]
        lead_comma = ''
        rem = seg
        if rem.startswith(','):
            lead_comma = ','
            rem = rem[1:]
        km = _FTEXT_ICU_BRANCH_KEY_RE.match(rem)
        if km:
            spans.append((lead_comma + rem[:km.end()], rem[km.end():]))
        else:
            spans.append((lead_comma, rem))
        start = end_idx
    return spans


def mask_protected(source: str, *, include_rail_codes: bool = True):
    saved = []
    pat = MASK_TOKEN_RE if include_rail_codes else TOKEN

    def _emit(tok: str) -> str:
        marker = f'⟦T{len(saved)}⟧'
        saved.append((marker, tok))
        return marker

    def _sub(match):
        tok = match.group()
        if include_rail_codes and tok == 'TEA' and _TEA_DRINK_RE.search(source):
            return tok
        return _emit(tok)

    def _mask_chunk(text: str) -> str:
        if '|' not in text:
            return pat.sub(_sub, text)
        blocks = _iter_ftext_icu_blocks(text)
        top_blocks = []
        last_end = -1
        for blk in blocks:
            if blk[4] and blk[0] >= last_end:
                top_blocks.append(blk)
                last_end = blk[1]
        if not top_blocks:
            return pat.sub(_sub, text)
        out: list[str] = []
        cursor = 0
        for b_start, b_end, head, body, _closed in top_blocks:
            if b_start > cursor:
                out.append(pat.sub(_sub, text[cursor:b_start]))
            out.append(_emit(head + '('))
            for key_prefix, val_text in _split_ftext_icu_branch_spans(body):
                if key_prefix:
                    out.append(_emit(key_prefix))
                if val_text:
                    out.append(_mask_chunk(val_text))
            out.append(_emit(')'))
            cursor = b_end
        if cursor < len(text):
            out.append(pat.sub(_sub, text[cursor:]))
        return ''.join(out)

    return _mask_chunk(source), saved


def unmask_protected(target: str, saved: list[tuple[str, str]]):
    if not isinstance(target, str):
        return None
    cleaned = target.strip()
    nl_tags = [(tag, orig) for tag, orig in saved if orig in ('\r\n', '\n', '\r')]
    if nl_tags and not any(tag in cleaned for tag, _ in nl_tags):
        lit_nls = re.findall(r'\r\n|\r|\n', cleaned)
        if len(lit_nls) == len(nl_tags):
            nl_iter = iter(nl_tags)
            cleaned = re.sub(r'\r\n|\r|\n', lambda _m: next(nl_iter)[0], cleaned)
    found = MARKER.findall(cleaned)
    if len(found) != len(saved) or sorted(found) != sorted(tag for tag, _ in saved):
        return None
    ordered_tags = [tag for tag, orig in saved if TOKEN.fullmatch(orig) and not _NAMED_PH_RE.fullmatch(orig)]
    if ordered_tags:
        ordered_set = set(ordered_tags)
        if [tag for tag in found if tag in ordered_set] != ordered_tags:
            return None
    lookup = dict(saved)
    return MARKER.sub(lambda m: lookup[m.group()], cleaned)


def make_template(source: str, reference: str = '', terms: dict | None = None):
    if MARKER.search(source) or (reference and MARKER.search(reference)):
        return None
    literals = []
    fixed = []
    var_markers = {}
    has_var = False

    def _sub(match):
        nonlocal has_var
        lit = match.group()
        marker = f'⟦T{len(literals)}⟧'
        if VAR_TOKEN.fullmatch(lit):
            has_var = True
            var_markers.setdefault(lit, marker)
        else:
            fixed.append((len(literals), lit))
        literals.append(lit)
        return marker

    pattern = TEMPLATE_TOKEN.sub(_sub, source)
    if not has_var:
        return None

    ref_pattern = ''
    if reference:
        ref_pattern = TEMPLATE_TOKEN.sub(lambda m: var_markers.get(m.group(), m.group()), reference)

    terms = terms or {}
    identity = json.dumps([pattern, fixed, ref_pattern, terms], sort_keys=True, ensure_ascii=False)
    return {
        'key': hashlib.sha256(identity.encode('utf-8')).hexdigest()[:24],
        'src': pattern,
        'ref': ref_pattern,
        'terms': terms,
        'literals': literals,
    }


def restore_template(source: str, literals: list[str], target_pattern: str):
    if not isinstance(target_pattern, str):
        return None
    cleaned = target_pattern.strip()
    if not cleaned or cleaned == 'TBT':
        return None
    expected = sorted(f'⟦T{i}⟧' for i in range(len(literals)))
    found = MARKER.findall(cleaned)
    if len(found) != len(expected) or sorted(found) != expected:
        return None
    restored = MARKER.sub(lambda m: literals[int(m.group()[2:-1])], cleaned)
    restored = normalize_zh_punctuation(source, restored)
    if sorted(NUMBER.findall(source)) != sorted(NUMBER.findall(restored)):
        return None
    if not is_acceptable_translation(source, restored):
        return None
    return restored


_REPEAT_CHAR_RE = re.compile(r'(.)\1{7,}')
_ARTIFACT_RE = re.compile(r'[⟦⟧]|```|\{"zh"|对不起|作为\s*AI|无法翻译|翻译如下|译文：', re.I)

_DANGLING_CLAUSE_RE = re.compile(
    r'(?:设置为|设为|显示为|转至|拨至|调至|移至|切至|切换至|切换为|切换到)$'
)
_DANGLING_STRONG_RE = re.compile(
    r'(?:不得处于|处于|可以在|不会设置|完成了|进入|按下|点击|名为|称为|叫做|穿越|替换|位于|属于|作为|来自|是从)$'
)
_DANGLING_WEAK_RE = re.compile(r'(?:[，、；]|的|为|从|把|将|在|至|到|于|输入|是|动力车|接触器)$')
_ABBREV_END_RE = re.compile(
    r'(?:[A-Z]\.|Hbf\.|Bf\.|Jn\.|St\.|No\.|Dr\.|Mr\.|Mrs\.|Stn\.|Rd\.|Ave\.|Inc\.|Ltd\.|Co\.|Ft\.|Mt\.|Dep\.|Arr\.|Plt\.|hl\.\s*n\.)$'
)
_DECADE_OR_CURRENCY_RE = re.compile(r'\b(?:1[789]\d0s|20[012]0s)\b|[£$€]\s*\d+(?:\.\d+)?\s*[mMbBkK]\b')
_MULTI_NUM_RE = re.compile(r'(?<![A-Za-z0-9])\d{2,}(?![A-Za-z0-9])')
_THOUSANDS_RE = re.compile(r'\b\d{1,3}(?:,\d{3})+\b')
_DECIMAL_TOKEN_RE = re.compile(r'(?<![A-Za-z0-9.])\d+\.\d+(?![A-Za-z0-9]|\.\d)')
_ZH_NUM_RUN_RE = re.compile(r'[零〇一二两三四五六七八九十百千万]+')
_ZH_DIGITS = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
_ZH_UNITS = {'十': 10, '百': 100, '千': 1000}


def _normalize_decimal(num_str: str) -> str:
    if '.' not in num_str:
        return str(int(num_str)) if num_str.isdigit() else num_str
    int_part, frac_part = num_str.split('.', 1)
    frac_clean = frac_part.rstrip('0')
    int_clean = str(int(int_part)) if int_part.isdigit() else int_part
    return f'{int_clean}.{frac_clean}' if frac_clean else int_clean


_KM_CHAINAGE_COMMA_RE = re.compile(r'(\bkm\s+\d+),(\d{1,3}\b)', re.I)
_MULT_NUM_RE = re.compile(r'(?<!\d)(\d+)\s*[x×](?![A-Za-z0-9])|(?<![A-Za-z0-9])[x×]\s*(\d+)(?!\d)', re.I)
_SRC_30_MIN_RE = re.compile(r'\b30\s*(?:min|mins|minute|minutes)\b', re.I)
_ZH_HALF_HOUR_RE = re.compile(r'半(?:个)?小时')


def _normalize_number_text(text: str) -> str:
    # Preserve European railway chainage decimal commas (e.g. km 128,250 -> km 128.250) before thousands stripping
    s = _KM_CHAINAGE_COMMA_RE.sub(r'\1.\2', text)
    s = _THOUSANDS_RE.sub(lambda m: m.group(0).replace(',', ''), s)
    return _DECIMAL_TOKEN_RE.sub(lambda m: _normalize_decimal(m.group(0)), s)


def _parse_zh_int(s: str) -> int | None:
    if not s or not any(ch in '十百千万' for ch in s):
        return None
    total = 0
    section = 0
    num = 0
    for ch in s:
        if ch in _ZH_DIGITS:
            num = _ZH_DIGITS[ch]
        elif ch in _ZH_UNITS:
            unit = _ZH_UNITS[ch]
            if num == 0 and unit == 10 and section == 0 and total == 0:
                num = 1
            elif num == 0:
                return None
            section += num * unit
            num = 0
        elif ch == '万':
            section = (section + num) or 1
            total += section * 10000
            section = 0
            num = 0
        else:
            return None
    return total + section + num


_STRUCTURAL_SINGLE_DIGIT_RE = re.compile(
    r'\b(?:Siding|Sidings|Platform|Plat(?:\s*#)?|Track|Road|Bay|Part|Line|Loop|Yard|Signal|Sig|Cab|Car|Coach|Class|Unit|Stage|Step|No\.?|kolej|Gleis|Bahnsteig|Nova|Mk|Type|Phase|Tier)(?:\s*#\s*|\s+)([1-9])\b|'
    r'(?<=\d)[/-]([0-9])\b',
    re.I,
)


def _extract_significant_src_numbers(source: str) -> set[str]:
    cleaned = _normalize_number_text(_DECADE_OR_CURRENCY_RE.sub('', TOKEN.sub('', source)))
    nums: set[str] = set()
    for m in _DECIMAL_TOKEN_RE.finditer(cleaned):
        nums.add(_normalize_decimal(m.group(0)))
    no_dec = _DECIMAL_TOKEN_RE.sub(' ', cleaned)
    for n in _MULTI_NUM_RE.findall(no_dec):
        nums.add(str(int(n)))
    for m in _STRUCTURAL_SINGLE_DIGIT_RE.finditer(no_dec):
        nums.add(str(int(m.group(1) or m.group(2))))
    for m in _MULT_NUM_RE.finditer(no_dec):
        n = m.group(1) or m.group(2)
        nums.add(str(int(n)))
    return nums


def _extract_target_numbers(source: str, target: str) -> set[str]:
    cleaned = _normalize_number_text(TOKEN.sub('', target))
    nums: set[str] = set()
    for m in _DECIMAL_TOKEN_RE.finditer(cleaned):
        nums.add(_normalize_decimal(m.group(0)))
    no_dec = _DECIMAL_TOKEN_RE.sub(' ', cleaned)
    for n in NUMBER.findall(no_dec):
        nums.add(str(int(n)))
    for ch in target:
        if ch in _ZH_DIGITS:
            nums.add(str(_ZH_DIGITS[ch]))
    for m in _ZH_NUM_RUN_RE.finditer(cleaned):
        val = _parse_zh_int(m.group(0))
        if val is not None and val >= 10:
            nums.add(str(val))
    if '30' in source and _SRC_30_MIN_RE.search(source) and _ZH_HALF_HOUR_RE.search(target):
        nums.add('30')
    return nums


def is_verbatim_exempt_vehicle_code(source: str) -> bool:
    """Return True for short standalone vehicle/livery/formation codes allowed to stay verbatim in English."""
    if not source or '\n' in source or '\r' in source:
        return False
    s = source.strip()
    if not s or len(s) > 48 or s.endswith(('.', '!', '?')):
        return False
    if not _VEH_OR_FORM_RE.search(s):
        return False
    bare = TOKEN.sub('', s)
    return len(_LOWER_EN_WORD_RE.findall(bare)) < 3


_PUNCT_SPACE_BEFORE_RE = re.compile(r'(?<=[\u3400-\u9fffA-Za-z0-9）》」』】\.\?!])[^\S\r\n]+([（），。：；！？、》”’])')
_PUNCT_SPACE_AFTER_OPEN_RE = re.compile(r'([（《“‘，。：；！？、])[^\S\r\n]+(?=\S)')
_PUNCT_SPACE_AFTER_CLOSE_RE = re.compile(r'([）》”’])[^\S\r\n]+(?=[\u3400-\u9fff，。：；！？、）》”’])')
_HAN_COLON_RE = re.compile(r'(?<=[\u3400-\u9fff）》」』】]):[^\S\r\n]*')
_HAN_HALF_PUNCT_RE = re.compile(r'(?<=[\u3400-\u9fff])([,;!\?])(?:[^\S\r\n]+|(?=[\u3400-\u9fff]|$))')
_HALF_TO_FULL_PUNCT = {',': '，', ';': '；', '!': '！', '?': '？'}
_SRC_STOP_SUFFIX_RE = re.compile(r'\(\s*\d+\s+stops?\s*\)', re.I)
_ZH_STOP_SUFFIX_RE = re.compile(r'[（(]\s*(?:(\d+)\s*站(?:停靠|停车|停)|(?:经停|停靠|停)\s*(\d+)\s*站)\s*[）)]')
_ZH_MONTH_DAY_SPACE_RE = re.compile(r'(?<=\d)[^\S\r\n]+(?=[月日])')
_ZH_EM_DASH_RUN_RE = re.compile(r'[^\S\r\n]*——[^\S\r\n]*')
_SRC_SLASH_MONTH_RE = re.compile(r'\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s*/\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b', re.I)
_ZH_SLASH_MONTH_RE = re.compile(r'(十[一二]|[一二三四五六七八九十])月\s*/\s*(十[一二]|[一二三四五六七八九十])月')
_ZH_MONTH_MAP = {'一': '1', '二': '2', '三': '3', '四': '4', '五': '5', '六': '6', '七': '7', '八': '8', '九': '9', '十': '10', '十一': '11', '十二': '12'}
_ARROW_SEP_RE = re.compile(r'[ \t]*->[ \t]*')
_SRC_BRACKET_RE = re.compile(r'\[\s*[^\[\]]+\s*\]')
_ZH_BRACKET_NORM_RE = re.compile(r'(?:【([^】]{1,24})】|［([^］]{1,24})］|〔([^〕]{1,24})〕)')


def normalize_zh_punctuation(source: str, target: str) -> str:
    """Apply deterministic Chinese punctuation/spacing cleanup without altering protected tokens."""
    if not isinstance(target, str) or not target or not HAN.search(target):
        return target
    lead_len = len(source) - len(source.lstrip(' ')) if isinstance(source, str) else 0
    trail_len = len(source) - len(source.rstrip(' ')) if isinstance(source, str) else 0
    lead_ws = source[:lead_len] if lead_len else ''
    trail_ws = source[len(source) - trail_len:] if trail_len else ''

    masked, saved = mask_protected(target, include_rail_codes=False)
    s = masked.replace('\u00a0', ' ')
    s = _HAN_COLON_RE.sub('：', s)
    s = _HAN_HALF_PUNCT_RE.sub(lambda m: _HALF_TO_FULL_PUNCT[m.group(1)], s)
    s = _PUNCT_SPACE_BEFORE_RE.sub(r'\1', s)
    s = _PUNCT_SPACE_AFTER_OPEN_RE.sub(r'\1', s)
    s = _PUNCT_SPACE_AFTER_CLOSE_RE.sub(r'\1', s)
    s = _ZH_MONTH_DAY_SPACE_RE.sub('', s)
    if isinstance(source, str):
        if ' -> ' in source and len(source) <= 120:
            s = _ARROW_SEP_RE.sub('—', s)
        if ' - ' in source and '--' not in source and '—' not in source:
            s = _ZH_EM_DASH_RUN_RE.sub(' - ', s)
        if '/' in source and _SRC_SLASH_MONTH_RE.search(source):
            s = _ZH_SLASH_MONTH_RE.sub(lambda m: f'{_ZH_MONTH_MAP[m.group(1)]}月/{_ZH_MONTH_MAP[m.group(2)]}月', s)
        if '(' in source and _SRC_STOP_SUFFIX_RE.search(source):
            s = _ZH_STOP_SUFFIX_RE.sub(lambda m: f'（经停 {m.group(1) or m.group(2)} 站）', s)
        if '[' in source and _SRC_BRACKET_RE.search(source):
            s = _ZH_BRACKET_NORM_RE.sub(
                lambda m: f'[{(m.group(1) or m.group(2) or m.group(3)).strip()}]',
                s,
            )
    if isinstance(source, str):
        s = normalize_service_emdash(source, s)
    restored = unmask_protected(s, saved)
    if not restored:
        return target
    result = restore_line_endings(source, f'{lead_ws}{restored}{trail_ws}') if isinstance(source, str) else f'{lead_ws}{restored}{trail_ws}'
    if isinstance(source, str) and source and not is_valid_translation(source, result):
        return target
    return result
_REAL_EN_WORD_RE = re.compile(r'\b[A-Za-z][a-z]{3,}\b')
_LOWER_EN_WORD_RE = re.compile(r'\b[a-z]{3,}\b')
_INLINE_LOWER_EN_RE = re.compile(r'[\u4e00-\u9fff]\s*([a-z]{5,})(?=(?:\s*[\u4e00-\u9fff，。、；：！？（）])|$)')
_INLINE_EN_ALLOWLIST = {'uasset', 'locres', 'steam', 'volts', 'hertz', 'watts'}
_PAREN_GLOSS_RE = re.compile(r'[（(][^()（）]{1,64}[）)]|\[[^\[\]]{1,48}\]|〔[^〔〕]{1,48}〕')
_DIACRITIC_WORD_RE = re.compile(
    r'[A-Za-z]*[ÁÉÍÓÚÝáéíóúýČčĎďĚěŇňŘřŠšŤťŮůŽžÄÖÜäöüß][A-Za-zÁÉÍÓÚÝáéíóúýČčĎďĚěŇňŘřŠšŤťŮůŽžÄÖÜäöüß]*'
)
_DIACRITIC_ALLOWLIST = {'ÖBB', 'OÖVV', 'NBÜ', 'Köf', 'Üg', 'ČD', 'ČKD', 'Škoda'}
_RAIL_DIACRITIC_IDENTIFIERS = {'MüNeX', 'ÚTD', 'Réseau'}
_BARE_FOREIGN_PLACE_RE = re.compile(
    r'\b(?:Stara\s+Paka|Kostalov|Liberec|Turnov|Semily|Lomnice|Jermanice|Vlecka|kolej)\b',
    re.I,
)
_LATIN_TOKEN_RE = re.compile(r'(?<![A-Za-z0-9])[A-Za-zÀ-ÖØ-öø-ÿĀ-ž]{2,}(?:-[A-Za-zÀ-ÖØ-öø-ÿĀ-ž]{1,})*(?![A-Za-z0-9])')
_VEH_PREFIX_OPS = (
    r'(?:BR|DB|ÖBB|OBB|CD|ČD|SBB|NS|SNCF|GWR|LNER|LNWR|AWC|WMT|WMR|XC|NT|EMR|TPE|SWR|SN|SE|SEB|FL|'
    r'DRS|GBRf|EWS|TFW|MBS|RCC|RTS|SETG|STB|RBH|JT|ATS|AABS|SHG|ECW|EMK|B2C|CMK|MAC|CLI|CLN|SYC|FTS)'
)
_VEH_OR_FORM_RE = re.compile(
    r'\s\+\s|\bx\s*\d+\b|\b\d+\s*x\b|\[\s*(?:Loaded|Empty|Unloaded|Coach|Car|Wagon|Light|Consist)|'
    rf'^(?:{_VEH_PREFIX_OPS}\s+)?(?:Class\s*\d+|BR\s+\d+|E\d{{2}}|V\d{{2,3}})\b|'
    rf'^{_VEH_PREFIX_OPS}\s+\d{{2,4}}(?:[/-]\d+)?\b|'
    r'^\d{2,3}/\d+\b',
    re.I,
)
_AWKWARD_VEHICLE_CARD_RE = re.compile(r'(?:^|\s)\d+(?:[/-]\d+)?\s*型\s+([A-Z]{2,5})(?:\s|$|[（(])')
_VEH_CODE_AFTER_TYPE = {
    'DMCL', 'DMSL', 'DMS', 'PTS', 'TC', 'TSO', 'FO', 'BSO', 'DVT', 'FKA', 'FCA', 'FNA', 'HKA', 'MLA', 'HYA',
    'JNA', 'KWA', 'HAA', 'HEA', 'IZA', 'LED', 'RCH', 'EMU', 'DMU', 'HST', 'AC', 'DC', 'EX', 'NV',
    'TTA', 'TEA', 'FEA', 'FSA', 'VGA', 'PCA', 'JHA', 'IOA', 'MBA', 'MFA', 'PZB', 'LZB', 'ETCS',
}
_VEHICLE_STATUS_TAG_RE = re.compile(r'\[\s*(Empty|Loaded|Unloaded|AI|Light)\s*\]', re.I)
_TUTORIAL_OR_SCENARIO_TITLE_RE = re.compile(
    r'\b(?:introduction|walkaround|walk-around|training|tutorial|cold\s+start|scenario|module|overview)\b',
    re.I,
)
_PASSENGER_UNIT_RE = re.compile(
    r'\b(?:4024|4124|5022|150|158|165|166|170|171|313|314|323|345|350|375|377|378|385|387|390|395|465|700|710|801|802|805|807|Coach(?:es)?|EMU|DMU|Cityjet|CityShuttle)\b',
    re.I,
)


def fold_diacritics(text: str) -> str:
    """Strip Latin combining diacritical marks for accent-insensitive station matching."""
    if not text:
        return ''
    return ''.join(ch for ch in unicodedata.normalize('NFD', text) if unicodedata.category(ch) != 'Mn')


def is_tutorial_or_scenario_title(source: str) -> bool:
    """Return True for short tutorial/training/walkaround titles that need gameplay context instead of timetable/card routing."""
    s = (source or '').strip()
    if not s or '\n' in s or '\r' in s or len(s) > 80 or s.endswith(('.', '!', '?')):
        return False
    if ' + ' in s or _VEHICLE_STATUS_TAG_RE.search(s):
        return False
    return bool(_TUTORIAL_OR_SCENARIO_TITLE_RE.search(s))


def is_vehicle_card(source: str) -> bool:
    """Return True for consist/vehicle livery card strings prone to batch row-shift."""
    s = (source or '').strip()
    if not s or '\n' in s or '\r' in s or len(s) > 140:
        return False
    if is_tutorial_or_scenario_title(s):
        return False
    return bool(_VEH_OR_FORM_RE.search(s) or _VEHICLE_STATUS_TAG_RE.search(s))


def is_passenger_vehicle_card(source: str) -> bool:
    """Return True when source denotes a passenger EMU/DMU/coach card rather than freight wagons."""
    s = (source or '').strip()
    return bool(s and len(s) <= 140 and _PASSENGER_UNIT_RE.search(s))
_FORBID_UPPER_IN_PROSE = {
    'WCML', 'ECML', 'GWML', 'SEB', 'TRACK', 'TRAIN', 'STAGE', 'START', 'ROUTE', 'CLASS', 'LIGHT',
    'DOOR', 'DOORS', 'BRAKE', 'STOP', 'OPEN', 'CLOSE',
}
_ALLOW_PROSE_LATIN_LOWER = {w.lower() for w in {
    'S-Bahn', 'U-Bahn', 'EBuLa', 'SiFa', 'GBRf', 'Railjet', 'Cityjet', 'CityShuttle', 'Pendolino',
    'Flirt', 'Desiro', 'Talent', 'Taurus', 'Vectron', 'Sprinter', 'Pacer', 'Electrostar', 'Turbostar',
    'Voyager', 'Meridian', 'Javelin', 'Evero', 'Azuma', 'Nova', 'Aventra', 'Networker', 'Eurofima',
    'InterCity', 'EuroCity', 'RegioJet', 'Westbahn', 'FlixTrain', 'Nightjet', 'Najbrt', 'RABe',
    'Habbins', 'Habbiins', 'Shimmns', 'Zaes', 'Zacns', 'Roos', 'Eas', 'Eanos', 'Laaers', 'Tadgs', 'Tads',
    'Falns', 'Fals', 'Fcs', 'Res', 'Rils', 'Rs', 'Sggmrss', 'Sgns', 'Sgnss', 'Sdggmrss', 'Sdgkkmss',
    'Hbis', 'Hbillns', 'Gbs', 'Kbs', 'Kls', 'Lps', 'Uacns', 'Uacs', 'Uagps', 'Ucs', 'Zans', 'Zas',
    'Da-k', 'Bmz', 'Bmpz', 'Bcmz', 'Amz', 'Ampz', 'WRmz', 'WLABmz', 'BDmpsz', 'ABmz', 'Dms', 'Bdmpee',
    'Mk1', 'Mk2', 'Mk2a', 'Mk2b', 'Mk2c', 'Mk2d', 'Mk2e', 'Mk2f', 'Mk3', 'Mk4', 'Mk5', 'Class',
    'Köf', 'Üg', 'Os', 'Sp', 'Ex', 'Sn', 'Gag', 'Dg', 'Ng', 'Mn', 'Lz', 'Rf', 'Brh', 'hl', 'km',
    'mph', 'kph', 'kV', 'kW', 'MW', 'Hz', 'mm', 'cm', 'dB', 'rpm', 'psi', 'bar', 'min', 'sec', 'hr',
    'am', 'pm', 'No', 'St', 'iPort', 'Steam', 'Discord', 'YouTube', 'Windows', 'PlayStation', 'Xbox',
    'Dovetail', 'Rivet', 'Skyhook', 'JustTrains', 'TrainSim', 'TSW', 'UE4', 'Unreal', 'Google', 'RhB',
    'Cemex', 'Crompton', 'Grampus', 'Buckeye', 'Oerlikon', 'Knorr', 'Westinghouse', 'Siemens', 'Alstom',
    'Bombardier', 'Hitachi', 'Stadler', 'Skoda', 'Škoda', 'Vossloh', 'Krauss-Maffei', 'BREL', 'Brush',
    'Dako', 'ČKD', 'CKD', 'Tatra', 'Cummins', 'Caterpillar', 'EMD', 'GEVO',
    'Indusi', 'Mirel', 'BoBo', 'CoCo', 'kN', 'Koploper', 'Allegra', 'Duplex', 'Shinkansen',
    'Hp', 'Vr', 'Zs', 'Ks', 'Sh', 'Ne', 'Lf', 'Ra', 'Zp', 'Gs',
    'BNSF', 'DRS', 'AI', 'JNA', 'DIRFT', 'Pn', 'Nex', 'ZMS', 'ZWS', 'MFA', 'DMSL', 'LVZ', 'TRS', 'GSM',
    'Postz', 'PbZ', 'ZvB', 'Westcode', 'Speedlink', 'ICMm', 'KiHa', 'Dash', 'Integra-Signum', 'Signum',
    'Exo', 'ABe', 'Signum-ZUB', 'Réseau', 'Arriva',
    'ATS-Sn', 'ATS-Ps', 'ATS-ST', 'ATS-PT', 'ATS-P', 'ATS-S', 'ATB-EG', 'ATB-NG', 'ATB-Vv',
}}
_RAIL_PREFIX_CTX_RE = re.compile(r"^(?:Re\s+\d{2,4}|Ge\s+\d/\d|Mat\s*'?\d{2})\b")
_FTEXT_ICU_HEAD_RE = re.compile(r'(\{[^{}\r\n]+\}\|(?:plural|ordinal|gender|hpp))\(')
_FTEXT_ICU_BRANCH_KEY_RE = re.compile(r'^\s*([A-Za-z0-9_]+)\s*=')
_DE_UIC_COACH_CODE_RE = re.compile(r'^(?:AB|BD|WR|WL|AR|DA|DB|[ABDW])(?:[a-z]{1,6}(?:mz|dzf?|rz|pza?|mbz|mbdzf|nrz|imdzf|vmz|pmz|kimbz))$')
_LONG_RAIL_CODE_RE = re.compile(r'^(?:[A-Z]{1,2}-[A-Z]{3,8}|[A-Z]{6,10})$')
_FOUR_CONSONANTS_RE = re.compile(r'[BCDFGHJKLMNPQRSTVWXZ]{4}')


def _iter_ftext_icu_blocks(text: str) -> list[tuple[int, int, str, str, bool]]:
    """Balanced paren/brace scanner for UE4 FText ICU blocks (supports nested {0} and parens inside branches)."""
    if not text or '|' not in text:
        return []
    blocks: list[tuple[int, int, str, str, bool]] = []
    n = len(text)
    for m in _FTEXT_ICU_HEAD_RE.finditer(text):
        head = m.group(1)
        i = m.end()
        paren_depth = 1
        brace_depth = 0
        closed = False
        while i < n:
            ch = text[i]
            if ch == '{':
                brace_depth += 1
            elif ch == '}' and brace_depth > 0:
                brace_depth -= 1
            elif brace_depth == 0:
                if ch == '(':
                    paren_depth += 1
                elif ch == ')':
                    paren_depth -= 1
                    if paren_depth == 0:
                        closed = True
                        blocks.append((m.start(), i + 1, head, text[m.end():i], True))
                        break
            i += 1
        if not closed:
            blocks.append((m.start(), n, head, text[m.end():n], False))
    return blocks


def _split_ftext_icu_branches(body: str) -> list[tuple[str, str]]:
    """Split top-level comma-separated key=value branches inside an FText ICU block without breaking nested parens/braces."""
    parts: list[str] = []
    start = 0
    paren_depth = 0
    brace_depth = 0
    for i, ch in enumerate(body):
        if ch == '{':
            brace_depth += 1
        elif ch == '}' and brace_depth > 0:
            brace_depth -= 1
        elif brace_depth == 0:
            if ch == '(':
                paren_depth += 1
            elif ch == ')' and paren_depth > 0:
                paren_depth -= 1
            elif ch == ',' and paren_depth == 0:
                parts.append(body[start:i])
                start = i + 1
    parts.append(body[start:])
    branches: list[tuple[str, str]] = []
    for seg in parts:
        if not seg.strip():
            continue
        km = _FTEXT_ICU_BRANCH_KEY_RE.match(seg)
        if km:
            branches.append((km.group(1), seg[km.end():]))
        else:
            branches.append(('', seg))
    return branches


def _strip_ftext_icu_syntax(text: str) -> str:
    """Replace ICU heads and branch keys with spaces while preserving branch values for prose audits."""
    blocks = _iter_ftext_icu_blocks(text)
    if not blocks:
        return text
    # Only substitute top-level spans (skip spans nested inside an outer ICU block)
    top_blocks: list[tuple[int, int, str, str, bool]] = []
    last_end = -1
    for blk in blocks:
        if blk[0] >= last_end:
            top_blocks.append(blk)
            last_end = blk[1]
    out: list[str] = []
    cursor = 0
    for start, end, _head, body, _closed in top_blocks:
        out.append(text[cursor:start])
        vals = [_strip_ftext_icu_syntax(val) for _k, val in _split_ftext_icu_branches(body)]
        out.append(' ' + ' '.join(vals) + ' ')
        cursor = end
    out.append(text[cursor:])
    return ''.join(out)


def has_broken_ftext_icu(source: str, target: str) -> bool:
    """Return True when UE4 FText ICU plural/ordinal/gender/hpp syntax, balancing, or branch keys are corrupted."""
    src_blocks = _iter_ftext_icu_blocks(source or '')
    if not src_blocks:
        return False
    tgt_blocks = _iter_ftext_icu_blocks(target or '')
    if len(src_blocks) != len(tgt_blocks):
        return True
    for (_ss, _se, sh, sb, s_closed), (_ts, _te, th, tb, t_closed) in zip(src_blocks, tgt_blocks):
        if s_closed and not t_closed:
            return True
        if sh != th:
            return True
        s_branches = _split_ftext_icu_branches(sb)
        t_branches = _split_ftext_icu_branches(tb)
        s_keys = [k for k, _ in s_branches]
        t_keys = [k for k, _ in t_branches]
        if not t_keys or any(not k for k in t_keys) or s_keys != t_keys:
            return True
    return False


def find_bare_foreign_words(source: str, target: str) -> list[str]:
    """Return bare foreign words left outside parenthetical glosses in prose/route/station translations."""
    if not target or not HAN.search(target) or _VEH_OR_FORM_RE.search(source.strip()):
        return []
    cleaned_tgt = _strip_ftext_icu_syntax(target) if '|' in target else target
    bare = _PAREN_GLOSS_RE.sub(' ', TOKEN.sub(' ', cleaned_tgt))
    out: list[str] = []
    seen: set[str] = set()
    for m in _LATIN_TOKEN_RE.finditer(bare):
        tok = m.group(0)
        if tok in ('Esc', 'TfW', 'D-pad', 'OPTIONS') and tok in source:
            continue
        if tok in ('Re', 'Ge', 'Mat') and _RAIL_PREFIX_CTX_RE.match(bare[m.start():]):
            continue
        if tok.lower() in _ALLOW_PROSE_LATIN_LOWER:
            continue
        if tok.isupper() and 2 <= len(tok) <= 5 and tok not in _FORBID_UPPER_IN_PROSE:
            continue
        if tok in source and _DE_UIC_COACH_CODE_RE.fullmatch(tok):
            continue
        if (
            tok in source
            and _LONG_RAIL_CODE_RE.fullmatch(tok)
            and (
                '-' in tok
                or sum(c in 'AEIOU' for c in tok) == 0
                or (len(tok) >= 7 and sum(c in 'AEIOU' for c in tok) <= 1 and _FOUR_CONSONANTS_RE.search(tok))
            )
        ):
            continue
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


_UNSOLICITED_LATIN_PAREN_RE = re.compile(r'[（(]\s*([A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ0-9\s\'’.,&/-]{2,48})\s*[）)]')
_SHORT_UPPER_TECH_RE = re.compile(r'^[A-Z0-9/-]{2,5}$')


def find_unsolicited_paren_glosses(source: str, target: str) -> list[str]:
    """Flag English/foreign parenthetical glosses appended by the LLM when source had no parentheses."""
    if not target or not HAN.search(target) or '(' in source or '（' in source:
        return []
    if _VEH_OR_FORM_RE.search(source.strip()):
        return []
    cleaned = TOKEN.sub(' ', target)
    out: list[str] = []
    seen: set[str] = set()
    for m in _UNSOLICITED_LATIN_PAREN_RE.finditer(cleaned):
        inner = m.group(1).strip()
        if not inner or _SHORT_UPPER_TECH_RE.fullmatch(inner):
            continue
        if inner not in seen:
            seen.add(inner)
            out.append(inner)
    return out


_P1_STOPPED_SHORT_EN_RE = re.compile(r'\bstopped\s+short\s+of\b', re.I)
_P1_STOPPED_SHORT_ZH_BAD_RE = re.compile(r'(?<![不未没非])(?<!没有)(?<!并非)(?<!尚未)已在连挂范围内|(?<![不未没非])(?<!没有)(?<!并非)(?<!尚未)在连挂距离内|范围内停车|过近|太近')
_P1_CB_OPEN_EN_RE = re.compile(
    r'\b(?:circuit\s+breaker|mcb)\b[^\n]{0,30}\b(?:open(?:ed|s|ing)?|is\s+open)\b'
    r'|\bopen(?:ed|s|ing)?\b[^\n]{0,24}\b(?:circuit\s+breaker|mcb)\b',
    re.I,
)
_P1_CB_OPEN_ZH_BAD_RE = re.compile(r'^(?!.*断开).*(?:(?:断路器|断电器|MCB)[^\n]{0,6}(?:打开|开启)|(?:打开|开启)[^\n]{0,6}(?:主电路)?(?:断路器|断电器|MCB))', re.I)
_P1_CB_CLOSE_EN_RE = re.compile(
    r'\b(?:circuit\s+breaker|mcb)\b[^\n]{0,40}\bclos(?:e|ed|ing)\b|\bclos(?:e|ed|ing)\b[^\n]{0,30}\b(?:circuit\s+breaker|mcb)\b',
    re.I,
)
_P1_CB_CLOSE_ZH_BAD_RE = re.compile(r'^(?!.*合上).*(?:关掉|关闭)[^\n]{0,8}(?:主电路)?(?:断路器|断电器|MCB)', re.I)
_NAMED_PLACEHOLDER_RE = re.compile(r'^\{[A-Za-z_][A-Za-z0-9_]*\}$')
_P1_RIGHT_ONLY_EN_RE = re.compile(
    r'^(?!.*\bleft\b).*\b(?:right\s+side|passenger\s+doors?\s+right|right\s+arrow\s+key|right\s+(?:passenger\s+)?doors?)\b',
    re.I,
)
_P1_LEFT_ONLY_EN_RE = re.compile(
    r'^(?!.*\bright\b).*\b(?:left\s+side|passenger\s+doors?\s+left|left\s+arrow\s+key|left\s+(?:passenger\s+)?doors?)\b',
    re.I,
)
_P1_TAUTOLOGY_ZH_RE = re.compile(r'超控控制')

_DOMAIN_BAD_RULES: list[tuple[re.Pattern, re.Pattern, str]] = [
    (re.compile(r'\bunstick\b', re.I), re.compile(r'解锁|开锁|上锁'), 'unstick it 指排除卡滞/恢复活动，非“解锁”；按上下文译为“解除卡滞”'),
    (re.compile(r'\b(?:Isle\s+of\s+Grain|Grain\s+Oil|Grain\b[^\n]*\bTerminal)\b', re.I), re.compile(r'谷物'), 'Grain Oil Terminal 为格雷恩油库/格雷恩石油码头，Grain 是地名非“谷物”'),
    (re.compile(r'\bCarlisle\s+N\.Y\.', re.I), re.compile(r'纽约'), 'Carlisle N.Y. 为“卡莱尔新编组场（New Yard）”，非“纽约”'),
    (re.compile(r'\bDrs\b', re.I), re.compile(r'司机室|驾驶室'), 'DRS 为 Direct Rail Services 货运公司缩写，非“驾驶室/司机室”'),
    (re.compile(r'\bF\.L\.T\.', re.I), re.compile(r'滚装码头'), 'F.L.T. 为 Freightliner Terminal（货运集装箱站），非“滚装码头”'),
    (re.compile(r'\b(?:Dungeness|Heysham\s+Harbour|Drax|Ratcliffe|Ferrybridge|Eggborough|Cottam|West\s+Burton|Didcot)\s+P\.S\.', re.I), re.compile(r'乘降所|存车线|专用线'), '核电站/电厂类 P.S. 为发电厂（Power Station），非“乘降所/存车线”'),
    (re.compile(r'(?:Preston\s+P\.?S\.?|Plasmor\s+P\.?\s*S\.?)', re.I), re.compile(r'发电厂|电站|乘降所'), 'Preston P.S. 为“包裹存车线（Parcel Sidings）”，Plasmor P S 为“混凝土厂专用线（Private Sidings）”，严禁译作发电厂'),
    (re.compile(r'(?=.*\b(?:4024|4124|5022|150|158|165|166|170|171|313|314|323|345|350|375|377|378|385|387|390|395|465|700|710|801|802|805|807|Coach(?:es)?|EMU|DMU|Cityjet|CityShuttle)\b)(?=.*\[\s*Loaded\s*\])', re.I), re.compile(r'载货|重载|重联'), '客运动车组/客车编组的 [Loaded] 请译作“[载客]”或“[满员]”，严禁译作“载货/重载/重联”'),
    (re.compile(r'^(?!.*\b(?:double[\s-]?stack|BNSF|Union\s+Pacific|CSX|Norfolk|Cajon|Sand\s+Patch|Sherman|Santa\s+Fe)\b).*\bintermodal\b', re.I), re.compile(r'双层集装箱'), '英欧铁路限界不运行双层集装箱，intermodal 请译作“多式联运”，勿译作“双层集装箱”'),
    (re.compile(r'(?=.*\b(?:Outer|Inner)\b)(?:.*\s\+\s|.*\[\s*(?:Loaded|Empty|Unloaded|Coach|Car|Wagon|Light)|.*\b(?:GB|Car|Coach|Set|Unit|Class\s*\d+|BR\s+\d+|E\d{2}|V\d{2,3})\b)', re.I), re.compile(r'外观|内饰'), '固定编组中的 Outer/Inner 指“端车/中间车”，非“外观/内饰”'),
    (re.compile(r'\bC\.S\.', re.I), re.compile(r'信号所'), 'C.S. 为客车存车线（Carriage Sidings），非“信号所”'),
    (re.compile(r'\bCar\.?\s*M\.D\.', re.I), re.compile(r'维护组'), 'Car. M.D. 为客车检修段（Carriage Maintenance Depot），非“维护组”'),
    (re.compile(r'\bMU\s+(?:Engine|Train|Control|Shutdown|Cable|Jumper)', re.I), re.compile(r'动车组'), '机车语境下 MU 为“重联（Multiple Unit）”，非“动车组”'),
    (re.compile(r'\bElectro-Motive\b', re.I), re.compile(r'通用电气'), 'Electro-Motive (EMD) 为易安迪公司，非“通用电气（GE）”'),
    (re.compile(r'Česká\s+Třebová', re.I), re.compile(r'捷克布杰约维采'), 'Česká Třebová 为“捷克特热博瓦”，非“捷克布杰约维采”'),
    (re.compile(r'\bleft\s+side\b', re.I), re.compile(r'^(?!.*左).*右'), '原文为左侧（left side），译文误作“右”'),
    (re.compile(r'\bright\s+side\b', re.I), re.compile(r'^(?!.*右).*左'), '原文为右侧（right side），译文误作“左”'),
    (_P1_RIGHT_ONLY_EN_RE, re.compile(r'^(?!.*右).*左'), '原文为右侧/右方向（right），译文误作“左”'),
    (_P1_LEFT_ONLY_EN_RE, re.compile(r'^(?!.*左).*右'), '原文为左侧/左方向（left），译文误作“右”'),
    (_P1_CB_OPEN_EN_RE, _P1_CB_OPEN_ZH_BAD_RE, '断路器 open 应译作“断开”，严禁直译为“打开/开启”'),
    (_P1_CB_CLOSE_EN_RE, _P1_CB_CLOSE_ZH_BAD_RE, '断路器 close 应译作“合上/闭合”，严禁反译为“关掉/关闭”'),
    (re.compile(r'^Class\s+\d+', re.I), re.compile(r'^车型\s*\d+'), '英国铁路 Class XX 应保留“Class XX”编号，禁止译为“车型 XX”或“XX 型”'),
    (re.compile(r'\bCabin\s+Lights\s+(?:On|Off)\b', re.I), re.compile(r'车厢灯'), 'Cabin Lights 应译为“驾驶室照明”以保持与官方一致'),
    (re.compile(r'\bCross[\s-]+City\b', re.I), re.compile(r'交叉城市'), 'Cross City 为“伯明翰跨城线/跨城线”，禁止直译为“交叉城市”'),
    (re.compile(r'\bWCML\b'), re.compile(r'\bWCML\b'), 'WCML 应译为“西海岸干线”，请勿在译文中保留英文缩写 WCML'),
    (re.compile(r'^Manchester\s+Airport\s+Commuter$', re.I), re.compile(r'通勤列车'), 'Manchester Airport Commuter 为线路名，应译为“曼彻斯特机场通勤线”，非“通勤列车”'),
    (re.compile(r'\bGB\s+Railfreight\b', re.I), re.compile(r'英国铁路货运(?:公司)?'), 'GB Railfreight 为英国私营货运品牌，请直接使用简称“GBRf”，勿译作“英国铁路货运公司”'),
    (re.compile(r'\b(?:Freightliner|Frghtliner)\b', re.I), re.compile(r'货运班列'), 'Freightliner 运营商译作“福莱特莱纳”，终端站名（如 London Gateway Frghtliner / Freightliner Terminal）译作“伦敦门户港货运集装箱站 / 货运集装箱站”，勿直译为“货运班列”'),
    (re.compile(r'London\s+Gateway\s+F(?:rght|reight)liner', re.I), re.compile(r'伦敦门户站'), 'London Gateway Frghtliner 为货运集装箱港口站“伦敦门户港货运集装箱站”，非客运“伦敦门户站”'),
    (re.compile(r'\bSoutheastern\b(?!\s+High\s*Speed)', re.I), re.compile(r'东南高铁线'), 'Southeastern 运营商请译为“东南铁路”，勿译作“东南高铁线”'),
    (re.compile(r'^(?!.*\b(?:round[\s-]?trip|return|back\s+and\s+forth)\b).*\b(?:Drive|Operate|Take|Run)\b[^\n]*\bbetween\b[^\n]*\band\b', re.I), re.compile(r'往返(?:于)?'), '驾驶任务的 between A and B 优先译为“在 A 与 B 之间运行”（以兼容双向复用描述，避免写反；也可视语境译“从 A 开往 B”），禁止译作“往返于/往返……之间”'),
    (re.compile(r'.+'), re.compile(r'往返(?!于)[^，。；！？\n]{2,30}之间'), '漏字语病：禁止写成“往返……之间”，between A and B 请改用“在 A 与 B 之间运行”'),
    (re.compile(r'\b(?:Freightliner|Colas|GBRf|GB\s+Railfreight|DRS|EWS|DB|Avanti|Southeastern|GWR|LNER|Northern|Southern|CrossCountry|WMT|WMR|EMR|TPE)\b', re.I), re.compile(r'(?:福莱特莱纳|Freightliner|科拉斯铁路|GBRf|DRS|EWS|德铁|阿万蒂西海岸|东南铁路|大西铁路|北方列车|南方铁路|越野铁路|西米德兰铁路|东米德兰铁路|奔宁快线)\s*英铁\s*\d+'), '私营运营商不得与国铁“英铁”叠写，请直接写“运营商 + Class XX 机车/动车组”'),
    (re.compile(r'\bspecial\s+service\b', re.I), re.compile(r'特殊(?:列车|班次|服务)'), 'special service（德文 Sonderzug）应译为“专列”，勿直译为“特殊列车/特殊服务”'),
    (re.compile(r'\bR\.M\.T\.', re.I), re.compile(r'\bR\.M\.T\.'), 'R.M.T. 为皇家邮政货运站（Royal Mail Terminal），请译作“皇家邮政货运站”，勿保留 R.M.T. 或硬加“站”'),
    (re.compile(r'\bECS\s+service\b', re.I), re.compile(r'空车转线|空客车底(?:服务|转线)'), 'ECS service（Leerzug）应译为“空车回送列车”或“回送空车”，勿译作“空车转线列车/空客车底服务”'),
    (re.compile(r'\bMedway\s+Valley\b', re.I), re.compile(r'梅德韦谷'), 'Medway Valley 请统一译作“梅德韦河谷”（如“梅德韦河谷线”），勿漏掉“河”字'),
    (re.compile(r'\bTrafford\s+Park\b', re.I), re.compile(r'特拉福德帕克'), 'Trafford Park 应译作“特拉福德公园”，勿音译为“特拉福德帕克”'),
    (re.compile(r'\bwagon\s+train\b', re.I), re.compile(r'货车列车'), 'wagon train 应译为“货运列车”，勿直译为“货车列车”'),
    (_P1_STOPPED_SHORT_EN_RE, _P1_STOPPED_SHORT_ZH_BAD_RE, 'stopped short of 指未到达/提前停车，严禁反译为“已在连挂范围内/范围内停车/过近/太近”'),
    (re.compile(r'\bDunblane\b', re.I), re.compile(r'阿洛厄'), 'Dunblane 应译为“邓布兰”，勿误译为“阿洛厄”'),
    (re.compile(r'\bCardiff\s+Central\b', re.I), re.compile(r'坎顿车库'), 'Cardiff Central 应译为“卡迪夫中央站”，勿误译为“坎顿车库”'),
    (re.compile(r'\bTilbury\b', re.I), re.compile(r'蒂尔堡'), '英国泰晤士河口 Tilbury 应译作“蒂尔伯里”，勿混淆为荷兰“蒂尔堡”（Tilburg）'),
    (re.compile(r'\bJn\.?(?:\s|$)', re.I), re.compile(r'^(?!.*(?:枢纽|联轨|交汇|道岔)).*站$'), '英国铁路地名缩写 Jn.（Junction）应译作“枢纽”，请勿省略 Jn. 并硬加“站”'),
    (re.compile(r'\bStatic\b', re.I), re.compile(r'静态展示'), '铁路时刻表/编组中的 Static 指“静态编组/静态列车”，请勿译作“静态展示”'),
    (re.compile(r'\bFKA\b'), re.compile(r'原(?:名|为|称)?[\u4e00-\u9fff]{2,}'), 'FKA 是英国铁路集装箱平车 TOPS 车型代码，请原样保留 FKA（如“（FKA）”），严禁按 Formerly Known As 译成“原……”'),
    (re.compile(r'\bM\.C\.T\.?', re.I), re.compile(r'马尔兰|M\.C\.T\.'), 'M.C.T. 为海运集装箱码头（Maritime Container Terminal），请译作“海运集装箱码头”'),
    (re.compile(r'\bTimetable\b', re.I), re.compile(r'运行图'), 'Timetable 在本游戏中统一译为“时刻表”，勿译作“运行图”'),
    (re.compile(r'\bUnisolate\b', re.I), re.compile(r'^(?!.*(?:解除|取消|退出|恢复)).*隔离'), 'Unisolate 为“解除隔离/取消隔离”，严禁反译为“隔离”'),
    (re.compile(r'\bDeactivate\b', re.I), re.compile(r'^(?!.*(?:停用|关闭|取消|解除|退出)).*(?:激活|启用)'), 'Deactivate 为“关闭/停用”，严禁反译为“激活/启用”'),
    (re.compile(r'\bLeft\s+Bumper\b', re.I), re.compile(r'左(?:缓冲|保险杠|后杠|扳机)'), '手柄键位 Left Bumper 请统一译作“左肩键”'),
    (re.compile(r'\bRight\s+Bumper\b', re.I), re.compile(r'右(?:缓冲|保险杠|后杠|扳机)'), '手柄键位 Right Bumper 请统一译作“右肩键”'),
    (re.compile(r'\bShoes\s+(?:Down|Up)\b', re.I), re.compile(r'鞋跟|鞋子'), '第三轨铁路 Shoes 指“受电靴/集电靴”，非“鞋跟”'),
    (re.compile(r'\bRail\s+Shoes?\b', re.I), re.compile(r'受电靴'), '非电气化/欧陆线路中的 Rail Shoe(s) 为“铁鞋/止轮器”，严禁误译为“受电靴”'),
    (re.compile(r'\bRight\s+Away\b', re.I), re.compile(r'右侧\s*Away|向右离开'), '英国铁路发车信号 Right Away 应译作“准许发车/发车信号”，禁止拆译为“右侧 Away”'),
    (re.compile(r'\bHeadout\b', re.I), re.compile(r'出线|出库'), 'Headout 为探出驾驶室车窗视角（探头视角），严禁误译为“出线/出库”'),
    (re.compile(r'\bFeather\b', re.I), re.compile(r'羽状道岔'), '英国信号机 Feather 为“羽状进路表示器”，非“羽状道岔”'),
    (re.compile(r'.+'), re.compile(r'站(?:编组站|港口|车辆段|机务段|存车线|货场)'), '地名已带“站”后缀时禁止直接拼接“编组站/港口/车辆段/机务段”等设施名（如“纽伦堡站编组站”应为“纽伦堡编组站”）'),
    (re.compile(r'\bLow\s+Cool\b', re.I), re.compile(r'冷却液'), '空调档位 Low Cool 应译作“制冷低档”，非“冷却液”'),
    (re.compile(r'\bBFK\b'), re.compile(r'牛肉'), 'Mk2D BFK 为英铁一等带守车室客车代码，请原样保留 BFK，勿译作“牛肉”'),
    (re.compile(r'\bLight\s+Loco(?:motive)?s?\b', re.I), re.compile(r'轻载|轻型'), 'Light Loco / Light Locomotive 应统一译作“单机”，勿译作“轻载/轻型机车”'),
    (re.compile(r'\bReverser\b', re.I), re.compile(r'换向器'), 'Reverser 请与官方一致统一译作“反向器”，勿译作“换向器”'),
    (re.compile(r'^(?!.*\bdoors?\b).*(?:\brelease(?:d|s|ing)?\b[^\n]{0,30}\b(?:hand)?brakes?\b|\b(?:hand)?brakes?\b[^\n]{0,30}\brelease(?:d|s|ing)?\b)', re.I), re.compile(r'(?:解除|释放|松开)[^\n]{0,6}(?:手)?制动|(?:手)?制动[^\n]{0,4}(?:解除|释放|松开)'), '制动语境的 release brake/handbrake 应与官方一致译作“缓解制动/缓解手制动”，勿译作“解除/释放/松开”'),
    (re.compile(r'\bcabless\b', re.I), re.compile(r'司机室'), 'cabless 请与官方一致译作“无驾驶室”，勿译作“无司机室”'),
    (re.compile(r'Branded\s*FCA', re.I), re.compile(r'品牌\s*FCA'), 'Branded FCA 为“涂装 FCA”，勿直译为“品牌 FCA”'),
    (re.compile(r'\bEur(?:p|o)\s+Tml\b', re.I), re.compile(r'隧道'), 'Eurp/Euro Tml 为欧洲货运站（European Terminal），非“欧洲隧道”'),
    (re.compile(r'\bintermodal\b', re.I), re.compile(r'空陆联运'), 'intermodal 为铁路“多式联运”，勿译作“空陆联运”'),
    (re.compile(r'\bStatics?\b'), re.compile(r'统计'), '铁路编组中的 Statics 指“静态编组”，非“统计”'),
    (re.compile(r'\bPower/Brake\b', re.I), re.compile(r'功率/制动'), 'Power/Brake 应译作“牵引/制动”，勿直译为“功率/制动”'),
    (re.compile(r'\bPORTAL\b', re.I), re.compile(r'传送门|门户'), '铁路地图中的 PORTAL 指区外“入口/地图边界”，勿译作“传送门/门户”'),
    (re.compile(r'\bGBRf\b', re.I), re.compile(r'英铁'), 'GBRf 为英国私营货运公司简称，请原样保留 GBRf，勿译作“英铁”'),
    (re.compile(r'\bbrakes?\b', re.I), re.compile(r'刹车'), '铁路制动统一译为“制动”，勿口语化译为“刹车”'),
    (re.compile(r'\b(?:throttle|gas)\b', re.I), re.compile(r'油门'), '铁路牵引统一译为“牵引/牵引手柄”，勿译作“油门”'),
    (re.compile(r'\bThrottle\b', re.I), re.compile(r'节流阀'), '机车/动车组牵引控制语境的 Throttle 应统一译作“牵引手柄”，勿译作“节流阀”'),
    (re.compile(r'\bTraining\s+Center\b', re.I), re.compile(r'培训中心'), 'Training Center 请与游戏官方简中统一译作“训练中心”，勿译作“培训中心”'),
    (re.compile(r'\bPower\s+Handle\b', re.I), re.compile(r'功率手柄'), 'Power Handle 应译作“牵引手柄”或“主控手柄”，勿直译为“功率手柄”'),
    (re.compile(r'\bDeadman\x27?s\s+Pedal\b', re.I), re.compile(r'死人踏板'), 'Deadman\x27s Pedal 应译作“无人警惕踏板/警惕踏板”，严禁直译为“死人踏板”'),
    (re.compile(r'^\s*Morning\s*,?\s*driver\b', re.I), re.compile(r'早班司机'), 'Morning driver 是问候语“早上好，司机！”，非“早班司机”'),
    (re.compile(r'Zelezny\s+Brod', re.I), re.compile(r'铁布罗德'), 'Zelezny Brod 应与 Železný Brod 统一音译为“热莱兹尼布罗德”，严禁意译为“铁布罗德”'),
    (re.compile(r'Vlecka\s+c\s*:', re.I), re.compile(r'次列车'), '捷克语 Vlecka c:（vlečka）指专用线/厂矿支线，非“次列车”'),
    (re.compile(r'\bscenarios?\b', re.I), re.compile(r'情景'), 'Scenario 请与游戏官方简中统一译作“场景”，勿译作“情景”'),
    (re.compile(r'\bgo\s+on\s+the\s+slows\b', re.I), re.compile(r'限速'), '英国铁路行话 go on the slows 指“改走慢线”，非“限速运行”'),
    (re.compile(r'\bform\s+\d+\s+of\s+\d+\b', re.I), re.compile(r'第[一二三\d]+(?:组|项指令)'), '德铁行车命令中的 form X of Y 指“命令表第X份（共Y份）”，非“第X组/第X项指令”'),
    (re.compile(r'\bSander\b', re.I), re.compile(r'桑德|砂纸|打磨'), 'Sander 为机车“撒砂器”，严禁音译为“桑德”或译作“砂纸/打磨”'),
    (re.compile(r'\bBar\b', re.I), re.compile(r'酒吧'), '铁路气压单位 Bar 应译作“巴”，严禁误译为“酒吧”'),
    (re.compile(r'\bFull\s+Service\b', re.I), re.compile(r'全服务|完整服务|全面服务|全功率'), '空气制动档位 Full Service 应译作“常用全制动”，严禁直译为“全服务”或误译为“全功率”'),
    (re.compile(r'\bService\s+Application\b', re.I), re.compile(r'服务制动'), '空气制动档位 Service Application 应译作“常用制动”，勿直译为“服务制动”'),
    (re.compile(r'\bFilling\s+Impulse\b', re.I), re.compile(r'注水'), '空气制动 Filling Impulse（Füllstoß）应译作“充风脉冲/过充脉冲”，非“注水脉冲”'),
    (re.compile(r'^Lap$', re.I), re.compile(r'空转|一圈|膝盖|大腿'), '空气制动阀档位 Lap 应译作“保压”，严禁误译为“空转”'),
    (re.compile(r'\bScreen\s+Heater\b', re.I), re.compile(r'屏幕加热'), '机车驾驶室 Screen Heater 指“风挡加热器”，非“屏幕加热器”'),
    (re.compile(r'\bPower\s+Controller\b', re.I), re.compile(r'功率控制器'), 'Power Controller 应译作“牵引控制器”，勿直译为“功率控制器”'),
    (re.compile(r'\bSaloon\b', re.I), re.compile(r'沙龙'), '客车车厢语境下的 Saloon 指“客室”（如客室门/客室照明），严禁音译为“沙龙”'),
    (re.compile(r'\bBrake\s+Overcharge\b', re.I), re.compile(r'制动过载'), 'Brake Overcharge 应统一译作“制动过充”，非“制动过载”'),
    (re.compile(r'\bEngineer\x27?s\s+Seat\b', re.I), re.compile(r'工程师座椅'), '铁路驾驶室 Engineer\x27s Seat 应译作“司机座椅”，非“工程师座椅”'),
    (re.compile(r'\b(?:Warrington\s+Bank\s+Quay|Old\s+Bank)\b', re.I), re.compile(r'银行'), '英国铁路地名中的 Bank 指河岸/坡道（如沃灵顿班克码头、托顿老班克），严禁译作“银行”'),
    (re.compile(r'\bindustry\s+Lead\b', re.I), re.compile(r'工业铅'), '美铁股道术语 industry Lead 指“工业牵出线/工业专用线”，非金属“铅”'),
    (re.compile(r'\brear\s+cab\s+wall\b', re.I), re.compile(r'后驾驶室后壁'), 'rear cab wall 指当前“驾驶室后壁”，勿误译为“后驾驶室后壁”'),
    (re.compile(r'\bSanta\s+Fe\s+Way\b', re.I), re.compile(r'圣菲铁路路'), 'Santa Fe Way 为道路名“圣菲路”，勿译作“圣菲铁路路”'),
    (re.compile(r'Mühlbergtunnel', re.I), re.compile(r'米特尔贝格隧道'), 'Mühlbergtunnel 应译作“米尔贝格隧道”，勿错拼为“米特尔贝格隧道”'),
    (re.compile(r'^(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)$', re.I), re.compile(r'^(?!\d{1,2}月$).+'), '3字母月份缩写（JAN–DEC）应直接译作“1月–12月”，严禁按设备/制动缩写胡译'),
    (re.compile(r'^Bright$', re.I), re.compile(r'布莱[特顿]'), '照明/显示亮度档位 Bright 应译作“高亮”，严禁音译为“布莱特/布莱顿”'),
    (re.compile(r'\bDoncaster\s+Carr\b', re.I), re.compile(r'卡车库'), 'Doncaster Carr Depot 为“唐卡斯特卡尔车辆段”，非“卡车库”'),
    (re.compile(r'\bwith\s+coaches\b', re.I), re.compile(r'教练陪同|在教练'), '铁路语境下 coaches 指“客车车厢”，非体育“教练”'),
    (re.compile(r'\bCut\s+(?:Bar|Lever)\b', re.I), re.compile(r'切割杆'), '美铁车钩部件 Cut Bar/Cut Lever 应译作“提钩杆”，非“切割杆”'),
    (re.compile(r'\bBuckeye\b', re.I), re.compile(r'耦合器'), '铁路车钩 Coupler/Buckeye 请统一译作“车钩”（如巴克艾车钩），勿译作“耦合器”'),
    (re.compile(r'\bhead\s*code\b', re.I), re.compile(r'车头代码'), '英国铁路 headcode 指“车次号”，勿直译为“车头代码”'),
    (re.compile(r'\bOverride\b', re.I), re.compile(r'超驰'), '铁路安全/控制语境的 Override 请统一译作“超控”，勿译作“超驰”'),
    (re.compile(r'\bAlderley\s+Edge\b', re.I), re.compile(r'奥尔德利奇'), 'Alderley Edge 应音译为“奥尔德利埃奇”，勿漏音译作“奥尔德利奇”'),
    (re.compile(r'\bUpperby\b', re.I), re.compile(r'上村'), '英国卡莱尔地名 Upperby 应音译为“阿珀比”（Upperby TMD 为“阿珀比机务检修段”），严禁意译为“上村”'),
    (re.compile(r'\bWillesden\b', re.I), re.compile(r'威尔士登'), '英国伦敦地名 Willesden 应统一译作“威尔斯登”，勿误作“威尔士登”'),
    (re.compile(r'\b(?:Doors?\s+Release|Release\s+(?:the\s+)?Doors?)\b', re.I), re.compile(r'缓解'), '车门语境的 Door Release/Release Doors 应译作“车门解锁/解锁车门”，严禁混用制动术语“缓解”'),
    (re.compile(r'\bDay\s+Head(?:lamp|light)s?\b', re.I), re.compile(r'日用前照灯'), 'Day Headlamp/Headlight 应译作“日间前照灯”，勿译作“日用前照灯”'),
    (re.compile(r'\bRbf\b'), re.compile(r'\bRbf\b'), '德铁站名缩写 Rbf（Rangierbahnhof）应译作“编组站”，请勿在译文中保留 Rbf'),
    (re.compile(r'\bSDGS\b', re.I), re.compile(r'\bSDGS\b', re.I), '英国铁路股道缩写 SDGS（Sidings）应译作“存车线”，请勿在译文中保留 SDGS'),
    (re.compile(r'^Junction$', re.I), re.compile(r'接线盒'), '铁路线路术语 Junction 应译作“道岔”，严禁译作电工“接线盒”'),
    (re.compile(r'^Service\s+\{(?:%|Service)\}$', re.I), re.compile(r'服务'), '制动档位 Service {%}/{Service} 应译作“常用制动”，严禁译作“服务”'),
    (re.compile(r'\bTMD\b', re.I), re.compile(r'机车维修车库'), '英国铁路 TMD（Traction Maintenance Depot）请统一译作“机务检修段”，勿译作“机车维修车库”'),
    (re.compile(r'\bpantographs?\b', re.I), re.compile(r'集电弓'), 'Pantograph 请与大陆铁路规范一致统一译作“受电弓”，禁用“集电弓”'),
    (re.compile(r'.+'), re.compile(r'制动[—\-/]?制动|站台站台|站车站|站站(?!停)|手柄手柄|执行操纵操作|进行操纵操作|尽量尽可能|发现[^，。；！？\n]{0,12}知识|厕所盥洗室|列车列车长|总风管风管|调车车辆|尽在在|超控控制'), '译文出现重复词根或明显中文病句（如“站站/站车站/手柄手柄/超控控制/厕所盥洗室/总风管风管/尽在在”），请改写为自然通顺的简体中文'),
]

_REASON_HINTS = {
    'invalid_basic': '译文为空、含 TBT 或占位符/格式标记不匹配',
    'ftext_icu_broken': 'UE4 FText 复数/序数/语法模板（如 {0}|plural(one=...,other=...)）的关键字或分支键名被破坏，请原样保留关键字与键名，仅翻译等号后的中文内容',
    'model_artifact': '包含残余占位符/模型废话/代码块标记（如 ⟦ ⟧）',
    'truncated_ellipsis': '译文未完整翻译并以多余省略号“……”截断结尾',
    'truncated_dangling': '译文在关键动词或助词处半截截断（疑似误输出英文双引号导致 JSON 提前闭合）',
    'truncated_no_term': '完整英文长句在译文中被腰斩且缺少结尾标点与后半句内容',
    'truncated_short': '长英文段落译文异常过短、严重漏译',
    'truncated_formation': '编组名称在“+”或括号处截断，丢失车厢或编组状态后缀',
    'number_dropped': '丢失了原文中的关键数字/年份/车号（如年代、编号、速度或指令数字）',
    'headcode_changed': '车次的数字与字母须完整保留，标题正文须译成中文',
    'inline_untranslated': '中文句子中夹杂未翻译的普通英文单词',
    'bare_foreign_word': '中文译文中裸留未翻译的外文词（请全部译为自然纯中文，不要附加英文括号注释）',
    'unsolicited_paren_gloss': '原文不含括号，请删除站名/地名/运营商后冗余的英文括号注释，直接输出自然纯中文',
    'awkward_vehicle_card': '车型牌卡语序生硬（英铁须保留 Class XX，如“运营商中文+涂装中文+Class XX 机车/动车组”；非英铁用“运营商中文+涂装中文+型号+型机车/动车组”）',
    'class_xx_mistranslated': '英国铁路 Class XX 应保留“Class XX”编号，禁止译为“XX 型”或“车型 XX”',
    'inconsistent_oebb': 'ÖBB 请统一译为“奥铁”，勿混用“奥地利联邦铁路”或半截保留 ÖBB',
    'untranslated_foreign_place': '中文译文中裸留未翻译的外文地名或带变音符外文词（请直接完整汉化，不要保留外文原文或追加英文括号）',
    'sentence_dropped': '英文包含多句但中文译文明显漏翻整句',
    'untranslated_station': '站名/地名原文原样未翻译',
    'untranslated_prose': '英文句子原样未翻译',
    'tag_dropped': '丢失了方括号编组状态标签（如 [Empty]/[Loaded]/[AI]/[Light]），严禁与相邻行串行吞字段',
    'duplicate_model': '车型数字在同一牌卡内无故重复（如“4024 型……4024 型”），请去掉冗余重复',
}

_SENT_ABBREV_RE = re.compile(
    r'(?:F\.L\.T|C\.S|P\.S|T\.M\.D|M\.D|N\.Y|hl\.\s*n)\.|'
    r'\b(?:No|St|Mr|Mrs|Dr|Hbf|Bf|Jn|Dep|Arr|Plt|Stn|Rd|Ave|Inc|Ltd|Co|Ft|Mt)\.',
    re.I,
)
_DECIMAL_RE = re.compile(r'\d+\.\d+')
_ELLIPSIS_RE = re.compile(r'\.{2,}|…+')
_EN_SENT_END_RE = re.compile(r'[.!?]+(?:\s+|$)')
_ZH_SENT_END_RE = re.compile(r'[。！？.!?]+')
_CANON_STATION_NAME_RE = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ\s'’.-]{3,}$")


def check_sentence_drop(source: str, target: str, *, max_ratio: float = 0.28) -> bool:
    """Detect multi-sentence English sources where whole sentences appear omitted in Chinese."""
    if not source or not target:
        return False
    ss = source.strip()
    zs = target.strip()
    if len(ss) < 60:
        return False
    src_clean = _ELLIPSIS_RE.sub(' ', _DECIMAL_RE.sub('0', _SENT_ABBREV_RE.sub('ABBR', TOKEN.sub(' ', ss))))
    tgt_clean = _ELLIPSIS_RE.sub(' ', _DECIMAL_RE.sub('0', TOKEN.sub(' ', zs)))
    en_sents = len(_EN_SENT_END_RE.findall(src_clean))
    zh_sents = len(_ZH_SENT_END_RE.findall(tgt_clean))
    return en_sents >= 3 and zh_sents <= en_sents - 2 and (len(zs) / max(len(ss), 1)) < max_ratio


def find_station_consistency_issues(
    resolved_map: dict[str, str],
    strings: dict,
    canonical_stations: dict[str, str],
) -> dict[str, list[str]]:
    """Find prose translations that mention a canonical English station/place without using its standard Chinese name."""
    compiled: list[tuple[re.Pattern, re.Pattern | None, str, str, str]] = []
    for en, zh in canonical_stations.items():
        en_s = en.strip()
        zh_s = zh.strip()
        en_fold = fold_diacritics(en_s)
        if len(en_s) < 5 or len(zh_s) < 2 or not _CANON_STATION_NAME_RE.fullmatch(en_fold):
            continue
        if not HAN.search(zh_s):
            continue
        zh_core = zh_s[:-1] if zh_s.endswith('站') and len(zh_s) >= 3 else zh_s
        fold_pat = re.compile(r'(?<!\w)' + re.escape(en_fold) + r'(?!\w)') if en_fold != en_s else None
        compiled.append((re.compile(r'(?<!\w)' + re.escape(en_s) + r'(?!\w)'), fold_pat, en_s, zh_s, zh_core))

    if not compiled:
        return {}

    issues: dict[str, list[str]] = {}
    for sid, zh in resolved_map.items():
        rec = strings.get(sid)
        if not rec or not zh:
            continue
        src = rec['s']
        if len(src) < 8:
            continue
        src_fold = fold_diacritics(src)
        hints: list[str] = []
        for pat, fold_pat, en_s, zh_s, zh_core in compiled:
            matched = bool(pat.search(src) or (fold_pat is not None and fold_pat.search(src_fold)))
            if matched and zh_core not in zh and en_s not in zh:
                hints.append(f'{en_s} 建议统一为“{zh_s}”')
        if hints:
            issues[sid] = hints[:5]
    return issues


_STATION_FACILITY_HINT_RE = re.compile(
    r'\b(?:reversing\s+siding|siding|sidings|loop|portal|turnback|stabling|headshunt|wash\s+plant|fuelling\s+point|depot|yard)\b',
    re.I,
)
_STATION_ALLOWED_LATIN_RE = re.compile(r'\b(?:Hbf|Bf|ICE|RER|TGV|DB|BR|JR|UK|US|S-Bahn|U-Bahn|P\d+|Pl\.?\s*\d+)\b', re.I)


def assess_station_confidence(
    en: str,
    zh: str,
    *,
    verified_by_wiki: bool = False,
    in_locked_dict: bool = False,
    wiki_checked: bool = False,
) -> tuple[str, list[str]]:
    """Score a Stage-1 auto-translated station/endpoint as ('high'|'medium'|'low', reasons)."""
    if in_locked_dict:
        return 'high', []
    en_s = (en or '').strip()
    zh_s = (zh or '').strip()
    reasons: list[str] = []
    han_chars = HAN.findall(zh_s)
    en_words = re.findall(r'[A-Za-zÀ-ÖØ-öø-ÿ]+', en_s)

    if _STATION_FACILITY_HINT_RE.search(en_s):
        reasons.append('facility_not_station')
    if len(en_words) == 1:
        if len(en_words[0]) >= 5 and len(han_chars) < 2:
            reasons.append('too_short_zh')
        elif len(en_words[0]) <= 8 and len(han_chars) >= 6:
            reasons.append('length_mismatch')
    elif len(en_words) >= 2 and len(han_chars) < 2:
        reasons.append('too_short_zh')

    zh_no_allowed = _STATION_ALLOWED_LATIN_RE.sub('', zh_s)
    if re.search(r'[A-Za-z]{2,}', zh_no_allowed):
        reasons.append('leftover_latin')
    if wiki_checked and not verified_by_wiki:
        reasons.append('wiki_unverified')
    elif not wiki_checked and not verified_by_wiki:
        reasons.append('unverified_offline')

    hard_flags = {'too_short_zh', 'length_mismatch', 'leftover_latin'}
    if any(r in hard_flags for r in reasons) or ('wiki_unverified' in reasons and 'facility_not_station' in reasons):
        return 'low', reasons
    if reasons:
        return 'medium', reasons
    return 'high', []


def has_model_artifact(target: str) -> bool:
    return bool(isinstance(target, str) and _ARTIFACT_RE.search(target))


_PROMPT_LEAK_KEY_RE = re.compile(r"""['"](?:ctx|terms|prev_bad|defect|src|id)['"]\s*:""")
_STATION_AND_SRC_RE = re.compile(r'\s+and\s+', re.I)
_STATION_CONJ_ZH_RE = re.compile(r'和|与|及|、|&')
_STATION_AND_ANY_SRC_RE = re.compile(r'\band\b|&|[/+]', re.I)
_STATION_HE_SAFE_RE = re.compile(r'和平|和谐|和歌山|和泉|和田|大和|浦和|昭和|宇和|十和田|仁和')
_STATION_PART_NUM_RE = re.compile(r'(?<![A-Za-z0-9])(?:Part|Pt\.?)\s*\d+', re.I)
_STATION_LOWER3_RE = re.compile(r'[a-z]{3,}')
_STATION_PAREN_RE = re.compile(r'[(（][^()（）]+[)）]')
_ALPHA_WORD_RE = re.compile(r'[A-Za-z]+')
_SLASH_ALPHA3_RE = re.compile(r'/[^{\r\n]*[A-Za-z]{3,}')
_UK_CLASS_ZH_RE = re.compile(r'(?<![A-Za-z0-9])Class\s*(\d{2,3}(?:/\d+)?)(?![A-Za-z0-9])', re.I)
_ZH_MISTRANSLATED_CLASS_RE = re.compile(r'(?:(?<!\d)(\d{2,3}(?:/\d+)?)\s*(?:型|级|系列)|车型\s*(\d{2,3}(?:/\d+)?)(?!\d))')


def _has_alnum_token(text: str, tok: str) -> bool:
    """Zero-regex check for tok bounded by non-[A-Za-z0-9] characters."""
    start = 0
    tlen = len(tok)
    n = len(text)
    while True:
        idx = text.find(tok, start)
        if idx < 0:
            return False
        left_ok = idx == 0 or not (text[idx - 1].isascii() and text[idx - 1].isalnum())
        end = idx + tlen
        right_ok = end == n or not (text[end].isascii() and text[end].isalnum())
        if left_ok and right_ok:
            return True
        start = idx + 1


def _has_word_token(text: str, word: str) -> bool:
    r"""Zero-regex check for word bounded by non-\w characters."""
    start = 0
    wlen = len(word)
    n = len(text)
    while True:
        idx = text.find(word, start)
        if idx < 0:
            return False
        left_ok = idx == 0 or not (text[idx - 1].isalnum() or text[idx - 1] == '_')
        end = idx + wlen
        right_ok = end == n or not (text[end].isalnum() or text[end] == '_')
        if left_ok and right_ok:
            return True
        start = idx + 1


def hard_rejection_reasons(source: str, target: str, *, mode: str = 'general') -> list[str]:
    """Return high-confidence quality defect tags that justify rejecting and re-translating a candidate."""
    if not is_valid_translation(source, target):
        return ['invalid_basic']

    reasons: list[str] = []
    ss = source.strip()
    zs = target.strip()

    if '|' in ss and has_broken_ftext_icu(ss, zs):
        reasons.append('ftext_icu_broken')
    if has_model_artifact(zs):
        reasons.append('model_artifact')
    if (('|' in zs and '|' not in ss) or ("','" in zs and "','" not in ss)
            or (':' in zs and _PROMPT_LEAK_KEY_RE.search(zs))):
        reasons.append('model_artifact')
    if mode == 'station':
        if _STATION_AND_SRC_RE.search(ss) and not _STATION_CONJ_ZH_RE.search(zs):
            reasons.append('station_pair_dropped')
        if ('和' in zs and not _STATION_AND_ANY_SRC_RE.search(ss)
                and not _STATION_HE_SAFE_RE.search(zs)):
            reasons.append('station_pair_added')
        if (_STATION_PART_NUM_RE.search(zs)
                or _STATION_LOWER3_RE.search(_STATION_PAREN_RE.sub('', zs))):
            reasons.append('inline_untranslated')

    bare = TOKEN.sub('', ss).strip()
    if zs == ss and is_translatable(ss):
        if mode == 'station':
            if _REAL_EN_WORD_RE.search(bare):
                reasons.append('untranslated_station')
        elif len(_LOWER_EN_WORD_RE.findall(bare)) >= 3:
            reasons.append('untranslated_prose')

    if (zs.endswith('……') or zs.endswith('...')) and not (
        ss.endswith('...') or ss.endswith('…') or ss.endswith('. . .')
    ):
        reasons.append('truncated_ellipsis')

    words = _ALPHA_WORD_RE.findall(ss)
    ratio = len(zs) / max(len(ss), 1)
    if len(words) >= 3:
        if _DANGLING_CLAUSE_RE.search(zs) and ratio < 0.45:
            reasons.append('truncated_dangling')
        elif len(words) >= 4 and _DANGLING_STRONG_RE.search(zs) and ratio < 0.45:
            reasons.append('truncated_dangling')
        elif zs.endswith(('：', ':')) and not ss.endswith(':'):
            reasons.append('truncated_dangling')
        elif _DANGLING_WEAK_RE.search(zs) and (ratio < 0.25 or (len(words) >= 6 and ss[-1] in '.!?')):
            reasons.append('truncated_dangling')
        elif zs.endswith(('型', '号')) and len(words) >= 6 and ss[-1] in '.!?' and ratio < 0.25:
            reasons.append('truncated_dangling')

    if '/' in ss and zs.endswith(('/', '／')) and _SLASH_ALPHA3_RE.search(ss) and 'truncated_dangling' not in reasons:
        reasons.append('truncated_dangling')

    if (
        len(words) >= 6
        and ss[-1] in '.!?'
        and not _ABBREV_END_RE.search(ss)
        and zs[-1] not in '。！？.!?…”’」』）)】]》"\'0123456789'
        and ratio < 0.20
    ):
        reasons.append('truncated_no_term')

    is_bilingual_slash = (' / ' in ss and bool(_DIACRITIC_WORD_RE.search(ss.split(' / ', 1)[0]))) and len(zs) >= 4
    if len(ss) >= 50 and ratio < 0.13 and not is_bilingual_slash:
        reasons.append('truncated_short')

    if (' + ' in ss and len(ss) >= 25 and ratio < 0.25) or (zs.startswith('+') and not ss.startswith('+')):
        reasons.append('truncated_formation')

    src_nums = _extract_significant_src_numbers(ss)
    headcode = _HEADCODE_PREFIX_RE.match(ss)
    if headcode and (not _has_alnum_token(zs, headcode[1])
                     or (is_prefixed_non_service_title(ss) and _FOUR_ALPHA_RE.search(ss) and not HAN.search(zs))):
        reasons.append('headcode_changed')
    if src_nums:
        tgt_nums = _extract_target_numbers(ss, zs)
        if not src_nums.issubset(tgt_nums):
            reasons.append('number_dropped')

    zs_no_paren = _PAREN_GLOSS_RE.sub('', zs)
    m_inline = _INLINE_LOWER_EN_RE.search(zs_no_paren)
    if m_inline and m_inline.group(1) not in _INLINE_EN_ALLOWLIST:
        reasons.append('inline_untranslated')

    has_han_no_paren = bool(HAN.search(zs_no_paren))
    if has_han_no_paren:
        if any(word not in _DIACRITIC_ALLOWLIST and
               (word not in _RAIL_DIACRITIC_IDENTIFIERS or not _has_word_token(ss, word))
               for word in (m.group(0) for m in _DIACRITIC_WORD_RE.finditer(zs_no_paren))):
            reasons.append('untranslated_foreign_place')
        elif _BARE_FOREIGN_PLACE_RE.search(zs_no_paren):
            reasons.append('untranslated_foreign_place')

    if has_han_no_paren or HAN.search(zs):
        m_awk = _AWKWARD_VEHICLE_CARD_RE.search(zs)
        if m_awk and m_awk.group(1) not in _VEH_CODE_AFTER_TYPE:
            reasons.append('awkward_vehicle_card')
        if '奥地利联邦铁路' in zs or _OEBB_NUM_RE.match(zs):
            reasons.append('inconsistent_oebb')
        m_dup = _DUP_MODEL_RE.search(zs)
        if m_dup and ss.count(m_dup.group(1)) < 2:
            reasons.append('duplicate_model')

    if '[' in ss and (
        (_TAG_EMPTY_SRC_RE.search(ss) and not _TAG_EMPTY_TGT_RE.search(zs))
        or (_TAG_LOADED_SRC_RE.search(ss) and not _TAG_LOADED_TGT_RE.search(zs))
        or (_TAG_AI_SRC_RE.search(ss) and not _TAG_AI_TGT_RE.search(zs))
        or (_TAG_LIGHT_SRC_RE.search(ss) and not _TAG_LIGHT_TGT_RE.search(zs))
    ):
        reasons.append('tag_dropped')

    for sp, tp, _hint in _DOMAIN_BAD_RULES:
        if sp.search(ss) and tp.search(zs):
            reasons.append('domain_mistranslation')
            break

    if 'class' in ss.lower():
        kept_cls = {m.group(1) for m in _UK_CLASS_ZH_RE.finditer(zs)}
        bad_cls = {m.group(1) or m.group(2) for m in _ZH_MISTRANSLATED_CLASS_RE.finditer(zs)}
        for m_cls in _UK_CLASS_NUM_RE.finditer(ss):
            cls_num = m_cls.group(1)
            if cls_num.split('/', 1)[0] in _NON_UK_CLASS_NUMS:
                continue
            if cls_num in bad_cls:
                reasons.append('class_xx_mistranslated')
                break

    if check_sentence_drop(ss, zs, max_ratio=0.22):
        reasons.append('sentence_dropped')

    return reasons


def is_acceptable_translation(source: str, target: str, *, mode: str = 'general') -> bool:
    """Return True when translation passes all structural and semantic integrity gates."""
    return not hard_rejection_reasons(source, target, mode=mode)


def describe_defects(source: str, target: str, reasons: list[str] | None = None) -> str:
    """Produce a concise Chinese explanation of detected defects to guide LLM repair."""
    tags = reasons if reasons is not None else hard_rejection_reasons(source, target)
    parts: list[str] = []
    for tag in tags:
        if tag == 'bare_foreign_word':
            bad_toks = find_bare_foreign_words(source, target)[:6]
            if bad_toks:
                parts.append(f'以下外文词在译文中裸留未译，请全部译为自然纯中文（不要附加英文括号）: {", ".join(bad_toks)}')
            else:
                parts.append(_REASON_HINTS[tag])
        elif tag == 'unsolicited_paren_gloss':
            bad_parens = find_unsolicited_paren_glosses(source, target)[:6]
            if bad_parens:
                parts.append(f'原文不含括号，请删除冗余英文括号注释（{", ".join(bad_parens)}），直接输出自然纯中文')
            else:
                parts.append(_REASON_HINTS[tag])
        elif tag == 'domain_mistranslation':
            for sp, tp, hint in _DOMAIN_BAD_RULES:
                if sp.search(source) and tp.search(target):
                    parts.append(hint)
        elif tag in _REASON_HINTS:
            parts.append(_REASON_HINTS[tag])
        else:
            parts.append(tag)
    return '；'.join(dict.fromkeys(parts))


_HEADCODE_PREFIX_RE = re.compile(r'^(\d[A-Z]\d{2})\s+[-–—]\s+')
_FOUR_ALPHA_RE = re.compile(r'[a-zA-Z]{4,}')
_OEBB_NUM_RE = re.compile(r'^ÖBB\s+\d+')
_DUP_MODEL_RE = re.compile(r'(?<!\d)(\d{2,4}(?:/\d+)?)\s*型[^\n]{1,36}(?<!\d)\1\s*型')
_TAG_EMPTY_SRC_RE = re.compile(r'\[\s*(?:Empty|Unloaded)\s*\]', re.I)
_TAG_EMPTY_TGT_RE = re.compile(r'空载|空车|空驶|空编组|Empty|Unloaded', re.I)
_TAG_LOADED_SRC_RE = re.compile(r'\[\s*Loaded\s*\]', re.I)
_TAG_LOADED_TGT_RE = re.compile(r'满载|载客|载货|满员|重车|运营|Loaded|[\[［]\s*装载(?=[^\s\]］])', re.I)
_TAG_AI_SRC_RE = re.compile(r'\[\s*AI\s*\]', re.I)
_TAG_AI_TGT_RE = re.compile(r'(?<![A-Za-z0-9])AI(?![A-Za-z0-9])', re.I)
_TAG_LIGHT_SRC_RE = re.compile(r'\[\s*Light\s*\]', re.I)
_TAG_LIGHT_TGT_RE = re.compile(r'单机|轻机|Light', re.I)
_UK_CLASS_NUM_RE = re.compile(r"\bClass\s+(\d{2,3}(?:/\d+)?)(?:['’]?s)?\b", re.I)

_WS_HYPHEN_RE = re.compile(r'[\s-]+')
_TEMP_SRC_RE = re.compile(r'(-?\d+(?:\.\d+)?)\s*°?[Cc]')
_TEMP_TGT_RE = re.compile(r'(-?\d+(?:\.\d+)?)\s*(?:℃|°C)')
_MULTI_SENT_PUNCT_RE = re.compile(r'[.!?]+')
_UNIT_READING_RE = re.compile(
    r'(?:[+-]?\d+(?:[.,]\d+)?|\{[A-Za-z0-9_]+\})\s*(?:°C|°F|℃|\b[CF]\b|bar|km/h|mph|kph|kN|kV|kW|MW|Hz|psi|rpm|mm|cm|m|t|%)',
    re.I,
)
_COMP_READING_RE = re.compile(r'[A-Za-z]{1,3}\s*[=<>]=?\s*[+-]?\d+(?:[.,]\d+)?')
_VERBATIM_NUM_TOK_RE = re.compile(
    r'(?:\d+(?:[.,]\d+)?(?:k?V|m?A|k?Hz|km/h|mph|bar|psi|kW|MW|m|km|%|°C)?|V[=<>]\d+|km/h|mph|kV|Hz|bar|psi)',
    re.I,
)
_WAGON_CODE_EXEMPT_RE = re.compile(
    r'(?:[A-Z][a-z]{1,2}\d{2,4}|(?!(?:Car|Cab|Bus|Day|Set|Run|Box|Map|Leg|End|Row|Act|Way|Key|Tip|Log|Pin|Fan|Air|Oil|Bar|Tap|Arm|Cap)\b)[A-Z][a-z]{1,2}\s\d{3,4}|![A-Z]{2,5})'
)
_SJ_CODE_RE = re.compile(r'(?:SJ|SO|SP)\s?\d{5,7} \d{5,7}')
_NSLOCTEXT_RE = re.compile(r'NSLOCTEXT\("\[[A-Fa-f0-9]{32}\]",\s*"[A-Fa-f0-9]{32}",\s*"([^"]+)"\)')
_FIRST_APP_RE = re.compile(r'\b1st\.? application\b', re.I)
_VERBATIM_RAIL_TOKENS = frozenset({
    'Esc', 'BP', 'DRA', 'DSD', 'AWS', 'TPWS', 'ETCS', 'GSM-R', 'GSMR', 'GSM', 'ERTMS',
    'SPAD', 'PBC', 'EASS', 'PTT', 'DPTS', 'MLA', 'PZB', 'LZB', 'Sifa', 'SIFA',
    'Indusi', 'MIREL', 'MCB', 'NBÜ', 'CSS', 'LSL', 'VZ', 'ATB', 'ZUB',
    'AFB', 'KVB', 'TVM', 'VACMA', 'ATS', 'ATS-P', 'ATS-S', 'ACSES', 'ATC', 'PTC', 'Integra-Signum', 'Signum',
    'ZMS', 'ZWS', 'MFA', 'DMSL', 'LVZ', 'TRS', 'BNSF', 'DRS', 'JNA', 'DIRFT', 'ČKD',
    'BoBo', 'CoCo', 'Wascosa', 'VTG', 'ERMEWA', 'GATX', 'Dako', 'Nacco', 'Touax',
})
_VERBATIM_RAIL_TOKENS_NORM = frozenset(_WS_HYPHEN_RE.sub('', k).casefold() for k in _VERBATIM_RAIL_TOKENS)


def audit_translation(source: str, target: str, *, hard_reasons: list[str] | None = None) -> list[str]:
    """Run grammar/placeholder/number/artifact/truncation/domain QA checks on a translated pair."""
    issues: list[str] = []
    if not isinstance(target, str) or not target.strip() or target.strip() == 'TBT':
        return ['untranslated']
    t_stripped = target.strip()
    s_stripped = source.strip()
    unchanged = t_stripped == s_stripped
    has_han = bool(HAN.search(t_stripped))
    verbatim_exempt = False
    if not has_han or unchanged:
        temp = _TEMP_SRC_RE.fullmatch(s_stripped)
        temp_t = _TEMP_TGT_RE.fullmatch(t_stripped) if temp else None
        same_temp = bool(temp and temp_t and temp_t.group(1) == temp.group(1))
        _norm_src = _WS_HYPHEN_RE.sub('', s_stripped).casefold()
        _norm_tgt = _WS_HYPHEN_RE.sub('', t_stripped).casefold()
        same_rail_acronym = bool(
            _norm_src and _norm_src == _norm_tgt
            and (t_stripped in _VERBATIM_RAIL_TOKENS or _norm_tgt in _VERBATIM_RAIL_TOKENS_NORM)
        )
        if same_temp or same_rail_acronym:
            verbatim_exempt = True
        elif unchanged:
            toks = t_stripped.split()
            verbatim_exempt = bool(
                _UNIT_READING_RE.fullmatch(t_stripped)
                or _COMP_READING_RE.fullmatch(t_stripped)
                or is_verbatim_exempt_vehicle_code(source)
                or t_stripped in _VERBATIM_RAIL_TOKENS
                or all(tok in _VERBATIM_RAIL_TOKENS for tok in toks)
                or (any(tok in _VERBATIM_RAIL_TOKENS for tok in toks)
                    and all(tok in _VERBATIM_RAIL_TOKENS or _VERBATIM_NUM_TOK_RE.fullmatch(tok) for tok in toks))
                or _WAGON_CODE_EXEMPT_RE.fullmatch(t_stripped)
                or _SJ_CODE_RE.fullmatch(t_stripped)
            )
    if unchanged and is_translatable(source) and not verbatim_exempt:
        issues.append('untranslated')
    if TOKEN.findall(source) != TOKEN.findall(target):
        issues.append('token_mismatch')
    loc = _NSLOCTEXT_RE.fullmatch(source) if source.startswith('NSLOCTEXT(') else None
    number_source = loc[1] if loc else source
    src_cmp = _normalize_number_text(_DECADE_OR_CURRENCY_RE.sub('', TOKEN.sub('', number_source)))
    tgt_cmp = _normalize_number_text(TOKEN.sub('', target))
    if '初制动位' in target and _FIRST_APP_RE.search(source):
        src_cmp = _FIRST_APP_RE.sub('', src_cmp)
    if NUMBER.search(src_cmp) and sorted(NUMBER.findall(src_cmp)) != sorted(NUMBER.findall(tgt_cmp)):
        sig_src = _extract_significant_src_numbers(source)
        tgt_nums = _extract_target_numbers(source, target)
        if sig_src:
            if not sig_src.issubset(tgt_nums):
                issues.append('number_mismatch')
        else:
            src_small = {int(n) for n in NUMBER.findall(src_cmp)}
            tgt_small = {int(n) for n in NUMBER.findall(tgt_cmp)} | {
                _ZH_DIGITS[ch] for ch in target if ch in _ZH_DIGITS
            }
            if not src_small.issubset(tgt_small):
                issues.append('number_mismatch')
    if not has_han and not verbatim_exempt:
        issues.append('no_han')
    if has_model_artifact(target):
        issues.append('model_artifact')
    if (len(source) >= 40 and len(t_stripped) < 4) or (len(t_stripped) > max(80, len(source) * 3)) or _REPEAT_CHAR_RE.search(t_stripped):
        issues.append('length_anomaly')
    if len(source) >= 25 and not verbatim_exempt:
        bare_t = TOKEN.sub('', target)
        non_space = [c for c in bare_t if not c.isspace()]
        if non_space and sum(c.isascii() and c.isalpha() for c in non_space) / len(non_space) > 0.65:
            issues.append('high_latin_ratio')
    hr = hard_reasons if hard_reasons is not None else hard_rejection_reasons(source, target)
    for tag in hr:
        if tag not in issues and tag != 'invalid_basic':
            issues.append(tag)
    if 'bare_foreign_word' not in issues and find_bare_foreign_words(source, target):
        issues.append('bare_foreign_word')
    if 'unsolicited_paren_gloss' not in issues and find_unsolicited_paren_glosses(source, target):
        issues.append('unsolicited_paren_gloss')
    if 'sentence_dropped' not in issues and check_sentence_drop(source, target, max_ratio=0.28):
        issues.append('sentence_dropped')
    return issues


def is_boilerplate_drive_service_desc(source: str) -> bool:
    """Return True for single-sentence A-to-B / between-A-and-B service blurbs ('Drive this ...')."""
    if not source or '\n' in source or '\r' in source:
        return False
    s = _BOILERPLATE_TAIL_STOP_RE.sub('', source.strip())
    if not _BOILERPLATE_DRIVE_RE.match(s):
        return False
    stripped = _ABBREV_DOT_RE.sub('', s).rstrip('.!?')
    return not _MULTI_SENT_PUNCT_RE.search(stripped)


def is_prefixed_non_service_title(source: str) -> bool:
    """Return True for creative train-prefixed titles without A-to-B route structure or shunting boilerplate."""
    if not source or '\n' in source or '\r' in source or len(source) > 140:
        return False
    s = source.strip()
    if not _PREFIX_RE.match(s):
        return False
    if decompose_service(source) is not None:
        return False
    if _TO_WORD_RE.search(s) or _SHUNT_TITLE_RE.search(s):
        return False
    return True


def is_natural_prose_for_review(source: str, min_chars: int = 55, min_words: int = 8) -> bool:
    """Return True for non-service prose lines long enough to benefit from AI pass-2 review."""
    s = (source or '').strip()
    return (
        len(s) >= min_chars
        and len(_PROSE_WORD_RE.findall(s)) >= min_words
        and decompose_service(source) is None
    )


_PORTAL_RE = re.compile(r'^Portal\s*-\s*(From|To)\s+(.+)$', re.I)
_TRACK_PAIR_RE = re.compile(r'^(.+?)\s+kolej\s+([0-9]+[A-Za-z]?)\s*(?:-|—|–)\s*(.+?)\s+kolej\s+([0-9]+[A-Za-z]?)$', re.I)
_TRACK_BARE_RE = re.compile(r'^(kolej|Platform|Siding|Track|Plat(?:\s*#)?)(?:\s+|(?<=#))([0-9]+[A-Za-z]?)$', re.I)
_TRACK_PLACE_RE = re.compile(r'^(.+?)\s+(kolej|Platform|Siding|Track|Plat(?:\s*#)?)(?:\s+|(?<=#))([0-9]+[A-Za-z]?)$', re.I)
_TRACK_TYPE_ZH = {'kolej': '道', 'platform': '号站台', 'plat': '号站台', 'siding': '号存车线', 'track': '号股道'}


def decompose_location_track(source: str) -> dict | None:
    """Atomically split Portal / kolej / Platform / Siding / Track strings into pure place names + fixed suffix templates."""
    if not source or '\n' in source or '\r' in source or len(source) > 140:
        return None
    s = source.strip()
    if not s or TOKEN.search(s):
        return None

    m_portal = _PORTAL_RE.match(s)
    if m_portal:
        place = m_portal.group(2).strip()
        if _is_valid_place_atom(place, max_len=65):
            return {'kind': 'portal', 'dir': m_portal.group(1).lower(), 'places': [place]}

    m_pair = _TRACK_PAIR_RE.match(s)
    if m_pair:
        p1, n1, p2, n2 = m_pair.group(1).strip(), m_pair.group(2), m_pair.group(3).strip(), m_pair.group(4)
        if all(_is_valid_place_atom(p, max_len=65) for p in (p1, p2)):
            return {'kind': 'track_pair', 'places': [p1, p2], 'n1': n1, 'n2': n2}

    m_bare = _TRACK_BARE_RE.match(s)
    if m_bare:
        return {'kind': 'track_bare', 'places': [], 'unit': re.sub(r'[\s#]+', '', m_bare.group(1).lower()), 'num': m_bare.group(2)}

    if _PREFIX_RE.match(s):
        return None
    m_trk = _TRACK_PLACE_RE.match(s)
    if m_trk:
        place, unit, num = m_trk.group(1).strip(), re.sub(r'[\s#]+', '', m_trk.group(2).lower()), m_trk.group(3)
        if _is_valid_place_atom(place, max_len=65):
            return {'kind': 'track_place', 'places': [place], 'unit': unit, 'num': num}
    return None


def assemble_location_track(source: str, parts: dict, place_map: dict[str, str]) -> str | None:
    """Reassemble a decomposed Portal/track item once its place atom(s) are translated."""
    lead_len = len(source) - len(source.lstrip(' '))
    trail_len = len(source) - len(source.rstrip(' '))
    lead_ws = source[:lead_len] if lead_len else ''
    trail_ws = source[len(source) - trail_len:] if trail_len else ''
    kind = parts['kind']
    if kind == 'portal':
        pl = place_map.get(parts['places'][0])
        if not pl:
            return None
        verb = '来自' if parts['dir'] == 'from' else '前往'
        res = f'{lead_ws}地图边界 - {verb}{pl.strip()}{trail_ws}'
    elif kind == 'track_pair':
        p1 = place_map.get(parts['places'][0])
        p2 = place_map.get(parts['places'][1])
        if not p1 or not p2:
            return None
        res = f"{lead_ws}{p1.strip()} {parts['n1']} 道—{p2.strip()} {parts['n2']} 道{trail_ws}"
    elif kind == 'track_bare':
        res = f"{lead_ws}{parts['num']} {_TRACK_TYPE_ZH[parts['unit']]}{trail_ws}"
    elif kind == 'track_place':
        pl = place_map.get(parts['places'][0])
        if not pl:
            return None
        res = f"{lead_ws}{pl.strip()} {parts['num']} {_TRACK_TYPE_ZH[parts['unit']]}{trail_ws}"
    else:
        return None
    return res if is_valid_translation(source, res) else None


_FORMATION_TAG_RE = re.compile(r'\s*\[([^\[\]]+)\]\s*$')
_FORMATION_TAG_ZH = {
    'empty': '[空载]',
    'loaded': '[满载]',
    'unloaded': '[空载]',
    'wood': '[木材]',
    'coal': '[煤炭]',
    'aggregates': '[骨料]',
    'clean ballast': '[净道砟]',
    'dirty ballast': '[废道砟]',
    'sleepers': '[轨枕]',
    'down loaded': '[下行满载]',
    'up loaded': '[上行满载]',
    'down empty': '[下行空载]',
    'up empty': '[上行空载]',
    'nuclear': '[核燃料]',
    'military': '[军用]',
    'ai': '[AI]',
    'expert': '[专家版]',
    'light': '[单机]',
}
_FORMATION_DETECT_RE = re.compile(r'\s\+\s|\b\d+\s*[x×]\b|\b[x×]\s*\d+\b', re.I)
_FORMATION_PRE_RE = re.compile(r'^(\d+)\s*[x×]\s+(.+)$', re.I)
_FORMATION_POST_RE = re.compile(r'^(.+?)\s+[x×]\s*(\d+)$', re.I)
_FORMATION_SUFFIX_UNIT_RE = re.compile(r'^(.*?)\s+(wagons?|coaches?|cars?)$', re.I)
_CLASS_VARIANT_RE = re.compile(r'((?:[A-Z]+ )?Class (\d{3}))(/\d+)?(?: (\d+) Cars?)?', re.I)


def try_compose_formation(source: str, term_lookup: dict[str, str]) -> str | None:
    """Deterministically compose consist/formation formulas when every unit and tag resolves cleanly."""
    if not source or '\n' in source or '\r' in source or len(source) > 140 or TOKEN.search(source):
        return None
    s = source.strip()
    if not (_FORMATION_DETECT_RE.search(s) or _FORMATION_TAG_RE.search(s)):
        return None
    cargo = re.fullmatch(r'KWA Well Wagon x(\d+) \[Loaded\] (Tanks|Trucks)', s)
    if cargo:
        load = '坦克' if cargo[2] == 'Tanks' else '卡车'
        return f'KWA 凹底平车 ×{cargo[1]} [装载{load}]'
    is_pax = is_passenger_vehicle_card(s) or 'MüNeX' in s
    low_lookup = {k.strip().lower(): v.strip() for k, v in term_lookup.items() if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()}
    for en, zh in [('Sdgkkmss Taschenwagen','Sdgkkmss 袋式平车'), ('DB BR 101','DB BR 101'),
                   ('MüNeX','MüNeX 客车'), ('Bpmmbdzf 286.3','Bpmmbdzf 286.3'),
                   ('ÖBB 4024 CityShuttle','奥铁 4024 型动车组 CityShuttle'),
                   ('ÖBB 4024 CityShuttle Regiobahn/S-Bahn Steiermark','奥铁 4024 型动车组 CityShuttle Regiobahn/施蒂利亚州快铁')]:
        low_lookup.setdefault(en.lower(),zh)
    segs = [seg.strip() for seg in s.split(' + ')]
    out_segs: list[str] = []
    for seg in segs:
        if not seg:
            return None
        tag_zh = ''
        m_tag = _FORMATION_TAG_RE.search(seg)
        if m_tag:
            tag_key = m_tag.group(1).strip().lower()
            if tag_key not in _FORMATION_TAG_ZH:
                return None
            tag_val = '[载客]' if (is_pax and tag_key == 'loaded') else _FORMATION_TAG_ZH[tag_key]
            tag_zh = ' ' + tag_val
            seg = seg[:m_tag.start()].strip()

        count = None
        pos = ''
        m_pre = _FORMATION_PRE_RE.match(seg)
        if m_pre:
            count, seg, pos = int(m_pre.group(1)), m_pre.group(2).strip(), 'pre'
        else:
            m_post = _FORMATION_POST_RE.match(seg)
            if m_post:
                seg, count, pos = m_post.group(1).strip(), int(m_post.group(2)), 'post'

        # Check full segment first (in case term_lookup already maps e.g. 'MLA Wagons' or 'Light Locomotive')
        unit_zh = low_lookup.get(seg.lower())
        variant = _CLASS_VARIANT_RE.fullmatch(seg) if is_pax and not unit_zh else None
        if variant:
            base, number, sub, cars = variant.groups()
            known = low_lookup.get(base.lower(), '')
            pattern = rf'(?<!\d){number}(?=\s*型)'
            if len(re.findall(pattern, known)) == 1:
                unit_zh = re.sub(pattern, number + (sub or ''), known)
                if cars:
                    unit_zh += f' {cars} 节编组'
        if unit_zh is None:
            m_suf = _FORMATION_SUFFIX_UNIT_RE.match(seg)
            if m_suf:
                base, suf = m_suf.group(1).strip(), m_suf.group(2).lower()
                suf_zh = '货车' if suf.startswith('wagon') else ('客车' if suf.startswith('coach') else '车厢')
                base_zh = low_lookup.get(base.lower()) or (base if RAIL_CODE_RE.fullmatch(base) else None)
                if base_zh:
                    unit_zh = f'{base_zh} {suf_zh}'
            elif RAIL_CODE_RE.fullmatch(seg):
                unit_zh = seg
        if not unit_zh:
            return None

        if pos == 'pre':
            if seg == 'MüNeX':
                unit = '节'
            elif '机车' in unit_zh and not any(k in unit_zh for k in ('客车', '货车', '车厢', '动车组')):
                unit = '台'
            else:
                unit = '辆'
            out_segs.append(f'{count} {unit} {unit_zh}{tag_zh}')
        elif pos == 'post':
            out_segs.append(f'{unit_zh} ×{count}{tag_zh}')
        else:
            out_segs.append(f'{unit_zh}{tag_zh}')
    result = ' + '.join(out_segs)
    return result if is_valid_translation(source, result) else None


_REGION_CZ_RE = re.compile(r'(?:liberec|stara\s*paka|vsim_cz|lbsp|praha|prague|cd\d{3})', re.I)
_REGION_CH_RE = re.compile(r'(?:arosa|bernina|luzern|lucerne|sursee|gotthard|albula|rhaetian|(?<![A-Za-z])rhb(?![A-Za-z])|(?<![A-Za-z])sbb(?![A-Za-z])|rabe\s*523|allegra)', re.I)
_REGION_NL_RE = re.compile(r'(?:zwolle|groningen|utrecht|amsterdam|rotterdam|koploper|icmm|prorail|nederland|ns_(?:icmm|sng|slt|virm|ddz|ddm|flirt|1700|1800))', re.I)
_REGION_FR_RE = re.compile(r'(?:lgv|mediterranee|marseille|avignon|(?<![A-Za-z])sncf(?![A-Za-z])|(?<![A-Za-z])tgv(?![A-Za-z]))', re.I)
_REGION_JP_RE = re.compile(r'(?:tadami|shinkansen|kiha\s*\d+|aizu|wakamatsu|(?<![A-Za-z])jr[\s_]+(?:east|west|central|freight|kyushu|hokkaido|shikoku))', re.I)
_REGION_CA_RE = re.compile(r'(?:oakville|canadian\s*national|canadian\s*pacific|via\s*rail|(?<![A-Za-z])cn_?gp)', re.I)
_REGION_CA_CS_RE = re.compile(r'(?:^|[-_\s])(?:CN|CP)_(?=(?:GP|SD|ES|AC|C44|MP|F40|F59|Dash|Oakville|Rail|Freight|Loco|Route))')
_REGION_US_RE = re.compile(r'(?:santafe|cajon|socal|bnsf|sandpatch|horseshoe|clinchfield|sherman|harlem|peninsula|norfolk|ns_heritage|dash8|dash9|sd70|sd40|gp38|gp40|es44|c40|ac4400|amtrak|csx|metrolink|caltrain|lirr|mbta|njt)', re.I)
_REGION_DE_RE = re.compile(r'(?:neckartal|nek_dbb|nurnberg|nuremberg|kassel|koln|aachen|spessart|almtal|austria|semmering|vorarlberg|frankfurt|munich|münchen|hamburg|bremen|stuttgart|leipzig|ruhr|oebb|öbb|eurofima|westbahn|(?<![A-Za-z])dbb?(?![A-Za-z])|(?<![A-Za-z])br(?:23|101|110|111|112|114|140|143|145|146|155|182|185|187|193|194|204|218|363|401|403|406|411|412|422|423|425|442|612|628|642|766)(?![0-9])|(?<![A-Za-z])e94(?![0-9])|sbn|srm|vbrg|dresden)', re.I)
_REGION_UK_RE = re.compile(r'(?:wcml|ecml|gwml|lner|crewe|preston|manchester|birmingham|cross.?city|medway|faversham|paddington|thames|ecw|london|southeastern|great.?western|greater.?anglia|south.?yorkshire|severn.?valley|ukgb|branded.?fca|bcc_regional|newjourneys1972|airedale|wharfedale|gwr|tpe|tfw|emr|colas|freightliner|class[\s_-]*\d{2,3}|(?<![A-Za-z])cl-|(?<![A-Za-z])hst(?![A-Za-z]))', re.I)

_REGION_STAGE2_CODES: tuple[tuple[str, re.Pattern], ...] = (
    ('cz', re.compile(r'(?:^|[-_\s])CZ(?:[-_\s]|$)')),
    ('ch', re.compile(r'(?:^|[-_\s])CH(?:[-_\s]|$)')),
    ('nl', re.compile(r'(?:^|[-_\s])NL(?:[-_\s]|$)')),
    ('fr', re.compile(r'(?:^|[-_\s])FR(?:[-_\s]|$)')),
    ('jp', re.compile(r'(?:^|[-_\s])(?:JP|JR)(?:[-_\s]|$)')),
    ('ca', re.compile(r'(?:^|[-_\s])CA(?:[-_\s]|$)')),
    ('us', re.compile(r'(?:^|[-_\s])US(?:[-_\s]|$)')),
    ('de_at', re.compile(r'(?:^|[-_\s])(?:DE|GER)(?:[-_\s]|$)|^AT[-_]')),
    ('uk', re.compile(r'(?:^|[-_\s])(?:UK|uk)(?:[-_\s]|$)')),
)
_REGION_BADGE = {
    'uk': 'UK', 'de_at': 'DE-AT', 'us': 'US', 'cz': 'CZ',
    'ch': 'CH', 'nl': 'NL', 'fr': 'FR', 'jp': 'JP', 'ca': 'CA', 'global': 'GLOBAL',
}


_ROUTES_COUNTRIES_CACHE: dict[str, str] | None = None


def _load_routes_countries() -> dict[str, str]:
    global _ROUTES_COUNTRIES_CACHE
    if _ROUTES_COUNTRIES_CACHE is not None:
        return _ROUTES_COUNTRIES_CACHE
    out: dict[str, str] = {}
    try:
        import json as _json
        from pathlib import Path as _Path
        p = _Path(__file__).resolve().parent / 'dictionaries' / 'routes.json'
        if p.is_file():
            raw = _json.loads(p.read_text(encoding='utf-8')).get('countries') or {}
            for k, v in raw.items():
                if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                    vv = 'de_at' if v.strip().lower() in ('de', 'at', 'de_at') else v.strip().lower()
                    if vv in _REGION_BADGE:
                        out[k.strip().lower()] = vv
    except Exception:
        pass
    _ROUTES_COUNTRIES_CACHE = out
    return out


def _normalize_pak_lookup_key(pak: str) -> str:
    s = str(pak or '').strip().lower()
    if s.startswith('ts2prototype-windowsnoeditor-'):
        s = s[len('ts2prototype-windowsnoeditor-'):]
    if s.endswith('.pak'):
        s = s[:-4]
    return s


def infer_pak_region_context(paks: list[str], namespace: str = '') -> tuple[str, str, str]:
    """Infer (region, ctx_domain, ctx_label) from pak names and optional locres namespace."""
    routes_map = _load_routes_countries()
    region = ''
    for pk in (paks or ()):
        hit = routes_map.get(_normalize_pak_lookup_key(pk))
        if hit:
            region = hit
            break
    joined = ' '.join(paks or ())
    # Stage 1: high-confidence route/operator/rolling-stock signals
    if region:
        pass
    elif _REGION_CZ_RE.search(joined):
        region = 'cz'
    elif _REGION_CH_RE.search(joined):
        region = 'ch'
    elif _REGION_NL_RE.search(joined):
        region = 'nl'
    elif _REGION_FR_RE.search(joined):
        region = 'fr'
    elif _REGION_JP_RE.search(joined):
        region = 'jp'
    elif _REGION_CA_RE.search(joined) or _REGION_CA_CS_RE.search(joined):
        region = 'ca'
    elif _REGION_US_RE.search(joined):
        region = 'us'
    elif _REGION_DE_RE.search(joined):
        region = 'de_at'
    elif _REGION_UK_RE.search(joined):
        region = 'uk'
    else:
        # Stage 2: strict country code fallback only when no strong feature matched
        for reg_code, code_re in _REGION_STAGE2_CODES:
            if code_re.search(joined):
                region = reg_code
                break
        else:
            region = 'global'
    ctx_domain = paks[0] if paks else region
    badge = _REGION_BADGE[region]
    ns_s = (namespace or '').strip()
    if ns_s and ns_s.lower() not in ctx_domain.lower() and len(ns_s) <= 32:
        ctx_label = f'{badge} | {ctx_domain} | {ns_s}'
    else:
        ctx_label = f'{badge} | {ctx_domain}'
    return region, ctx_domain, ctx_label


_INHERIT_EXCLUDE_RE: dict[str, re.Pattern] = {
    'us': re.compile(
        r'^(?:Barstow|Cajon Pass|San Bernardino|Victorville|Santa Fe|ATSF|BNSF|US Freight Engineer|' 
        r'US\s|Amtrak|CSX|Union Pacific|Caltrain|LIRR|MBTA|NJT|Metrolink|Sand Patch|Horseshoe Curve|Clinchfield|Sherman Hill)',
        re.I,
    ),
    'de_at': re.compile(
        r'^(?:DB\b|BR\s+\d|RBH\b|MBS\b|RCC\b|RTS\b|SETG\b|STB\b|ÖBB\b|VOR$|VVT$|VMOBIL$|SBN$|'
        r'Neckartalbahn$|Almtalbahn$|Grünau im Almtal$|Cityjet$|CityShuttle$|Railjet$|Regional-Express$|Regionalbahn$|'
        r'PZB\b|Wachsam$|Frei$|Befehl\s+40$|Hp\s+\d|Vr\s+\d|Sh\s+\d|Ks\s+\d|Zs\s+\d|Ne\s+\d|Lf\s+\d|Zugart\s+[OMU]$)',
        re.I,
    ),
}


def filter_inherited_region_dict(parent_region: str, parent_dict: dict[str, str]) -> dict[str, str]:
    """Filter out operator-, route-, and country-specific entries when inheriting a parent L2 region dictionary."""
    if not parent_dict:
        return {}
    excl = _INHERIT_EXCLUDE_RE.get(parent_region)
    if excl is None:
        return dict(parent_dict)
    return {k: v for k, v in parent_dict.items() if not excl.search(k)}


_POLYSEMOUS_CTX_WORD_RE = re.compile(
    r'\b(?:tanks?|gas|ac|blind|switch(?:es)?|bar|shoes?|nv|cool|mode|plate|guard|stock|bell|horn|fan)\b',
    re.I,
)


def needs_context_isolated_tm(source: str) -> bool:
    """Return True for short (<25 char) or polysemous (<=45 char) strings whose AI TM cache isolates by DLC domain."""
    s = (source or '').strip()
    return len(s) < 25 or (len(s) <= 45 and bool(_POLYSEMOUS_CTX_WORD_RE.search(s)))


def is_polysemous_ctx_term(source: str) -> bool:
    """Return True when source contains a short-context polysemous word that must never fall back to global TM."""
    s = (source or '').strip()
    return len(s) <= 45 and bool(_POLYSEMOUS_CTX_WORD_RE.search(s))


_STEM_LEAD_VERB_RE = re.compile(
    r'^(?:open|close|lock|unlock|enable|disable|raise|lower|start|stop|apply|release|set|select|switch|turn|move|press|hold|pull|push|activate|deactivate|isolate|unisolate)\b\s*',
    re.I,
)
_STEM_TRAIL_STATE_RE = re.compile(
    r'(?:\s*[-:,(\[]\s*(?:part\s*\d+|on|off|up|down|left|right|bright|dim|high|low|auto|manual|normal|full|empty|loaded)\s*[\])]?|\s+\b(?:on|off|up|down|left|right|bright|dim|high|low|auto|manual|normal|full|empty|loaded|\d+)\b)+\s*[.!?]*$',
    re.I,
)


def clustering_stem_key(source: str) -> str:
    """Normalize away leading verbs and trailing toggle states so related UI/control strings batch together."""
    s = re.sub(r'\s+', ' ', (source or '').strip())
    s = _STEM_LEAD_VERB_RE.sub('', s)
    s = _STEM_TRAIL_STATE_RE.sub('', s)
    return s.strip(' .,:;-_()[]').lower() or (source or '').strip().lower()


_HIGH_RISK_STRICT_RE = re.compile(
    r'\b(?:unisolate|deactivate|isolate|unstick|stuck|stabling|empty\s+stock|charter\s+service|farewell\s+tour|bi[- ]mode|operate\s+the\s+leg|bumper|trigger|shoes?|ac\b|cool|blind|switch(?:es)?|limit\s+of\s+shunt|possession|hpt|climb\s+up|bell)\b',
    re.I,
)
_PHRASAL_UP_DOWN_RE = re.compile(
    r'\b(?:set|pick|warm|speed|start|power|build|line|hook|couple|step|shut|slow|bring|pull|back|turn|look|head|walk|run|sit|stand|break|hold)\s+(?:up|down)\b',
    re.I,
)
_HIGH_RISK_DIR_RE = re.compile(r'\b(?:up|down|left|right)\b', re.I)
_HARMLESS_PAREN_RE = re.compile(
    r'\(\s*(?:\d+\s+stops?|Part\s+\d+|Empty|Loaded|Light|AI|Reduced)\s*\)',
    re.I,
)
_ACRONYM_TOKEN_RE = re.compile(r'\b[A-Z]{2,5}\b')
_PAREN_CONTENT_RE = re.compile(r'\([^)]{2,24}\)')
_KNOWN_SAFE_ACRONYMS = {
    'UK', 'US', 'EU', 'BR', 'DB', 'GWR', 'AWC', 'LNER', 'LNWR', 'TPE', 'EMR', 'SWR',
    'WMT', 'WMR', 'XC', 'NT', 'SN', 'SE', 'TFL', 'LO', 'WCML', 'ECML', 'GWML', 'HST',
    'EMU', 'DMU', 'ECS', 'TMD', 'FLT', 'MCT', 'RMT', 'MOD', 'BNF', 'PZB', 'LZB', 'AWS',
    'TPWS', 'DRA', 'DSD', 'DVD', 'SIFA', 'AFB', 'ETCS', 'GSM', 'LED', 'HUD', 'AI', 'OK',
    'AM', 'PM', 'MPH', 'KMH', 'DC', 'KB', 'MB', 'GB', 'II', 'III', 'IV', 'VI', 'CD',
    'OBB', 'ÖBB', 'SBB', 'NS', 'SNCF', 'BNSF', 'UP', 'CSX', 'EMD', 'GE', 'TO', 'IN',
    'ON', 'OF', 'AT', 'BY', 'OR', 'NO', 'IS', 'IT', 'BE', 'AS', 'AN', 'THE', 'AND',
    'FOR', 'NOT', 'ALL', 'NEW', 'OLD', 'END', 'RUN', 'SET', 'OFF', 'CAR', 'CAB', 'DAY',
    'WAY', 'OUT', 'RED', 'TOP', 'MAX', 'MIN', 'REV', 'FWD',
}


def is_high_risk_review_item(source: str) -> bool:
    """Identify short trap instructions, unknown acronym/code-bearing strings, and creative/tutorial titles for Pass-2 Critic."""
    s = (source or '').strip()
    if (
        not s
        or decompose_service(s) is not None
        or decompose_location_track(s) is not None
        or is_boilerplate_drive_service_desc(s)
        or is_vehicle_card(s)
    ):
        return False
    if is_prefixed_non_service_title(s) or is_tutorial_or_scenario_title(s):
        return True
    # These operational phrases are easy to render fluently while reversing or
    # weakening the instruction. Include them even in longer tutorial prose.
    if len(s) <= 500 and _HIGH_RISK_STRICT_RE.search(s):
        return True
    if len(s) <= 45 and _HIGH_RISK_DIR_RE.search(_PHRASAL_UP_DOWN_RE.sub(' ', s)):
        return True
    if len(s) <= 80:
        s_clean = _HARMLESS_PAREN_RE.sub(' ', s)
        if _PAREN_CONTENT_RE.search(s_clean):
            return True
        for tok in _ACRONYM_TOKEN_RE.findall(s_clean):
            if tok not in _KNOWN_SAFE_ACRONYMS:
                return True
    return False


TEXT_ROLE_LABELS: dict[str, str] = {
    'cab_ui': '驾驶室控件/UI标签',
    'timetable': '时刻表/车次/编组',
    'objective': '任务目标/教程指令',
    'dialogue': '无线电/角色对话',
    'lore': '线路/车型简介',
    'general': '通用文本',
}

_DIALOGUE_ROLE_RE = re.compile(
    r'^(?:Driver|Guard|Signaller|Signalman|Dispatcher|Conductor|Controller|PICOP|Control|Station\s+Master|Instructor|Passenger)\s*[:：]|'
    r'^(?:Hello|Hi|Hey|Good\s+(?:morning|afternoon|evening)|Welcome\s+aboard|Attention\s+passengers|Ladies\s+and\s+gentlemen)\b|'
    r'\b(?:I\s+read\s+back|Sperrfahrt|Over\.|Copy\s+that|Roger\b|'
    r'here\s+[A-Za-zÀ-ÖØ-öø-ÿ\-\s]{0,24}(?:dispatcher|signaller|signalman|control)|'
    r'this\s+is\s+(?:your\s+)?(?:driver|conductor|guard|dispatcher|signaller|control))\b',
    re.I,
)
_OBJECTIVE_VERB_RE = re.compile(
    r'^(?:Press|Set|Move|Open|Close|Turn|Insert|Apply|Release|Switch|Hold|Drive|Operate|Wait|Stop|'
    r'Couple|Uncouple|Walk|Sit|Climb|Enter|Exit|Check|Enable|Disable|Activate|Deactivate|Isolate|'
    r'Unisolate|Acknowledge|Reset|Start|Continue|Proceed|Follow|Change|Pull|Push|Raise|Lower|'
    r'Select|Use|Take|Bring|Keep|Maintain|Ensure|Confirm|Contact|Board|Alight|Head|Go|Leave|Load|Unload|'
    r'Increase|Decrease|Reduce|Adjust|Engage|Disengage|Now|Next|Then|First|Finally|Remember|Make\s+sure|Be\s+sure|Once\s+(?:the|you)|Before\s+(?:you|departing|moving))\b',
    re.I,
)
_GAMEPLAY_INSTRUCT_RE = re.compile(
    r'\b(?:you\s+(?:can|will|need|should|must|have\s+to)|press|hold|move|release|increase|decrease|'
    r'throttle|brake|reverser|master\s+key|pantograph|bumper|trigger)\b',
    re.I,
)
_CAB_UI_HINT_RE = re.compile(
    r'\b(?:Switch|Breaker|MCB|Button|Lever|Handle|Valve|Key|Lamp|Light|Lights|Gauge|Indicator|'
    r'Display|Screen|Panel|Door|Doors|Brake|Throttle|Reverser|Pantograph|Horn|Whistle|Sander|'
    r'Wiper|Heater|Demist|Fan|Buzzer|Bell|Isolat|Cutout|Camera|Headout|View|Mode|Notch|Step|Test|Reset|Off|On)\b',
    re.I,
)


def infer_text_role(source: str, slot: str = '', ns: str = '') -> str:
    """Classify a TSW localization string into a functional genre role for bucketing and prompting."""
    if not isinstance(source, str):
        return 'general'
    s = source.strip()
    if not s:
        return 'general'
    slot_l = (slot or '').lower()
    ns_l = (ns or '').lower()
    is_gameplay = '_gameplay' in slot_l or 'gameplay' in ns_l or 'scenario' in ns_l or 'tutorial' in ns_l

    if (
        is_vehicle_card(s)
        or decompose_service(s) is not None
        or decompose_location_track(s) is not None
        or is_prefixed_non_service_title(s)
        or re.match(r'^Static[A-Z0-9]', s)
    ):
        return 'timetable'

    if _DIALOGUE_ROLE_RE.search(s) or (s.startswith(('"', '“')) and s.endswith(('"', '”'))):
        return 'dialogue'

    words = re.findall(r"[A-Za-z0-9']+", s)
    n_words = len(words)
    sent_ends = len(re.findall(r'[.!?](?:\s|$)', s))

    if _OBJECTIVE_VERB_RE.search(s) and n_words <= 65:
        return 'objective'
    if is_gameplay and ('{' in s or '[button]' in s.lower() or _GAMEPLAY_INSTRUCT_RE.search(s)):
        return 'objective'
    if is_gameplay and n_words <= 24 and s.endswith(('.', '!')):
        return 'objective'

    if sent_ends >= 2 or n_words >= 20 or len(s) >= 120:
        return 'lore'

    if n_words <= 8 and not s.endswith(('.', '!', '?')):
        if not is_gameplay or _CAB_UI_HINT_RE.search(s):
            return 'cab_ui'

    if not is_gameplay and n_words <= 10 and _CAB_UI_HINT_RE.search(s):
        return 'cab_ui'

    return 'general'


def find_glossary_violations(source: str, target: str, terms: dict[str, str] | None) -> list[str]:
    """Return locked canonical terms matched in source whose Chinese translation is missing in target."""
    if not source or not target or not terms or not HAN.search(target):
        return []
    violations: list[str] = []
    for en, zh in terms.items():
        en_s = (en or '').strip()
        zh_s = (zh or '').strip()
        if len(en_s) < 3 or len(zh_s) < 2 or not HAN.search(zh_s):
            continue
        if any(sep in zh_s for sep in ('/', '或', '、', '，')):
            continue
        zh_base = re.split(r'[（(]', zh_s, maxsplit=1)[0].strip()
        if len(zh_base) < 2 or not HAN.search(zh_base):
            continue
        if not re.search(r'(?<!\w)' + re.escape(en_s) + r'(?!\w)', source, re.I):
            continue
        zh_core = zh_base[:-1] if zh_base.endswith('站') and len(zh_base) >= 3 else zh_base
        if zh_core not in target:
            en_cf = en_s.casefold()
            # Allow '牵引' when Throttle is used as traction power in verb phrases (e.g. increase/decrease the Throttle)
            if en_cf == 'throttle' and zh_s == '牵引手柄' and '牵引' in target:
                if re.search(r'\b(?:increase|decrease|reduce|apply|cut|close|shut|advance|notch)\b[^.!?]{0,24}\bthrottle\b', source, re.I):
                    continue
            # Exempt German town 'Brake (Unterweser)' / service endpoints and compound 'brake shoes' from bare Brake->制动
            if en_cf == 'brake' and zh_s == '制动':
                scrubbed = re.sub(r'\bBrake\s*\([^)]{2,24}\)|\bbrake\s+shoes?\b', '', source, flags=re.I)
                if not re.search(r'(?<!\w)brake(?!\w)', scrubbed, re.I):
                    continue
                svc = decompose_service(source)
                if svc and any(re.search(r'(?<!\w)Brake(?!\w)', svc.get(k, '')) for k in ('origin', 'destination')):
                    continue
            violations.append(f'{en_s}->{zh_s}')
    return violations


_PROTECTED_TRAIN_CODES = ('IC', 'NJ', 'TEE', 'ECS', 'FKA', 'FCA', 'FNA', 'HOA', 'JNA', 'HKA', 'GBRf')
_PROTECTED_BRAND_NAMES = (
    'Cityjet', 'CityShuttle', 'Evero', 'Voyager', 'Pendolino', 'Vectron',
    'Taurus', 'Flirt', 'Desiro', 'Talent', 'Cargoline', 'Speedlink',
)


_REVIEW_FALSE_FRIEND_RULES: tuple[tuple[str, re.Pattern, re.Pattern], ...] = (
    ('coast', re.compile(r'\bcoast\b', re.I), re.compile(r'海岸')),
    ('banking', re.compile(r'\bbanking\b', re.I), re.compile(r'银行')),
    (
        'lead_trail',
        re.compile(r'\b(?:cut\s+in\s+and\s+lead|cut\s+out\s+and\s+trail|\blead\b.*\btrail\b|\btrail\b.*\blead\b)\b', re.I),
        re.compile(r'领先|尾随'),
    ),
    ('rugby_ball', re.compile(r'\brugby\s+balls?\b', re.I), re.compile(r'拉格比球')),
    ('milepost_meter', re.compile(r'\b\d+\s*m\s+\d+\s*yds?\b', re.I), re.compile(r'\d+\s*米')),
    ('proceed_from', re.compile(r'\bproceed\s+from\b', re.I), re.compile(r'通过至')),
    ('arrow_train', re.compile(r'\barrows?\b', re.I), re.compile(r'箭头')),
    ('pacer_train', re.compile(r'\bpacers?\b', re.I), re.compile(r'步行者|起搏器|配速员')),
    ('street_drive', re.compile(r'\b(?:central|north|south|east|west|park|station|main|high)\s+drive\b', re.I), re.compile(r'驱动')),
    ('track_lead', re.compile(r'\b(?:back|front|yard|siding|branch)\s+lead\b', re.I), re.compile(r'导线')),
)

_NON_CODE_LATIN_EXEMPT = frozenset({
    'class', 'comm', 'comms', 'acses', 'atcs', 'etcs', 'tpws', 'sifa', 'indusi',
    'unit', 'diesel', 'electric', 'steam', 'depot', 'loop', 'yard', 'line', 'track', 'rail',
    'metrorail', 'amtrak', 'arrow', 'arrows', 'acela', 'cityjet', 'talent', 'desiro', 'flirt',
    'taurus', 'vectron', 'eurostar', 'pendolino', 'voyager', 'meridian', 'electrostar',
    'turbostar', 'aventra', 'evero', 'azuma', 'sprinter', 'pacer', 'networker',
})

_SUSPICIOUS_REVIEW_NOTE_RE = re.compile(r'通常不直译|保留英文|无需翻译|保持英文|不建议直译')
_PROPER_JUNCTION_RE = re.compile(r"\b[A-Z][A-Za-z0-9'\-]+\s+Junction\b")

_ARBITER_INTRA_PAK_FAMILIES: tuple[tuple[str, re.Pattern, tuple[str, ...]], ...] = (
    ('Junction', re.compile(r'\bjunction\b', re.I), ('接线', '接点', '岔线', '道岔', '联络线', '交汇处', '枢纽', '分岔', '线路所')),
    ('Release', re.compile(r'\brelease\b', re.I), ('缓解', '释放', '松开', '解除')),
    ('Siding', re.compile(r'\bsidings?\b', re.I), ('侧线', '存车线', '岔线', '调车线')),
    ('Depot', re.compile(r'\bdepot\b', re.I), ('机务段', '车辆段', '车库', '动车所', '车厂')),
)


def _non_code_latin_words(text: str) -> list[str]:
    if not text:
        return []
    out: list[str] = []
    for w in re.findall(r'[A-Za-z]{4,}', text):
        wl = w.lower()
        if wl in _NON_CODE_LATIN_EXEMPT:
            continue
        if w.isupper() and len(w) <= 5:
            continue
        out.append(w)
    return out


_REVIEW_POLARITY_PAIRS: tuple[tuple[str, re.Pattern, re.Pattern, re.Pattern, re.Pattern], ...] = (
    (
        'release_apply',
        re.compile(r'\b(?:release|releasing|released)\b', re.I),
        re.compile(r'缓解|释放|松开|解除'),
        re.compile(r'\b(?:apply|applying|applied)\b', re.I),
        re.compile(r'施加|施闸'),
    ),
    (
        'forward_reverse',
        re.compile(r'\b(?:forward|forwards)\b', re.I),
        re.compile(r'前进|向前'),
        re.compile(r'\b(?:reverse|backward|backwards)\b', re.I),
        re.compile(r'后退|向后|倒车'),
    ),
    (
        'raise_lower',
        re.compile(r'\b(?:raise|raising|raised|pan\s+up)\b', re.I),
        re.compile(r'升起|升弓|抬起|上升|升高'),
        re.compile(r'\b(?:lower|lowering|lowered|pan\s+down)\b', re.I),
        re.compile(r'降下|降弓|放下|下降|降低'),
    ),
    (
        'open_close',
        re.compile(r'\b(?:open|opening|opened)\b', re.I),
        re.compile(r'断开|打开|开门|开启'),
        re.compile(r'\b(?:close|closing|closed)\b', re.I),
        re.compile(r'合上|闭合|关闭|关门'),
    ),
    (
        'left_right',
        re.compile(r'\bleft\b', re.I),
        re.compile(r'左'),
        re.compile(r'(?<!all )\bright\b(?!\s+(?:now|away|here|there|back|in|on|at|to)\b)', re.I),
        re.compile(r'右'),
    ),
    (
        'increase_decrease',
        re.compile(r'\b(?:increase|increasing|increased)\b', re.I),
        re.compile(r'增加|上调|提高|增大|加大|升高'),
        re.compile(r'\b(?:decrease|decreasing|decreased|reduce|reducing|reduced)\b', re.I),
        re.compile(r'减小|下调|降低|减少|下降'),
    ),
    (
        'activate_deactivate',
        re.compile(r'\b(?:activate|activating|activated|enable|enabling|enabled|turn\s+on|switch\s+on|power\s+on)\b', re.I),
        re.compile(r'激活|启用|开启|打开|接通'),
        re.compile(r'\b(?:deactivate|deactivating|deactivated|disable|disabling|disabled|turn\s+off|switch\s+off|power\s+off)\b', re.I),
        re.compile(r'停用|禁用|关闭|断开|切除'),
    ),
    (
        'isolate_unisolate',
        re.compile(r'\b(?:isolate|isolating|isolated|cut\s+out)\b', re.I),
        re.compile(r'隔离|切除'),
        re.compile(r'\b(?:unisolate|un-isolate|cut\s+in)\b', re.I),
        re.compile(r'解除隔离|恢复|投入'),
    ),
    (
        'couple_uncouple',
        re.compile(r'\b(?:couple|coupling|coupled)\b', re.I),
        re.compile(r'连挂|挂钩'),
        re.compile(r'\b(?:uncouple|uncoupling|uncoupled)\b', re.I),
        re.compile(r'解挂|摘钩|解钩'),
    ),
    (
        'before_after',
        re.compile(r'\bbefore\b', re.I),
        re.compile(r'之前|以前|前(?![进方灯窗排门窗段端])'),
        re.compile(r'\bafter\b', re.I),
        re.compile(r'之后|以后|后(?![退方灯窗排门段端])'),
    ),
    (
        'at_least_at_most',
        re.compile(r'\b(?:at\s+least|no\s+less\s+than|minimum\s+of|or\s+more)\b', re.I),
        re.compile(r'至少|不少于|最低|不低于|及以上|以上'),
        re.compile(r'\b(?:at\s+most|no\s+more\s+than|maximum\s+of|up\s+to|or\s+less)\b', re.I),
        re.compile(r'最多|至多|不超过|最高|不高于|及以下|以下'),
    ),
    (
        'brake_throttle',
        re.compile(r'\b(?:brake|brakes|braking)\b', re.I),
        re.compile(r'制动|刹车'),
        re.compile(r'\b(?:throttle|traction|regulator)\b', re.I),
        re.compile(r'油门|牵引|节流阀|调节阀'),
    ),
)
_REVIEW_EN_NEG_RE = re.compile(
    r"\b(?:not|never|don't|do\s+not|doesn't|does\s+not|didn't|did\s+not|cannot|can't|couldn't|won't|wouldn't|shouldn't|must\s+not|mustn't|without|no\s+longer)\b",
    re.I,
)
_REVIEW_EN_NEG_BROAD_RE = re.compile(
    r"\b(?:no|none|neither|nor|n't|fail|failed|unable|prohibit|forbid|avoid|prevent|stop|off|empty|zero)\b",
    re.I,
)
_REVIEW_ZH_NEG_RE = re.compile(r'不|未|勿|严禁|不得|不要|无|没有|并非|尚未|切勿|禁止|别')
_REVIEW_ZH_PROHIBIT_RE = re.compile(r'严禁|不得|不要|不可|切勿|禁止')
_REVIEW_NUM_RE = re.compile(r'(?<![A-Za-z0-9_.\-])\d+(?:\.\d+)?(?![A-Za-z0-9_.])')
_REVIEW_UNIT_LOCKS: tuple[tuple[str, re.Pattern, re.Pattern, tuple[re.Pattern, re.Pattern]], ...] = (
    ('mph_vs_kmh', re.compile(r'\bmph\b', re.I), re.compile(r'英里/小时|mph', re.I), (re.compile(r'\b(?:km/h|kmh|kph)\b', re.I), re.compile(r'公里/小时|千米/小时|km/h|kph', re.I))),
    ('kmh_vs_mph', re.compile(r'\b(?:km/h|kmh|kph)\b', re.I), re.compile(r'公里/小时|千米/小时|km/h|kph', re.I), (re.compile(r'\bmph\b', re.I), re.compile(r'英里/小时|mph', re.I))),
    ('bar_vs_psi', re.compile(r'\bbar\b', re.I), re.compile(r'巴|bar', re.I), (re.compile(r'\bpsi\b', re.I), re.compile(r'psi|磅/平方英寸', re.I))),
    ('psi_vs_bar', re.compile(r'\bpsi\b', re.I), re.compile(r'psi|磅/平方英寸', re.I), (re.compile(r'\bbar\b', re.I), re.compile(r'巴|bar', re.I))),
)


def review_regression_reasons(
    source: str,
    old_zh: str,
    new_zh: str,
    terms: dict[str, str] | None = None,
) -> list[str]:
    """Reject pass-2 review edits that regress locked terminology, compact em-dash, or verified railway phrasing."""
    if not source or not old_zh or not new_zh:
        return []
    reasons: list[str] = []
    if '—' in old_zh and '—' not in new_zh and (
        len(source) <= 90 or decompose_service(source) is not None or decompose_location_track(source) is not None
    ):
        reasons.append('connector_regressed')
    if terms:
        old_viol = set(find_glossary_violations(source, old_zh, terms))
        new_viol = set(find_glossary_violations(source, new_zh, terms))
        if new_viol - old_viol:
            reasons.append('glossary_regressed')
    if re.search(r'\brelease\b', source, re.I) and not _DOOR_RELEASE_EXEMPT_RE.search(source) and '缓解' in old_zh and '缓解' not in new_zh and re.search(r'松开|释放|解除', new_zh):
        reasons.append('release_regressed')
    if re.search(r'\brelease\s+valve\b', source, re.I) and '缓解阀' in old_zh and '排放阀' in new_zh:
        reasons.append('release_valve_regressed')
    if re.search(r'\bMCB\b', source) and '断路器' in old_zh and '主断路器' in new_zh and '主断路器' not in old_zh:
        reasons.append('mcb_regressed')
    for m_cls in re.finditer(r'\bClass\s+(\d{2,3}(?:/\d+)?)\b', source, re.I):
        cls_num = m_cls.group(1)
        if cls_num.split('/', 1)[0] in _NON_UK_CLASS_NUMS:
            continue
        cls_pat = re.compile(rf'(?<![A-Za-z0-9])Class\s*{re.escape(cls_num)}(?![A-Za-z0-9])', re.I)
        if cls_pat.search(old_zh) and not cls_pat.search(new_zh):
            reasons.append('class_xx_regressed')
            break
    if re.search(r'\breverser\b', source, re.I) and '反向器' in old_zh and '换向器' in new_zh:
        reasons.append('reverser_regressed')
    if re.search(r'\bcab\b', source, re.I) and '驾驶室' in old_zh and '司机室' in new_zh:
        reasons.append('cab_regressed')
    if re.search(r'\bcamera\b', source, re.I) and '视角' in old_zh and '摄像机' in new_zh:
        reasons.append('camera_regressed')
    if re.search(r'制动[—\-/]?制动|站台站台', new_zh) and not re.search(r'制动[—\-/]?制动|站台站台', old_zh):
        reasons.append('duplicate_token_regressed')
    for code in _PROTECTED_TRAIN_CODES:
        pat = re.compile(r'(?<![A-Za-z0-9])' + code + r'(?![A-Za-z0-9])')
        if pat.search(source) and pat.search(old_zh) and not pat.search(new_zh):
            reasons.append(f'code_dropped:{code}')
            break
    for brand in _PROTECTED_BRAND_NAMES:
        pat = re.compile(r'(?<![A-Za-z0-9])' + re.escape(brand) + r'(?![A-Za-z0-9])', re.I)
        if pat.search(source) and pat.search(old_zh) and not pat.search(new_zh):
            reasons.append(f'brand_dropped:{brand}')
            break
    for ff_name, src_re, bad_re in _REVIEW_FALSE_FRIEND_RULES:
        if src_re.search(source) and bad_re.search(new_zh) and not bad_re.search(old_zh):
            reasons.append(f'false_friend_regressed:{ff_name}')
    if HAN.search(old_zh) and not HAN.search(new_zh) and (len(source.strip()) >= 6 or ' ' in source.strip()):
        reasons.append('english_regression')
    if re.search(r'\bSummit\b', source) and re.search(r'\bSummit\b', new_zh):
        reasons.append('residual_summit_regressed')
    # Hard deterministic operational polarity lock (single-polarity flip + dual-polarity order swap)
    for pol_name, en_a, zh_a, en_b, zh_b in _REVIEW_POLARITY_PAIRS:
        has_a = bool(en_a.search(source))
        has_b = bool(en_b.search(source))
        if has_a and not has_b:
            if zh_a.search(old_zh) and not zh_b.search(old_zh) and (zh_b.search(new_zh) or not zh_a.search(new_zh)):
                reasons.append(f'polarity_flipped:{pol_name}')
                break
        elif has_b and not has_a:
            if zh_b.search(old_zh) and not zh_a.search(old_zh) and (zh_a.search(new_zh) or not zh_b.search(new_zh)):
                reasons.append(f'polarity_flipped:{pol_name}')
                break
        elif has_a and has_b:
            # Both polarities appear in source (e.g. 'Release brakes and apply power' or 'Push left stick right'):
            # catch action/direction swap when old_zh and new_zh invert their relative order
            ma_old, mb_old = zh_a.search(old_zh), zh_b.search(old_zh)
            ma_new, mb_new = zh_a.search(new_zh), zh_b.search(new_zh)
            if ma_old and mb_old and ma_new and mb_new:
                if (ma_old.start() < mb_old.start()) != (ma_new.start() < mb_new.start()):
                    reasons.append(f'polarity_order_swapped:{pol_name}')
                    break
    # Hard deterministic negation polarity lock
    src_has_neg = bool(_REVIEW_EN_NEG_RE.search(source))
    if src_has_neg and _REVIEW_ZH_NEG_RE.search(old_zh) and not _REVIEW_ZH_NEG_RE.search(new_zh):
        reasons.append('negation_dropped')
    elif not src_has_neg and not _REVIEW_EN_NEG_BROAD_RE.search(source) and not _REVIEW_ZH_PROHIBIT_RE.search(old_zh) and _REVIEW_ZH_PROHIBIT_RE.search(new_zh):
        reasons.append('negation_hallucinated')
    # Hard deterministic number value & order lock (catches '60 to 30' -> '30 to 60')
    src_nums = _REVIEW_NUM_RE.findall(source)
    if src_nums:
        old_nums = _REVIEW_NUM_RE.findall(old_zh)
        new_nums = _REVIEW_NUM_RE.findall(new_zh)
        if sorted(old_nums) == sorted(src_nums) and sorted(new_nums) != sorted(src_nums):
            reasons.append('number_regressed')
        elif len(src_nums) >= 2 and old_nums == src_nums and new_nums != src_nums:
            reasons.append('number_order_regressed')
    for unit_name, en_u, zh_u, conflict_u in _REVIEW_UNIT_LOCKS:
        if en_u.search(source) and not conflict_u[0].search(source):
            if zh_u.search(old_zh) and not conflict_u[1].search(old_zh) and conflict_u[1].search(new_zh):
                reasons.append(f'unit_regressed:{unit_name}')
                break
    return reasons


def detect_suspicious_review_changes(changes: list[dict]) -> list[dict]:
    """Stage-A deterministic screener over Tier0/Tier1 review edits to route risky changes to the medium-thinking arbiter."""
    if not changes:
        return []
    pak_term_variants: dict[tuple[str, str], set[str]] = {}
    for row in changes:
        ctx = str(row.get('ctx') or '')
        src = str(row.get('source') or '')
        new_zh = str(row.get('new_zh') or '')
        if not ctx or not src or not new_zh:
            continue
        for fam_name, fam_re, variants in _ARBITER_INTRA_PAK_FAMILIES:
            if not fam_re.search(src):
                continue
            if fam_name == 'Release' and _DOOR_RELEASE_EXEMPT_RE.search(src):
                continue
            for v in variants:
                if v in new_zh:
                    pak_term_variants.setdefault((ctx, fam_name), set()).add(v)
                    break

    flagged: list[dict] = []
    for row in changes:
        src = str(row.get('source') or '')
        old_zh = str(row.get('old_zh') or '')
        new_zh = str(row.get('new_zh') or '')
        note = str(row.get('note') or '')
        ctx = str(row.get('ctx') or '')
        reasons: list[str] = list(review_regression_reasons(src, old_zh, new_zh))
        if HAN.search(old_zh) and not HAN.search(new_zh) and 'english_regression' not in reasons:
            reasons.append('english_regression')
        elif HAN.search(old_zh) and len(_non_code_latin_words(new_zh)) > len(_non_code_latin_words(old_zh)):
            reasons.append('more_latin_introduced')
        if _SUSPICIOUS_REVIEW_NOTE_RE.search(note) and len(re.findall(r'[A-Za-z]{2,}', new_zh)) > len(re.findall(r'[A-Za-z]{2,}', old_zh)):
            reasons.append('suspicious_revert_note')
        src_words = re.findall(r'[A-Za-z]{2,}', src)
        if len(src) <= 45 and len(src_words) <= 6 and HAN.search(old_zh) and HAN.search(new_zh):
            h_old = set(HAN.findall(old_zh))
            h_new = set(HAN.findall(new_zh))
            if h_old and h_new:
                jaccard = len(h_old & h_new) / len(h_old | h_new)
                if jaccard < 0.20:
                    reasons.append('short_semantic_jump')
        if (
            (_PROPER_JUNCTION_RE.search(src) or re.search(r'\b[A-Z][a-z]+\s+Jn\.?\b', src))
            and not re.search(r'\bjunction\s+\d+\b', src, re.I)
            and (
                '道岔' in new_zh
                or (
                    re.search(r'枢纽|接点|交汇|分界点|\bJunction\b', old_zh, re.I)
                    and re.search(r'岔线|接线', new_zh)
                )
            )
            and '枢纽' not in new_zh
        ):
            reasons.append('junction_downgraded')
        if (
            not re.search(r'[（(]', old_zh)
            and re.search(r'[（(][^（）()]*[\u3400-\u9fff][^（）()]*[）)]', new_zh)
        ):
            reasons.append('paren_added_in_review')
        if '河畔' in old_zh and '河畔' not in new_zh:
            reasons.append('river_place_regressed')
        for fam_name, fam_re, _variants in _ARBITER_INTRA_PAK_FAMILIES:
            if len(pak_term_variants.get((ctx, fam_name), ())) >= 2 and fam_re.search(src):
                if fam_name == 'Release' and _DOOR_RELEASE_EXEMPT_RE.search(src):
                    continue
                reasons.append(f'intra_pak_split:{fam_name}')
        if reasons:
            flagged.append({**row, 'flags': sorted(dict.fromkeys(reasons))})
    return flagged


_INTRA_ROUTE_TERM_FAMILIES: list[tuple[str, re.Pattern, tuple[str, ...]]] = [
    ('Reverser', re.compile(r'\breverser\b', re.I), ('换向手柄', '换向器', '反向器', '方向手柄')),
    ('Siding', re.compile(r'\bsidings?\b', re.I), ('侧线', '存车线', '岔线', '调车线')),
    ('Depot', re.compile(r'\bdepot\b', re.I), ('机务段', '车辆段', '车库', '动车所', '车厂')),
    ('Release', re.compile(r'\brelease\b', re.I), ('缓解', '释放', '松开', '解除')),
    ('Cab', re.compile(r'\bcab\b', re.I), ('驾驶室', '司机室')),
    ('Portal', re.compile(r'\bportal\b', re.I), ('入口', '地图边界', '传送门', '传送点', '门户')),
]
_NON_UK_CLASS_NUMS = {'750', '843', '043'}
_DOOR_RELEASE_EXEMPT_RE = re.compile(
    r'\b(?:doors?|buttons?|pedals?|switch(?:es)?|keys?|horns?|triggers?|pzb)\s+release\b'
    r'|\brelease\b[^\n]{0,24}\b(?:doors?|buttons?|pedals?|switch(?:es)?|keys?|horns?|triggers?|pzb)\b',
    re.I,
)


def normalize_service_emdash(source: str, target: str) -> str:
    """Tighten spaced em-dash ' — ' to compact '—' on service/track/route labels."""
    if not source or not target or '—' not in target:
        return target
    if len(source) <= 120 or decompose_service(source) is not None or decompose_location_track(source) is not None:
        return re.sub(r'[ \t\u00a0]+—[ \t\u00a0]+', '—', target)
    return target


_OP_SUFFIX_RE = re.compile(r'^(?P<base>.+?)\s+(?P<op>GBRf|Gbrf|DRS|Drs|EWS|Ews)$')
_OP_CANON = {'gbrf': 'GBRf', 'drs': 'DRS', 'ews': 'EWS'}


def strip_operator_suffix(place: str) -> tuple[str, str]:
    """Strip trailing UK freight operator tags (GBRf/DRS/EWS) so base place names stay consistent."""
    s = (place or '').strip()
    m = _OP_SUFFIX_RE.match(s)
    if not m or len(m.group('base').strip()) < 3:
        return s, ''
    return m.group('base').strip(), _OP_CANON[m.group('op').lower()]


def audit_intra_route_consistency(
    resolved_scoped: dict[tuple[str, str], str],
    strings: dict,
) -> list[dict]:
    """Detect terminology and service-connector drift within each individual pak/route."""
    by_pak: dict[str, list[tuple[str, str, str]]] = {}
    for (pak, sid), zh in resolved_scoped.items():
        rec = strings.get(sid)
        if not rec or not zh or not HAN.search(zh):
            continue
        by_pak.setdefault(pak, []).append((sid, rec['s'], zh))

    conflicts: list[dict] = []
    for pak, items in sorted(by_pak.items()):
        for term_name, pat, variants in _INTRA_ROUTE_TERM_FAMILIES:
            counts: dict[str, int] = {}
            samples: dict[str, str] = {}
            for sid, src, zh in items:
                if not pat.search(src):
                    continue
                if term_name == 'Release' and _DOOR_RELEASE_EXEMPT_RE.search(src):
                    continue
                for v in variants:
                    if v in zh:
                        counts[v] = counts.get(v, 0) + 1
                        samples.setdefault(v, sid)
                        break
            if len(counts) >= 2:
                conflicts.append({
                    'pak': pak,
                    'topic': term_name,
                    'variants': counts,
                    'samples': samples,
                })
        conn_counts: dict[str, int] = {}
        conn_samples: dict[str, str] = {}
        for sid, src, zh in items:
            if len(src) > 90 or (' - ' not in src and ' to ' not in src.lower()):
                continue
            if ' — ' in zh:
                style = 'spaced_emdash'
            elif '—' in zh:
                style = 'compact_emdash'
            elif ' - ' in zh:
                style = 'spaced_hyphen'
            else:
                continue
            conn_counts[style] = conn_counts.get(style, 0) + 1
            conn_samples.setdefault(style, sid)
        if len(conn_counts) >= 2:
            conflicts.append({
                'pak': pak,
                'topic': 'service_connector',
                'variants': conn_counts,
                'samples': conn_samples,
            })
    return conflicts


_LEGACY_ZH_GLOBAL_EXACT = {
    '更换目的地': '换端',
    '从右方驶离': '右侧探出车窗视角',
    '向左驶离': '左侧探出车窗视角',
    '中转杆': '道岔手柄',
    '接线盒': '道岔',
    '服务 {%}': '常用制动 {%}',
    '服务 {Service}': '常用制动 {Service}',
    '动力阀': '牵引手柄',
    '已使用动力阀': '已施加牵引',
    'DB BR 204 工程师': 'DB BR 204 司机',
    'TPWS 断流': 'TPWS 隔离',
    '接地继电器断流开关': '接地继电器切除开关',
    'ATP 转轨': 'ATP 调车',
    '转轨': '调车',
    'UIC 耦合器配置变更': 'UIC 车钩配置变更',
    '切杆': '提钩杆',
    'ECML DR Class 47': '东海岸干线 DR Class 47 机车',
    'ECML DR MK1 BSO (BSO)': '东海岸干线 DR MK1 BSO 车厢',
    'ECML DR MK1 TSO (TSO)': '东海岸干线 DR MK1 TSO 车厢',
}

_LEGACY_ZH_GLOBAL_SUBS: tuple[tuple[str, str], ...] = (
    ('牵引手柄手柄', '牵引手柄'),
    ('节流阀手柄', '牵引手柄'),
    ('老橡树公地车站', '老橡树公地车辆段'),
    ('火车维护站', '机务检修段'),
    ('机车维修车库', '机务检修段'),
    ('西萨默赛特', '西萨默塞特'),
    ('威尔士登', '威尔斯登'),
    ('警卫蜂鸣器', '列车长蜂鸣器'),
    ('警卫灯', '列车长信号灯'),
    ('使用乘客沙龙灯', '使用客室照明'),
    ('沙龙热度 1（保险丝）', '客室暖风 1（保险丝）'),
    ('列车火险警报器', '列车火灾报警器'),
    ('日用前照灯', '日间前照灯'),
    ('节流阀', '牵引手柄'),
    ('将动力阀调至', '将牵引手柄调至'),
    ('坐在后方车厢的工程师座位上', '坐在后方车厢的司机座椅上'),
    ('超驰控制', '超控'),
    ('超控控制', '超控'),
    ('超驰', '超控'),
    ('尽在在', '尽在'),
    ('停在火车上，手动连接耦合器', '停在列车旁，手动连挂车钩'),
    ('威利顿机车站迂回', '威利顿机车换挂'),
    ('将机车迂回到', '将机车绕行换挂到'),
    ('机车迂回', '机车换挂'),
    ('进示范调车', '进行示范调车'),
    ('提高加速', '增加牵引'),
    ('减小加速', '减小牵引'),
    ('运输服务{Service}', '常用制动 {Service}'),
    ('“Service 30%”', '“常用制动 30%”'),
    ('“运输服务 30%”', '“常用制动 30%”'),
    ('”运输服务 30%"', '“常用制动 30%”'),
    ('返程前需要加注燃料,', '返程前需要加注燃料，'),
    ('泰晤士支线', '泰晤士河谷支线'),
    ('贝克街线', '贝克卢线'),
    ('伦敦维多利亚站到布莱顿站', '伦敦维多利亚站—布莱顿站'),
)

_LEGACY_ZH_ROUTE_TITLE_SUBS: tuple[tuple[str, str], ...] = (
    ('克鲁至米尔顿凯恩斯', '克鲁—米尔顿凯恩斯'),
    ('伯明翰新街至克鲁', '伯明翰新街—克鲁'),
    ('伯明翰至克鲁', '伯明翰—克鲁'),
    ('伦敦尤斯顿至米尔顿凯恩斯', '伦敦尤斯顿—米尔顿凯恩斯'),
    ('伦敦尤斯顿到米尔顿凯恩斯', '伦敦尤斯顿—米尔顿凯恩斯'),
    ('克鲁至普雷斯顿', '克鲁—普雷斯顿'),
    ('普雷斯顿至克鲁', '普雷斯顿—克鲁'),
    ('普雷斯顿至卡莱尔', '普雷斯顿—卡莱尔'),
    ('纽伦堡至维尔茨堡', '纽伦堡—维尔茨堡'),
    ('德累斯顿至莱比锡', '德累斯顿—莱比锡'),
    ('美因茨 - 科布伦茨', '美因茨—科布伦茨'),
    ('纽约与霍博肯 - 多佛', '纽约与霍博肯—多佛'),
    ('纽伦堡 - 因戈尔施塔特', '纽伦堡—因戈尔施塔特'),
    ('纽约 - 斯坦福德', '纽约—斯坦福德'),
    ('韦尔斯 - 阿尔姆河谷格林瑙', '韦尔斯—阿尔姆河谷格林瑙'),
)

_GWRHST_NOTCH_RE = re.compile(r'^(\d+\.)节点\s*(\d+)$')
_TIMETABLE_HEADCODE_RE = re.compile(
    r'^((?:\[[^\]]+\]\s*)?(?:[A-Z]{1,5}\s*\d[A-Z0-9/\-]{0,10}|\d[A-Z0-9/\-]{1,10})(?:\s*[:：]|\s+))(.+)$'
)
_TIMETABLE_NON_ROUTE_SUFFIX_RE = re.compile(
    r'^(?:第|(?:一|二|三|四|五|六|七|八|九|十|十一|十二|\d+)月|仅|缓解|紧急|快速|制动|过充|虚拟)'
)
_TIMETABLE_VERB_DAO_RE = re.compile(r'(?:到达|开到|驶到|做到|回到|直到|到站|到此)')
_TIMETABLE_TRAILING_JUNK_RE = re.compile(r'(?:\t+|\s{2,})$')

_LEGACY_ZH_BR204_EXACT = {
    '全面服务': '常用全制动',
    '最大档位': '常用全制动',
    '跑步': '运行',
    '活性': '已激活',
    '引擎关机': '发动机停机',
    '使用': '施加',
}

_LEGACY_ZH_BR204_SUBS: tuple[tuple[str, str], ...] = (
    ('哈比斯卡车', 'Habbiins 侧移门棚车'),
    ('希姆斯货车', 'Shimmns 卷钢平车'),
    ('油船', '罐车'),
    ('马车', '车厢'),
    ('汽车货物', '汽车运输车'),
    ('手刹', '手制动'),
    ('刹车', '制动'),
)


def _normalize_timetable_connectors(s: str) -> str:
    """Normalize short timetable title connectors to '—' and trim trailing tab/multi-space junk."""
    if len(s) > 80 or any(ch in s for ch in '。！？\n'):
        return s
    if ' — ' in s:
        s = s.replace(' — ', '—')
    m = _TIMETABLE_HEADCODE_RE.match(s)
    if not m:
        return s
    s = _TIMETABLE_TRAILING_JUNK_RE.sub('', s)
    m = _TIMETABLE_HEADCODE_RE.match(s)
    if not m:
        return s
    prefix, rest = m.group(1), m.group(2)
    if '—' in rest:
        return s
    if rest.count(' - ') == 1:
        left, right = rest.split(' - ', 1)
        if (
            left.strip() and right.strip()
            and HAN.search(left) and HAN.search(right)
            and not _TIMETABLE_NON_ROUTE_SUFFIX_RE.match(right.strip())
        ):
            return f'{prefix}{left.strip()}—{right.strip()}'
        return s
    if '月至' in rest or _TIMETABLE_VERB_DAO_RE.search(rest):
        return s
    for sep in ('至', '到'):
        if rest.count(sep) == 1:
            left, right = rest.split(sep, 1)
            left_clean = left.strip()
            if left_clean.startswith('从') and len(left_clean) >= 3:
                left_clean = left_clean[1:].strip()
            right_clean = right.strip()
            if (
                left_clean and right_clean
                and len(left_clean) <= 30 and len(right_clean) <= 30
                and HAN.search(left_clean) and HAN.search(right_clean)
                and not _TIMETABLE_NON_ROUTE_SUFFIX_RE.match(right_clean)
            ):
                return f'{prefix}{left_clean}—{right_clean}'
    return s


def sanitize_legacy_zh(text: str, pak_name: str = '') -> str:
    """Deterministically clean verified Dovetail legacy official ZH defects and NBSP artifacts."""
    if not isinstance(text, str) or not text:
        return text
    s = text.replace('\u00a0', ' ')
    stripped = s.strip()
    lead = s[:len(s) - len(s.lstrip())]
    trail = s[len(s.rstrip()):] if len(s) != len(s.rstrip()) else ''
    if stripped in _LEGACY_ZH_GLOBAL_EXACT:
        return f'{lead}{_LEGACY_ZH_GLOBAL_EXACT[stripped]}{trail}'
    if not HAN.search(s):
        return text
    m_notch = _GWRHST_NOTCH_RE.match(stripped)
    if m_notch:
        return f'{lead}{m_notch.group(1)}档位 {m_notch.group(2)}{trail}'
    pak_low = (pak_name or '').lower()
    if 'br204' in pak_low:
        if stripped in _LEGACY_ZH_BR204_EXACT:
            return f'{lead}{_LEGACY_ZH_BR204_EXACT[stripped]}{trail}'
        s = _LEGACY_ZH_BR204_RE.sub(lambda m: _LEGACY_ZH_BR204_MAP[m.group(0)], s)
        stripped = s.strip()
    if stripped.startswith('入口 - '):
        s = f'{lead}地图边界 - {stripped[5:]}{trail}'
    s = _LEGACY_ZH_GLOBAL_RE.sub(lambda m: _LEGACY_ZH_GLOBAL_MAP[m.group(0)], s)
    if len(stripped) <= 55 and '。' not in stripped and '，' not in stripped:
        for old, new in _LEGACY_ZH_ROUTE_TITLE_SUBS:
            if old in s:
                s = s.replace(old, new)
    return _normalize_timetable_connectors(s)


def _compile_longest_match_sub(pairs: tuple[tuple[str, str], ...]) -> tuple[re.Pattern, dict[str, str]]:
    """Compile a single-pass longest-match regex so replacements never cascade into tautologies."""
    mapping: dict[str, str] = {}
    for old, new in pairs:
        mapping.setdefault(old, new)
    ordered = sorted(mapping.keys(), key=len, reverse=True)
    return re.compile('|'.join(re.escape(k) for k in ordered)), mapping


_LEGACY_ZH_GLOBAL_RE, _LEGACY_ZH_GLOBAL_MAP = _compile_longest_match_sub(_LEGACY_ZH_GLOBAL_SUBS)
_LEGACY_ZH_BR204_RE, _LEGACY_ZH_BR204_MAP = _compile_longest_match_sub(_LEGACY_ZH_BR204_SUBS)

# Shared P1/Domain regex constants are defined above _DOMAIN_MISTRANSLATIONS so both rulesets stay strictly unified.
_P1_HEADCODE_NUM_RE = re.compile(r'(?<![A-Za-z0-9])(\d{3}[A-Z]?-\d{1,2})(?![A-Za-z0-9])')
_CTRL_PROMPT_EN_RE = re.compile(
    r'\b(?i:press|push|hold|release|set|turn|flip|toggle)\s+(?:(?i:the)\s+)?([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){1,2})\b[^\n]{0,24}\b(?i:button|switch|lever|key|valve)\b',
)
_CTRL_ZH_STOP_RE = re.compile(r'请|按下|按住|按|松开|切换|打开|关闭|取消|按钮|开关|按键|手柄|键|的|将|至|到|。|，|\s+')


def check_hard_p1_issues(source: str, zh: str) -> list[str]:
    """Fast, zero-LLM universal structural invariant check (no DLC-specific hardcoding)."""
    issues: list[str] = []
    if not isinstance(zh, str):
        return issues
    src = source if isinstance(source, str) else ''

    # 1. Placeholder / token equality (runs even on pure tokens like {Step})
    # Ignore trailing \t whitespace differences and allow reordering of named {Placeholder} tokens
    # (e.g. {Day}/{Month}/{Year} -> {Year}/{Month}/{Day}) when the multiset matches.
    if src:
        en_toks = TOKEN.findall(src.rstrip('\t'))
        zh_toks = TOKEN.findall(zh.rstrip('\t'))
        if en_toks and en_toks != zh_toks:
            _only_named_reordered = (
                len(en_toks) == len(zh_toks)
                and _TokCounter(en_toks) == _TokCounter(zh_toks)
                and all(
                    (_NAMED_PLACEHOLDER_RE.match(a) and _NAMED_PLACEHOLDER_RE.match(b))
                    for a, b in zip(en_toks, zh_toks)
                    if a != b
                )
            )
            if not _only_named_reordered:
                issues.append('p1_token_mismatch')

    # 2. Post-processing tautology (works even when src is empty)
    if _P1_TAUTOLOGY_ZH_RE.search(zh):
        issues.append('p1_tautology_override')

    # 3. Coupling distance polarity
    if src:
        if _P1_STOPPED_SHORT_EN_RE.search(src) and _P1_STOPPED_SHORT_ZH_BAD_RE.search(zh):
            issues.append('p1_coupling_reversed')
    elif ('靠近' in zh or '连挂' in zh or '车钩' in zh) and _P1_STOPPED_SHORT_ZH_BAD_RE.search(zh):
        issues.append('p1_coupling_reversed')

    # 4. Circuit breaker open/close polarity
    if src:
        if _P1_CB_OPEN_EN_RE.search(src) and _P1_CB_OPEN_ZH_BAD_RE.search(zh):
            issues.append('p1_circuit_breaker_open')
        if _P1_CB_CLOSE_EN_RE.search(src) and _P1_CB_CLOSE_ZH_BAD_RE.search(zh):
            issues.append('p1_circuit_breaker_close')
    else:
        if _P1_CB_OPEN_ZH_BAD_RE.search(zh) and ('断路器' in zh or '断电器' in zh):
            issues.append('p1_circuit_breaker_open')
        if _P1_CB_CLOSE_ZH_BAD_RE.search(zh) and ('断路器' in zh or '断电器' in zh):
            issues.append('p1_circuit_breaker_close')

    if not src:
        return issues

    # 5. Left/Right directional polarity
    if _P1_RIGHT_ONLY_EN_RE.search(src) and '左' in zh and '右' not in zh:
        issues.append('p1_direction_reversed')
    elif _P1_LEFT_ONLY_EN_RE.search(src) and '右' in zh and '左' not in zh:
        issues.append('p1_direction_reversed')

    # 6. Headcode / numeric trip-ID drift (e.g. 204-10 -> 240-10); allow UK class slash variant (313-2 <-> 313/2)
    src_hcs = _P1_HEADCODE_NUM_RE.findall(src)
    if src_hcs:
        for hc in src_hcs:
            if hc not in zh and hc.replace('-', '/') not in zh:
                issues.append('p1_headcode_drift')
                break

    return issues


def check_table_term_consistency(slot: str, rows: list[tuple[str, str, str]]) -> list[dict]:
    """Generic within-table consistency detector: flags exact-EN splits and conflicting control-button terms."""
    warnings: list[dict] = []
    # 1) Exact same EN translated into >= 2 distinct Chinese strings in the same table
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

    # 2) Shared Title-Case control phrase (e.g. 'Service Retention') translating to disjoint Chinese cores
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
        # Check if any two cores differ completely (not substring of each other)
        core_list = sorted(cores)
        disjoint = False
        for i in range(len(core_list)):
            for j in range(i + 1, len(core_list)):
                a, b = core_list[i], core_list[j]
                if a not in b and b not in a:
                    disjoint = True
                    break
            if disjoint:
                break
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
