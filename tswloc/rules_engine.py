"""Pluggable declarative rules engine backed by kb/rules/*.json + Python OPERATOR_REGISTRY.

Layer 2 (L2): may import only L1 modules (`kb_loader`, `text_utils`).

Boundary contract:
- JSON declares `id`, `enabled`, `stages`, `action`, `operator`, regex patterns, flags, thresholds, messages.
- Python implements comparison/parsing/negation/order/token/span-proof algorithms.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable

from .kb_loader import KnowledgeBase, compile_flags
from .text_utils import (
    HAN,
    TOKEN,
    _NAMED_PLACEHOLDER_RE,
    decompose_location_track,
    decompose_service,
)


@dataclass
class RuleHit:
    rule_id: str
    action: str
    message: str
    stage: str
    detail: str = ''


_GWRHST_NOTCH_RE = re.compile(r'^(?i:notch)\s+(\d{1,2})$')
_DOOR_RELEASE_EXEMPT_RE = re.compile(
    r'\b(?:doors?|buttons?|pedals?|switch(?:es)?|keys?|horns?|triggers?|pzb)\s+release\b'
    r'|\brelease\b[^\n]{0,24}\b(?:doors?|buttons?|pedals?|switch(?:es)?|keys?|horns?|triggers?|pzb)\b',
    re.I,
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

_POLARITY_PAIRS: tuple[tuple[str, re.Pattern[str], re.Pattern[str], re.Pattern[str], re.Pattern[str]], ...] = (
    ('release_apply', re.compile(r'\b(?:release|releasing|released)\b', re.I), re.compile(r'缓解|释放|松开|解除'), re.compile(r'\b(?:apply|applying|applied)\b', re.I), re.compile(r'施加|施闸')),
    ('forward_reverse', re.compile(r'\b(?:forward|forwards)\b', re.I), re.compile(r'前进|向前'), re.compile(r'\b(?:reverse|backward|backwards)\b', re.I), re.compile(r'后退|向后|倒车')),
    ('raise_lower', re.compile(r'\b(?:raise|raising|raised|pan\s+up)\b', re.I), re.compile(r'升起|升弓|抬起|上升|升高'), re.compile(r'\b(?:lower|lowering|lowered|pan\s+down)\b', re.I), re.compile(r'降下|降弓|放下|下降|降低')),
    ('open_close', re.compile(r'\b(?:open|opening|opened)\b', re.I), re.compile(r'断开|打开|开门|开启'), re.compile(r'\b(?:close|closing|closed)\b', re.I), re.compile(r'合上|闭合|关闭|关门')),
    ('left_right', re.compile(r'\bleft\b', re.I), re.compile(r'左'), re.compile(r'(?<!all )\bright\b(?!\s+(?:now|away|here|there|back|in|on|at|to)\b)', re.I), re.compile(r'右')),
    ('increase_decrease', re.compile(r'\b(?:increase|increasing|increased)\b', re.I), re.compile(r'增加|上调|提高|增大|加大|升高'), re.compile(r'\b(?:decrease|decreasing|decreased|reduce|reducing|reduced)\b', re.I), re.compile(r'减小|下调|降低|减少|下降')),
    ('activate_deactivate', re.compile(r'\b(?:activate|activating|activated|enable|enabling|enabled|turn\s+on|switch\s+on|power\s+on)\b', re.I), re.compile(r'激活|启用|开启|打开|接通'), re.compile(r'\b(?:deactivate|deactivating|deactivated|disable|disabling|disabled|turn\s+off|switch\s+off|power\s+off)\b', re.I), re.compile(r'停用|禁用|关闭|断开|切除')),
    ('isolate_unisolate', re.compile(r'\b(?:isolate|isolating|isolated|cut\s+out)\b', re.I), re.compile(r'隔离|切除'), re.compile(r'\b(?:unisolate|un-isolate|cut\s+in)\b', re.I), re.compile(r'解除隔离|恢复|投入|切入')),
    ('couple_uncouple', re.compile(r'\b(?:couple|coupling|coupled)\b', re.I), re.compile(r'连挂|挂钩'), re.compile(r'\b(?:uncouple|uncoupling|uncoupled)\b', re.I), re.compile(r'解挂|摘钩|解钩')),
    ('before_after', re.compile(r'\bbefore\b', re.I), re.compile(r'之前|以前|前(?![进方灯窗排门段端])'), re.compile(r'\bafter\b', re.I), re.compile(r'之后|以后|后(?![退方灯窗排门段端])')),
    ('at_least_at_most', re.compile(r'\b(?:at\s+least|no\s+less\s+than|minimum\s+of|or\s+more)\b', re.I), re.compile(r'至少|不少于|最低|不低于|及以上|以上'), re.compile(r'\b(?:at\s+most|no\s+more\s+than|maximum\s+of|up\s+to|or\s+less)\b', re.I), re.compile(r'最多|至多|不超过|最高|不高于|及以下|以下')),
    ('brake_throttle', re.compile(r'\b(?:brake|brakes|braking)\b', re.I), re.compile(r'制动|刹车'), re.compile(r'\b(?:throttle|traction|regulator)\b', re.I), re.compile(r'油门|牵引|节流阀|调节阀')),
)

_UNIT_LOCKS: tuple[tuple[str, re.Pattern[str], re.Pattern[str], tuple[re.Pattern[str], re.Pattern[str]]], ...] = (
    ('mph_vs_kmh', re.compile(r'\bmph\b', re.I), re.compile(r'英里/小时|mph', re.I), (re.compile(r'\b(?:km/h|kmh|kph)\b', re.I), re.compile(r'公里/小时|千米/小时|km/h|kph', re.I))),
    ('kmh_vs_mph', re.compile(r'\b(?:km/h|kmh|kph)\b', re.I), re.compile(r'公里/小时|千米/小时|km/h|kph', re.I), (re.compile(r'\bmph\b', re.I), re.compile(r'英里/小时|mph', re.I))),
    ('bar_vs_psi', re.compile(r'\bbar\b', re.I), re.compile(r'巴|bar', re.I), (re.compile(r'\bpsi\b', re.I), re.compile(r'psi|磅/平方英寸', re.I))),
    ('psi_vs_bar', re.compile(r'\bpsi\b', re.I), re.compile(r'psi|磅/平方英寸', re.I), (re.compile(r'\bbar\b', re.I), re.compile(r'巴|bar', re.I))),
)


def _compile_longest_match(pairs: list[list[str]] | tuple[tuple[str, str], ...]) -> tuple[re.Pattern[str] | None, dict[str, str]]:
    mapping: dict[str, str] = {}
    for pair in pairs or ():
        if len(pair) == 2 and pair[0]:
            mapping.setdefault(str(pair[0]), str(pair[1]))
    if not mapping:
        return None, {}
    ordered = sorted(mapping.keys(), key=len, reverse=True)
    return re.compile('|'.join(re.escape(k) for k in ordered)), mapping


def _op_token_invariant(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    zh = ctx.get('zh', '')
    if not src or not isinstance(zh, str):
        return False
    en_toks = TOKEN.findall(src.rstrip('\t'))
    zh_toks = TOKEN.findall(zh.rstrip('\t'))
    if not en_toks or en_toks == zh_toks:
        return False
    only_named_reordered = (
        len(en_toks) == len(zh_toks)
        and Counter(en_toks) == Counter(zh_toks)
        and all(
            _NAMED_PLACEHOLDER_RE.match(a) and _NAMED_PLACEHOLDER_RE.match(b)
            for a, b in zip(en_toks, zh_toks)
            if a != b
        )
    )
    return not only_named_reordered


def _op_regex_pair(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    zh = ctx.get('zh', '')
    if not isinstance(zh, str):
        return False
    src_re = rule.get('_compiled_src')
    bad_re = rule.get('_compiled_bad')
    if src_re is not None:
        if not src or not src_re.search(src):
            return False
    if bad_re is not None:
        return bool(bad_re.search(zh))
    return False


def _op_coupling_polarity(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    zh = ctx.get('zh', '')
    bad_re = rule.get('_compiled_bad')
    src_re = rule.get('_compiled_src')
    if bad_re is None or not isinstance(zh, str):
        return False
    if src:
        return bool(src_re and src_re.search(src) and bad_re.search(zh))
    return ('靠近' in zh or '连挂' in zh or '车钩' in zh) and bool(bad_re.search(zh))


def _op_circuit_breaker(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    zh = ctx.get('zh', '')
    bad_re = rule.get('_compiled_bad')
    src_re = rule.get('_compiled_src')
    if bad_re is None or not isinstance(zh, str):
        return False
    if src:
        return bool(src_re and src_re.search(src) and bad_re.search(zh))
    return ('断路器' in zh or '断电器' in zh) and bool(bad_re.search(zh))


def _op_direction_consistency(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    zh = ctx.get('zh', '')
    if not src or not isinstance(zh, str):
        return False
    right_re = rule.get('_compiled_right')
    left_re = rule.get('_compiled_left')
    if right_re and right_re.search(src) and '左' in zh and '右' not in zh:
        return True
    if left_re and left_re.search(src) and '右' in zh and '左' not in zh:
        return True
    return False


def _op_headcode_drift(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    zh = ctx.get('zh', '')
    hc_re = rule.get('_compiled_headcode')
    if not src or not isinstance(zh, str) or hc_re is None:
        return False
    for hc in hc_re.findall(src):
        if hc not in zh and hc.replace('-', '/') not in zh:
            return True
    return False


def _op_regex_match(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    max_len = int(rule.get('max_len') or 0)
    if max_len and len(src) > max_len:
        return False
    src_re = rule.get('_compiled_src')
    return bool(src_re and src_re.search(src))


def _op_short_direction_check(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    max_len = int(rule.get('max_len') or 45)
    if len(src) > max_len:
        return False
    strip_re = rule.get('_compiled_strip')
    cleaned = strip_re.sub('', src) if strip_re else src
    src_re = rule.get('_compiled_src')
    return bool(src_re and src_re.search(cleaned))


def _op_unknown_acronym_or_paren(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    max_len = int(rule.get('max_len') or 80)
    if len(src) > max_len:
        return False
    harmless = rule.get('_compiled_harmless')
    cleaned = harmless.sub('', src) if harmless else src
    if re.search(r'\([^()]{2,}\)', cleaned):
        return True
    safe_acronyms: set[str] = ctx.get('safe_acronyms', set())
    for tok in re.findall(r'\b[A-Z]{2,5}\b', cleaned):
        if tok not in safe_acronyms:
            return True
    return False


def _op_glossary_violation(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    zh = ctx.get('zh', '')
    terms: dict[str, str] = ctx.get('terms') or {}
    if not src or not zh or not terms:
        return False
    src_low = src.lower()
    for k, v in terms.items():
        if k and v and k.lower() in src_low and HAN.search(v) and v not in zh:
            return True
    return False


def _op_bare_foreign_word(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    zh = ctx.get('zh', '')
    if not zh or not HAN.search(zh):
        return False
    safe_acronyms: set[str] = ctx.get('safe_acronyms', set())
    no_han_ok: set[str] = ctx.get('extra_safe_no_han_codes', set())
    for w in re.findall(r'\b[A-Za-z]{4,}\b', zh):
        if w.upper() in safe_acronyms or w in no_han_ok:
            continue
        if w.islower() and w not in {'km/h', 'mph', 'bar', 'psi'}:
            return True
    return False


def _op_station_drift(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    return bool(ctx.get('station_drift'))


def _op_audit_force_mandatory(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    return bool(ctx.get('is_audit_force'))


def _op_low_confidence_station(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    return bool(ctx.get('low_confidence_station'))


def _op_legacy_sanitize(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    engine: RulesEngine | None = ctx.get('engine')
    old_zh = ctx.get('old_zh', '')
    new_zh = ctx.get('new_zh', '')
    if not engine or not old_zh or not new_zh:
        return False
    return engine.normalize_post(old_zh, ctx.get('pak_name', '')).strip() == new_zh.strip()


def _op_token_restore(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    old_zh = ctx.get('old_zh', '')
    new_zh = ctx.get('new_zh', '')
    src_tokens = TOKEN.findall(src)
    if not src_tokens or TOKEN.findall(old_zh) == src_tokens or TOKEN.findall(new_zh) != src_tokens:
        return False
    return re.sub(r'\s+', '', TOKEN.sub('', old_zh)) == re.sub(r'\s+', '', TOKEN.sub('', new_zh))


def _valid_term_targets(src: str, old_zh: str, new_zh: str, row_terms: dict[str, str] | None) -> list[tuple[str, str]]:
    if not row_terms:
        return []
    src_low = src.lower()
    out: list[tuple[str, str]] = []
    for k_t, v_t in row_terms.items():
        if k_t and v_t and k_t.lower() in src_low and v_t in new_zh and v_t not in old_zh:
            out.append((k_t, re.sub(r'\s+', '', v_t)))
    return out


def _op_exact_term_replace(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    old_zh, new_zh = ctx.get('old_zh', ''), ctx.get('new_zh', '')
    old_cmp = re.sub(r'\s+', '', old_zh)
    new_cmp = re.sub(r'\s+', '', new_zh)
    if not old_cmp or old_cmp == new_cmp:
        return False
    for k_t, v_cmp in _valid_term_targets(ctx.get('source', ''), old_zh, new_zh, ctx.get('terms')):
        k_cmp = re.sub(r'\s+', '', k_t)
        if k_cmp and re.sub(re.escape(k_cmp), v_cmp, old_cmp, flags=re.I) == new_cmp:
            return True
    return False


def _op_exact_term_span_fix(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    old_zh, new_zh = ctx.get('old_zh', ''), ctx.get('new_zh', '')
    old_cmp = re.sub(r'\s+', '', old_zh)
    new_cmp = re.sub(r'\s+', '', new_zh)
    if not old_cmp or old_cmp == new_cmp:
        return False
    targets = _valid_term_targets(ctx.get('source', ''), old_zh, new_zh, ctx.get('terms'))
    if not targets:
        return False
    opcodes = [op for op in difflib.SequenceMatcher(None, old_cmp, new_cmp).get_opcodes() if op[0] != 'equal']
    if not opcodes or len(opcodes) > 3:
        return False
    covered: list[tuple[int, int]] = []
    max_term_len = 0
    for k_t, v_cmp in targets:
        if not v_cmp:
            continue
        max_term_len = max(max_term_len, len(v_cmp), len(k_t))
        start = 0
        while True:
            idx = new_cmp.find(v_cmp, start)
            if idx < 0:
                break
            covered.append((idx, idx + len(v_cmp)))
            start = idx + 1
    if not covered:
        return False
    for _tag, i1, i2, j1, j2 in opcodes:
        if (i2 - i1) > max_term_len + 4:
            return False
        if re.search(r'\d|[不未没勿禁止]', old_cmp[i1:i2]):
            return False
        if j1 == j2:
            if not any(s <= j1 <= e for s, e in covered):
                return False
        elif not any(s <= j1 and j2 <= e for s, e in covered):
            return False
    return True


def _op_hard_defect_repaired(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    engine: RulesEngine | None = ctx.get('engine')
    src = ctx.get('source', '')
    old_zh = ctx.get('old_zh', '')
    new_zh = ctx.get('new_zh', '')
    if not engine or not old_zh or not new_zh:
        return False
    old_bad = engine.check_p1(src, old_zh) or engine.check_hard_reject(src, old_zh, stage='translate_hard')
    if not old_bad:
        return False
    new_bad = engine.check_p1(src, new_zh) or engine.check_hard_reject(src, new_zh, stage='translate_hard')
    return not new_bad


def _op_polarity_flip(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    old_zh = ctx.get('old_zh', '')
    new_zh = ctx.get('new_zh', '')
    for _name, en_a, zh_a, en_b, zh_b in _POLARITY_PAIRS:
        has_a, has_b = bool(en_a.search(src)), bool(en_b.search(src))
        if has_a and not has_b:
            if zh_a.search(old_zh) and not zh_b.search(old_zh) and (zh_b.search(new_zh) or not zh_a.search(new_zh)):
                return True
        elif has_b and not has_a:
            if zh_b.search(old_zh) and not zh_a.search(old_zh) and (zh_a.search(new_zh) or not zh_b.search(new_zh)):
                return True
    return False


def _op_order_swap_conflict(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    old_zh = ctx.get('old_zh', '')
    new_zh = ctx.get('new_zh', '')
    for _name, en_a, zh_a, en_b, zh_b in _POLARITY_PAIRS:
        if en_a.search(src) and en_b.search(src):
            ma_o, mb_o = zh_a.search(old_zh), zh_b.search(old_zh)
            ma_n, mb_n = zh_a.search(new_zh), zh_b.search(new_zh)
            if ma_o and mb_o and ma_n and mb_n:
                if (ma_o.start() < mb_o.start()) != (ma_n.start() < mb_n.start()):
                    return True
    src_nums = _REVIEW_NUM_RE.findall(src)
    if len(src_nums) >= 2:
        old_nums = _REVIEW_NUM_RE.findall(old_zh)
        new_nums = _REVIEW_NUM_RE.findall(new_zh)
        if old_nums == src_nums and new_nums != src_nums:
            return True
    return False


def _op_negation_drop(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    old_zh = ctx.get('old_zh', '')
    new_zh = ctx.get('new_zh', '')
    src_has_neg = bool(_REVIEW_EN_NEG_RE.search(src))
    if src_has_neg and _REVIEW_ZH_NEG_RE.search(old_zh) and not _REVIEW_ZH_NEG_RE.search(new_zh):
        return True
    if not src_has_neg and not _REVIEW_EN_NEG_BROAD_RE.search(src):
        if not _REVIEW_ZH_PROHIBIT_RE.search(old_zh) and _REVIEW_ZH_PROHIBIT_RE.search(new_zh):
            return True
    return False


def _op_unit_regressed(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    old_zh = ctx.get('old_zh', '')
    new_zh = ctx.get('new_zh', '')
    for _name, en_u, zh_u, conflict in _UNIT_LOCKS:
        if en_u.search(src) and not conflict[0].search(src):
            if zh_u.search(old_zh) and not conflict[1].search(old_zh) and conflict[1].search(new_zh):
                return True
    return False


def _op_english_regression(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    old_zh = ctx.get('old_zh', '')
    new_zh = ctx.get('new_zh', '')
    return bool(HAN.search(old_zh) and not HAN.search(new_zh) and (len(src.strip()) >= 6 or ' ' in src.strip()))


OPERATOR_REGISTRY: dict[str, Callable[[dict[str, Any], dict[str, Any]], bool]] = {
    'token_invariant': _op_token_invariant,
    'regex_pair': _op_regex_pair,
    'coupling_polarity': _op_coupling_polarity,
    'circuit_breaker_open': _op_circuit_breaker,
    'circuit_breaker_close': _op_circuit_breaker,
    'direction_consistency': _op_direction_consistency,
    'headcode_drift': _op_headcode_drift,
    'regex_match': _op_regex_match,
    'short_direction_check': _op_short_direction_check,
    'unknown_acronym_or_paren': _op_unknown_acronym_or_paren,
    'glossary_violation': _op_glossary_violation,
    'bare_foreign_word': _op_bare_foreign_word,
    'station_drift': _op_station_drift,
    'audit_force_mandatory': _op_audit_force_mandatory,
    'low_confidence_station': _op_low_confidence_station,
    'legacy_sanitize': _op_legacy_sanitize,
    'token_restore': _op_token_restore,
    'exact_term_replace': _op_exact_term_replace,
    'exact_term_span_fix': _op_exact_term_span_fix,
    'hard_defect_repaired': _op_hard_defect_repaired,
    'polarity_flip': _op_polarity_flip,
    'order_swap_conflict': _op_order_swap_conflict,
    'negation_drop': _op_negation_drop,
    'unit_regressed': _op_unit_regressed,
    'english_regression': _op_english_regression,
}


def _compile_rule_entry(entry: dict[str, Any]) -> dict[str, Any]:
    r = dict(entry)
    if r.get('src_regex'):
        r['_compiled_src'] = re.compile(r['src_regex'], compile_flags(r.get('src_flags', '')))
    if r.get('bad_zh_regex'):
        r['_compiled_bad'] = re.compile(r['bad_zh_regex'], compile_flags(r.get('bad_zh_flags', '')))
    if r.get('right_only_src_regex'):
        r['_compiled_right'] = re.compile(r['right_only_src_regex'], re.I)
    if r.get('left_only_src_regex'):
        r['_compiled_left'] = re.compile(r['left_only_src_regex'], re.I)
    if r.get('headcode_regex'):
        r['_compiled_headcode'] = re.compile(r['headcode_regex'])
    if r.get('phrasal_strip_regex'):
        r['_compiled_strip'] = re.compile(r['phrasal_strip_regex'], re.I)
    if r.get('harmless_paren_regex'):
        r['_compiled_harmless'] = re.compile(r['harmless_paren_regex'], re.I)
    return r


class RulesEngine:
    """Evaluates declarative kb/rules/*.json entries using Python OPERATOR_REGISTRY."""

    def __init__(self, kb: KnowledgeBase):
        self.kb = kb
        self._p1_rules = [_compile_rule_entry(r) for r in (kb.rules.get('p1_blockers', {}).get('rules') or ()) if r.get('enabled', True)]
        self._hard_rules = [_compile_rule_entry(r) for r in (kb.rules.get('hard_reject', {}).get('rules') or ()) if r.get('enabled', True)]
        self._selector_rules = [_compile_rule_entry(r) for r in (kb.rules.get('review_selectors', {}).get('rules') or ()) if r.get('enabled', True)]
        self._writeback_rules = [_compile_rule_entry(r) for r in (kb.rules.get('writeback_guard', {}).get('rules') or ()) if r.get('enabled', True)]

        sw = kb.get_stopwords()
        self.prompt_stopwords: set[str] = {str(x).lower() for x in (sw.get('prompt_term_stopwords') or ())}
        self.safe_acronyms: set[str] = {str(x).upper() for x in (sw.get('known_safe_acronyms') or ())}
        self.extra_safe_no_han_codes: set[str] = {str(x) for x in (sw.get('extra_safe_no_han_codes') or ())}

        pn = kb.get_post_normalize()
        self._global_exact: dict[str, str] = dict(pn.get('global_exact') or {})
        self._global_re, self._global_map = _compile_longest_match(pn.get('global_subs') or [])
        self._route_title_subs: list[tuple[str, str]] = [
            (str(a), str(b)) for a, b in (pn.get('route_title_subs') or ()) if len((a, b)) == 2
        ]
        self._br204_exact: dict[str, str] = dict(pn.get('br204_exact') or {})
        self._br204_re, self._br204_map = _compile_longest_match(pn.get('br204_subs') or [])

        inf = kb.get_inherit_filters()
        self._inherit_parent_map: dict[str, str] = dict(inf.get('parent_map') or {})
        self._inherit_exclude: dict[str, re.Pattern[str]] = {}
        for parent, spec in (inf.get('exclude_regex') or {}).items():
            if isinstance(spec, dict) and spec.get('pattern'):
                self._inherit_exclude[parent] = re.compile(spec['pattern'], compile_flags(spec.get('flags', '')))

    def _eval_rule(self, rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
        op_name = rule.get('operator') or 'regex_pair'
        fn = OPERATOR_REGISTRY.get(op_name)
        if fn is None:
            raise KeyError(f'Unknown rule operator {op_name!r} in rule {rule.get("id")}')
        return bool(fn(rule, ctx))

    def check_p1(self, source: str, zh: str, *, stage: str = 'pack_gate') -> list[RuleHit]:
        hits: list[RuleHit] = []
        ctx = {'source': source or '', 'zh': zh or '', 'engine': self}
        for rule in self._p1_rules:
            if stage not in (rule.get('stages') or ()):
                continue
            if self._eval_rule(rule, ctx):
                hits.append(RuleHit(rule['id'], rule.get('action', 'block'), rule.get('message', ''), stage))
        return hits

    def check_hard_reject(
        self,
        source: str,
        zh: str,
        *,
        stage: str = 'translate_hard',
        include_p1: bool = True,
    ) -> list[RuleHit]:
        hits: list[RuleHit] = []
        if include_p1:
            hits.extend(self.check_p1(source, zh, stage=stage))
        ctx = {'source': source or '', 'zh': zh or '', 'engine': self}
        for rule in self._hard_rules:
            if stage not in (rule.get('stages') or ()):
                continue
            if self._eval_rule(rule, ctx):
                hits.append(RuleHit(rule['id'], rule.get('action', 'block'), rule.get('message', ''), stage))
        return hits

    def select_for_review(
        self,
        source: str,
        zh: str,
        *,
        terms: dict[str, str] | None = None,
        station_drift: bool = False,
        is_audit_force: bool = False,
        low_confidence_station: bool = False,
    ) -> list[RuleHit]:
        hits: list[RuleHit] = []
        ctx = {
            'source': source or '',
            'zh': zh or '',
            'terms': terms or {},
            'safe_acronyms': self.safe_acronyms,
            'extra_safe_no_han_codes': self.extra_safe_no_han_codes,
            'station_drift': station_drift,
            'is_audit_force': is_audit_force,
            'low_confidence_station': low_confidence_station,
            'engine': self,
        }
        for rule in self._selector_rules:
            if 'review_selector' not in (rule.get('stages') or ()):
                continue
            if self._eval_rule(rule, ctx):
                hits.append(RuleHit(rule['id'], rule.get('action', 'warn'), rule.get('message', ''), 'review_selector'))
        return hits

    def evaluate_writeback(
        self,
        source: str,
        old_zh: str,
        new_zh: str,
        *,
        row_terms: dict[str, str] | None = None,
        pak_name: str = '',
        stage_semantic: bool = True,
    ) -> tuple[str, str]:
        """Unified writeback gate across Tier0/Tier1/Arbiter/Polish.

        Returns `(decision, reason)` where decision is `'allow_direct'` or `'stage_proposal'`.
        """
        if not old_zh or not new_zh or old_zh.strip() == new_zh.strip():
            return 'allow_direct', 'no_change'
        ctx = {
            'source': source or '',
            'old_zh': old_zh,
            'new_zh': new_zh,
            'terms': row_terms or {},
            'pak_name': pak_name,
            'engine': self,
        }
        # First check any blocking regression rules (`action == 'stage_proposal'`)
        for rule in self._writeback_rules:
            if rule.get('action') != 'stage_proposal':
                continue
            if self._eval_rule(rule, ctx):
                return 'stage_proposal', rule['id']

        # Then allow strictly provable local repairs (`action == 'allow_direct'`)
        for rule in self._writeback_rules:
            if rule.get('action') != 'allow_direct':
                continue
            if self._eval_rule(rule, ctx):
                return 'allow_direct', rule['id']

        # All other semantic edits default to staging when proposal mode is enabled
        if stage_semantic:
            return 'stage_proposal', 'semantic_rewrite_staged'
        return 'allow_direct', 'semantic_rewrite_direct'

    def normalize_post(self, text: str, pak_name: str = '') -> str:
        """Single-pass longest-match post-normalization (no cascading tautologies)."""
        if not isinstance(text, str) or not text:
            return text
        s = text.replace('\u00a0', ' ')
        stripped = s.strip()
        lead = s[:len(s) - len(s.lstrip())]
        trail = s[len(s.rstrip()):] if len(s) != len(s.rstrip()) else ''
        if stripped in self._global_exact:
            return f'{lead}{self._global_exact[stripped]}{trail}'
        if not HAN.search(s):
            return text
        m_notch = _GWRHST_NOTCH_RE.match(stripped)
        if m_notch:
            return f'{lead}{m_notch.group(1)}档位 {m_notch.group(2)}{trail}'
        if 'br204' in (pak_name or '').lower():
            if stripped in self._br204_exact:
                return f'{lead}{self._br204_exact[stripped]}{trail}'
            if self._br204_re is not None:
                s = self._br204_re.sub(lambda m: self._br204_map[m.group(0)], s)
                stripped = s.strip()
        if stripped.startswith('入口 - '):
            s = f'{lead}地图边界 - {stripped[5:]}{trail}'
        if self._global_re is not None:
            s = self._global_re.sub(lambda m: self._global_map[m.group(0)], s)
        if len(stripped) <= 55 and '。' not in stripped and '，' not in stripped:
            for old, new in self._route_title_subs:
                if old in s:
                    s = s.replace(old, new)
        return s

    def filter_inherited_dict(self, parent_region: str, parent_dict: dict[str, str]) -> dict[str, str]:
        if not parent_dict:
            return {}
        excl = self._inherit_exclude.get(parent_region)
        if excl is None:
            return dict(parent_dict)
        return {k: v for k, v in parent_dict.items() if not excl.search(k)}

    def inherit_parent_region(self, region: str) -> str | None:
        return self._inherit_parent_map.get(region)

    @staticmethod
    def is_connector_regressed(source: str, old_zh: str, new_zh: str) -> bool:
        return bool(
            '—' in old_zh
            and '—' not in new_zh
            and (len(source) <= 90 or decompose_service(source) is not None or decompose_location_track(source) is not None)
        )

    @staticmethod
    def is_door_release_exempt(source: str) -> bool:
        return bool(_DOOR_RELEASE_EXEMPT_RE.search(source or ''))
