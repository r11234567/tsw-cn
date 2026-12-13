import hashlib
import json
import re

HAN = re.compile(r'[\u3400-\u9fff]')

TOKEN = re.compile(
    r'^\d[A-Z]\d{2} \d{2}:?\d{2}(?= )|'
    r'=\{[^{}\r\n]+\}|'
    r'\{[^{}\r\n]+\}|'
    r'</?[A-Za-z][^<>\r\n]*>|'
    r'&(?:[A-Za-z]+|#\d+|#x[0-9A-Fa-f]+);|'
    r'\\[nrt]|'
    r'%%|%(?:\d+\$)?[-+#0 ]*\d*(?:\.\d+)?[sdifux]|'
    r'\r\n|\r|\n|\t'
)

MOD_ID = re.compile(r'^(?:[A-Za-z0-9]+_){2,}[A-Za-z0-9_]+$|^(?:/Game/|/Script/|Default__|None$)')

NOISE = re.compile(
    r'^(?:'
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


def text_sha16(source: str) -> str:
    return hashlib.sha256(source.encode('utf-8')).hexdigest()[:16]


def is_translatable(source: str, is_mod: bool = False) -> bool:
    if not source:
        return False
    if len(source) > 3000:
        return False
    if is_mod and MOD_ID.search(source):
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


def is_valid_translation(source: str, target: str) -> bool:
    if not isinstance(target, str):
        return False
    stripped = target.strip()
    if not stripped or stripped == 'TBT':
        return False
    return TOKEN.findall(source) == TOKEN.findall(target)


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

    if body.endswith(('.', '!', '?')):
        return None

    parts = _SPLIT_RE.split(body)
    if len(parts) != 2:
        return None
    orig, dest = parts[0].strip(), parts[1].strip()
    if not (2 <= len(orig) <= 60 and 2 <= len(dest) <= 60):
        return None
    if not any(c.isalpha() for c in orig) or not any(c.isalpha() for c in dest):
        return None
    if TOKEN.search(orig) or TOKEN.search(dest):
        return None
    if _SENTENCE_WORD_RE.search(orig) or _SENTENCE_WORD_RE.search(dest):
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
    result = f"{parts.get('lead_ws', '')}{parts['prefix']}{origin_zh.strip()} — {dest_zh.strip()}{parts['suffix_zh']}{parts.get('trail_ws', '')}"
    if not is_valid_translation(source, result):
        return None
    return result


def mask_protected(source: str):
    saved = []

    def _sub(match):
        marker = f'⟦T{len(saved)}⟧'
        saved.append((marker, match.group()))
        return marker

    return TOKEN.sub(_sub, source), saved


def unmask_protected(target: str, saved: list[tuple[str, str]]):
    if not isinstance(target, str):
        return None
    cleaned = target.strip()
    if MARKER.findall(cleaned) != [tag for tag, _ in saved]:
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
    if not is_valid_translation(source, restored):
        return None
    if sorted(NUMBER.findall(source)) != sorted(NUMBER.findall(restored)):
        return None
    return restored


_REPEAT_CHAR_RE = re.compile(r'(.)\1{7,}')
_ARTIFACT_RE = re.compile(r'⟦T|```|\{"zh"|对不起|作为\s*AI|无法翻译|翻译如下|译文：', re.I)


def has_model_artifact(target: str) -> bool:
    return bool(isinstance(target, str) and _ARTIFACT_RE.search(target))


def audit_translation(source: str, target: str) -> list[str]:
    """Run grammar/placeholder/number/artifact/length QA checks on a translated pair."""
    issues: list[str] = []
    if not isinstance(target, str) or not target.strip() or target.strip() == 'TBT':
        return ['untranslated']
    t_stripped = target.strip()
    if t_stripped == source.strip() and is_translatable(source):
        issues.append('untranslated')
    if TOKEN.findall(source) != TOKEN.findall(target):
        issues.append('token_mismatch')
    if NUMBER.search(source) and sorted(NUMBER.findall(source)) != sorted(NUMBER.findall(target)):
        issues.append('number_mismatch')
    if not HAN.search(target):
        issues.append('no_han')
    if has_model_artifact(target):
        issues.append('model_artifact')
    if (len(source) >= 40 and len(t_stripped) < 4) or (len(t_stripped) > max(80, len(source) * 3)) or _REPEAT_CHAR_RE.search(t_stripped):
        issues.append('length_anomaly')
    if len(source) >= 25:
        bare_t = TOKEN.sub('', target)
        non_space = [c for c in bare_t if not c.isspace()]
        if non_space and sum(c.isascii() and c.isalpha() for c in non_space) / len(non_space) > 0.65:
            issues.append('high_latin_ratio')
    return issues
