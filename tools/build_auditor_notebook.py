"""Build standalone Colab notebook for fast, full-auto official Chinese DLC auditing (V2).

V2 Upgrades:
- HF_HUB_DISABLE_XET=1 baked in to prevent Xet/CAS 429 rate-limit errors on Colab
- Smart CPU rule prescreening (placeholders, train/platform numbers, speed/HP units, known mechanical bad terms)
- Structural folding for timetable service titles, boilerplate service descriptions, and numbered labels
  (cuts ~117k raw unique rows down to ~15k-25k high-value semantic items while still CPU-checking 100% of rows)
- Ultra-compact JSON output ({"0":["K"],"1":["R","old","new","why"],"2":["X","why"]}) for 2.5-3.5 items/s on L4

Generates:
    output/TSW7-Colab-Official-Auditor.ipynb
"""

from __future__ import annotations

import json
from pathlib import Path
from textwrap import dedent

ROOT = Path(__file__).resolve().parents[1]
OUT_NB = ROOT / 'output' / 'TSW7-Colab-Official-Auditor.ipynb'


CELL_MD_HEADER = """
# TSW7 官中全自动逐条评审台 · Official-ZH Auditor V2 (极速去重 + 紧凑枚举)

本 Notebook 与主翻译工作台完全独立，直接读取 `audit_official_dlc.py` 导出的 **`TSW7-All-DLC-EN-DE-ZH.zip`**，通过 **长句全局去重 → 时刻表/编号模板折叠 + CPU 全量规则秒审 → GPU 极简紧凑 JSON 评审**，2–3 小时内将全库官中精确分为三类：
- **`keep`（合格保留）**：译文准确自然，无需改动
- **`batch_replace`（仅需批量替换）**：句子通顺，仅个别烂词/术语错误（附带精确 `find -> replace`）
- **`retranslate`（不合格需重翻）**：硬伤/漏翻/语序崩坏/语义错误（附带原因）

**备份与下载**：进度每 30 秒实时备份至 `MyDrive/TSW7-LocStudio/official_audit/`（断线续审），第 5 节完成后自动打包 **`TSW7-Official-Audit-Results-*.zip`** 备份到 Drive 并弹出浏览器直接下载。
"""


CELL_1_CONFIG = """
# ==============================================================================
# 1. 配置区（V2 极速版：默认已针对 L4 / A100 / G4 优化）
# ==============================================================================
INPUT_ZIP = 'TSW7-All-DLC-EN-DE-ZH.zip'  # 放在 MyDrive/TSW7-LocStudio/inputs/，找不到会自动弹出上传框
DRIVE_BASE_DIR = '/content/drive/MyDrive/TSW7-LocStudio'
AUDIT_RUN_TAG = 'official-audit-v2'      # 独立进度批次名，同名断线自动续审

# 模型选择：
#   'gemma4-31b'  (推荐主力：英/德/中三语铁路术语纠错最强；L4 用 IQ4_XS 16.4GB 开 6 路并发，T4 自动降级 gemma4-12b)
#   'qwen3.8-27b' (备选：L4 用 Q4_K_M 16.6GB 开 6 路并发，T4 自动降级 qwen3-14b)
#   'gemma4-12b'  (低显存/T4 极速档)
AUDIT_MODEL = 'gemma4-31b'
GPU_TIER = 'auto'           # 'auto' | 'G4' | 'A100' | 'L4' | 'T4'
PARALLEL_SLOTS = 6          # 并发槽位上限（显存不足自动逐级回退）
BATCH_ROWS = 20             # 紧凑格式下每批 20 条，显著降低请求开销
MAX_BATCH_CHARS = 3000      # 单批字符上限
HF_TOKEN = ''               # 可选：填写免费 HuggingFace Token 以彻底避免下载限流

# 提速折叠开关（强烈建议保持 True，可将 11.7 万条压到 ~2 万条真正有语义价值的句子）：
FOLD_TIMETABLES = True      # True: 时刻表标题 & 套话简介 100% 走 CPU 规则全检，同类模板每 DLC 仅抽样 2 条送 GPU
FOLD_NUMBERED = True        # True: Platform 1..44 / Track 1..20 等纯编号标签按模板折叠，每类只审 1 次

ONLY_PAKS = []              # 留空 = 评审全部 DLC；填列表如 ['LeftRhine', 'MSBBR204'] 可先小范围试跑
SKIP_NON_ZH_DLCS = True     # True: 跳过整包完全无官中的 DLC
RESUME = True               # True: 自动加载 Drive 备份的进度续审
SAVE_TO_DRIVE = True        # True: 实时备份进度和最终结果到 Google Drive
AUTO_DOWNLOAD_ZIP = True    # True: 第 5 节完成后自动触发浏览器下载结果 ZIP
"""


