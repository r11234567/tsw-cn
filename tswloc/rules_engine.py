"""Pluggable declarative rules engine backed by kb/rules/*.json + Python OPERATOR_REGISTRY.

Layer 2 (L2): may import only L1 modules (`kb_loader`, `text_utils`).

Single authoritative rule execution engine for extraction, planning, translation,
review, arbiter, polish, post-processing, and packing.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .kb_loader import KnowledgeBase, compile_flags, load_kb
from .text_utils import (
    HAN,
    NUMBER,
    RAIL_CODE_RE,
    TOKEN,
    _DECADE_OR_CURRENCY_RE,
    _DOOR_RELEASE_EXEMPT_RE,
    _NAMED_PLACEHOLDER_RE,
    _REPEAT_CHAR_RE,
    _ZH_DIGITS,
    _ZH_MONTH_MAP,
    _ALLOW_PROSE_LATIN_LOWER,
    _extract_significant_src_numbers,
    _extract_target_numbers,
    _normalize_number_text,
    check_sentence_drop,
    decompose_location_track,
    decompose_service,
    find_bare_foreign_words,
    find_unsolicited_paren_glosses,
    has_broken_ftext_icu,
    has_model_artifact,
    is_ambiguous_short_control,
    is_boilerplate_drive_service_desc,
    is_prefixed_non_service_title,
    is_translatable,
    is_tutorial_or_scenario_title,
    is_valid_translation,
    is_vehicle_card,
    is_verbatim_exempt_vehicle_code,
    match_term_spans,
    normalize_zh_punctuation,
    restore_edge_tabs,
    restore_line_endings,
)


@dataclass
class RuleHit:
    rule_id: str
    action: str
    message: str
    stage: str
    detail: str = ''


_P1_RULE_TO_LEGACY_TAG: dict[str, str] = {
    'p1_token_invariant': 'p1_token_mismatch',
    'p1_tautology_override': 'p1_tautology_override',
    'p1_coupling_polarity': 'p1_coupling_reversed',
    'p1_circuit_breaker_open': 'p1_circuit_breaker_open',
    'p1_circuit_breaker_close': 'p1_circuit_breaker_close',
    'p1_direction_consistency': 'p1_direction_reversed',
    'p1_headcode_drift': 'p1_headcode_drift',
}

_REASON_HINTS: dict[str, str] = {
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

_GWRHST_NOTCH_RE = re.compile(r'^(\d+\.)节点\s*(\d+)$')
_TIMETABLE_HEADCODE_RE = re.compile(
    r'^((?:\[[^\]]+\]\s*)?(?:[A-Z]{1,5}\s*\d[A-Z0-9/\-]{0,10}|\d[A-Z0-9/\-]{1,10})(?:\s*[:：]|\s+))(.+)$'
)
_TIMETABLE_NON_ROUTE_SUFFIX_RE = re.compile(
    r'^(?:第|(?:一|二|三|四|五|六|七|八|九|十|十一|十二|\d+)月|仅|缓解|紧急|快速|制动|过充|虚拟)'
)
_TIMETABLE_VERB_DAO_RE = re.compile(r'(?:到达|开到|驶到|做到|回到|直到|到站|到此)')
_TIMETABLE_TRAILING_JUNK_RE = re.compile(r'(?:\t+|\s{2,})$')

_PROMPT_LEAK_KEY_RE = re.compile(r"""['"](?:ctx|terms|prev_bad|defect|src|id)['"]\s*:""")
_STATION_AND_SRC_RE = re.compile(r'\s+and\s+', re.I)
_STATION_CONJ_ZH_RE = re.compile(r'和|与|及|、|&')
_STATION_AND_ANY_SRC_RE = re.compile(r'\band\b|&|[/+]', re.I)
_STATION_HE_SAFE_RE = re.compile(r'和平|和谐|和歌山|和泉|和田|大和|浦和|昭和|宇和|十和田|仁和')
_STATION_PART_NUM_RE = re.compile(r'(?<![A-Za-z0-9])(?:Part|Pt\.?)\s*\d+', re.I)
_STATION_LOWER3_RE = re.compile(r'[a-z]{3,}')
_STATION_PAREN_RE = re.compile(r'[(（][^()（）]+[)）]')
_ALPHA_WORD_RE = re.compile(r'[A-Za-z]+')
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
_BARE_FOREIGN_PLACE_RE = re.compile(r'\b(?:Stara\s+Paka|Kostalov|Liberec|Turnov|Semily|Lomnice|Jermanice|Vlecka|kolej)\b', re.I)
_DANGLING_CLAUSE_RE = re.compile(r'(?:设置为|设为|显示为|转至|拨至|调至|移至|切至|切换至|切换为|切换到)$')
_DANGLING_STRONG_RE = re.compile(r'(?:不得处于|处于|可以在|不会设置|完成了|进入|按下|点击|名为|称为|叫做|穿越|替换|位于|属于|作为|来自|是从)$')
_DANGLING_WEAK_RE = re.compile(r'(?:[，、；]|的|为|从|把|将|在|至|到|于|输入|是|动力车|接触器)$')
_ABBREV_END_RE = re.compile(r'(?:[A-Z]\.|Hbf\.|Bf\.|Jn\.|St\.|No\.|Dr\.|Mr\.|Mrs\.|Stn\.|Rd\.|Ave\.|Inc\.|Ltd\.|Co\.|Ft\.|Mt\.|Dep\.|Arr\.|Plt\.|hl\.\s*n\.)$')
_SLASH_ALPHA3_RE = re.compile(r'/[^{\r\n]*[A-Za-z]{3,}')
_HEADCODE_PREFIX_RE = re.compile(r'^(\d[A-Z]\d{2})\s+[-–—]\s+')
_FOUR_ALPHA_RE = re.compile(r'[a-zA-Z]{4,}')
_OEBB_NUM_RE = re.compile(r'^ÖBB\s+\d+')
_DUP_MODEL_RE = re.compile(r'(?<!\d)(\d{2,4}(?:/\d+)?)\s*型[^\n]{1,36}(?<!\d)\1\s*型')
_AWKWARD_VEHICLE_CARD_RE = re.compile(r'(?:^|\s)\d+(?:[/-]\d+)?\s*型\s+([A-Z]{2,5})(?:\s|$|[（(])')
_VEH_CODE_AFTER_TYPE = {
    'DMCL', 'DMSL', 'DMS', 'PTS', 'TC', 'TSO', 'FO', 'BSO', 'DVT', 'FKA', 'FCA', 'FNA', 'HKA', 'MLA', 'HYA',
    'JNA', 'KWA', 'HAA', 'HEA', 'IZA', 'LED', 'RCH', 'EMU', 'DMU', 'HST', 'AC', 'DC', 'EX', 'NV',
    'TTA', 'TEA', 'FEA', 'FSA', 'VGA', 'PCA', 'JHA', 'IOA', 'MBA', 'MFA', 'PZB', 'LZB', 'ETCS',
}
_TAG_EMPTY_SRC_RE = re.compile(r'\[\s*(?:Empty|Unloaded)\s*\]', re.I)
_TAG_EMPTY_TGT_RE = re.compile(r'空载|空车|空驶|空编组|Empty|Unloaded', re.I)
_TAG_LOADED_SRC_RE = re.compile(r'\[\s*Loaded\s*\]', re.I)
_TAG_LOADED_TGT_RE = re.compile(r'满载|已装载|载客|载货|满员|重车|运营|Loaded|[\[［]\s*装载(?=[^\s\]］])', re.I)
_TAG_AI_SRC_RE = re.compile(r'\[\s*AI\s*\]', re.I)
_TAG_AI_TGT_RE = re.compile(r'(?<![A-Za-z0-9])AI(?![A-Za-z0-9])', re.I)
_TAG_LIGHT_SRC_RE = re.compile(r'\[\s*Light\s*\]', re.I)
_TAG_LIGHT_TGT_RE = re.compile(r'单机|轻机|Light', re.I)
_UK_CLASS_NUM_RE = re.compile(r"\bClass\s+(\d{2,3}(?:/\d+)?)(?:['’]?s)?\b", re.I)
_UK_CLASS_ZH_RE = re.compile(r'(?<![A-Za-z0-9])Class\s*(\d{2,3}(?:/\d+)?)(?![A-Za-z0-9])', re.I)
_ZH_MISTRANSLATED_CLASS_RE = re.compile(
    r'(?P<kept>(?<![A-Za-z0-9])Class\s*)?(?<!\d)(?P<number>\d{2,3}(?:/\d+)?)\s*(?:型|级|系列)'
    r'|车型\s*(?P<model>\d{2,3}(?:/\d+)?)(?!\d)', re.I,
)
_NON_UK_CLASS_NUMS = {'750', '843', '043'}
_STEAM_CONTROL = re.compile(r'\bregulator\b', re.I)
_THROTTLE_CONTROL = re.compile(r'\bthrottle\b|^(?:T Max|ApplyMoreThrottle)$', re.I)
_BRAKE_SERVICE = re.compile(r'\bservice\s*(?:\{(?:service|%)\}|30\s*%)', re.I)
_SEMANTIC_SUBS = {
    **{key: _THROTTLE_CONTROL for key in ('节流阀', '节流阀手柄', '动力阀', '已使用动力阀', '将动力阀调至',
                                           '提高加速', '减小加速')},
    **{key: _BRAKE_SERVICE for key in ('服务 {%}', '运输服务{Service}', '“Service 30%”',
                                       '“运输服务 30%”', '”运输服务 30%"')},
    '接线盒': re.compile(r'^junction$', re.I),
    '更换目的地': re.compile(r'^change ends$', re.I),
    '转轨': re.compile(r'^shunt$', re.I),
    'ATP 转轨': re.compile(r'^ATP shunt$', re.I),
    '使用': re.compile(r'^apply(?:ing)?$', re.I),
    '跑步': re.compile(r'^running$', re.I),
    '全面服务': re.compile(r'\bfull service\b', re.I),
    '最大档位': re.compile(r'\b(?:full service|max(?:imum)? brake)\b', re.I),
}


