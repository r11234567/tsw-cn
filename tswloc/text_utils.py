"""Pure text utilities for TSW7 localization (single source of truth, zero rule tables).

Layer 1 (L1): depends only on Python stdlib.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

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

_PASSTHROUGH_STATIC_RE = re.compile(r'^Static(?:Text|\d+)[A-Za-z0-9_]*$')
_PASSTHROUGH_BERTH_RE = re.compile(r'^\d{1,3}[A-Z]?\r?\n[A-Z]{2,4}\d{3,5}$')
_PASSTHROUGH_MM_RE = re.compile(r'^\d{1,4}\s*MM$')
_PASSTHROUGH_ENGINE_RE = re.compile(
    r'^(?:MTU|GEC|GM|LIAZ|MAN|CAT|Voith|Perkins|Cummins|Deutz|Sulzer|Paxman)\s+[A-Z0-9][A-Z0-9./ -]{3,}$'
)
_PASSTHROUGH_TECH_CODE_RE = re.compile(r'^(?:MeS-[A-Z]\d+|DPTF-[A-Za-z0-9]+|UIC[- ]?NB[ÜU](?:-ep)?|DB-NBU-ep|UIC-ep|el/pn)$')
_PASSTHROUGH_WEATHERED_GAP_RE = re.compile(r'[A-Za-z]\s{2,}[a-z]{1,2}(?:\b|\s|$)')
_UE_INTERNAL_ID_RE = re.compile(r'^(?:NewEnumerator\d+|(?:BP|Default__|ST|Enum)_[A-Za-z0-9_]+)$')
_NAMED_PLACEHOLDER_RE = re.compile(r'^\{[A-Za-z_][A-Za-z0-9_]*\}$')
_NAMED_PH_RE = _NAMED_PLACEHOLDER_RE

_ABBREV_END_RE = re.compile(
    r'(?:[A-Z]\.|Hbf\.|Bf\.|Jn\.|St\.|No\.|Dr\.|Mr\.|Mrs\.|Stn\.|Rd\.|Ave\.|Inc\.|Ltd\.|Co\.|Ft\.|Mt\.|Dep\.|Arr\.|Plt\.|hl\.\s*n\.)$'
)
_UK_DOT_PREFIX_RE = re.compile(r'\d[A-Z]\d{2}\s*-\s*')
_UK_DOT_BODY_RE = re.compile(r"[A-Z][\w' &().-]+ to [A-Z][\w' &().-]+\.")
_PLACE_IMPERATIVE_LEAD_RE = re.compile(
    r'^(?:stop|proceed|wait|go|pull|head|arrive|depart|enter|exit|reverse|couple|uncouple|switch|change|load|unload|board)\b',
    re.I,
)
_TEA_DRINK_RE = re.compile(
    r'\b(?:AFTERNOON|CREAM|MORNING|HIGH|GREEN|BLACK|HERBAL|ENGLISH)\s+TEA\b|\bTEA\s+(?:TIME|ROOM|SHOP|PARTY)\b',
    re.I,
)
_REPEAT_CHAR_RE = re.compile(r'(.)\1{7,}')
_ARTIFACT_RE = re.compile(r'[⟦⟧]|```|\{"zh"|对不起|作为\s*AI|无法翻译|翻译如下|译文：', re.I)
_DECADE_OR_CURRENCY_RE = re.compile(r'\b(?:1[789]\d0s|20[012]0s)\b|[£$€]\s*\d+(?:\.\d+)?\s*[mMbBkK]\b')
_MULTI_NUM_RE = re.compile(r'(?<![A-Za-z0-9])\d{2,}(?![A-Za-z0-9])')
_THOUSANDS_RE = re.compile(r'(?<!\d)\d{1,3}(?:,\d{3})+(?!\d)')
_DECIMAL_TOKEN_RE = re.compile(r'(?<![A-Za-z0-9.])\d+\.\d+(?![A-Za-z0-9]|\.\d)')
_ZH_NUM_RUN_RE = re.compile(r'[零〇一二两三四五六七八九十百千万]+')
_ZH_DIGITS = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
_ZH_UNITS = {'十': 10, '百': 100, '千': 1000}
_KM_CHAINAGE_COMMA_RE = re.compile(r'(\bkm\s+\d+),(\d{1,3}\b)', re.I)
_MULT_NUM_RE = re.compile(r'(?<!\d)(\d+)\s*[x×](?![A-Za-z0-9])|(?<![A-Za-z0-9])[x×]\s*(\d+)(?!\d)', re.I)
_SRC_30_MIN_RE = re.compile(r'\b30\s*(?:min|mins|minute|minutes)\b', re.I)
_ZH_HALF_HOUR_RE = re.compile(r'半(?:个)?小时')
_STRUCTURAL_SINGLE_DIGIT_RE = re.compile(
    r'\b(?:Siding|Sidings|Platform|Plat(?:\s*#)?|Track|Road|Bay|Part|Line|Loop|Yard|Signal|Sig|Cab|Car|Coach|Class|Unit|Stage|Step|No\.?|kolej|Gleis|Bahnsteig|Nova|Mk|Type|Phase|Tier)(?:\s*#\s*|\s+)([1-9])\b|'
    r'(?<=\d)[/-]([0-9])\b',
    re.I,
)
_LOWER_EN_WORD_RE = re.compile(r'\b[a-z]{3,}\b')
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
_VEHICLE_STATUS_TAG_RE = re.compile(r'\[\s*(Empty|Loaded|Unloaded|AI|Light)\s*\]', re.I)
_TUTORIAL_OR_SCENARIO_TITLE_RE = re.compile(
    r'\b(?:introduction|walkaround|walk-around|training|tutorial|cold\s+start|scenario|module|overview)\b',
    re.I,
)
_PASSENGER_UNIT_RE = re.compile(
    r'\b(?:4024|4124|5022|150|158|165|166|170|171|313|314|323|345|350|375|377|378|385|387|390|395|465|700|710|801|802|805|807|Coach(?:es)?|EMU|DMU|Cityjet|CityShuttle)\b',
    re.I,
)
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
_PAREN_GLOSS_RE = re.compile(r'[（(][^()（）]{1,64}[）)]|\[[^\[\]]{1,48}\]|〔[^〔〕]{1,48}〕')
_LATIN_TOKEN_RE = re.compile(r'(?<![A-Za-z0-9])[A-Za-zÀ-ÖØ-öø-ÿĀ-ž]{2,}(?:-[A-Za-zÀ-ÖØ-öø-ÿĀ-ž]{1,})*(?![A-Za-z0-9])')
_UNSOLICITED_LATIN_PAREN_RE = re.compile(r'[（(]\s*([A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ0-9\s\'’.,&/-]{2,48})\s*[）)]')
_SHORT_UPPER_TECH_RE = re.compile(r'^[A-Z0-9/-]{2,5}$')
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
_STATION_FACILITY_HINT_RE = re.compile(
    r'\b(?:reversing\s+siding|siding|sidings|loop|portal|turnback|stabling|headshunt|wash\s+plant|fuelling\s+point|depot|yard)\b',
    re.I,
)
_STATION_ALLOWED_LATIN_RE = re.compile(r'\b(?:Hbf|Bf|ICE|RER|TGV|DB|BR|JR|UK|US|S-Bahn|U-Bahn|P\d+|Pl\.?\s*\d+)\b', re.I)
_MULTI_SENT_PUNCT_RE = re.compile(r'[.!?]+')


def text_sha16(source: str) -> str:
    return hashlib.sha256(source.encode('utf-8')).hexdigest()[:16]


def fold_diacritics(text: str) -> str:
    if not text:
        return ''
    return ''.join(ch for ch in unicodedata.normalize('NFD', text) if unicodedata.category(ch) != 'Mn')


def is_passthrough_code(source: str) -> bool:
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


def is_translatable(source: str, is_mod: bool = False) -> bool:
    if not source or len(source) > 3000:
        return False
    if _UE_INTERNAL_ID_RE.fullmatch(source.strip()):
        return False
    if is_mod and MOD_ID.search(source):
        return False
    if is_passthrough_code(source):
        return False
    bare = TOKEN.sub('', source).strip()
    if not bare or len(bare) <= 1 or HAN.search(bare) or not any(ch.isalpha() for ch in bare):
        return False
    if NOISE.fullmatch(bare):
        return False
    return True


def _normalize_token_seq(text: str) -> tuple[list[str], list[str]]:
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


def restore_edge_tabs(source: str, target: str) -> str:
    """Restore only outer tab delimiters. Never synthesize missing interior tokens."""
    if not source or not target or '\t' not in source:
        return target
    left = re.match(r'[ \t]*', source).group()
    right = re.search(r'[ \t]*$', source).group()
    if '\t' in left:
        target = left + target.lstrip(' \t')
    if '\t' in right:
        target = target.rstrip(' \t') + right
    return target


def restore_line_endings(source: str, target: str) -> str:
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


def _is_valid_place_atom(text: str, *, max_len: int = 60) -> bool:
    s = (text or '').strip()
    if not (2 <= len(s) <= max_len) or not any(c.isalpha() for c in s):
        return False
    if TOKEN.search(s) or _SENTENCE_WORD_RE.search(s) or _PLACE_IMPERATIVE_LEAD_RE.match(s):
        return False
    if any(ch in s for ch in (';', '?', '!')):
        return False
    if s.endswith((',', ':')) or (s.endswith('.') and not _ABBREV_END_RE.search(s)):
        return False
    if s.count('(') != s.count(')') or s.count('[') != s.count(']'):
        return False
    return True


def decompose_service(source: str) -> dict | None:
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
    if (
        _UK_DOT_PREFIX_RE.fullmatch(prefix)
        and _UK_DOT_BODY_RE.fullmatch(body)
        and not _ABBREV_END_RE.search(body)
    ):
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
            suffix_zh = f'（{_WORD_ZH[word]}）' if m_word.group('close') else f' - {_WORD_ZH[word]}'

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


def assemble_service(source: str, parts: dict, origin_zh: str, dest_zh: str) -> str | None:
    if not origin_zh or not dest_zh:
        return None
    result = f"{parts.get('lead_ws', '')}{parts['prefix']}{origin_zh.strip()}—{dest_zh.strip()}{parts['suffix_zh']}{parts.get('trail_ws', '')}"
    return result if is_valid_translation(source, result) else None


def _iter_ftext_icu_blocks(text: str) -> list[tuple[int, int, str, str, bool]]:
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
        branches.append((km.group(1), seg[km.end():]) if km else ('', seg))
    return branches


def _split_ftext_icu_branch_spans(body: str) -> list[tuple[str, str]]:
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
        lead_comma = ',' if seg.startswith(',') else ''
        rem = seg[1:] if lead_comma else seg
        km = _FTEXT_ICU_BRANCH_KEY_RE.match(rem)
        spans.append((lead_comma + rem[:km.end()], rem[km.end():]) if km else (lead_comma, rem))
        start = end_idx
    return spans


def _strip_ftext_icu_syntax(text: str) -> str:
    blocks = _iter_ftext_icu_blocks(text)
    if not blocks:
        return text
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
    src_blocks = _iter_ftext_icu_blocks(source or '')
    if not src_blocks:
        return False
    tgt_blocks = _iter_ftext_icu_blocks(target or '')
    if len(src_blocks) != len(tgt_blocks):
        return True
    for (_ss, _se, sh, sb, s_closed), (_ts, _te, th, tb, t_closed) in zip(src_blocks, tgt_blocks):
        if (s_closed and not t_closed) or sh != th:
            return True
        s_keys = [k for k, _ in _split_ftext_icu_branches(sb)]
        t_keys = [k for k, _ in _split_ftext_icu_branches(tb)]
        if not t_keys or any(not k for k in t_keys) or s_keys != t_keys:
            return True
    return False


def mask_protected(source: str, *, include_rail_codes: bool = True) -> tuple[str, list[tuple[str, str]]]:
    saved: list[tuple[str, str]] = []
    pat = MASK_TOKEN_RE if include_rail_codes else TOKEN

    def _emit(tok: str) -> str:
        marker = f'⟦T{len(saved)}⟧'
        saved.append((marker, tok))
        return marker

    def _sub(match: re.Match[str]) -> str:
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


def unmask_protected(target: str, saved: list[tuple[str, str]]) -> str | None:
    if not isinstance(target, str):
        return None
    cleaned = target.strip(' ')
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


def make_template(source: str, reference: str = '', terms: dict | None = None) -> dict | None:
    if MARKER.search(source) or (reference and MARKER.search(reference)):
        return None
    literals: list[str] = []
    fixed: list[tuple[int, str]] = []
    var_markers: dict[str, str] = {}
    has_var = False

    def _sub(match: re.Match[str]) -> str:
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
    ref_pattern = TEMPLATE_TOKEN.sub(lambda m: var_markers.get(m.group(), m.group()), reference) if reference else ''
    terms = terms or {}
    identity = json.dumps([pattern, fixed, ref_pattern, terms], sort_keys=True, ensure_ascii=False)
    return {
        'key': hashlib.sha256(identity.encode('utf-8')).hexdigest()[:24],
        'src': pattern,
        'ref': ref_pattern,
        'terms': terms,
        'literals': literals,
    }


def restore_template(
    source: str,
    literals: list[str],
    target_pattern: str,
    *,
    validator: Callable[[str, str], bool] | None = None,
) -> str | None:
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
    if validator is not None and not validator(source, restored):
        return None
    return restored


def _normalize_decimal(num_str: str) -> str:
    if '.' not in num_str:
        return str(int(num_str)) if num_str.isdigit() else num_str
    int_part, frac_part = num_str.split('.', 1)
    frac_clean = frac_part.rstrip('0')
    int_clean = str(int(int_part)) if int_part.isdigit() else int_part
    return f'{int_clean}.{frac_clean}' if frac_clean else int_clean


def _normalize_number_text(text: str) -> str:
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
        nums.add(str(int(m.group(1) or m.group(2))))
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
    if not source or '\n' in source or '\r' in source:
        return False
    s = source.strip()
    if not s or len(s) > 48 or s.endswith(('.', '!', '?')):
        return False
    if not _VEH_OR_FORM_RE.search(s):
        return False
    return len(_LOWER_EN_WORD_RE.findall(TOKEN.sub('', s))) < 3


def normalize_service_emdash(source: str, target: str) -> str:
    if not source or not target or '—' not in target:
        return target
    if len(source) <= 120 or decompose_service(source) is not None or decompose_location_track(source) is not None:
        return re.sub(r'[ \t\u00a0]+—[ \t\u00a0]+', '—', target)
    return target


def normalize_zh_punctuation(source: str, target: str) -> str:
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
            s = _ZH_BRACKET_NORM_RE.sub(lambda m: f'[{(m.group(1) or m.group(2) or m.group(3)).strip()}]', s)
        s = normalize_service_emdash(source, s)
    restored = unmask_protected(s, saved)
    if not restored:
        return target
    result = restore_line_endings(source, f'{lead_ws}{restored}{trail_ws}') if isinstance(source, str) else f'{lead_ws}{restored}{trail_ws}'
    if isinstance(source, str) and source and not is_valid_translation(source, result):
        return target
    return result


def is_tutorial_or_scenario_title(source: str) -> bool:
    s = (source or '').strip()
    if not s or '\n' in s or '\r' in s or len(s) > 80 or s.endswith(('.', '!', '?')):
        return False
    if ' + ' in s or _VEHICLE_STATUS_TAG_RE.search(s):
        return False
    return bool(_TUTORIAL_OR_SCENARIO_TITLE_RE.search(s))


def is_vehicle_card(source: str) -> bool:
    s = (source or '').strip()
    if not s or '\n' in s or '\r' in s or len(s) > 140 or is_tutorial_or_scenario_title(s):
        return False
    return bool(_VEH_OR_FORM_RE.search(s) or _VEHICLE_STATUS_TAG_RE.search(s))


def is_passenger_vehicle_card(source: str) -> bool:
    s = (source or '').strip()
    return bool(s and len(s) <= 140 and _PASSENGER_UNIT_RE.search(s))


def find_bare_foreign_words(source: str, target: str) -> list[str]:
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


def find_unsolicited_paren_glosses(source: str, target: str) -> list[str]:
    if not target or not HAN.search(target) or '(' in source or '（' in source or _VEH_OR_FORM_RE.search(source.strip()):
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


def check_sentence_drop(source: str, target: str, *, max_ratio: float = 0.28) -> bool:
    if not source or not target:
        return False
    ss, zs = source.strip(), target.strip()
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
    compiled: list[tuple[re.Pattern, re.Pattern | None, str, str, str]] = []
    for en, zh in canonical_stations.items():
        en_s, zh_s = en.strip(), zh.strip()
        en_fold = fold_diacritics(en_s)
        if len(en_s) < 5 or len(zh_s) < 2 or not _CANON_STATION_NAME_RE.fullmatch(en_fold) or not HAN.search(zh_s):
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
        hints = [
            f'{en_s} 建议统一为“{zh_s}”'
            for pat, fold_pat, en_s, zh_s, zh_core in compiled
            if (pat.search(src) or (fold_pat is not None and fold_pat.search(src_fold)))
            and zh_core not in zh
            and en_s not in zh
        ]
        if hints:
            issues[sid] = hints[:5]
    return issues


def assess_station_confidence(
    en: str,
    zh: str,
    *,
    verified_by_wiki: bool = False,
    in_locked_dict: bool = False,
    wiki_checked: bool = False,
) -> tuple[str, list[str]]:
    if in_locked_dict:
        return 'high', []
    en_s, zh_s = (en or '').strip(), (zh or '').strip()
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
    if re.search(r'[A-Za-z]{2,}', _STATION_ALLOWED_LATIN_RE.sub('', zh_s)):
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


def is_boilerplate_drive_service_desc(source: str) -> bool:
    if not source or '\n' in source or '\r' in source:
        return False
    s = _BOILERPLATE_TAIL_STOP_RE.sub('', source.strip())
    if not _BOILERPLATE_DRIVE_RE.match(s):
        return False
    stripped = _ABBREV_DOT_RE.sub('', s).rstrip('.!?')
    return not _MULTI_SENT_PUNCT_RE.search(stripped)


def is_prefixed_non_service_title(source: str) -> bool:
    if not source or '\n' in source or '\r' in source or len(source) > 140:
        return False
    s = source.strip()
    if not _PREFIX_RE.match(s) or decompose_service(source) is not None:
        return False
    if _TO_WORD_RE.search(s) or _SHUNT_TITLE_RE.search(s):
        return False
    return True


def is_natural_prose_for_review(source: str, min_chars: int = 55, min_words: int = 8) -> bool:
    s = (source or '').strip()
    return len(s) >= min_chars and len(_PROSE_WORD_RE.findall(s)) >= min_words and decompose_service(source) is None


_PORTAL_RE = re.compile(r'^Portal\s*-\s*(From|To)\s+(.+)$', re.I)
_TRACK_PAIR_RE = re.compile(r'^(.+?)\s+kolej\s+([0-9]+[A-Za-z]?)\s*(?:-|—|–)\s*(.+?)\s+kolej\s+([0-9]+[A-Za-z]?)$', re.I)
_TRACK_BARE_RE = re.compile(r'^(kolej|Platform|Siding|Track|Plat(?:\s*#)?)(?:\s+|(?<=#))([0-9]+[A-Za-z]?)$', re.I)
_TRACK_PLACE_RE = re.compile(r'^(.+?)\s+(kolej|Platform|Siding|Track|Plat(?:\s*#)?)(?:\s+|(?<=#))([0-9]+[A-Za-z]?)$', re.I)
_TRACK_TYPE_ZH = {'kolej': '道', 'platform': '号站台', 'plat': '号站台', 'siding': '号存车线', 'track': '号股道'}


def decompose_location_track(source: str) -> dict | None:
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
        p1, p2 = place_map.get(parts['places'][0]), place_map.get(parts['places'][1])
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
    'empty': '[空载]', 'loaded': '[满载]', 'unloaded': '[空载]', 'wood': '[木材]', 'coal': '[煤炭]',
    'aggregates': '[骨料]', 'clean ballast': '[净道砟]', 'dirty ballast': '[废道砟]', 'sleepers': '[轨枕]',
    'down loaded': '[下行满载]', 'up loaded': '[上行满载]', 'down empty': '[下行空载]', 'up empty': '[上行空载]',
    'nuclear': '[核燃料]', 'military': '[军用]', 'ai': '[AI]', 'expert': '[专家版]', 'light': '[单机]',
}
_FORMATION_DETECT_RE = re.compile(r'\s\+\s|\b\d+\s*[x×]\b|\b[x×]\s*\d+\b', re.I)
_FORMATION_PRE_RE = re.compile(r'^(\d+)\s*[x×]\s+(.+)$', re.I)
_FORMATION_POST_RE = re.compile(r'^(.+?)\s+[x×]\s*(\d+)$', re.I)
_FORMATION_SUFFIX_UNIT_RE = re.compile(r'^(.*?)\s+(wagons?|coaches?|cars?)$', re.I)
_CLASS_VARIANT_RE = re.compile(r'((?:[A-Z]+ )?Class (\d{3}))(/\d+)?(?: (\d+) Cars?)?', re.I)


def try_compose_formation(source: str, term_lookup: dict[str, str]) -> str | None:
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
    low_lookup = {
        k.strip().lower(): v.strip()
        for k, v in (term_lookup or {}).items()
        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
    }
    for en, zh in (
        ('Sdgkkmss Taschenwagen', 'Sdgkkmss 袋式平车'),
        ('DB BR 101', 'DB BR 101'),
        ('MüNeX', 'MüNeX 客车'),
        ('Bpmmbdzf 286.3', 'Bpmmbdzf 286.3'),
        ('ÖBB 4024 CityShuttle', '奥铁 4024 型动车组 CityShuttle'),
        ('ÖBB 4024 CityShuttle Regiobahn/S-Bahn Steiermark', '奥铁 4024 型动车组 CityShuttle 区域列车/施蒂利亚州城市快铁'),
    ):
        low_lookup.setdefault(en.lower(), zh)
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
        unit_zh = low_lookup.get(seg.lower())
        variant = _CLASS_VARIANT_RE.fullmatch(seg) if is_pax and not unit_zh else None
        if variant:
            base, number, sub, cars = variant.groups()
            known = low_lookup.get(base.lower(), '')
            pattern = rf'(?<!\d){number}(?=\s*型)'
            cls_pattern = rf'(?<=\bClass\s){number}(?![0-9/])'
            if len(re.findall(pattern, known)) == 1:
                unit_zh = re.sub(pattern, number + (sub or ''), known)
                if cars:
                    unit_zh += f' {cars} 节编组'
            elif len(re.findall(cls_pattern, known, re.I)) == 1:
                unit_zh = re.sub(cls_pattern, number + (sub or ''), known, flags=re.I)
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
            unit = '节' if seg == 'MüNeX' else ('台' if ('机车' in unit_zh and not any(k in unit_zh for k in ('客车', '货车', '车厢', '动车组'))) else '辆')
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
_REGION_DE_RE = re.compile(r'(?:neckartal|nek_dbb|nurnberg|nuremberg|kassel|koln|aachen|spessart|almtal|austria|semmering|vorarlberg|frankfurt|munich|münchen|hamburg|bremen|stuttgart|leipzig|ruhr|oebb|öbb|eurofima|westbahn|taschenwagen|(?<![A-Za-z])dbb?(?![A-Za-z])|(?<![A-Za-z])br(?:23|101|110|111|112|114|140|143|145|146|155|182|185|187|193|194|204|218|363|401|403|406|411|412|422|423|425|442|612|628|642|766)(?![0-9])|(?<![A-Za-z])e94(?![0-9])|sbn|srm|vbrg|dresden)', re.I)
_REGION_UK_RE = re.compile(r'(?:wcml|ecml|gwml|lner|crewe|preston|manchester|birmingham|cross.?city|medway|faversham|paddington|thames|ecw|london|southeastern|great.?western|greater.?anglia|south.?yorkshire|severn.?valley|ukgb|branded.?fca|bcc_regional|newjourneys1972|airedale|wharfedale|gwr|tpe|tfw|emr|colas|freightliner|class[\s_-]*\d{2,3}|(?<![A-Za-z])cl-(?:aggregates|petroleum|intermodal|military|nuclear|vans)|(?<![A-Za-z])hst(?![A-Za-z]))', re.I)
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


def _normalize_pak_lookup_key(pak: str) -> str:
    s = str(pak or '').strip().lower()
    if s.startswith('ts2prototype-windowsnoeditor-'):
        s = s[len('ts2prototype-windowsnoeditor-'):]
    if s.endswith('.pak'):
        s = s[:-4]
    return s


def load_routes_countries_from_dict(routes: dict | None) -> dict[str, str]:
    if not isinstance(routes, dict):
        return {}
    out: dict[str, str] = {}
    countries = routes.get('countries')
    if isinstance(countries, dict):
        for k, v in countries.items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                vv = 'de_at' if v.strip().lower() in ('de', 'at', 'de_at') else v.strip().lower()
                if vv in _REGION_BADGE:
                    out[_normalize_pak_lookup_key(k)] = vv
    return out


def _load_routes_countries() -> dict[str, str]:
    global _ROUTES_COUNTRIES_CACHE
    if _ROUTES_COUNTRIES_CACHE is not None:
        return _ROUTES_COUNTRIES_CACHE
    out: dict[str, str] = {}
    try:
        p = Path(__file__).resolve().parent.parent / 'kb' / 'dictionaries' / 'routes.json'
        if p.is_file():
            out = load_routes_countries_from_dict(json.loads(p.read_text(encoding='utf-8')))
    except Exception:
        pass
    _ROUTES_COUNTRIES_CACHE = out
    return out


def infer_pak_region_context(
    paks: list[str],
    namespace: str = '',
    routes_countries: dict[str, str] | None = None,
) -> tuple[str, str, str]:
    routes_map = load_routes_countries_from_dict(routes_countries) if (isinstance(routes_countries, dict) and 'countries' in routes_countries) else (routes_countries if routes_countries is not None else _load_routes_countries())
    region = ''
    for pk in (paks or ()):
        hit = routes_map.get(_normalize_pak_lookup_key(pk))
        if hit:
            region = hit
            break
    joined = ' '.join(paks or ())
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
        for reg_code, code_re in _REGION_STAGE2_CODES:
            if code_re.search(joined):
                region = reg_code
                break
        else:
            region = 'global'
    ctx_domain = paks[0] if paks else region
    badge = _REGION_BADGE.get(region, 'GLOBAL')
    ns_s = (namespace or '').strip()
    ctx_label = f'{badge} | {ctx_domain} | {ns_s}' if (ns_s and ns_s.lower() not in ctx_domain.lower() and len(ns_s) <= 32) else f'{badge} | {ctx_domain}'
    return region, ctx_domain, ctx_label


_POLYSEMOUS_CTX_WORD_RE = re.compile(
    r'\b(?:tanks?|gas|ac|blind|switch(?:es)?|bar|shoes?|nv|cool|mode|plate|guard|stock|bell|horn|fan)\b',
    re.I,
)


def needs_context_isolated_tm(source: str) -> bool:
    s = (source or '').strip()
    return len(s) < 25 or (len(s) <= 45 and bool(_POLYSEMOUS_CTX_WORD_RE.search(s)))


def is_polysemous_ctx_term(source: str) -> bool:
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
    s = re.sub(r'\s+', ' ', (source or '').strip())
    s = _STEM_LEAD_VERB_RE.sub('', s)
    s = _STEM_TRAIL_STATE_RE.sub('', s)
    return s.strip(' .,:;-_()[]').lower() or (source or '').strip().lower()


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
_SAFETY_RESET_RE = re.compile(
    r'\b(?:penalty|emergency)\s+brak(?:e|ing)\b[^.!?]{0,60}[,;:.!]\s*'
    r'(?:please\s+)?(?:reset|acknowledge|release|wait|press)\b',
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
    if not isinstance(source, str):
        return 'general'
    s = source.strip()
    if not s:
        return 'general'
    slot_l, ns_l = (slot or '').lower(), (ns or '').lower()
    is_gameplay = '_gameplay' in slot_l or 'gameplay' in ns_l or 'scenario' in ns_l or 'tutorial' in ns_l
    if is_vehicle_card(s) or decompose_service(s) is not None or decompose_location_track(s) is not None or is_prefixed_non_service_title(s) or re.match(r'^Static[A-Z0-9]', s):
        return 'timetable'
    if _DIALOGUE_ROLE_RE.search(s) or (s.startswith(('"', '“')) and s.endswith(('"', '”'))):
        return 'dialogue'
    n_words = len(re.findall(r"[A-Za-z0-9']+", s))
    sent_ends = len(re.findall(r'[.!?](?:\s|$)', s))
    if n_words <= 65 and (_OBJECTIVE_VERB_RE.search(s) or _SAFETY_RESET_RE.search(s)):
        return 'objective'
    if is_gameplay and ('{' in s or '[button]' in s.lower() or _GAMEPLAY_INSTRUCT_RE.search(s)):
        return 'objective'
    if is_gameplay and n_words <= 24 and s.endswith(('.', '!')):
        return 'objective'
    if sent_ends >= 2 or n_words >= 20 or len(s) >= 120:
        return 'lore'
    if n_words <= 8 and not s.endswith(('.', '!', '?')) and (not is_gameplay or _CAB_UI_HINT_RE.search(s)):
        return 'cab_ui'
    if not is_gameplay and n_words <= 10 and _CAB_UI_HINT_RE.search(s):
        return 'cab_ui'
    return 'general'


_OP_SUFFIX_RE = re.compile(r'^(?P<base>.+?)\s+(?P<op>GBRf|Gbrf|DRS|Drs|EWS|Ews)$')
_OP_CANON = {'gbrf': 'GBRf', 'drs': 'DRS', 'ews': 'EWS'}


def strip_operator_suffix(place: str) -> tuple[str, str]:
    s = (place or '').strip()
    m = _OP_SUFFIX_RE.match(s)
    if not m or len(m.group('base').strip()) < 3:
        return s, ''
    return m.group('base').strip(), _OP_CANON[m.group('op').lower()]


_INTRA_ROUTE_TERM_FAMILIES: list[tuple[str, re.Pattern, tuple[str, ...]]] = [
    ('Reverser', re.compile(r'\breverser\b', re.I), ('换向手柄', '换向器', '反向器', '方向手柄')),
    ('Siding', re.compile(r'\bsidings?\b', re.I), ('侧线', '存车线', '岔线', '调车线')),
    ('Depot', re.compile(r'\bdepot\b', re.I), ('机务段', '车辆段', '车库', '动车所', '车厂')),
    ('Release', re.compile(r'\brelease\b', re.I), ('缓解', '释放', '松开', '解除')),
    ('Cab', re.compile(r'\bcab\b', re.I), ('驾驶室', '司机室')),
    ('Portal', re.compile(r'\bportal\b', re.I), ('入口', '地图边界', '传送门', '传送点', '门户')),
]
_DOOR_RELEASE_EXEMPT_RE = re.compile(
    r'\b(?:doors?|buttons?|pedals?|switch(?:es)?|keys?|horns?|triggers?|pzb)\s+release\b'
    r'|\brelease\b[^\n]{0,24}\b(?:doors?|buttons?|pedals?|switch(?:es)?|keys?|horns?|triggers?|pzb)\b',
    re.I,
)


def audit_intra_route_consistency(resolved_scoped: dict[tuple[str, str], str], strings: dict) -> list[dict]:
    by_pak: dict[str, list[tuple[str, str, str]]] = {}
    for (pak, sid), zh in resolved_scoped.items():
        rec = strings.get(sid)
        if rec and zh and HAN.search(zh):
            by_pak.setdefault(pak, []).append((sid, rec['s'], zh))
    conflicts: list[dict] = []
    for pak, items in sorted(by_pak.items()):
        for term_name, pat, variants in _INTRA_ROUTE_TERM_FAMILIES:
            counts: dict[str, int] = {}
            samples: dict[str, str] = {}
            for sid, src, zh in items:
                if not pat.search(src) or (term_name == 'Release' and _DOOR_RELEASE_EXEMPT_RE.search(src)):
                    continue
                for v in variants:
                    if v in zh:
                        counts[v] = counts.get(v, 0) + 1
                        samples.setdefault(v, sid)
                        break
            if len(counts) >= 2:
                conflicts.append({'pak': pak, 'topic': term_name, 'variants': counts, 'samples': samples})
        conn_counts: dict[str, int] = {}
        conn_samples: dict[str, str] = {}
        for sid, src, zh in items:
            if len(src) > 90 or (' - ' not in src and ' to ' not in src.lower()):
                continue
            style = 'spaced_emdash' if ' — ' in zh else ('compact_emdash' if '—' in zh else ('spaced_hyphen' if ' - ' in zh else ''))
            if style:
                conn_counts[style] = conn_counts.get(style, 0) + 1
                conn_samples.setdefault(style, sid)
        if len(conn_counts) >= 2:
            conflicts.append({'pak': pak, 'topic': 'service_connector', 'variants': conn_counts, 'samples': conn_samples})
    return conflicts


_CTRL_PROMPT_EN_RE = re.compile(
    r'\b(?i:press|push|hold|release|set|turn|flip|toggle)\s+(?:(?i:the)\s+)?([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){1,2})\b[^\n]{0,24}\b(?i:button|switch|lever|key|valve)\b',
)
_CTRL_ZH_STOP_RE = re.compile(r'请|按下|按住|按|松开|切换|打开|关闭|取消|按钮|开关|按键|手柄|键|的|将|至|到|。|，|\s+')


def check_table_term_consistency(slot: str, rows: list[tuple[str, str, str]]) -> list[dict]:
    warnings: list[dict] = []
    by_en: dict[str, dict[str, str]] = {}
    for key, src, zh in rows:
        s_en, s_zh = (src or '').strip(), (zh or '').strip()
        if len(s_en) >= 4 and s_zh and HAN.search(s_zh):
            by_en.setdefault(s_en, {})[s_zh] = key
    for s_en, zh_map in by_en.items():
        if len(zh_map) > 1:
            variants = sorted(zh_map.keys())
            warnings.append({'slot': slot, 'key': zh_map[variants[0]], 'issues': f'table_exact_en_split:{len(variants)}', 'source': s_en, 'zh': ' | '.join(variants[:3])})
    by_ctrl: dict[str, list[tuple[str, str, str, str]]] = {}
    for key, src, zh in rows:
        if not src or not zh or not HAN.search(zh):
            continue
        m = _CTRL_PROMPT_EN_RE.search(src)
        if not m:
            continue
        phrase = m.group(1).strip()
        pw = phrase.split()
        if len(pw) >= 3 and pw[-1].lower() in ('cancel', 'reset', 'release', 'on', 'off'):
            phrase = ' '.join(pw[:-1])
        core = _CTRL_ZH_STOP_RE.sub('', zh)
        if len(core) >= 2:
            by_ctrl.setdefault(phrase, []).append((key, src, zh, core))
    for phrase, items in by_ctrl.items():
        cores = sorted({it[3] for it in items})
        if len(cores) > 1 and any(cores[i] not in cores[j] and cores[j] not in cores[i] for i in range(len(cores)) for j in range(i + 1, len(cores))):
            sample_key, sample_src, sample_zh, _ = items[0]
            warnings.append({'slot': slot, 'key': sample_key, 'issues': f'table_term_split:{phrase}:{" vs ".join(cores[:3])}', 'source': sample_src, 'zh': sample_zh})
    return warnings


_AMBIGUOUS_SHORT_CONTROL_WORDS = frozenset({
    'normal', 'on', 'off', 'set', 'high', 'low', 'hold', 'fast', 'slow',
    'active', 'both', 'blind', 'forward', 'reverse', 'couple', 'released',
    'isolated', 'bright', 'junction', 'cabin', 'approach', 'proceed',
    'clearance', 'release', 'neutral', 'lap', 'open', 'close',
})
_AMBIGUOUS_WORD_RE = re.compile(r"[A-Za-z0-9'\-]+")
# Asset labels use underscores as separators, including after formation counts.
_WORD_BOUND_LEFT = r'(?<![0-9A-Za-zÀ-ÖØ-öø-ÿĀ-ž])'
_WORD_BOUND_RIGHT = r'(?![0-9A-Za-zÀ-ÖØ-öø-ÿĀ-ž])'
_THREE_LETTER_UPPER_RE = re.compile(r'^[A-Z]{3}$')


@dataclass(frozen=True)
class TermSpan:
    term: str
    zh: str
    start: int
    end: int
    tier: int = 1


SLOT_CONTEXT_VERSION = 1


def input_context_coverage(strings: dict) -> dict[str, int]:
    """Count source IDs, including slot-scoped neighbors in schema-2 snapshots."""
    slots = neighbors = 0
    for rec in strings.values():
        contexts = rec.get('slot_ctx') or {}
        if not isinstance(contexts, dict):
            contexts = {}
        slots += bool(contexts)
        neighbors += bool(rec.get('neighbors') or any(
            isinstance(c, dict) and c.get('neighbors') for c in contexts.values()))
    return {'slot_strings': slots, 'neighbor_strings': neighbors}


def is_ambiguous_short_control(source: str, stopwords: set[str] | None = None) -> bool:
    s = (source or '').strip()
    if not s or len(s) > 20 or '\n' in s or '\r' in s:
        return False
    words = _AMBIGUOUS_WORD_RE.findall(s)
    if not (1 <= len(words) <= 2):
        return False
    low = s.lower()
    if stopwords and low in stopwords:
        return True
    if low in _AMBIGUOUS_SHORT_CONTROL_WORDS:
        return True
    return len(words) == 1 and bool(is_polysemous_ctx_term(s))


def nearby_sources(source: str, pos: int, size: int, source_at: Callable[[int], str],
                   *, is_mod: bool = False) -> list[str]:
    """Weak evidence from at most two rows either side in the same source table."""
    result = []
    for index in range(max(0, pos - 2), min(size, pos + 3)):
        if index == pos:
            continue
        neighbor = str(source_at(index) or '').strip()
        if (neighbor and neighbor != source and len(neighbor) <= 40
                and neighbor not in result and is_translatable(neighbor, is_mod=is_mod)):
            result.append(neighbor)
    return result


def _build_term_pattern(term: str) -> re.Pattern[str]:
    esc = re.escape(term)
    if term.lower() == 'possession':
        poss_guard_left = (
            r'(?<!\bmy\s)(?<!\bhis\s)(?<!\bher\s)(?<!\bits\s)(?<!\bour\s)'
            r'(?<!\byour\s)(?<!\btheir\s)(?<!\btake\s)(?<!\btook\s)'
            r'(?<!\btaken\s)(?<!\btaking\s)(?<!\bpersonal\s)(?<!\bprivate\s)'
        )
        return re.compile(poss_guard_left + _WORD_BOUND_LEFT + esc + r's?' + _WORD_BOUND_RIGHT + r'(?!\s+of\b)', re.I)
    has_alpha = any(c.isalpha() for c in term)
    is_short_upper = 2 <= len(term) <= 5 and has_alpha and term.isupper()
    flags = 0 if is_short_upper else re.I
    if term.endswith('.'):
        right = _WORD_BOUND_RIGHT + r'(?!\s*\.[A-Za-z])'
    elif term[-1].isdigit():
        right = _WORD_BOUND_RIGHT + r'(?![/.\-]\d)'
    elif RAIL_CODE_RE.fullmatch(term) or _THREE_LETTER_UPPER_RE.fullmatch(term.split()[-1]):
        right = r'(?=(?:[x×]\d+)?' + _WORD_BOUND_RIGHT + ')'
    elif len(term) >= 4 and not term.isupper() and term[-1].isalpha():
        low = term.lower()
        if low.endswith(('sh', 'ch', 'x', 'z', 'ss')):
            right = r'(?:es)?' + _WORD_BOUND_RIGHT
        else:
            right = r's?' + _WORD_BOUND_RIGHT
    else:
        right = _WORD_BOUND_RIGHT
    return re.compile(_WORD_BOUND_LEFT + esc + right, flags)


def compile_term_matcher(
    term_entries: dict[str, str] | list[tuple[str, str, int]],
    stopwords: set[str] | None = None,
) -> list[tuple[re.Pattern[str], str, str, int]]:
    sw = {w.lower() for w in (stopwords or ())}
    if isinstance(term_entries, dict):
        raw_items = [(str(k).strip(), str(v).strip(), 1) for k, v in term_entries.items() if k and v]
    else:
        raw_items = [(str(k).strip(), str(v).strip(), int(t)) for k, v, t in term_entries if k and v]
    compiled: list[tuple[re.Pattern[str], str, str, int]] = []
    for term, zh, tier in raw_items:
        if len(term) < 3 or term.lower() in sw:
            continue
        compiled.append((_build_term_pattern(term), term, zh, tier))
    return compiled


def match_compiled_term_spans(
    source: str,
    compiled: list[tuple[re.Pattern[str], str, str, int]],
) -> list[TermSpan]:
    if not source or not compiled:
        return []
    candidates: list[TermSpan] = []
    for pat, term, zh, tier in compiled:
        for m in pat.finditer(source):
            candidates.append(TermSpan(term=term, zh=zh, start=m.start(), end=m.end(), tier=tier))
    if not candidates:
        return []
    candidates.sort(key=lambda sp: (-(sp.end - sp.start), -sp.tier, sp.start, -len(sp.term)))
    accepted: list[TermSpan] = []
    used: list[tuple[int, int]] = []
    for sp in candidates:
        if any(not (sp.end <= us or sp.start >= ue) for us, ue in used):
            continue
        accepted.append(sp)
        used.append((sp.start, sp.end))
    accepted.sort(key=lambda sp: (sp.start, -(sp.end - sp.start)))
    return accepted


def match_term_spans(
    source: str,
    term_entries: dict[str, str] | list[tuple[str, str, int]],
    stopwords: set[str] | None = None,
) -> list[TermSpan]:
    """Unified word-boundary, case-aware, longest-span non-overlapping term matcher."""
    if not source or not term_entries:
        return []
    return match_compiled_term_spans(source, compile_term_matcher(term_entries, stopwords=stopwords))


def safe_json_loads(text: str):
    s = (text or '').strip()
    if s.startswith('```'):
        s = re.sub(r'^```[a-zA-Z]*\s*|\s*```$', '', s)
    return json.loads(s)