CELL_2_LOAD_AND_PRESCREEN = """
# ==============================================================================
# 2. 挂载 Drive、读取三语 ZIP、CPU 全量规则秒审 + 时刻表/编号智能折叠
# ==============================================================================
import atexit
import csv
import hashlib
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import requests

try:
    from tqdm.auto import tqdm
except ImportError:
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'tqdm'], check=True)
    from tqdm.auto import tqdm

try:
    from google.colab import drive, files
except ImportError:
    drive = files = None

IN_COLAB = files is not None and Path('/content').is_dir()
LOCAL_CACHE = Path('/content/tsw7-studio') if IN_COLAB else (Path.home() / '.cache' / 'tsw7-studio')
LOCAL_WORK = Path('/content/tsw7-official-audit') if IN_COLAB else (Path.cwd() / 'official_audit_work')
LOCAL_CACHE.mkdir(parents=True, exist_ok=True)
LOCAL_WORK.mkdir(parents=True, exist_ok=True)

DRIVE_AUDIT_DIR = None
if IN_COLAB and SAVE_TO_DRIVE:
    if not Path('/content/drive/MyDrive').is_dir():
        drive.mount('/content/drive')
    DRIVE_AUDIT_DIR = Path(DRIVE_BASE_DIR) / 'official_audit' / AUDIT_RUN_TAG
    DRIVE_AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    (Path(DRIVE_BASE_DIR) / 'inputs').mkdir(parents=True, exist_ok=True)

def _locate_input_zip() -> Path:
    candidates = []
    if Path(INPUT_ZIP).is_file():
        candidates.append(Path(INPUT_ZIP))
    if IN_COLAB and SAVE_TO_DRIVE:
        candidates.extend([
            Path(DRIVE_BASE_DIR) / 'inputs' / INPUT_ZIP,
            Path(DRIVE_BASE_DIR) / 'official_audit' / INPUT_ZIP,
            Path('/content') / INPUT_ZIP,
        ])
    else:
        candidates.extend([Path('output') / INPUT_ZIP, Path.cwd() / INPUT_ZIP])
    for p in candidates:
        if p.is_file():
            return p
    if IN_COLAB and files is not None:
        print(f'未在 Drive 找到 {INPUT_ZIP}，请直接选择本地 output/{INPUT_ZIP} 上传...')
        uploaded = files.upload()
        if not uploaded:
            raise FileNotFoundError('未上传输入 ZIP。')
        name = next(iter(uploaded))
        dst = LOCAL_WORK / name
        dst.write_bytes(uploaded[name])
        if SAVE_TO_DRIVE:
            drive_copy = Path(DRIVE_BASE_DIR) / 'inputs' / INPUT_ZIP
            shutil.copy2(dst, drive_copy)
            print(f'已自动备份输入 ZIP 到 Drive: {drive_copy}')
        return dst
    raise FileNotFoundError(f'找不到输入文件 {INPUT_ZIP}')

INPUT_ZIP_PATH = _locate_input_zip()
print(f'[输入包] {INPUT_ZIP_PATH} ({INPUT_ZIP_PATH.stat().st_size / (1024 * 1024):.2f} MB)')

_REGION_RULES = [
    ('de_at', re.compile(r'(?:^|_|-)(?:DB|DR|OBB|OEBB|SBB|BR\\d{3}|ICE|SFS|MSB|HRR|RRO|RSN|SKA|DRA|DCZ|HBK|KWG|LFR|NWB|SRM|VBG|FRF|MAB|NEK)|(?:bahn|rhein|ruhr|dresden|leipzig|munich|munchen|frankfurt|koln|koeln|aachen|salzburg|vorarlberg|semmering|nuremberg|wurzburg|kassel|bremen|oldenburg|hamburg|lubeck|mainz|koblenz|maintal|neckartal)', re.I)),
    ('ch', re.compile(r'(?:arosa|bernina|luzern|sursee|rhb|sbb|gotthard|swiss)', re.I)),
    ('cz', re.compile(r'(?:liberec|stara.?paka|cd_?\\d|cesk|praha|plzen)', re.I)),
    ('nl', re.compile(r'(?:zwolle|groningen|ns_|icm|sng|spoor|amsterdam|rotterdam)', re.I)),
    ('fr', re.compile(r'(?:lgv|tgv|sncf|marseille|avignon|paris|lyon)', re.I)),
    ('jp', re.compile(r'(?:tadami|shinkansen|kiha|aizu|wakamatsu|jr_?east)', re.I)),
    ('us', re.compile(r'(?:amtrak|acela|lirr|ny_|newyork|trenton|nec|boston|harlem|sandpatch|clinchfield|cajon|sherman|horseshoe|sanbernardino|antelope|metrolink|caltrain|peninsula|mbta|njt|csx|up_|bnsf|spg|bpe|sd40|es44|f40|mp36|m3|m7|m9)', re.I)),
    ('ca', re.compile(r'(?:oakville|cn_|canadian|toronto|vancouver)', re.I)),
    ('uk', re.compile(r'(?:gwr|ecml|wcml|lms|lner|br_?class|class_?\\d{2,3}|scot|london|paddington|reading|somerset|brighton|faversham|southeastern|midland|peakforest|preston|carlisle|blackpool|birmingham|crewe|manchester|goblin|suffragette|riviera|penzance|truro|medway|cathcart|glasgow|edinburgh|fife|glossop|bakerloo|isleofwight|teesside|bcc_regional|newjourneys1972|airedale|wharfedale|ntp|tvl|ecw|bml|seh|wsr|gwe|mth|flyingscotsman)', re.I)),
]

def infer_region(pak: str) -> str:
    for reg, pat in _REGION_RULES:
        if pat.search(pak):
            return reg
    return 'global'

# --- 100% 确定性 CPU 规则预审 ---
_TOKEN_RE = re.compile(r'\\{[A-Za-z0-9_]+\\}|%(?:\\d+\\$)?[sdif]|</?\\s*[A-Za-z][^<>]{0,40}>|</>')
_EN_WORD_RE = re.compile(r'[A-Za-z]{3,}')
_SHORT_EN_WORD_RE = re.compile(r'^(?:on|up|go|no|ok|in|to)(?:\\s+(?:on|up|go|no|ok|in|to))*[.!?]?$', re.I)
_SPEED_MPH_RE = re.compile(r'\\b(\\d+(?:\\.\\d+)?)\\s*mph\\b', re.I)
_SPEED_KMH_RE = re.compile(r'\\b(\\d+(?:\\.\\d+)?)\\s*km/h\\b', re.I)
_ZH_KMH_RE = re.compile(r'(\\d+(?:\\.\\d+)?)\\s*(?:公里/小时|千米/小时|km/h)', re.I)
_ZH_MPH_RE = re.compile(r'(\\d+(?:\\.\\d+)?)\\s*(?:英里/小时|mph)', re.I)
_TRAIN_NUM_RE = re.compile(r'\\b(?:ICE|IC|RE|RB|S\\d{1,2}|EC|IR|TGV|TER)\\s*\\((\\d{2,6})\\)', re.I)
_HEADCODE_RE = re.compile(r'^([0-9][A-Z][0-9]{2})\\b')
_PLAT_NUM_RE = re.compile(r'\\bPlatform\\s+(\\d{1,3}[A-Za-z]?)\\b', re.I)

# 已知确定性烂词（只对高置信一对一替换直接秒判 batch_replace；长句仍允许 LLM 兜底）
_KNOWN_BAD_REPLACE = [
    ('Master Key', '主密钥', '主控钥匙', '驾驶室钥匙误用计算机术语'),
    ('Light Engine', '轻型机车', '单机', 'Light Engine 误译为轻型机车'),
    ('Light Engine', '轻型引擎', '单机', 'Light Engine 误译为轻型引擎'),
    ('Light Loco', '轻型机车', '单机', 'Light Loco 误译为轻型机车'),
    ('Guard', '警卫蜂鸣器', '列车长蜂鸣器', 'Guard 误译为警卫'),
    ('Guard', '守卫蜂鸣器', '列车长蜂鸣器', 'Guard 误译为守卫'),
    ('Guard', '警卫室', '列车长室', 'Guard Compartment 误译为警卫室'),
    ('Up platform', '上行平台', '上行站台', 'platform 误译为平台'),
    ('Down platform', '下行平台', '下行站台', 'platform 误译为平台'),
    ('Pantograph', '集电弓', '受电弓', '大陆标准术语应为受电弓'),
    ('Habbiins', '哈宾斯', 'Habbiins', 'UIC 货车代号不应音译'),
    ('Eanos', '埃诺斯', 'Eanos', 'UIC 货车代号不应音译'),
    ('Zacns', '扎克恩斯', 'Zacns', 'UIC 货车代号不应音译'),
    ('Vectron', '维克创', 'Vectron', '机车品牌名不应强行音译'),
    ('Roos-t', '鲁斯-t', 'Roos-t', 'UIC 货车代号不应音译'),
    ('', '點鍵', '点键', '混入繁体字'),
]

# 时刻表标题 / 套话简介 / 纯编号标签识别
_TIMETABLE_TITLE_RE = re.compile(
    r'^(?:[0-9][A-Z][0-9]{2}\\b|\\d{1,2}:\\d{2}\\b|(?:ICE|IC|RE|RB|S\\d{1,2}|EC|IR|TGV|TER|REX|CJX|RJ|NJ|D|R|Os|Sp|Ex)\\s*(?:\\(\\d+\\)|\\d{2,6})\\b|[A-Z]{1,3}\\d{3,5}\\b)'
    r'|\\b(?:to|-)\\b.*\\b(?:Hbf|Station|Depot|Yard|Sidings?|Terminal|Airport|Central|Junction|Parkway|International|Harbour|Port|F\\.L\\.T\\.|T\\.M\\.D\\.|C\\.S\\.)\\b',
    re.I,
)
_BOILERPLATE_DESC_RE = re.compile(
    r'^(?:Drive|Operate|Take control of|Run|Complete)\\s+(?:this|the)\\s+.{4,80}\\b(?:service|train|freight|empty coaching stock|ECS|light engine|shunt)\\b.*\\b(?:from|between)\\b',
    re.I,
)
_NUMBERED_LABEL_RE = re.compile(
    r'^(?:Platform|Track|Siding|Signal|Car|Coach|Wagon|Unit|Bay|Portal|Milepost|Kilometre|Marker|Stop|Depot|Road|Line|Loop|Berth|Headshunt|Turntable)\\s+[A-Z0-9#\\-/]{1,12}$',
    re.I,
)
_TIME_ONLY_RE = re.compile(r'^\\d{1,2}:\\d{2}(?::\\d{2})?(?:\\s*(?:AM|PM))?$', re.I)

def _prescreen_row(en: str, de: str, zh: str, zh_status: str) -> tuple[str, str, str, str] | None:
    en_s = en.strip()
    zh_s = zh.strip()
    if not en_s or _TIME_ONLY_RE.match(en_s):
        return ('keep', '', '', 'empty_or_time')
    if zh_status == 'missing':
        en_no_tok = _TOKEN_RE.sub('', en_s).strip()
        if not _EN_WORD_RE.search(en_no_tok) and not _SHORT_EN_WORD_RE.match(en_no_tok):
            return ('keep', '', '', 'non_translatable')
        return ('retranslate', '', '', 'missing_zh')
    if zh_status == 'untranslated_no_han':
        if not _EN_WORD_RE.search(en_s) or (en_s.isupper() and len(en_s) <= 8):
            return ('keep', '', '', 'code_or_symbol')
        if len(re.findall(r'[A-Za-z]{3,}', en_s)) >= 2 or len(en_s) >= 12:
            return ('retranslate', '', '', 'untranslated_english')
        return None
    if zh_status == 'stale_hash':
        return ('retranslate', '', '', 'stale_hash_mismatch')

    # 1) 占位符与 UE 富文本标签（大小写敏感）
    en_toks = Counter(_TOKEN_RE.findall(en_s))
    zh_toks = Counter(_TOKEN_RE.findall(zh_s))
    if en_toks != zh_toks:
        return ('retranslate', '', '', f'placeholder_or_tag_mismatch: en={dict(en_toks)} vs zh={dict(zh_toks)}')

    # 2) 车次号 / 英国 4 位 headcode / 站台号篡改检查
    for m in _TRAIN_NUM_RE.finditer(en_s):
        num = m.group(1)
        if num not in zh_s:
            return ('retranslate', '', '', f'train_number_tampered:{num}')
    mh = _HEADCODE_RE.match(en_s)
    if mh and mh.group(1) not in zh_s:
        return ('retranslate', '', '', f'headcode_tampered:{mh.group(1)}')
    for m in _PLAT_NUM_RE.finditer(en_s):
        pnum = m.group(1)
        if not re.search(rf'(?<!\\d){re.escape(pnum)}(?!\\d)', zh_s, re.I):
            return ('retranslate', '', '', f'platform_number_tampered:{pnum}')

    # 3) 速度单位错乱/颠倒检查
    mph_nums = {m.group(1) for m in _SPEED_MPH_RE.finditer(en_s)}
    kmh_nums = {m.group(1) for m in _SPEED_KMH_RE.finditer(en_s)}
    if mph_nums:
        zh_kmh_nums = {m.group(1) for m in _ZH_KMH_RE.finditer(zh_s)}
        zh_mph_nums = {m.group(1) for m in _ZH_MPH_RE.finditer(zh_s)}
        if (mph_nums & zh_kmh_nums) and not (mph_nums & kmh_nums):
            return ('retranslate', '', '', f'speed_unit_wrong:mph={sorted(mph_nums)}')
        if kmh_nums and (kmh_nums & zh_mph_nums) and not (mph_nums & kmh_nums):
            return ('retranslate', '', '', f'speed_unit_swapped:kmh={sorted(kmh_nums)}')

    # 4) 已知高置信机械烂词直接判 batch_replace（零 GPU 成本）
    en_cf = en_s.casefold()
    for en_needle, bad_zh, good_zh, why in _KNOWN_BAD_REPLACE:
        if bad_zh in zh_s and (not en_needle or en_needle.casefold() in en_cf):
            # 短句或时刻表直接归 batch_replace；超长复杂句仅当没有其他明显问题时也归 batch_replace
            return ('batch_replace', bad_zh, good_zh, f'rule:{why}')

    return None

def _fold_key(pak: str, en: str, zh: str) -> str | None:
    \"\"\"Return a template-folding bucket key for repetitive timetable/boilerplate/numbered strings.\"\"\"
    en_s = en.strip()
    if FOLD_NUMBERED and _NUMBERED_LABEL_RE.match(en_s):
        en_tpl = re.sub(r'[0-9]+', '{N}', en_s)
        zh_tpl = re.sub(r'[0-9]+', '{N}', zh.strip())
        return f'num::{en_tpl}::{zh_tpl}'
    if FOLD_TIMETABLES:
        if _BOILERPLATE_DESC_RE.match(en_s) and len(en_s) <= 220:
            # 折叠同一 DLC 下的 "Drive this X service from A to B (N Stops)"
            prefix = ' '.join(en_s.split()[:5]).lower()
            has_stops = 'stop' in en_s.lower()
            return f'bp::{pak}::{prefix}::{has_stops}'
        if len(en_s) <= 110 and _TIMETABLE_TITLE_RE.search(en_s):
            # 折叠同一 DLC 下的时刻表班次标题（车次号/站台号/烂词已 100% 经过 CPU 检查）
            en_shape = re.sub(r'\\b[0-9][A-Z][0-9]{2}\\b', '{HC}', en_s)
            en_shape = re.sub(r'\\d+', '{N}', en_shape)
            prefix = en_shape.split()[0] if en_shape.split() else 'tt'
            return f'tt::{pak}::{prefix}'
    return None

ALL_ROWS = []          # (pak, region, slot, loc_key, en, de, zh, zh_status, uid)
RULE_DECISIONS = {}    # uid -> (verdict, find, replace, reason, stage)
LLM_UNIQUE = {}        # uid -> {'uid', 'region', 'en', 'de', 'zh', 'sample_pak'}
FOLD_SAMPLES = defaultdict(int)  # fold_key -> number of samples sent to LLM
FOLDED_AUTO_KEEP = 0
SKIPPED_DLCS = []

only_set = {p.lower() for p in ONLY_PAKS}

with ZipFile(INPUT_ZIP_PATH, 'r') as zf:
    dlc_csvs = sorted(n for n in zf.namelist() if n.startswith('dlc/') and n.endswith('.csv'))
    for member in dlc_csvs:
        pak = Path(member).stem
        if only_set and pak.lower() not in only_set:
            continue
        raw_text = zf.read(member).decode('utf-8-sig', errors='replace')
        rows_in_pak = list(csv.DictReader(io.StringIO(raw_text)))
        if SKIP_NON_ZH_DLCS:
            has_zh = sum(1 for r in rows_in_pak if r.get('zh_status') in ('ok', 'stale_hash'))
            if has_zh < 10:
                SKIPPED_DLCS.append((pak, len(rows_in_pak), has_zh))
                continue
        region = infer_region(pak)
        for r in rows_in_pak:
            slot = r.get('locres_table', '')
            loc_key = r.get('loc_key', '')
            en = r.get('en', '')
            de = r.get('de', '')
            zh = r.get('zh', '')
            zh_status = r.get('zh_status', '')
            # 长句 (>=18 chars) 全局去重，短词保留 region 隔离
            dedup_scope = 'global' if len(en.strip()) >= 18 else region
            sig = f'{dedup_scope}\\x1f{en}\\x1f{de}\\x1f{zh}\\x1f{zh_status}'
            uid = hashlib.sha1(sig.encode('utf-8')).hexdigest()[:16]
            ALL_ROWS.append((pak, region, slot, loc_key, en, de, zh, zh_status, uid))
            if uid in RULE_DECISIONS or uid in LLM_UNIQUE:
                continue
            pre = _prescreen_row(en, de, zh, zh_status)
            if pre is not None:
                RULE_DECISIONS[uid] = (*pre, 'rule')
                continue
            fk = _fold_key(pak, en, zh)
            if fk is not None:
                limit = 1 if fk.startswith('num::') else 2
                if FOLD_SAMPLES[fk] >= limit:
                    RULE_DECISIONS[uid] = ('keep', '', '', 'folded_template_rule_ok', 'rule_fold')
                    FOLDED_AUTO_KEEP += 1
                    continue
                FOLD_SAMPLES[fk] += 1
            LLM_UNIQUE[uid] = {
                'uid': uid,
                'region': region,
                'en': en,
                'de': de,
                'zh': zh,
                'sample_pak': pak,
            }

rule_counts = Counter(v[0] for v in RULE_DECISIONS.values())
print(f'[解析完成] 纳入 {len({r[0] for r in ALL_ROWS})} 个有官中 DLC（跳过 {len(SKIPPED_DLCS)} 个无官中 DLC）')
print(f'  - 原始总行数           : {len(ALL_ROWS):,}')
print(f'  - 去重后唯一项         : {len(RULE_DECISIONS) + len(LLM_UNIQUE):,}')
print(f'  - CPU 规则/折叠直接判定: {len(RULE_DECISIONS):,} 条 ({dict(rule_counts)}，其中模板折叠 {FOLDED_AUTO_KEEP:,} 条)')
print(f'  - 最终送 GPU 精审数量  : {len(LLM_UNIQUE):,} 条')
"""