def _class_number_mistranslated(source: str, zh: str) -> bool:
    if 'class' not in source.lower():
        return False
    # Ignore only the occurrence that retained Class. Another vehicle
    # (even with the same number) can still be wrong on this line.
    stripped = {m['number'] or m['model'] for m in _ZH_MISTRANSLATED_CLASS_RE.finditer(zh)
                if not m['kept']}
    return any(m[1] in stripped and m[1].split('/', 1)[0] not in _NON_UK_CLASS_NUMS
               for m in _UK_CLASS_NUM_RE.finditer(source))


_WS_HYPHEN_RE = re.compile(r'[\s-]+')
_TEMP_SRC_RE = re.compile(r'(-?\d+(?:\.\d+)?)\s*°?[Cc]')
_TEMP_TGT_RE = re.compile(r'(-?\d+(?:\.\d+)?)\s*(?:℃|°C)')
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
    'GBRf', 'TGV', 'JR', 'OUIGO', 'Railjet', 'Cityjet', 'CityShuttle',
    'Vectron', 'Allegra', 'Koploper', 'ICMm', 'Arriva',
    'ATS-Sn', 'ATS-Ps', 'ATS-ST', 'ATS-PT',
    'ATB-EG', 'ATB-NG', 'ATB-Vv', 'Signum-ZUB',
    'SNG', 'SLT', 'VIRM', 'DDZ', 'ICNG',
    'Mk1', 'Mk2', 'Mk3', 'Mk4', 'Mk5',
    'TSO', 'BSO', 'BFK', 'FCA', 'FNA', 'HKA', 'HOA', 'IZA', 'HYA', 'KWA',
    'HAA', 'HEA', 'TTA', 'TEA', 'FEA', 'FSA', 'VGA', 'PCA', 'JHA', 'IOA',
    'MBA', 'BBA', 'PGA',
})
_VERBATIM_RAIL_TOKENS_NORM = frozenset(_WS_HYPHEN_RE.sub('', k).casefold() for k in _VERBATIM_RAIL_TOKENS)
_VERBATIM_ROLLING_STOCK_RE = re.compile(
    r"(?:(?:RABe|Re)\s+\d{2,4}|(?:Ge|ABe)\s+\d+/\d+(?:\s+(?:I|II|III|IV))?|Mat\s*'\d{2}|TVM-\d{3}|TGV(?:\s+(?:Duplex|Réseau|POS))?|Nova\s+\d+)"
)

_PROTECTED_TRAIN_CODES = ('IC', 'NJ', 'TEE', 'ECS', 'FKA', 'FCA', 'FNA', 'HOA', 'JNA', 'HKA', 'GBRf')
_PROTECTED_BRAND_NAMES = (
    'Cityjet', 'CityShuttle', 'Evero', 'Voyager', 'Pendolino', 'Vectron',
    'Taurus', 'Flirt', 'Desiro', 'Talent', 'Cargoline', 'Speedlink',
)
_REVIEW_FALSE_FRIEND_RULES: tuple[tuple[str, re.Pattern, re.Pattern], ...] = (
    ('coast', re.compile(r'(?<!West\s)(?<!East\s)\bcoast(?:ing)?\b(?!\s+Main\s+Line|\s*way)', re.I), re.compile(r'海岸')),
    ('banking', re.compile(r'\bbanking\b', re.I), re.compile(r'银行')),
    ('lead_trail', re.compile(r'\b(?:cut\s+in\s+and\s+lead|cut\s+out\s+and\s+trail|\blead\b.*\btrail\b|\btrail\b.*\blead\b)\b', re.I), re.compile(r'领先|尾随')),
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
    ('before_after', re.compile(r'\bbefore\b', re.I), re.compile(r'之前|以前|前(?![进方灯窗排门窗段端])'), re.compile(r'\bafter\b', re.I), re.compile(r'之后|以后|后(?![退方灯窗排门段端])')),
    ('at_least_at_most', re.compile(r'\b(?:at\s+least|no\s+less\s+than|minimum\s+of|or\s+more)\b', re.I), re.compile(r'至少|不少于|最低|不低于|及以上|以上'), re.compile(r'\b(?:at\s+most|no\s+more\s+than|maximum\s+of|up\s+to|or\s+less)\b', re.I), re.compile(r'最多|至多|不超过|最高|不高于|及以下|以下')),
    ('brake_throttle', re.compile(r'\b(?:brake|brakes|braking)\b', re.I), re.compile(r'制动|刹车'), re.compile(r'\b(?:throttle|traction|regulator)\b', re.I), re.compile(r'油门|牵引|节流阀|调节阀')),
)
_UNIT_LOCKS: tuple[tuple[str, re.Pattern[str], re.Pattern[str], tuple[re.Pattern[str], re.Pattern[str]]], ...] = (
    ('mph_vs_kmh', re.compile(r'\bmph\b', re.I), re.compile(r'英里/小时|mph', re.I), (re.compile(r'\b(?:km/h|kmh|kph)\b', re.I), re.compile(r'公里/小时|千米/小时|km/h|kph', re.I))),
    ('kmh_vs_mph', re.compile(r'\b(?:km/h|kmh|kph)\b', re.I), re.compile(r'公里/小时|千米/小时|km/h|kph', re.I), (re.compile(r'\bmph\b', re.I), re.compile(r'英里/小时|mph', re.I))),
    ('bar_vs_psi', re.compile(r'\bbar\b', re.I), re.compile(r'巴|bar', re.I), (re.compile(r'\bpsi\b', re.I), re.compile(r'psi|磅/平方英寸', re.I))),
    ('psi_vs_bar', re.compile(r'\bpsi\b', re.I), re.compile(r'psi|磅/平方英寸', re.I), (re.compile(r'\bbar\b', re.I), re.compile(r'巴|bar', re.I))),
)


def _has_alnum_token(text: str, tok: str) -> bool:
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


def _non_code_latin_words(text: str) -> list[str]:
    if not text:
        return []
    out: list[str] = []
    for w in re.findall(r'[A-Za-z]{4,}', text):
        if w.lower() in _NON_CODE_LATIN_EXEMPT or (w.isupper() and len(w) <= 5):
            continue
        out.append(w)
    return out


def _compile_longest_match(pairs: list[list[str]] | tuple[tuple[str, str], ...]) -> tuple[re.Pattern[str] | None, dict[str, str]]:
    mapping: dict[str, str] = {}
    for pair in pairs or ():
        if len(pair) == 2 and pair[0]:
            mapping.setdefault(str(pair[0]), str(pair[1]))
    if not mapping:
        return None, {}
    ordered = sorted(mapping.keys(), key=len, reverse=True)
    return re.compile('|'.join(re.escape(k) for k in ordered)), mapping