CELL_3_BACKEND = """
# ==============================================================================
# 3. 启动 GPU 推理服务（禁用 HF Xet 防 429 + 四级 GPU 自适应 + V9.3.1 优雅清理）
# ==============================================================================
os.environ['HF_HUB_DISABLE_XET'] = '1'
os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
if HF_TOKEN.strip():
    os.environ['HF_TOKEN'] = HF_TOKEN.strip()

_SERVER_PID_FILE = LOCAL_WORK / 'llama_server_auditor.pid'
_ACTIVE_SOCKETS_LOCK = threading.Lock()
_ACTIVE_SOCKETS: set = set()
_ACTIVE_SESSIONS_LOCK = threading.Lock()
_ACTIVE_SESSIONS: set = set()
_STOP_EVENT = threading.Event()
_THREAD_LOCAL = threading.local()
server = None

def _register_active_socket(sock) -> None:
    if sock is None:
        return
    with _ACTIVE_SOCKETS_LOCK:
        if _STOP_EVENT.is_set():
            for fn in (lambda s: s.shutdown(socket.SHUT_RDWR), lambda s: s.close()):
                try:
                    fn(sock)
                except Exception:
                    pass
            raise OSError('HTTP request aborted')
        _ACTIVE_SOCKETS.add(sock)

def _build_abortable_adapter():
    import urllib3.connection
    import urllib3.connectionpool
    from requests.adapters import HTTPAdapter

    class _TrackedHTTPConnection(urllib3.connection.HTTPConnection):
        def _new_conn(self):
            conn = super()._new_conn()
            _register_active_socket(conn)
            return conn
        def connect(self):
            super().connect()
            _register_active_socket(self.sock)
        def close(self):
            s = getattr(self, 'sock', None)
            if s is not None:
                with _ACTIVE_SOCKETS_LOCK:
                    _ACTIVE_SOCKETS.discard(s)
            super().close()

    class _TrackedHTTPSConnection(urllib3.connection.HTTPSConnection):
        def _new_conn(self):
            conn = super()._new_conn()
            _register_active_socket(conn)
            return conn
        def connect(self):
            super().connect()
            _register_active_socket(self.sock)
        def close(self):
            s = getattr(self, 'sock', None)
            if s is not None:
                with _ACTIVE_SOCKETS_LOCK:
                    _ACTIVE_SOCKETS.discard(s)
            super().close()

    class _TrackedHTTPPool(urllib3.connectionpool.HTTPConnectionPool):
        ConnectionCls = _TrackedHTTPConnection

    class _TrackedHTTPSPool(urllib3.connectionpool.HTTPSConnectionPool):
        ConnectionCls = _TrackedHTTPSConnection

    class _AbortableHTTPAdapter(HTTPAdapter):
        def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
            super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)
            self.poolmanager.pool_classes_by_scheme = {
                **self.poolmanager.pool_classes_by_scheme,
                'http': _TrackedHTTPPool,
                'https': _TrackedHTTPSPool,
            }
        def proxy_manager_for(self, proxy, **proxy_kwargs):
            mgr = super().proxy_manager_for(proxy, **proxy_kwargs)
            if hasattr(mgr, 'pool_classes_by_scheme'):
                mgr.pool_classes_by_scheme = {
                    **mgr.pool_classes_by_scheme,
                    'http': _TrackedHTTPPool,
                    'https': _TrackedHTTPSPool,
                }
            return mgr

    return _AbortableHTTPAdapter()

def _get_http_session():
    sess = getattr(_THREAD_LOCAL, 'session', None)
    if sess is None:
        sess = requests.Session()
        adapter = _build_abortable_adapter()
        sess.mount('http://', adapter)
        sess.mount('https://', adapter)
        _THREAD_LOCAL.session = sess
        with _ACTIVE_SESSIONS_LOCK:
            _ACTIVE_SESSIONS.add(sess)
    return sess

def reset_stop_signal() -> None:
    _STOP_EVENT.clear()

def abort_active_http() -> None:
    with _ACTIVE_SOCKETS_LOCK:
        _STOP_EVENT.set()
        socks = list(_ACTIVE_SOCKETS)
        _ACTIVE_SOCKETS.clear()
    for sock in socks:
        for fn in (lambda s: s.shutdown(socket.SHUT_RDWR), lambda s: s.close()):
            try:
                fn(sock)
            except Exception:
                pass
    with _ACTIVE_SESSIONS_LOCK:
        sessions = list(_ACTIVE_SESSIONS)
        _ACTIVE_SESSIONS.clear()
    for sess in sessions:
        try:
            sess.close()
        except Exception:
            pass
    if hasattr(_THREAD_LOCAL, 'session'):
        try:
            delattr(_THREAD_LOCAL, 'session')
        except Exception:
            pass

def _kill_pid_group(pid: int) -> None:
    if pid <= 0:
        return
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                return
        time.sleep(0.5 if sig == signal.SIGTERM else 0.1)

def stop_server() -> None:
    global server
    abort_active_http()
    if server is not None:
        try:
            if server.poll() is None:
                _kill_pid_group(server.pid)
                try:
                    server.wait(timeout=3)
                except Exception:
                    pass
        except Exception:
            pass
        server = None
    if _SERVER_PID_FILE.is_file():
        try:
            old_pid = int(_SERVER_PID_FILE.read_text().strip())
            _kill_pid_group(old_pid)
        except Exception:
            pass
        try:
            _SERVER_PID_FILE.unlink()
        except Exception:
            pass

atexit.register(stop_server)
stop_server()

try:
    _gpu = subprocess.check_output(
        ['nvidia-smi', '--query-gpu=name,memory.free', '--format=csv,noheader,nounits'], text=True
    ).splitlines()[0]
except Exception as err:
    raise RuntimeError('请先在 Colab 将运行时类型设置为 GPU（推荐 L4 / A100 / G4）。') from err

gpu_name, free_text = _gpu.rsplit(',', 1)
free_mib = int(free_text.strip())
gpu_up = gpu_name.upper()
if GPU_TIER != 'auto':
    tier = GPU_TIER
elif 'PRO 6000' in gpu_up or 'B200' in gpu_up or free_mib >= 70000:
    tier = 'G4'
elif 'A100' in gpu_up or 'H100' in gpu_up or free_mib >= 35000:
    tier = 'A100'
elif 'L4' in gpu_up or 'A10' in gpu_up or free_mib >= 19000:
    tier = 'L4'
else:
    tier = 'T4'
print(f'[GPU] {gpu_name.strip()} | 空闲显存 {free_mib} MiB | 档位 {tier}')

release = 'b13170'
install_dir = LOCAL_CACHE / f'llama-{release}'
binary = list(install_dir.rglob('llama-server'))
if not binary or not (install_dir / 'ready').is_file():
    install_dir.mkdir(parents=True, exist_ok=True)
    artifacts = {
        f'llama-{release}-bin-ubuntu-cuda-12.8-x64.tar.gz': 'ef4b88ff9064bce6019a40ccfde2aff4cd3477ff52ee79ffa7f90fdc9ddf2e21',
        f'cudart-llama-{release}-bin-ubuntu-cuda-12.8-x64.tar.gz': 'c96e509a42aebbfc0737f27dd0274d580bd3339723df45f1eb77829341cd4aab',
    }
    for fname, expected_sha in artifacts.items():
        arc_path = LOCAL_CACHE / fname
        url = f'https://github.com/ggml-org/llama.cpp/releases/download/{release}/{fname}'
        subprocess.run(['curl', '--fail', '--location', '--retry', '3', '-o', str(arc_path), url], check=True)
        with arc_path.open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() != expected_sha:
                raise RuntimeError(f'SHA256 校验失败: {fname}')
        subprocess.run(['tar', '-xzf', str(arc_path), '-C', str(install_dir)], check=True)
        arc_path.unlink()
    binary = list(install_dir.rglob('llama-server'))
    (install_dir / 'ready').touch()

from importlib.util import find_spec
if find_spec('huggingface_hub') is None:
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'huggingface_hub'], check=True)
from huggingface_hub import hf_hub_download

env = os.environ.copy()
env['PYTHONUNBUFFERED'] = '1'
libdirs = sorted({str(p.parent) for p in install_dir.rglob('*.so*')})
env['LD_LIBRARY_PATH'] = ':'.join(filter(None, libdirs + [env.get('LD_LIBRARY_PATH')]))

effective_model = AUDIT_MODEL
if tier == 'T4' and AUDIT_MODEL in ('gemma4-31b', 'qwen3.8-27b'):
    effective_model = 'gemma4-12b' if AUDIT_MODEL == 'gemma4-31b' else 'qwen3-14b'
    print(f'[T4 自适应] {AUDIT_MODEL} 自动回退为 {effective_model}')

model_cache = LOCAL_CACHE / 'hf-models'
model_cache.mkdir(parents=True, exist_ok=True)
fa_val = 'auto' if tier == 'T4' else 'on'

candidates = []
if effective_model == 'gemma4-31b':
    rev = 'c1ac76e99d5513b141e8adde7288b85c3f9c32ec'
    catalog = [
        ('UD-Q8_K_XL', 'gemma-4-31B-it-UD-Q8_K_XL.gguf', 35_000_000_000),
        ('UD-Q6_K_XL', 'gemma-4-31B-it-UD-Q6_K_XL.gguf', 27_500_000_000),
        ('IQ4_XS', 'gemma-4-31B-it-IQ4_XS.gguf', 16_372_460_480),
        ('UD-Q3_K_XL', 'gemma-4-31B-it-UD-Q3_K_XL.gguf', 15_380_222_912),
    ]
    start_q = {'G4': 'UD-Q8_K_XL', 'A100': 'UD-Q6_K_XL', 'L4': 'IQ4_XS'}.get(tier, 'IQ4_XS')
    idx = next((i for i, x in enumerate(catalog) if x[0] == start_q), 2)
    for q, fname, sz in catalog[idx:]:
        if free_mib >= sz / 1048576 + 1500:
            candidates.append(('unsloth/gemma-4-31B-it-GGUF', fname, rev, q))
elif effective_model == 'qwen3.8-27b':
    rev = '4af51b3542f775b0a8e4b310bfb3f17e01c306c9'
    catalog = [
        ('Q8_K_XL', 'Qwen3.8-27B-UD-Q8_K_XL.gguf', 31_500_000_000),
        ('Q6_K_XL', 'Qwen3.8-27B-UD-Q6_K_XL.gguf', 25_900_000_000),
        ('Q4_K_M', 'Qwen3.8-27B-UD-Q4_K_M.gguf', 16_564_259_744),
        ('IQ4_XS', 'Qwen3.8-27B-UD-IQ4_XS.gguf', 14_352_911_264),
    ]
    start_q = {'G4': 'Q8_K_XL', 'A100': 'Q6_K_XL', 'L4': 'Q4_K_M'}.get(tier, 'Q4_K_M')
    idx = next((i for i, x in enumerate(catalog) if x[0] == start_q), 2)
    for q, fname, sz in catalog[idx:]:
        if free_mib >= sz / 1048576 + 1500:
            candidates.append(('unsloth/Qwen3.8-27B-GGUF', fname, rev, q))
elif effective_model == 'gemma4-12b':
    candidates.append(('unsloth/gemma-4-12b-it-GGUF', 'gemma-4-12b-it-Q4_K_M.gguf', None, 'Q4_K_M'))
else:
    candidates.append(('Qwen/Qwen3-14B-GGUF', 'Qwen3-14B-Q4_K_M.gguf', '530227a7d994db8eca5ab5ced2fb692b614357fd', 'Q4_K_M'))

if not candidates:
    raise MemoryError(f'空闲显存 {free_mib} MiB 不足以加载 {effective_model}')

with socket.socket() as _s:
    _s.bind(('127.0.0.1', 0))
    port = _s.getsockname()[1]
base_url = f'http://127.0.0.1:{port}'
active_slots = 1
started_label = ''
hf_tok = os.environ.get('HF_TOKEN') or False

for repo, fname, rev, q in candidates:
    print(f'[加载模型] {repo} / {fname} (XET=OFF) ...', flush=True)
    gguf_path = hf_hub_download(repo, fname, revision=rev, cache_dir=model_cache, token=hf_tok)
    max_np = min(PARALLEL_SLOTS, 8 if tier in ('G4', 'A100') else (6 if tier == 'L4' else 2))
    for np_n in range(max_np, 0, -1):
        ctx_per_slot = 4096 if tier != 'T4' else 3072
        total_ctx = max(4096, ctx_per_slot * np_n)
        log_path = LOCAL_WORK / 'llama_auditor.log'
        cmd = [
            str(binary[0]), '-m', gguf_path, '--host', '127.0.0.1', '--port', str(port),
            '-ngl', '999', '--no-mmproj', '--reasoning', 'off',
            '-np', str(np_n), '-c', str(total_ctx), '-ctk', 'q8_0', '-ctv', 'q8_0',
            '-fa', fa_val, '-b', '1024' if np_n >= 2 else '512', '-ub', '512' if np_n >= 2 else '256',
        ]
        log_f = log_path.open('w', encoding='utf-8')
        server = subprocess.Popen(cmd, stdout=log_f, stderr=subprocess.STDOUT, env=env, start_new_session=(os.name != 'nt'))
        _SERVER_PID_FILE.write_text(str(server.pid), encoding='utf-8')
        ready = False
        for _ in range(180):
            if server.poll() is not None:
                break
            try:
                r = requests.get(f'{base_url}/health', timeout=2)
                if r.status_code == 200 and r.json().get('status') == 'ok':
                    ready = True
                    break
            except Exception:
                pass
            time.sleep(1.0)
        log_f.close()
        if ready:
            active_slots = np_n
            started_label = f'{effective_model} ({q}) | NP={np_n} | CTX={total_ctx}'
            reset_stop_signal()
            print(f'[服务就绪] {started_label} @ {base_url}')
            break
        stop_server()
    if started_label:
        break

if not started_label:
    tail = (LOCAL_WORK / 'llama_auditor.log').read_text(encoding='utf-8', errors='replace')[-1500:]
    raise RuntimeError(f'llama-server 启动失败:\\n{tail}')
"""


CELL_4_RUN_AUDIT = """
# ==============================================================================
# 4. 全自动逐条 LLM 极简紧凑评审（实时落盘 + Drive 同步备份 + 断点续审）
# ==============================================================================
reset_stop_signal()

LOCAL_CACHE_JSONL = LOCAL_WORK / f'audit_cache_{AUDIT_RUN_TAG}.jsonl'
DRIVE_CACHE_JSONL = (DRIVE_AUDIT_DIR / f'audit_cache_{AUDIT_RUN_TAG}.jsonl') if DRIVE_AUDIT_DIR else None

if RESUME and DRIVE_CACHE_JSONL and DRIVE_CACHE_JSONL.is_file():
    if (not LOCAL_CACHE_JSONL.is_file()) or (DRIVE_CACHE_JSONL.stat().st_size > LOCAL_CACHE_JSONL.stat().st_size):
        shutil.copy2(DRIVE_CACHE_JSONL, LOCAL_CACHE_JSONL)
        print(f'[续审] 已从 Drive 恢复进度文件: {DRIVE_CACHE_JSONL}')

LLM_DECISIONS = {}
if RESUME and LOCAL_CACHE_JSONL.is_file():
    with LOCAL_CACHE_JSONL.open('r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                LLM_DECISIONS[rec['uid']] = (rec['v'], rec.get('find', ''), rec.get('rep', ''), rec.get('why', ''), 'llm')
            except Exception:
                continue
    print(f'[续审] 已载入 {len(LLM_DECISIONS):,} 条历史评审结果')

AUDIT_SYSTEM_PROMPT = \"\"\"你是《模拟火车世界》(TSW) 资深铁路本地化总审。逐条评审官方简体中文(zh)，结合英文(en)、德文(de)和区域(reg)，输出极简 JSON 对象，键为条目编号字符串 "0","1",...：
- 合格保留：["K"]（译文准确通顺，不吹毛求疵，无害风格偏好一律 ["K"]；严禁改动已规范的铁路术语：反向器、缓解、受电弓、牵引手柄、城市快铁，禁止改成方向控制杆/换向器/释放/城市快铁(S-Bahn)）
- 仅需批量替换：["R","原译文片段","替换为","简短原因"]（整句通顺，仅个别烂词错译如 主密钥->主控钥匙、轻型机车->单机、警卫蜂鸣器->列车长蜂鸣器、缓冲区->车挡、应用制动->施加制动、上行平台->上行站台、集电弓->受电弓、货车代号音译、繁体字；原译文片段必须逐字存在于 zh，替换为字段严禁包含斜杠多选词或新增英文括号注释）
- 不合格需重翻：["X","简短原因"]（明显机翻、漏翻、语义相反/严重错误、数字/单位/站名错、单次替换修不好）
只输出合法 JSON 对象，禁止任何多余解释。\"\"\"

def _compact_schema(n: int) -> dict:
    item_schema = {
        'anyOf': [
            {'type': 'array', 'prefixItems': [{'const': 'K'}], 'minItems': 1, 'maxItems': 1},
            {'type': 'array', 'prefixItems': [{'const': 'R'}, {'type': 'string'}, {'type': 'string'}, {'type': 'string'}], 'minItems': 4, 'maxItems': 4},
            {'type': 'array', 'prefixItems': [{'const': 'X'}, {'type': 'string'}], 'minItems': 2, 'maxItems': 2},
        ]
    }
    return {
        'type': 'object',
        'properties': {str(i): item_schema for i in range(n)},
        'required': [str(i) for i in range(n)],
        'additionalProperties': False,
    }

_THINK_RE = re.compile(r'<think>.*?</think>|<\\|channel>thought.*?<channel\\|>', re.S | re.I)

def _parse_compact_obj(text: str) -> dict:
    cleaned = _THINK_RE.sub('', text or '').strip()
    if cleaned.startswith('```'):
        cleaned = re.sub(r'^```(?:json)?\\s*|\\s*```$', '', cleaned, flags=re.S).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except Exception:
        m = re.search(r'\\{[\\s\\S]*\\}', cleaned)
        if m:
            try:
                obj = json.loads(m.group(0))
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
    return {}

_ADDED_LATIN_PAREN_RE = re.compile(r'[（(][A-Za-z0-9\\-]{2,}[）)]')

def _audit_batch_once(batch_items: list[dict]) -> list[dict]:
    payload_rows = []
    for idx, it in enumerate(batch_items):
        row = {'i': idx, 'r': it['region'], 'en': it['en'], 'zh': it['zh']}
        if it['de'] and it['de'] != it['en']:
            row['de'] = it['de']
        payload_rows.append(row)
    user_content = json.dumps(payload_rows, ensure_ascii=False, separators=(',', ':'))
    payload = {
        'model': effective_model,
        'temperature': 0.1,
        'max_tokens': max(512, 96 * len(batch_items) + 256),
        'chat_template_kwargs': {'enable_thinking': False},
        'response_format': {'type': 'json_schema', 'schema': _compact_schema(len(batch_items))},
        'messages': [
            {'role': 'system', 'content': AUDIT_SYSTEM_PROMPT},
            {'role': 'user', 'content': user_content},
        ],
    }
    backoffs = (2, 5, 10)
    resp = None
    for attempt in range(len(backoffs) + 1):
        if _STOP_EVENT.is_set():
            raise KeyboardInterrupt('评审已中断')
        if server is not None and server.poll() is not None:
            raise RuntimeError('llama-server 意外退出，请重跑第 3 节后继续。')
        try:
            resp = _get_http_session().post(f'{base_url}/v1/chat/completions', timeout=(10, 300), json=payload)
            if _STOP_EVENT.is_set():
                raise KeyboardInterrupt('评审已中断')
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < len(backoffs):
                if _STOP_EVENT.wait(backoffs[attempt]):
                    raise KeyboardInterrupt('评审已中断')
                continue
            break
        except (requests.RequestException, OSError):
            if _STOP_EVENT.is_set():
                raise KeyboardInterrupt('评审已中断，已关闭在途连接')
            if attempt >= len(backoffs):
                raise
            if _STOP_EVENT.wait(backoffs[attempt]):
                raise KeyboardInterrupt('评审已中断')
    assert resp is not None
    resp.raise_for_status()
    content = resp.json()['choices'][0].get('message', {}).get('content', '')
    obj = _parse_compact_obj(content)

    out = []
    for idx, it in enumerate(batch_items):
        arr = obj.get(str(idx))
        if not isinstance(arr, list) or not arr:
            continue
        code = str(arr[0]).upper()
        if code == 'K':
            verdict, find, rep, why = 'keep', '', '', ''
        elif code == 'R' and len(arr) >= 3:
            verdict = 'batch_replace'
            find = str(arr[1] or '').strip()
            rep = str(arr[2] or '').strip()
            why = str(arr[3] if len(arr) >= 4 else '').strip()[:120]
            if find == 'K' or why.upper() == 'K':
                verdict, find, rep, why = 'keep', '', '', ''
            elif ('/' in rep and '/' not in it['zh']) or (
                _ADDED_LATIN_PAREN_RE.search(rep) and not _ADDED_LATIN_PAREN_RE.search(it['zh'])
            ):
                verdict, find, rep, why = 'keep', '', '', ''
            elif not find or not rep or find == rep or find not in it['zh']:
                verdict = 'retranslate'
                why = (why + ' (替换片段校验未通过)').strip()
                find, rep = '', ''
        else:
            verdict = 'retranslate'
            find, rep = '', ''
            why = str(arr[1] if len(arr) >= 2 else '').strip()[:120]
        out.append({'uid': it['uid'], 'v': verdict, 'find': find, 'rep': rep, 'why': why})
    return out

def _audit_batch(batch_items: list[dict]) -> list[dict]:
    out = _audit_batch_once(batch_items)
    got = {r['uid'] for r in out}
    missing = [it for it in batch_items if it['uid'] not in got]
    if not missing:
        return out
    if len(missing) == 1:
        retry = _audit_batch_once(missing)
        if retry:
            return out + retry
        return out + [{'uid': missing[0]['uid'], 'v': 'retranslate', 'find': '', 'rep': '', 'why': '审校输出截断/解析失败自动转重翻'}]
    mid = len(missing) // 2
    return out + _audit_batch(missing[:mid]) + _audit_batch(missing[mid:])

pending = [it for uid, it in LLM_UNIQUE.items() if uid not in LLM_DECISIONS]
pending.sort(key=lambda x: (x['region'], len(x['en'])))

eff_batch_rows = min(BATCH_ROWS, 4) if len(pending) <= 500 else BATCH_ROWS
eff_max_chars = min(MAX_BATCH_CHARS, 1200) if len(pending) <= 500 else MAX_BATCH_CHARS

batches = []
cur_b, cur_chars = [], 0
for it in pending:
    cost = len(it['en']) + len(it['zh']) + len(it['de']) + 32
    if cur_b and (len(cur_b) >= eff_batch_rows or cur_chars + cost > eff_max_chars):
        batches.append(cur_b)
        cur_b, cur_chars = [], 0
    cur_b.append(it)
    cur_chars += cost
if cur_b:
    batches.append(cur_b)

print(f'[开始评审] 待审 {len(pending):,} 条唯一文本，共 {len(batches):,} 批（每批≤{eff_batch_rows}条），并发槽位 {active_slots}')

_WRITE_LOCK = threading.Lock()
_last_drive_sync = time.monotonic()

def _sync_cache_to_drive(force: bool = False) -> None:
    global _last_drive_sync
    if not DRIVE_CACHE_JSONL or not LOCAL_CACHE_JSONL.is_file():
        return
    now = time.monotonic()
    if force or (now - _last_drive_sync >= 30.0):
        tmp = DRIVE_CACHE_JSONL.with_suffix('.jsonl.tmp')
        shutil.copy2(LOCAL_CACHE_JSONL, tmp)
        tmp.replace(DRIVE_CACHE_JSONL)
        _last_drive_sync = now

live_counts = Counter(v[0] for v in LLM_DECISIONS.values())

try:
    with LOCAL_CACHE_JSONL.open('a', encoding='utf-8') as cache_f:
        pbar = tqdm(total=len(pending), desc='官中极速评审', unit='条')
        with ThreadPoolExecutor(max_workers=active_slots) as pool:
            it_batches = iter(batches)
            in_flight = set()
            for _ in range(min(active_slots * 2, len(batches))):
                try:
                    in_flight.add(pool.submit(_audit_batch, next(it_batches)))
                except StopIteration:
                    break
            while in_flight:
                done_batch = set()
                for fut in as_completed(in_flight):
                    done_batch.add(fut)
                    res_list = fut.result()
                    with _WRITE_LOCK:
                        for rec in res_list:
                            LLM_DECISIONS[rec['uid']] = (rec['v'], rec['find'], rec['rep'], rec['why'], 'llm')
                            live_counts[rec['v']] += 1
                            cache_f.write(json.dumps(rec, ensure_ascii=False) + '\\n')
                        cache_f.flush()
                        os.fsync(cache_f.fileno())
                        _sync_cache_to_drive(force=False)
                    pbar.update(len(res_list))
                    pbar.set_postfix(K=live_counts['keep'], R=live_counts['batch_replace'], X=live_counts['retranslate'])
                    try:
                        in_flight.add(pool.submit(_audit_batch, next(it_batches)))
                    except StopIteration:
                        pass
                    break
                in_flight -= done_batch
        pbar.close()
except KeyboardInterrupt:
    abort_active_http()
    print('\\n[已安全中断] 已评审进度全部落盘，下次直接重跑第 4 节即可无缝续审。')
    raise
finally:
    _sync_cache_to_drive(force=True)
    stop_server()
    print('[显存已释放] llama-server 已自动关闭，进度已同步至 Drive。')
"""