def _normalize_timetable_connectors(s: str) -> str:
    if len(s) > 80 or any(ch in s for ch in '。！？\n'):
        return s
    if ' — ' in s:
        s = s.replace(' — ', '—')
    if not _TIMETABLE_HEADCODE_RE.match(s):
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
        if left.strip() and right.strip() and HAN.search(left) and HAN.search(right) and not _TIMETABLE_NON_ROUTE_SUFFIX_RE.match(right.strip()):
            return f'{prefix}{left.strip()}—{right.strip()}'
        return s
    if '月至' in rest or _TIMETABLE_VERB_DAO_RE.search(rest):
        return s
    for sep in ('至', '到'):
        if rest.count(sep) == 1:
            left, right = rest.split(sep, 1)
            lc = left.strip()[1:].strip() if (left.strip().startswith('从') and len(left.strip()) >= 3) else left.strip()
            rc = right.strip()
            if lc and rc and len(lc) <= 30 and len(rc) <= 30 and HAN.search(lc) and HAN.search(rc) and not _TIMETABLE_NON_ROUTE_SUFFIX_RE.match(rc):
                return f'{prefix}{lc}—{rc}'
    return s


# --- Declarative Operator Implementations ---

def _op_token_invariant(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, zh = ctx.get('source', ''), ctx.get('zh', '')
    if not src or not isinstance(zh, str):
        return False
    en_toks = TOKEN.findall(src.rstrip('\t'))
    zh_toks = TOKEN.findall(zh.rstrip('\t'))
    if not en_toks or en_toks == zh_toks:
        return False
    only_named_reordered = (
        len(en_toks) == len(zh_toks)
        and Counter(en_toks) == Counter(zh_toks)
        and all(_NAMED_PLACEHOLDER_RE.match(a) and _NAMED_PLACEHOLDER_RE.match(b) for a, b in zip(en_toks, zh_toks) if a != b)
    )
    return not only_named_reordered


def _op_regex_pair(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, zh = ctx.get('source', ''), ctx.get('zh', '')
    if not isinstance(zh, str):
        return False
    src_re, bad_re = rule.get('_compiled_src'), rule.get('_compiled_bad')
    if src_re is not None and (not src or not src_re.search(src)):
        return False
    if not bad_re or not bad_re.search(zh):
        return False
    # A line may contain two actions or labels. Restrict these matches to
    # the offending phrase, including during generation and final QA.
    rid = rule.get('id')
    if (rid in ('domain_bad_074', 'policy_reject_010')
            and re.search(r'\bregulator\b', src, re.I) and zh.count('节流阀') == 1
            and re.search(r'牵引手柄|动力阀', zh)):
        # A steam tutorial can explicitly contrast the two controls.
        return False
    if rid == 'domain_bad_111' and re.search(r'\b(?:hand)?brakes?\b', src, re.I):
        return bool(re.search(r'缓解(?:了|所有|左侧|右侧|两侧|乘客|列车|的|本侧|\s)*车?门|车?门(?:已|被|的|\s)*缓解', zh))
    if rid == 'domain_bad_008' and re.search(r'[\[［]\s*(?:载客|满员)\s*[\]］]', zh):
        return bool(re.search(r'载货|重载|[\[［]\s*重联\s*[\]］]', zh))
    if rid == 'domain_bad_119' and '站站' in zh:
        return bool(bad_re.search(re.sub(r'站站(?=[台场])', '站', zh)))
    return True


def _op_coupling_polarity(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, zh = ctx.get('source', ''), ctx.get('zh', '')
    bad_re, src_re = rule.get('_compiled_bad'), rule.get('_compiled_src')
    if bad_re is None or not isinstance(zh, str):
        return False
    if src:
        return bool(src_re and src_re.search(src) and bad_re.search(zh))
    return ('靠近' in zh or '连挂' in zh or '车钩' in zh) and bool(bad_re.search(zh))


def _op_circuit_breaker(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, zh = ctx.get('source', ''), ctx.get('zh', '')
    bad_re, src_re = rule.get('_compiled_bad'), rule.get('_compiled_src')
    if bad_re is None or not isinstance(zh, str):
        return False
    if src:
        return bool(src_re and src_re.search(src) and bad_re.search(zh))
    return ('断路器' in zh or '断电器' in zh) and bool(bad_re.search(zh))


def _op_direction_consistency(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, zh = ctx.get('source', ''), ctx.get('zh', '')
    if not src or not isinstance(zh, str):
        return False
    right_re, left_re = rule.get('_compiled_right'), rule.get('_compiled_left')
    if right_re and right_re.search(src) and '左' in zh and '右' not in zh:
        return True
    if left_re and left_re.search(src) and '右' in zh and '左' not in zh:
        return True
    return False


def _op_headcode_drift(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, zh = ctx.get('source', ''), ctx.get('zh', '')
    hc_re = rule.get('_compiled_headcode')
    if not src or not isinstance(zh, str) or hc_re is None:
        return False
    return any(hc not in zh and hc.replace('-', '/') not in zh for hc in hc_re.findall(src))


def _op_regex_match(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    max_len = int(rule.get('max_len') or 0)
    if max_len and len(src) > max_len:
        return False
    src_re = rule.get('_compiled_src')
    return bool(src_re and src_re.search(src))


def _op_short_direction_check(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    if len(src) > int(rule.get('max_len') or 45):
        return False
    strip_re = rule.get('_compiled_strip')
    cleaned = strip_re.sub(' ', src) if strip_re else src
    src_re = rule.get('_compiled_src')
    return bool(src_re and src_re.search(cleaned))


def _op_unknown_acronym_or_paren(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src = ctx.get('source', '')
    if len(src) > int(rule.get('max_len') or 80):
        return False
    harmless = rule.get('_compiled_harmless')
    cleaned = harmless.sub(' ', src) if harmless else src
    if re.search(r'\([^)]{2,24}\)', cleaned):
        return True
    safe_acronyms: set[str] = ctx.get('safe_acronyms', set())
    extra_safe_codes = {str(x).upper() for x in (ctx.get('extra_safe_no_han_codes') or ())}
    return any(tok not in safe_acronyms and tok not in extra_safe_codes for tok in re.findall(r'\b[A-Z]{2,5}\b', cleaned))


def _op_glossary_violation(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    engine: RulesEngine | None = ctx.get('engine')
    if engine is None:
        return False
    return bool(engine.find_glossary_violations(ctx.get('source', ''), ctx.get('zh', ''), ctx.get('terms')))


def _op_bare_foreign_word(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    return bool(find_bare_foreign_words(ctx.get('source', ''), ctx.get('zh', '')))


def _op_station_drift(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    return bool(ctx.get('station_drift'))


def _op_audit_force_mandatory(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    return bool(ctx.get('is_audit_force'))


def _op_low_confidence_station(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    return bool(ctx.get('low_confidence_station'))


def _op_ambiguous_short_control(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    if ctx.get('has_de_ref'):
        return False
    engine: RulesEngine | None = ctx.get('engine')
    stopwords = engine.prompt_stopwords if engine is not None else None
    return is_ambiguous_short_control(ctx.get('source', ''), stopwords)


def _op_legacy_sanitize(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    engine: RulesEngine | None = ctx.get('engine')
    old_zh, new_zh = ctx.get('old_zh', ''), ctx.get('new_zh', '')
    if not engine or not old_zh or not new_zh:
        return False
    return engine.normalize_post(old_zh, ctx.get('pak_name', ''), source=ctx.get('source', '')).strip() == new_zh.strip()


def _op_token_restore(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, old_zh, new_zh = ctx.get('source', ''), ctx.get('old_zh', ''), ctx.get('new_zh', '')
    src_tokens = TOKEN.findall(src)
    if not src_tokens or TOKEN.findall(old_zh) == src_tokens or TOKEN.findall(new_zh) != src_tokens:
        return False
    return re.sub(r'\s+', '', TOKEN.sub('', old_zh)) == re.sub(r'\s+', '', TOKEN.sub('', new_zh))


def _valid_term_targets(src: str, old_zh: str, new_zh: str, row_terms: dict[str, str] | None) -> list[tuple[str, str]]:
    if not row_terms:
        return []
    matched = {sp.term: sp.zh for sp in match_term_spans(src, row_terms)}
    return [
        (k_t, re.sub(r'\s+', '', v_t))
        for k_t, v_t in matched.items()
        if k_t and v_t and v_t in new_zh and v_t not in old_zh
    ]


def _op_exact_term_replace(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    old_zh, new_zh = ctx.get('old_zh', ''), ctx.get('new_zh', '')
    old_cmp, new_cmp = re.sub(r'\s+', '', old_zh), re.sub(r'\s+', '', new_zh)
    if not old_cmp or old_cmp == new_cmp:
        return False
    for k_t, v_cmp in _valid_term_targets(ctx.get('source', ''), old_zh, new_zh, ctx.get('terms')):
        k_cmp = re.sub(r'\s+', '', k_t)
        if k_cmp and re.sub(re.escape(k_cmp), v_cmp, old_cmp, flags=re.I) == new_cmp:
            return True
    return False


def _op_exact_term_span_fix(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    old_zh, new_zh = ctx.get('old_zh', ''), ctx.get('new_zh', '')
    old_cmp, new_cmp = re.sub(r'\s+', '', old_zh), re.sub(r'\s+', '', new_zh)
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
        if (i2 - i1) > max_term_len + 4 or re.search(r'\d|[不未没勿禁止]', old_cmp[i1:i2]):
            return False
        if j1 == j2:
            if not any(s <= j1 <= e for s, e in covered):
                return False
        elif not any(s <= j1 and j2 <= e for s, e in covered):
            return False
    return True


def _op_hard_defect_repaired(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    engine: RulesEngine | None = ctx.get('engine')
    src, old_zh, new_zh = ctx.get('source', ''), ctx.get('old_zh', ''), ctx.get('new_zh', '')
    if not engine or not old_zh or not new_zh:
        return False
    old_bad = engine.check_p1(src, old_zh) or engine.hard_rejection_reasons(src, old_zh)
    if not old_bad:
        return False
    new_bad = engine.check_p1(src, new_zh) or engine.hard_rejection_reasons(src, new_zh)
    return not new_bad


def _op_polarity_flip(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, old_zh, new_zh = ctx.get('source', ''), ctx.get('old_zh', ''), ctx.get('new_zh', '')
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
    src, old_zh, new_zh = ctx.get('source', ''), ctx.get('old_zh', ''), ctx.get('new_zh', '')
    for _name, en_a, zh_a, en_b, zh_b in _POLARITY_PAIRS:
        if en_a.search(src) and en_b.search(src):
            ma_o, mb_o = zh_a.search(old_zh), zh_b.search(old_zh)
            ma_n, mb_n = zh_a.search(new_zh), zh_b.search(new_zh)
            if ma_o and mb_o and ma_n and mb_n and ((ma_o.start() < mb_o.start()) != (ma_n.start() < mb_n.start())):
                return True
    src_nums = _REVIEW_NUM_RE.findall(src)
    if len(src_nums) >= 2 and _REVIEW_NUM_RE.findall(old_zh) == src_nums and _REVIEW_NUM_RE.findall(new_zh) != src_nums:
        return True
    return False


def _op_negation_drop(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, old_zh, new_zh = ctx.get('source', ''), ctx.get('old_zh', ''), ctx.get('new_zh', '')
    src_has_neg = bool(_REVIEW_EN_NEG_RE.search(src))
    if src_has_neg and _REVIEW_ZH_NEG_RE.search(old_zh) and not _REVIEW_ZH_NEG_RE.search(new_zh):
        return True
    if not src_has_neg and not _REVIEW_EN_NEG_BROAD_RE.search(src) and not _REVIEW_ZH_PROHIBIT_RE.search(old_zh) and _REVIEW_ZH_PROHIBIT_RE.search(new_zh):
        return True
    return False


def _op_unit_regressed(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, old_zh, new_zh = ctx.get('source', ''), ctx.get('old_zh', ''), ctx.get('new_zh', '')
    for _name, en_u, zh_u, conflict in _UNIT_LOCKS:
        if en_u.search(src) and not conflict[0].search(src) and zh_u.search(old_zh) and not conflict[1].search(old_zh) and conflict[1].search(new_zh):
            return True
    return False


def _op_english_regression(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src, old_zh, new_zh = ctx.get('source', ''), ctx.get('old_zh', ''), ctx.get('new_zh', '')
    return bool(HAN.search(old_zh) and not HAN.search(new_zh) and (len(src.strip()) >= 6 or ' ' in src.strip()))


_SERVICE_PLACEHOLDER_RE = re.compile(r'^Service\s+\{(?:%|Service)\}$', re.I)
_DEFAULT_DE_BRAKE_RE = re.compile(r'\b(?:Bremsleistung|Bremsen|Bremse|Betriebsbrems\w*)\b', re.I)


def _match_approved_service_key(entries: Any, pak: str, slot: str, loc_key: str) -> bool:
    if not entries or not pak or not loc_key:
        return False
    pak_low = pak.removeprefix('TS2Prototype-WindowsNoEditor-').casefold()
    slot_low = slot.replace('\\', '/').casefold()
    for ent in entries:
        if not isinstance(ent, dict):
            continue
        e_pak = str(ent.get('pak') or '').strip().removeprefix('TS2Prototype-WindowsNoEditor-').casefold()
        if not e_pak or e_pak != pak_low:
            continue
        e_slot = str(ent.get('slot') or '').strip().replace('\\', '/').casefold()
        if e_slot and slot_low and e_slot not in slot_low and Path(e_slot).stem != Path(slot_low).stem:
            continue
        e_key = str(ent.get('loc_key') or ent.get('key') or '').strip()
        e_pref = str(ent.get('key_prefix') or '').strip()
        # Never match by package alone — require an explicit key or key_prefix.
        if e_key and loc_key == e_key:
            return True
        if e_pref and loc_key.startswith(e_pref):
            return True
    return False


def _op_service_brake_context(rule: dict[str, Any], ctx: dict[str, Any]) -> bool:
    src_pat = rule.get('_compiled_src')
    if src_pat is not None and not src_pat.search(ctx.get('source', '')):
        return False
    zh = ctx.get('zh', '')
    bad_pat = rule.get('_compiled_bad')
    if bad_pat is not None and bad_pat.search(zh):
        return True
    brake_bad = rule.get('_compiled_brake_bad')
    if brake_bad is not None and brake_bad.search(zh):
        eng: RulesEngine | None = ctx.get('engine')
        return bool(eng and eng.classify_service_context(ctx.get('source', ''), ctx.get('evidence')) in ('brake', 'conflict'))
    return False


OPERATOR_REGISTRY: dict[str, Callable[[dict[str, Any], dict[str, Any]], bool]] = {
    'token_invariant': _op_token_invariant,
    'regex_pair': _op_regex_pair,
    'service_brake_context': _op_service_brake_context,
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
    'ambiguous_short_control': _op_ambiguous_short_control,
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
    if r.get('brake_bad_zh_regex'):
        r['_compiled_brake_bad'] = re.compile(r['brake_bad_zh_regex'], compile_flags(r.get('brake_bad_zh_flags', '')))
    if r.get('de_brake_regex'):
        r['_compiled_de_brake'] = re.compile(r['de_brake_regex'], compile_flags(r.get('de_brake_flags', '')))
    if r.get('bad_zh_regex') and r.get('brake_bad_zh_regex'):
        comb_flags = compile_flags(r.get('bad_zh_flags', '')) | compile_flags(r.get('brake_bad_zh_flags', ''))
        r['_compiled_fast_bad'] = re.compile(f"(?:{r['bad_zh_regex']})|(?:{r['brake_bad_zh_regex']})", comb_flags)
    elif r.get('_compiled_bad') is not None:
        r['_compiled_fast_bad'] = r['_compiled_bad']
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
    """Single authoritative rules executor for the entire TSW7 localization pipeline."""

    def __init__(self, kb: KnowledgeBase):
        self.kb = kb
        self._p1_rules = [_compile_rule_entry(r) for r in (kb.rules.get('p1_blockers', {}).get('rules') or ()) if r.get('enabled', True)]
        self._hard_rules = [_compile_rule_entry(r) for r in (kb.rules.get('hard_reject', {}).get('rules') or ()) if r.get('enabled', True)]
        self._domain_bad_rules = [r for r in self._hard_rules if str(r.get('id', '')).startswith('domain_bad_')]
        self._domain_bad_by_id = {str(r.get('id', '')): r for r in self._domain_bad_rules}
        self._service_brake_rule = next(
            (r for r in self._domain_bad_rules if r.get('operator') == 'service_brake_context'),
            None,
        )
        self._policy_reject_rules = [r for r in self._hard_rules if str(r.get('id', '')).startswith('policy_reject_')]
        self._fixed_review_rules = [
            rule for rule in (*self._domain_bad_rules, *self._policy_reject_rules)
            if rule.get('action', 'block') == 'block'
            and {'translate_hard', 'extract_official'}.intersection(rule.get('stages') or ())
        ]
        self._selector_rules = [_compile_rule_entry(r) for r in (kb.rules.get('review_selectors', {}).get('rules') or ()) if r.get('enabled', True)]
        self._writeback_rules = [_compile_rule_entry(r) for r in (kb.rules.get('writeback_guard', {}).get('rules') or ()) if r.get('enabled', True)]

        sw = kb.get_stopwords()
        self.prompt_stopwords: set[str] = {str(x).lower() for x in (sw.get('prompt_term_stopwords') or ())}
        self.safe_acronyms: set[str] = {str(x).upper() for x in (sw.get('known_safe_acronyms') or ())}
        raw_extra = sw.get('extra_safe_no_han_codes')
        if isinstance(raw_extra, dict):
            extra_items = (raw_extra.get('codes') or ()) if raw_extra.get('enabled', True) else ()
        else:
            extra_items = raw_extra or ()
        self.extra_safe_no_han_codes: set[str] = {str(x).strip() for x in extra_items if str(x).strip()}
        self._extra_safe_no_han_norm: frozenset[str] = frozenset(
            _WS_HYPHEN_RE.sub('', k).casefold() for k in self.extra_safe_no_han_codes
        )

        pn = kb.get_post_normalize()
        self._global_exact: dict[str, str] = dict(pn.get('global_exact') or {})
        self._global_re, self._global_map = _compile_longest_match(pn.get('global_subs') or [])
        self._route_title_subs: list[tuple[str, str]] = [(str(a), str(b)) for a, b in (pn.get('route_title_subs') or ()) if len((a, b)) == 2]
        self._br204_exact: dict[str, str] = dict(pn.get('br204_exact') or {})
        self._br204_re, self._br204_map = _compile_longest_match(pn.get('br204_subs') or [])

        inf = kb.get_inherit_filters()
        self._inherit_parent_map: dict[str, str] = dict(inf.get('parent_map') or {})
        self._inherit_exclude: dict[str, re.Pattern[str]] = {
            parent: re.compile(spec['pattern'], compile_flags(spec.get('flags', '')))
            for parent, spec in (inf.get('exclude_regex') or {}).items()
            if isinstance(spec, dict) and spec.get('pattern')
        }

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

    def check_p1_tags(self, source: str, zh: str, *, stage: str = 'pack_gate') -> list[str]:
        return [_P1_RULE_TO_LEGACY_TAG.get(h.rule_id, h.rule_id) for h in self.check_p1(source, zh, stage=stage)]

    def classify_service_context(self, source: str, evidence: dict[str, Any] | None = None) -> str:
        """Classify Service {%}/{Service} strictly from explicit key or same-hash German evidence."""
        if not _SERVICE_PLACEHOLDER_RE.fullmatch((source or '').strip()):
            return 'not_applicable'
        if not evidence:
            return 'unknown'
        explicit = str(evidence.get('approved_service_context') or '').strip()
        if explicit in ('brake', 'train_service'):
            return explicit
        rule = self._service_brake_rule or {}
        pak = str(evidence.get('pak') or '').strip()
        slot = str(evidence.get('slot') or evidence.get('slot_stem') or '').strip()
        loc_key = str(evidence.get('loc_key') or '').strip()
        if _match_approved_service_key(rule.get('approved_train_service_keys'), pak, slot, loc_key):
            return 'train_service'
        if _match_approved_service_key(rule.get('approved_brake_keys'), pak, slot, loc_key):
            return 'brake'
        role = str(evidence.get('role') or '').strip()
        if role and role != 'cab_ui':
            return 'unknown'
        de_pat = rule.get('_compiled_de_brake') or _DEFAULT_DE_BRAKE_RE

        def _from_de(de_str: str) -> str:
            return 'brake' if de_str and de_pat.search(de_str) else 'unknown'

        key_de = evidence.get('key_de')
        if loc_key and isinstance(key_de, dict) and key_de:
            if loc_key in key_de:
                return _from_de(str(key_de[loc_key] or ''))
            pref_matches = [str(v or '') for k, v in key_de.items() if k.startswith(loc_key) or loc_key.startswith(k)]
            if len(pref_matches) == 1:
                return _from_de(pref_matches[0])
        if not loc_key and isinstance(key_de, dict) and key_de:
            classes = set()
            for k, d in key_de.items():
                if _match_approved_service_key(rule.get('approved_train_service_keys'), pak, slot, k):
                    classes.add('train_service')
                elif _match_approved_service_key(rule.get('approved_brake_keys'), pak, slot, k):
                    classes.add('brake')
                else:
                    classes.add(_from_de(str(d or '')))
            if classes == {'brake'}:
                return 'brake'
            if classes == {'train_service'}:
                return 'train_service'
            if len(classes) > 1:
                return 'conflict'
            return 'unknown'
        if evidence.get('ref_scope') != 'shared':
            return _from_de(str(evidence.get('de_ref') or ''))
        return 'unknown'

    def check_hard_reject(
        self,
        source: str,
        zh: str,
        *,
        stage: str = 'translate_hard',
        include_p1: bool = True,
        evidence: dict[str, Any] | None = None,
    ) -> list[RuleHit]:
        hits: list[RuleHit] = []
        if include_p1:
            hits.extend(self.check_p1(source, zh, stage=stage))
        ctx = {'source': source or '', 'zh': zh or '', 'engine': self, 'evidence': evidence}
        for rule in self._hard_rules:
            if stage not in (rule.get('stages') or ()):
                continue
            if self._eval_rule(rule, ctx):
                hits.append(RuleHit(rule['id'], rule.get('action', 'block'), rule.get('message', ''), stage))
        return hits

    def is_blocked_pair(self, source: str, zh: str) -> bool:
        """Check kb/rules/hard_reject.json policy_reject_* pairs against (source, zh)."""
        ctx = {'source': source or '', 'zh': zh or '', 'engine': self}
        return any(self._eval_rule(r, ctx) for r in self._policy_reject_rules)

    def check_fixed_text_domain_issues(
        self,
        source: str,
        zh: str,
        *,
        stage: str = 'extract_official',
        evidence: dict[str, Any] | None = None,
    ) -> list[RuleHit]:
        """Evaluate high-confidence domain_bad_* and policy_reject_* rules on fixed official/patch text."""
        hits: list[RuleHit] = []
        ctx = {'source': source or '', 'zh': zh or '', 'engine': self, 'evidence': evidence}
        for rule in (*self._domain_bad_rules, *self._policy_reject_rules):
            if stage not in (rule.get('stages') or ()):
                continue
            if self._eval_rule(rule, ctx):
                hits.append(RuleHit(rule['id'], rule.get('action', 'block'), rule.get('message', ''), stage))
        return hits

    def fixed_review_tags(self, source: str, zh: str, *, evidence: dict[str, Any] | None = None) -> list[str]:
        """Unreviewed bilingual rows must pass both retention and translation rules.

        Translation-only findings request review, not a permanent veto on a
        reviewed synonym. Old ZIP snapshots also pass through this path.
        """
        if not source or not zh:
            return []
        ctx = {'source': source.strip(), 'zh': zh.strip(), 'engine': self, 'evidence': evidence}
        tags = []
        for rule in self._fixed_review_rules:
            # Most pairs fail on the target. Avoid expensive source lookaheads
            # for the hundreds of thousands of retained bilingual entries.
            bad = rule.get('_compiled_fast_bad') or rule.get('_compiled_bad')
            if bad and not bad.search(ctx['zh']):
                continue
            if self._eval_rule(rule, ctx):
                if rule['id'] == 'domain_bad_100' and ctx['zh'].endswith('月'):
                    number = _ZH_MONTH_MAP.get(ctx['zh'][:-1])
                    months = 'JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split()
                    if number and months[int(number) - 1] == ctx['source'].upper():
                        continue
                tags.append(rule['id'])
        if (not HAN.search(zh) and source.strip() != zh.strip() and is_translatable(source)
                and re.fullmatch(r'[A-Za-z][A-Za-z0-9.-]*', zh.strip())
                and re.search(r'(?<!\w)' + re.escape(zh.strip()) + r'(?!\w)', source, re.I)
                and self.missing_han(source, zh)):
            tags.append('missing_han')
        if _class_number_mistranslated(source, zh):
            tags.append('class_xx_mistranslated')
        return tags

    def missing_han(self, source: str, target: str, terms: dict[str, str] | None = None) -> bool:
        """Only a whole-source equivalence may excuse a non-Han response."""
        if HAN.search(target) or not is_translatable(source):
            return False
        src, zh = source.strip(), target.strip()
        if not zh:
            return True
        exact = (terms or {}).get(src) == zh
        same = _WS_HYPHEN_RE.sub('', src).casefold() == _WS_HYPHEN_RE.sub('', zh).casefold()
        if _TEMP_TGT_RE.fullmatch(zh):
            return not self.is_valid_non_han_override(src, zh)
        if exact or same:
            if self.is_valid_non_han_override(src, zh):
                return False
        return (len(src) >= 6 or (not same and len(zh) < len(src))) and 'no_han' in self.audit_translation(src, zh)

    def is_valid_non_han_override(self, source: str, target: str) -> bool:
        """Allow curated non-HAN verbatim rail codes/brands/temperatures without triggering missing_han deadlock."""
        if not isinstance(target, str):
            return False
        t_s = target.strip()
        s_s = (source or '').strip()
        if not t_s or not is_valid_translation(source, target):
            return False
        if t_s.casefold() != s_s.casefold() and re.search(r'(?<!\w)' + re.escape(t_s) + r'(?!\w)', s_s, re.I):
            # A copied subterm is not evidence of a complete translation.
            return False
        if _TEMP_TGT_RE.fullmatch(t_s):
            s_temp = _TEMP_SRC_RE.fullmatch(s_s)
            t_temp = _TEMP_TGT_RE.fullmatch(t_s)
            return bool(s_temp and t_temp and s_temp.group(1) == t_temp.group(1))
        if t_s == s_s and not is_translatable(source):
            return True
        if not self.audit_translation(source, target):
            return True
        if t_s in _VERBATIM_RAIL_TOKENS or t_s.lower() in _ALLOW_PROSE_LATIN_LOWER:
            return True
        if t_s.isupper() and 2 <= len(t_s) <= 6 and t_s.isascii() and t_s.isalnum():
            return True
        if t_s == s_s and _VERBATIM_ROLLING_STOCK_RE.fullmatch(t_s):
            return True
        return False

    def translation_blockers(
        self,
        source: str,
        zh: str,
        terms: dict[str, str] | None = None,
        *,
        evidence: dict[str, Any] | None = None,
    ) -> list[str]:
        """Non-optional checks shared by generated text, TM reuse and release."""
        tags = self.fixed_review_tags(source, zh, evidence=evidence)
        tags.extend(self.hard_rejection_reasons(source, zh, evidence=evidence))
        if self.missing_han(source, zh, terms):
            tags.append('missing_han')
        return list(dict.fromkeys(tags))

    def hard_rejection_reasons(
        self,
        source: str,
        target: str,
        *,
        mode: str = 'general',
        evidence: dict[str, Any] | None = None,
    ) -> list[str]:
        if not is_valid_translation(source, target):
            return ['invalid_basic']
        reasons: list[str] = []
        ss, zs = source.strip(), target.strip()
        if '|' in ss and has_broken_ftext_icu(ss, zs):
            reasons.append('ftext_icu_broken')
        if has_model_artifact(zs):
            reasons.append('model_artifact')
        if (('|' in zs and '|' not in ss) or ("','" in zs and "','" not in ss) or (':' in zs and _PROMPT_LEAK_KEY_RE.search(zs))):
            reasons.append('model_artifact')
        if mode == 'station':
            if _STATION_AND_SRC_RE.search(ss) and not _STATION_CONJ_ZH_RE.search(zs):
                reasons.append('station_pair_dropped')
            if '和' in zs and not _STATION_AND_ANY_SRC_RE.search(ss) and not _STATION_HE_SAFE_RE.search(zs):
                reasons.append('station_pair_added')
            if _STATION_PART_NUM_RE.search(zs) or _STATION_LOWER3_RE.search(_STATION_PAREN_RE.sub('', zs)):
                reasons.append('inline_untranslated')
        bare = TOKEN.sub('', ss).strip()
        if zs == ss and is_translatable(ss):
            if mode == 'station':
                if _REAL_EN_WORD_RE.search(bare):
                    reasons.append('untranslated_station')
            elif len(_LOWER_EN_WORD_RE.findall(bare)) >= 3:
                reasons.append('untranslated_prose')
        if (zs.endswith('……') or zs.endswith('...')) and not (ss.endswith('...') or ss.endswith('…') or ss.endswith('. . .')):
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
            elif (_DANGLING_WEAK_RE.search(zs) and (ratio < 0.25 or (len(words) >= 6 and ss[-1] in '.!?'))
                  and not (ss.endswith((',', ';')) and zs.endswith(('，', '、', '；')))):
                reasons.append('truncated_dangling')
            elif zs.endswith(('型', '号')) and len(words) >= 6 and ss[-1] in '.!?' and ratio < 0.25:
                reasons.append('truncated_dangling')
        if '/' in ss and zs.endswith(('/', '／')) and _SLASH_ALPHA3_RE.search(ss) and 'truncated_dangling' not in reasons:
            reasons.append('truncated_dangling')
        if len(words) >= 6 and ss[-1] in '.!?' and not _ABBREV_END_RE.search(ss) and zs[-1] not in '。！？.!?…”’」』）)】]》"\'0123456789' and ratio < 0.20:
            reasons.append('truncated_no_term')
        is_bilingual_slash = (' / ' in ss and bool(_DIACRITIC_WORD_RE.search(ss.split(' / ', 1)[0]))) and len(zs) >= 4
        if len(ss) >= 50 and ratio < 0.13 and not is_bilingual_slash:
            reasons.append('truncated_short')
        if (' + ' in ss and len(ss) >= 25 and ratio < 0.25) or (zs.startswith('+') and not ss.startswith('+')):
            reasons.append('truncated_formation')
        src_nums = _extract_significant_src_numbers(ss)
        headcode = _HEADCODE_PREFIX_RE.match(ss)
        if headcode and (not _has_alnum_token(zs, headcode[1]) or (is_prefixed_non_service_title(ss) and _FOUR_ALPHA_RE.search(ss) and not HAN.search(zs))):
            reasons.append('headcode_changed')
        if src_nums and not src_nums.issubset(_extract_target_numbers(ss, zs)):
            reasons.append('number_dropped')
        zs_no_paren = _PAREN_GLOSS_RE.sub('', zs)
        m_inline = _INLINE_LOWER_EN_RE.search(zs_no_paren)
        if m_inline and m_inline.group(1) not in _INLINE_EN_ALLOWLIST:
            reasons.append('inline_untranslated')
        has_han_no_paren = bool(HAN.search(zs_no_paren))
        if has_han_no_paren:
            if any(word not in _DIACRITIC_ALLOWLIST and (word not in _RAIL_DIACRITIC_IDENTIFIERS or not _has_word_token(ss, word)) for word in (m.group(0) for m in _DIACRITIC_WORD_RE.finditer(zs_no_paren))):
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
        # Declarative domain_bad_* rules sourced exclusively from kb/rules/hard_reject.json
        ctx = {'source': ss, 'zh': zs, 'engine': self, 'evidence': evidence}
        for rule in self._domain_bad_rules:
            if self._eval_rule(rule, ctx):
                reasons.append('domain_mistranslation')
                break
        if _class_number_mistranslated(ss, zs):
            reasons.append('class_xx_mistranslated')
        if check_sentence_drop(ss, zs, max_ratio=0.22):
            reasons.append('sentence_dropped')
        return reasons

    def is_acceptable_translation(
        self,
        source: str,
        target: str,
        *,
        mode: str = 'general',
        evidence: dict[str, Any] | None = None,
    ) -> bool:
        return not self.hard_rejection_reasons(source, target, mode=mode, evidence=evidence)

    def describe_defects(
        self,
        source: str,
        target: str,
        reasons: list[str] | None = None,
        *,
        evidence: dict[str, Any] | None = None,
    ) -> str:
        tags = reasons if reasons is not None else self.hard_rejection_reasons(source, target, evidence=evidence)
        parts: list[str] = []
        ctx = {'source': source or '', 'zh': target or '', 'engine': self, 'evidence': evidence}
        for tag in tags:
            if tag == 'bare_foreign_word':
                bad_toks = find_bare_foreign_words(source, target)[:6]
                parts.append(f'以下外文词在译文中裸留未译，请全部译为自然纯中文（不要附加英文括号）: {", ".join(bad_toks)}' if bad_toks else _REASON_HINTS[tag])
            elif tag == 'unsolicited_paren_gloss':
                bad_parens = find_unsolicited_paren_glosses(source, target)[:6]
                parts.append(f'原文不含括号，请删除冗余英文括号注释（{", ".join(bad_parens)}），直接输出自然纯中文' if bad_parens else _REASON_HINTS[tag])
            elif tag == 'domain_mistranslation':
                for rule in self._domain_bad_rules:
                    if self._eval_rule(rule, ctx):
                        parts.append(rule.get('message', ''))
            elif tag in self._domain_bad_by_id:
                parts.append(self._domain_bad_by_id[tag].get('message', tag))
            elif tag in _REASON_HINTS:
                parts.append(_REASON_HINTS[tag])
            else:
                parts.append(tag)
        return '；'.join(dict.fromkeys(p for p in parts if p))

    def audit_translation(
        self,
        source: str,
        target: str,
        *,
        hard_reasons: list[str] | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> list[str]:
        issues: list[str] = []
        if not isinstance(target, str) or not target.strip() or target.strip() == 'TBT':
            return ['untranslated']
        if _STEAM_CONTROL.search(source) and '牵引手柄' in target and not _THROTTLE_CONTROL.search(source):
            issues.append('check_regulator_not_throttle')
        if target.strip() == '转轨' and re.search(r'\bhead shunt\b', source, re.I):
            issues.append('check_head_shunt')
        t_stripped, s_stripped = target.strip(), source.strip()
        unchanged = t_stripped == s_stripped
        has_han = bool(HAN.search(t_stripped))
        verbatim_exempt = False
        if not has_han or unchanged:
            if unchanged and not is_translatable(source):
                verbatim_exempt = True
            else:
                temp = _TEMP_SRC_RE.fullmatch(s_stripped)
                temp_t = _TEMP_TGT_RE.fullmatch(t_stripped) if temp else None
                same_temp = bool(temp and temp_t and temp_t.group(1) == temp.group(1))
                ns_norm = _WS_HYPHEN_RE.sub('', s_stripped).casefold()
                nt_norm = _WS_HYPHEN_RE.sub('', t_stripped).casefold()
                same_rail = bool(
                    ns_norm
                    and ns_norm == nt_norm
                    and (
                        t_stripped in _VERBATIM_RAIL_TOKENS
                        or nt_norm in _VERBATIM_RAIL_TOKENS_NORM
                        or t_stripped in self.extra_safe_no_han_codes
                        or nt_norm in self._extra_safe_no_han_norm
                    )
                )
                curated_op_abbr = s_stripped.casefold() == 'gb railfreight' and t_stripped == 'GBRf'
                if same_temp or same_rail or curated_op_abbr:
                    verbatim_exempt = True
                elif unchanged:
                    toks = t_stripped.split()
                    verbatim_exempt = bool(
                        _UNIT_READING_RE.fullmatch(t_stripped)
                        or _COMP_READING_RE.fullmatch(t_stripped)
                        or is_verbatim_exempt_vehicle_code(source)
                        or RAIL_CODE_RE.fullmatch(t_stripped)
                        or _VERBATIM_ROLLING_STOCK_RE.fullmatch(t_stripped)
                        or t_stripped in _VERBATIM_RAIL_TOKENS
                        or all(tok in _VERBATIM_RAIL_TOKENS for tok in toks)
                        or (any(tok in _VERBATIM_RAIL_TOKENS for tok in toks) and all(tok in _VERBATIM_RAIL_TOKENS or _VERBATIM_NUM_TOK_RE.fullmatch(tok) for tok in toks))
                        or _WAGON_CODE_EXEMPT_RE.fullmatch(t_stripped)
                        or _SJ_CODE_RE.fullmatch(t_stripped)
                    )
        if unchanged and is_translatable(source) and not verbatim_exempt:
            issues.append('untranslated')
        if TOKEN.findall(source) != TOKEN.findall(target):
            issues.append('token_mismatch')
        loc = _NSLOCTEXT_RE.fullmatch(source) if source.startswith('NSLOCTEXT(') else None
        src_cmp = _normalize_number_text(_DECADE_OR_CURRENCY_RE.sub('', TOKEN.sub('', loc[1] if loc else source)))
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
                tgt_small = {int(n) for n in NUMBER.findall(tgt_cmp)} | {_ZH_DIGITS[ch] for ch in target if ch in _ZH_DIGITS}
                if not src_small.issubset(tgt_small):
                    issues.append('number_mismatch')
        if not has_han and not verbatim_exempt:
            issues.append('no_han')
        if has_model_artifact(target):
            issues.append('model_artifact')
        if (len(source) >= 40 and len(t_stripped) < 4) or len(t_stripped) > max(80, len(source) * 3) or _REPEAT_CHAR_RE.search(t_stripped):
            issues.append('length_anomaly')
        if len(source) >= 25 and not verbatim_exempt:
            non_space = [c for c in TOKEN.sub('', target) if not c.isspace()]
            if non_space and sum(c.isascii() and c.isalpha() for c in non_space) / len(non_space) > 0.65:
                issues.append('high_latin_ratio')
        hr = hard_reasons if hard_reasons is not None else self.hard_rejection_reasons(source, target, evidence=evidence)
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

    def find_glossary_violations(self, source: str, target: str, terms: dict[str, str] | None) -> list[str]:
        if not source or not target or not terms or not HAN.search(target):
            return []
        violations: list[str] = []
        matched_spans = match_term_spans(source, terms, self.prompt_stopwords)
        seen_pairs: set[tuple[str, str]] = set()
        for sp in matched_spans:
            en_s, zh_s = sp.term.strip(), sp.zh.strip()
            if (en_s, zh_s) in seen_pairs:
                continue
            seen_pairs.add((en_s, zh_s))
            if len(en_s) < 3 or len(zh_s) < 2 or not HAN.search(zh_s):
                continue
            if any(sep in zh_s for sep in ('/', '或', '、', '，')):
                continue
            zh_base = re.split(r'[（(]', zh_s, maxsplit=1)[0].strip()
            if len(zh_base) < 2 or not HAN.search(zh_base):
                continue
            zh_core = zh_base[:-1] if zh_base.endswith('站') and len(zh_base) >= 3 else zh_base
            if zh_core not in target:
                en_cf = en_s.casefold()
                if en_cf == 'throttle' and zh_s == '牵引手柄' and '牵引' in target:
                    if re.search(r'\b(?:increase|decrease|reduce|apply|cut|close|shut|advance|notch)\b[^.!?]{0,24}\bthrottle\b', source, re.I):
                        continue
                if en_cf == 'brake' and zh_s == '制动':
                    scrubbed = re.sub(r'\bBrake\s*\([^)]{2,24}\)|\bbrake\s+shoes?\b', '', source, flags=re.I)
                    if not re.search(r'(?<!\w)brake(?!\w)', scrubbed, re.I):
                        continue
                    svc = decompose_service(source)
                    if svc and any(re.search(r'(?<!\w)Brake(?!\w)', svc.get(k, '')) for k in ('origin', 'destination')):
                        continue
                violations.append(f'{en_s}->{zh_s}')
        return violations

    def is_high_risk_review_item(self, source: str) -> bool:
        s = (source or '').strip()
        if not s or decompose_service(s) is not None or decompose_location_track(s) is not None or is_boilerplate_drive_service_desc(s) or is_vehicle_card(s):
            return False
        if is_prefixed_non_service_title(s) or is_tutorial_or_scenario_title(s):
            return True
        ctx = {'source': s, 'zh': '', 'safe_acronyms': self.safe_acronyms, 'extra_safe_no_han_codes': self.extra_safe_no_han_codes, 'engine': self}
        for r in self._selector_rules:
            if r.get('id') in ('sel_high_risk_strict', 'sel_short_direction', 'sel_unknown_acronym_or_paren') and self._eval_rule(r, ctx):
                return True
        return False

    def review_regression_reasons(self, source: str, old_zh: str, new_zh: str, terms: dict[str, str] | None = None) -> list[str]:
        if not source or not old_zh or not new_zh:
            return []
        reasons: list[str] = []
        if '—' in old_zh and '—' not in new_zh and (len(source) <= 90 or decompose_service(source) is not None or decompose_location_track(source) is not None):
            reasons.append('connector_regressed')
        if terms and (set(self.find_glossary_violations(source, new_zh, terms)) - set(self.find_glossary_violations(source, old_zh, terms))):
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
        for pol_name, en_a, zh_a, en_b, zh_b in _POLARITY_PAIRS:
            has_a, has_b = bool(en_a.search(source)), bool(en_b.search(source))
            if has_a and not has_b:
                if zh_a.search(old_zh) and not zh_b.search(old_zh) and (zh_b.search(new_zh) or not zh_a.search(new_zh)):
                    reasons.append(f'polarity_flipped:{pol_name}')
                    break
            elif has_b and not has_a:
                if zh_b.search(old_zh) and not zh_a.search(old_zh) and (zh_a.search(new_zh) or not zh_b.search(new_zh)):
                    reasons.append(f'polarity_flipped:{pol_name}')
                    break
            elif has_a and has_b:
                ma_o, mb_o, ma_n, mb_n = zh_a.search(old_zh), zh_b.search(old_zh), zh_a.search(new_zh), zh_b.search(new_zh)
                if ma_o and mb_o and ma_n and mb_n and ((ma_o.start() < mb_o.start()) != (ma_n.start() < mb_n.start())):
                    reasons.append(f'polarity_order_swapped:{pol_name}')
                    break
        src_has_neg = bool(_REVIEW_EN_NEG_RE.search(source))
        if src_has_neg and _REVIEW_ZH_NEG_RE.search(old_zh) and not _REVIEW_ZH_NEG_RE.search(new_zh):
            reasons.append('negation_dropped')
        elif not src_has_neg and not _REVIEW_EN_NEG_BROAD_RE.search(source) and not _REVIEW_ZH_PROHIBIT_RE.search(old_zh) and _REVIEW_ZH_PROHIBIT_RE.search(new_zh):
            reasons.append('negation_hallucinated')
        src_nums = _REVIEW_NUM_RE.findall(source)
        if src_nums:
            old_nums, new_nums = _REVIEW_NUM_RE.findall(old_zh), _REVIEW_NUM_RE.findall(new_zh)
            if sorted(old_nums) == sorted(src_nums) and sorted(new_nums) != sorted(src_nums):
                reasons.append('number_regressed')
            elif len(src_nums) >= 2 and old_nums == src_nums and new_nums != src_nums:
                reasons.append('number_order_regressed')
        for unit_name, en_u, zh_u, conflict_u in _UNIT_LOCKS:
            if en_u.search(source) and not conflict_u[0].search(source) and zh_u.search(old_zh) and not conflict_u[1].search(old_zh) and conflict_u[1].search(new_zh):
                reasons.append(f'unit_regressed:{unit_name}')
                break
        return reasons

    def detect_suspicious_review_changes(self, changes: list[dict]) -> list[dict]:
        """Stage-A deterministic screener routing risky review edits to the independent arbiter."""
        if not changes:
            return []
        pak_term_variants: dict[tuple[str, str], set[str]] = {}
        for row in changes:
            ctx, src, new_zh = str(row.get('ctx') or ''), str(row.get('source') or ''), str(row.get('new_zh') or '')
            if not ctx or not src or not new_zh:
                continue
            for fam_name, fam_re, variants in _ARBITER_INTRA_PAK_FAMILIES:
                if not fam_re.search(src) or (fam_name == 'Release' and _DOOR_RELEASE_EXEMPT_RE.search(src)):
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
            reasons: list[str] = list(self.review_regression_reasons(src, old_zh, new_zh))
            if HAN.search(old_zh) and not HAN.search(new_zh) and 'english_regression' not in reasons:
                reasons.append('english_regression')
            elif HAN.search(old_zh) and len(_non_code_latin_words(new_zh)) > len(_non_code_latin_words(old_zh)):
                reasons.append('more_latin_introduced')
            if _SUSPICIOUS_REVIEW_NOTE_RE.search(note) and len(re.findall(r'[A-Za-z]{2,}', new_zh)) > len(re.findall(r'[A-Za-z]{2,}', old_zh)):
                reasons.append('suspicious_revert_note')
            if len(src) <= 45 and len(re.findall(r'[A-Za-z]{2,}', src)) <= 6 and HAN.search(old_zh) and HAN.search(new_zh):
                h_old, h_new = set(HAN.findall(old_zh)), set(HAN.findall(new_zh))
                if h_old and h_new and (len(h_old & h_new) / len(h_old | h_new)) < 0.20:
                    reasons.append('short_semantic_jump')
            if (
                (_PROPER_JUNCTION_RE.search(src) or re.search(r'\b[A-Z][a-z]+\s+Jn\.?\b', src))
                and not re.search(r'\bjunction\s+\d+\b', src, re.I)
                and ('道岔' in new_zh or (re.search(r'枢纽|接点|交汇|分界点|\bJunction\b', old_zh, re.I) and re.search(r'岔线|接线', new_zh)))
                and '枢纽' not in new_zh
            ):
                reasons.append('junction_downgraded')
            if not re.search(r'[（(]', old_zh) and re.search(r'[（(][^（）()]*[\u3400-\u9fff][^（）()]*[）)]', new_zh):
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

    def select_for_review(
        self,
        source: str,
        zh: str,
        *,
        terms: dict[str, str] | None = None,
        station_drift: bool = False,
        is_audit_force: bool = False,
        low_confidence_station: bool = False,
        has_de_ref: bool = False,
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
            'has_de_ref': has_de_ref,
            'engine': self,
        }
        for rule in self._selector_rules:
            if 'review_selector' in (rule.get('stages') or ()) and self._eval_rule(rule, ctx):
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
        evidence: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        if not isinstance(new_zh, str) or not new_zh.strip():
            return 'reject', 'empty_translation'
        if old_zh and old_zh.strip() == new_zh.strip():
            return 'allow_direct', 'no_change'
        blockers = self.translation_blockers(source, new_zh, row_terms, evidence=evidence)
        if blockers:
            return 'reject', '|'.join(blockers)
        ctx = {'source': source or '', 'old_zh': old_zh, 'new_zh': new_zh, 'terms': row_terms or {}, 'pak_name': pak_name, 'engine': self}
        for rule in self._writeback_rules:
            if rule.get('action') == 'stage_proposal' and self._eval_rule(rule, ctx):
                return 'stage_proposal', rule['id']
        for rule in self._writeback_rules:
            if rule.get('action') == 'allow_direct' and self._eval_rule(rule, ctx):
                return 'allow_direct', rule['id']
        return ('stage_proposal', 'semantic_rewrite_staged') if stage_semantic else ('allow_direct', 'semantic_rewrite_direct')

    def final_translation(self, source: str, text: str, pak_name: str, *, trace: list[str] | None = None) -> str:
        """The exact candidate shown to editors and emitted for a translated resource.

        Fixed official text and per-key decisions have separate release policies.
        Keep the raw candidate available to the caller for independent rejection checks.
        """
        value = restore_edge_tabs(source, text)
        # A domain substitution can expose punctuation to the next pass. Require
        # a stable result so a resume or pack cannot silently change a verdict.
        for _ in range(4):
            formatted = restore_line_endings(source, normalize_zh_punctuation(source, value))
            result = self.normalize_post(formatted, pak_name, source=source, trace=trace)
            if result == value:
                return result
            value = result
        raise ValueError(f'译文归一化未收敛，检查替换规则 {pak_name} / {source[:80]}')

    def normalize_post(self, text: str, pak_name: str = '', *, source: str | None = None,
                       trace: list[str] | None = None) -> str:
        if not isinstance(text, str) or not text:
            return text
        s = text.replace('\u00a0', ' ')
        stripped = s.strip()
        lead = s[:len(s) - len(s.lstrip())]
        trail = s[len(s.rstrip()):] if len(s) != len(s.rstrip()) else ''

        def apply_term(old: str, new: str) -> str:
            # Source-less legacy callers retain the old behavior. In production
            # an unavailable original is explicitly passed as an empty string.
            if source is not None:
                condition = _SEMANTIC_SUBS.get(old)
                if condition and (not condition.search(source.strip()) or
                                  ('节流阀' in old and _STEAM_CONTROL.search(source))):
                    if trace is not None:
                        trace.append('skipped:' + old)
                    return old
            if trace is not None and old != new:
                trace.append(old)
            return new

        if stripped in self._global_exact:
            return lead + apply_term(stripped, self._global_exact[stripped]) + trail
        if not HAN.search(s):
            return text
        m_notch = _GWRHST_NOTCH_RE.match(stripped)
        if m_notch:
            return f'{lead}{m_notch.group(1)}档位 {m_notch.group(2)}{trail}'
        if 'br204' in (pak_name or '').lower():
            if stripped in self._br204_exact:
                return lead + apply_term(stripped, self._br204_exact[stripped]) + trail
            if self._br204_re is not None:
                s = self._br204_re.sub(lambda m: apply_term(m[0], self._br204_map[m[0]]), s)
                stripped = s.strip()
        if stripped.startswith('入口 - '):
            s = f'{lead}地图边界 - {stripped[5:]}{trail}'
        if self._global_re is not None:
            s = self._global_re.sub(lambda m: apply_term(m[0], self._global_map[m[0]]), s)
        if len(stripped) <= 55 and '。' not in stripped and '，' not in stripped:
            for old, new in self._route_title_subs:
                if old in s:
                    s = s.replace(old, new)
        return _normalize_timetable_connectors(s)

    def sanitize_legacy_zh(self, text: str, pak_name: str = '') -> str:
        return self.normalize_post(text, pak_name)

    def filter_inherited_dict(self, parent_region: str, parent_dict: dict[str, str]) -> dict[str, str]:
        if not parent_dict:
            return {}
        excl = self._inherit_exclude.get(parent_region)
        return dict(parent_dict) if excl is None else {k: v for k, v in parent_dict.items() if not excl.search(k)}

    def inherit_parent_region(self, region: str) -> str | None:
        return self._inherit_parent_map.get(region)


_DEFAULT_ENGINE_CACHE: RulesEngine | None = None


def get_default_rules_engine() -> RulesEngine:
    global _DEFAULT_ENGINE_CACHE
    if _DEFAULT_ENGINE_CACHE is None:
        _DEFAULT_ENGINE_CACHE = RulesEngine(load_kb())
    return _DEFAULT_ENGINE_CACHE