CELL_5_EXPORT_AND_DOWNLOAD = """
# ==============================================================================
# 5. 生成四份结果报表、备份到 Drive、并直接触发浏览器下载 ZIP
# ==============================================================================
RESULTS_DIR = LOCAL_WORK / 'results'
RESULTS_DIR.mkdir(parents=True, exist_ok=True)
RESULTS_ZIP = LOCAL_WORK / f'TSW7-Official-Audit-Results-{AUDIT_RUN_TAG}.zip'

ALL_DECISIONS = {**RULE_DECISIONS, **LLM_DECISIONS}

pak_stats = defaultdict(lambda: Counter())
replace_clusters = defaultdict(lambda: {'count': 0, 'paks': set(), 'sample_en': '', 'sample_zh': '', 'sample_why': ''})
retranslate_by_pak = defaultdict(list)
detail_rows = []
missing_llm = 0

for pak, region, slot, loc_key, en, de, zh, zh_status, uid in ALL_ROWS:
    dec = ALL_DECISIONS.get(uid)
    if dec is None:
        missing_llm += 1
        verdict, find, rep, why, stage = 'pending', '', '', 'not_yet_audited', 'none'
    else:
        verdict, find, rep, why, stage = dec
    pak_stats[pak]['total'] += 1
    pak_stats[pak][verdict] += 1
    detail_rows.append([verdict, stage, pak, region, slot, loc_key, en, de, zh, find, rep, why])

    if verdict == 'batch_replace' and find and rep:
        cl = replace_clusters[(find, rep)]
        cl['count'] += 1
        cl['paks'].add(pak)
        if not cl['sample_en']:
            cl['sample_en'] = en[:140]
            cl['sample_zh'] = zh[:140]
            cl['sample_why'] = why
    elif verdict == 'retranslate':
        retranslate_by_pak[pak].append({
            'slot': slot,
            'loc_key': loc_key,
            'en': en,
            'de': de,
            'zh': zh,
            'reason': why,
            'stage': stage,
        })

def _write_csv(path: Path, header: list[str], rows) -> None:
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)

scorecard = []
for pak, st in pak_stats.items():
    tot = st['total'] or 1
    k_n, r_n, x_n, p_n = st['keep'], st['batch_replace'], st['retranslate'], st['pending']
    x_rate = x_n * 100.0 / tot
    r_rate = r_n * 100.0 / tot
    k_rate = k_n * 100.0 / tot
    if x_rate >= 25.0 or (x_n >= 80 and x_rate >= 12.0):
        action = 'overhaul_full'
    elif x_n > 0:
        action = 'patch_and_retranslate_bad_keys'
    elif r_n > 0:
        action = 'batch_replace_only'
    else:
        action = 'keep_official'
    scorecard.append((x_rate, r_rate, x_n, [
        pak, infer_region(pak), tot, k_n, r_n, x_n, p_n,
        f'{k_rate:.1f}%', f'{r_rate:.1f}%', f'{x_rate:.1f}%', action,
    ]))
scorecard.sort(key=lambda t: (-t[0], -t[1], -t[2]))
p_scorecard = RESULTS_DIR / '00_dlc_scorecard.csv'
_write_csv(
    p_scorecard,
    ['dlc_pak', 'region', 'total_keys', 'keep', 'batch_replace', 'retranslate', 'pending',
     'keep_rate', 'batch_replace_rate', 'retranslate_rate', 'recommend_action'],
    [t[3] for t in scorecard],
)

cluster_rows = []
for (find, rep), cl in sorted(replace_clusters.items(), key=lambda kv: (-kv[1]['count'], kv[0][0])):
    paks_sorted = sorted(cl['paks'])
    cluster_rows.append([
        find, rep, cl['count'], len(paks_sorted),
        ', '.join(paks_sorted[:6]) + ('...' if len(paks_sorted) > 6 else ''),
        cl['sample_why'], cl['sample_en'], cl['sample_zh'],
    ])
p_clusters = RESULTS_DIR / '01_batch_replace_clusters.csv'
_write_csv(
    p_clusters,
    ['find', 'replace', 'occurrences', 'affected_dlcs', 'sample_dlcs', 'sample_reason', 'sample_en', 'sample_zh'],
    cluster_rows,
)

p_retrans = RESULTS_DIR / '02_retranslate_keys.json'
p_retrans.write_text(json.dumps(retranslate_by_pak, ensure_ascii=False, indent=2), encoding='utf-8')

sev_ord = {'retranslate': 0, 'batch_replace': 1, 'pending': 2, 'keep': 3}
detail_rows.sort(key=lambda r: (sev_ord.get(r[0], 9), r[2], r[4], r[5]))
p_detail = RESULTS_DIR / '03_full_audit_detail.csv'
_write_csv(
    p_detail,
    ['verdict', 'stage', 'dlc_pak', 'region', 'slot', 'loc_key', 'en', 'de', 'zh', 'find', 'replace', 'reason'],
    detail_rows,
)

with ZipFile(RESULTS_ZIP, 'w', compression=ZIP_DEFLATED, compresslevel=6) as zf:
    for p in (p_scorecard, p_clusters, p_retrans, p_detail):
        zf.write(p, p.name)

if DRIVE_AUDIT_DIR is not None:
    drive_res = DRIVE_AUDIT_DIR / 'results'
    drive_res.mkdir(parents=True, exist_ok=True)
    for p in (p_scorecard, p_clusters, p_retrans, p_detail, RESULTS_ZIP):
        shutil.copy2(p, drive_res / p.name)
    print(f'[Drive 备份完成] {drive_res}')

total_k = sum(st['keep'] for st in pak_stats.values())
total_r = sum(st['batch_replace'] for st in pak_stats.values())
total_x = sum(st['retranslate'] for st in pak_stats.values())
print(f'\\n=== 全库官中评审总览（共 {len(ALL_ROWS):,} 条，未完成 {missing_llm:,} 条）===')
print(f'  - 合格保留 (keep)          : {total_k:,}')
print(f'  - 仅需批量替换 (replace)   : {total_r:,}（聚类后 {len(cluster_rows):,} 条替换规则）')
print(f'  - 不合格需重翻 (retranslate): {total_x:,}')
print(f'  - 打包文件                 : {RESULTS_ZIP} ({RESULTS_ZIP.stat().st_size / (1024 * 1024):.2f} MB)')

print('\\n=== 官中翻车 Top 20 DLC（按需重翻比例排序）===')
for idx, (_, _, _, row) in enumerate(scorecard[:20], 1):
    print(f'{idx:>2}. {row[0]:<36} 总={row[2]:<5} 保留={row[7]:<6} 替换={row[8]:<6} 重翻={row[9]:<6} -> {row[10]}')

if AUTO_DOWNLOAD_ZIP and IN_COLAB and files is not None:
    print(f'\\n正在触发浏览器直接下载 {RESULTS_ZIP.name} ...')
    files.download(str(RESULTS_ZIP))
"""


def build_auditor_notebook(out_path: Path = OUT_NB) -> Path:
    cells = []

    def add(kind: str, source: str):
        content = dedent(source).strip() + '\n'
        cell = {
            'cell_type': kind,
            'id': f'audit-cell-{len(cells) + 1:02d}',
            'metadata': {},
            'source': content.splitlines(keepends=True),
        }
        if kind == 'code':
            compile(content, cell['id'], 'exec')
            cell['execution_count'] = None
            cell['outputs'] = []
        cells.append(cell)

    add('markdown', CELL_MD_HEADER)
    specs = [
        ('1. 配置评审模型、输入包与 V2 极速折叠开关', CELL_1_CONFIG),
        ('2. 挂载 Drive、读取三语 ZIP、CPU 全量规则秒审与模板折叠', CELL_2_LOAD_AND_PRESCREEN),
        ('3. 启动 GPU 推理服务（默认禁用 HF Xet 防 429 + 四级自适应）', CELL_3_BACKEND),
        ('4. 全自动逐条 LLM 极简紧凑评审（实时落盘 Drive + 断点续审）', CELL_4_RUN_AUDIT),
        ('5. 导出四份成品报表、备份 Drive 并直接下载结果 ZIP', CELL_5_EXPORT_AND_DOWNLOAD),
    ]
    for title, code in specs:
        add('markdown', f'## {title}')
        add('code', code)

    notebook = {
        'cells': cells,
        'metadata': {
            'accelerator': 'GPU',
            'colab': {'provenance': [], 'gpuType': 'L4'},
            'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'},
            'language_info': {'name': 'python'},
        },
        'nbformat': 4,
        'nbformat_minor': 5,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(notebook, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'Built official auditor V2 notebook: {out_path} ({len(cells)} cells)')
    return out_path


if __name__ == '__main__':
    build_auditor_notebook()
