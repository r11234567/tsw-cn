"""Build the self-contained interactive Colab notebook (TSW7-Colab-L4-Studio.ipynb) backed by tswloc.workflow.

Scheme A: bundles all 12 `tswloc/*.py` modules directly inside the notebook so Colab requires zero repo install.
Zero dependency on the archived legacy monolithic runtime.
"""
from __future__ import annotations

import base64
import json
import zlib
from pathlib import Path
from textwrap import dedent

ROOT = Path(__file__).resolve().parent
NOTEBOOK_OUT = ROOT / 'TSW7-Colab-L4-Studio.ipynb'

# Exact 5-layer DAG bootstrap order
TSWLOC_BUNDLE_ORDER: tuple[str, ...] = (
    '__init__',
    'locres',
    'text_utils',
    'kb_loader',
    'rules_engine',
    'storage',
    'planner',
    'dossier',
    'llm_client',
    'translator',
    'reviewer',
    'packer',
    'workflow',
)


def load_sections(path: Path) -> dict[str, str]:
    """Utility helper retained for legacy section-based test fixtures."""
    text = path.read_text(encoding='utf-8')
    parts = text.split('# %% ')[1:]
    out = {}
    for part in parts:
        name, body = part.split('\n', 1)
        out[name.strip()] = body.strip()
    return out


def review_patch(rt: dict[str, str]) -> str:
    """Legacy kernel hot-patch helper retained solely for test_reference_pass compatibility."""
    engine, backend = rt['engine'], rt['backend']
    sections = [
        '''if not all(k in globals() for k in ('_TM_LOCK', '_DRIVE_SYNC_LOCK', 'RUN_TAG', 'STRINGS',
                                    'start_llama_server', '_ensure_hf_gguf', 'unique_rows')):
    raise RuntimeError('请在已加载第 1–3 节的 Studio 会话中使用。')
if AI_REVIEW_MODEL != 'gemma4-31b' or AI_REVIEW_REASONING_EFFORT != 'off':
    raise RuntimeError('此补丁适用于 Gemma 4 31B 非思考审校。')
''',
        engine[engine.index('def detect_gpu_tier('):engine.index('CURATED_OVERRIDES_RAW_URL =')],
        engine[engine.index('def _iter_jsonl_tm_records'):engine.index('def prune_library_to_current')],
        engine[engine.index('def load_jsonl_tm'):engine.index('def load_imported_paks')],
        engine[engine.index('def _route_mode('):engine.index('def tm_key_for_item(')],
        engine[engine.index('_request_state ='):engine.index('def llm_translate_batch(')],
        engine[engine.index('def make_batches('):engine.index('def translate_with_bisect(')],
        engine[engine.index('_CRITIC_CHECKS ='):],
        backend[backend.index('def start_llama_server('):backend.index("if not globals().get('COMPARE_QUANTS'")],
        '\n'.join(s for s in rt['config'].splitlines() if s.startswith('GEMMA_')),
        '''flush_jsonl_tm()
AI_REVIEW_SKIP_DONE = True
serving_model = None
print('已载入 Gemma 加速补丁，批次', RUN_TAG, '已记录审校键和译文摘要', len(load_review_done(run_tag=RUN_TAG)))
print('请继续运行 5b。将重新加载审校服务并跳过已审且未变化的译文。')''',
    ]
    code = '\n\n'.join(sections) + '\n'
    compile(code, 'fast_review.py', 'exec')
    return code


def bundle_tswloc_modules() -> str:
    """Serialize all 12 `tswloc/` modules into a self-contained in-memory Python bootstrap block."""
    pkg_dir = ROOT / 'tswloc'
    sources: dict[str, str] = {}
    for mod in TSWLOC_BUNDLE_ORDER:
        path = pkg_dir / f'{mod}.py'
        if not path.is_file():
            raise FileNotFoundError(f'Missing tswloc module for notebook bundle: {path}')
        sources[mod] = path.read_text(encoding='utf-8')
    blob = base64.b64encode(zlib.compress(json.dumps(sources, ensure_ascii=False).encode('utf-8'), level=9)).decode('ascii')
    order_repr = repr(TSWLOC_BUNDLE_ORDER)
    code = dedent(f'''
    # === Self-contained TSW7 v10 `tswloc` package bundle (12 modules, 5-layer DAG) ===
    import base64 as _b64
    import json as _json
    import sys as _sys
    import types as _types
    import zlib as _zlib

    _TSWLOC_ORDER = {order_repr}
    _TSWLOC_SOURCES = _json.loads(_zlib.decompress(_b64.b64decode({blob!r})).decode('utf-8'))

    def _install_tswloc_bundle():
        pkg = _types.ModuleType('tswloc')
        pkg.__path__ = []
        pkg.__package__ = 'tswloc'
        _sys.modules['tswloc'] = pkg
        exec(compile(_TSWLOC_SOURCES['__init__'], 'tswloc/__init__.py', 'exec'), pkg.__dict__)
        for _name in _TSWLOC_ORDER:
            if _name == '__init__':
                continue
            full_name = f'tswloc.{{_name}}'
            mod = _types.ModuleType(full_name)
            mod.__package__ = 'tswloc'
            mod.__file__ = f'tswloc/{{_name}}.py'
            _sys.modules[full_name] = mod
            setattr(pkg, _name, mod)
            exec(compile(_TSWLOC_SOURCES[_name], mod.__file__, 'exec'), mod.__dict__)
        return pkg

    _install_tswloc_bundle()
    from tswloc.llm_client import (
        LlamaServerManager,
        OpenAICompatClient,
        detect_gpu_tier,
        ensure_llama_server,
        ensure_python_dep,
    )
    from tswloc.packer import ensure_repak
    from tswloc.workflow import TranslationWorkflow, WorkflowConfig
    print('已加载自包含 tswloc v10 核心包（12 模块 / 5 层 DAG）')
    ''').strip()
    compile(code, 'tswloc_bundle.py', 'exec')
    return code


CONFIG_CELL = dedent('''
# === TSW7 v10 工作台配置（普通交互版）===
GPU_TIER = 'auto'              # 'auto' | 'G4' | 'A100' | 'L4' | 'T4'
L4_QUANT = 'Q5_K_M'            # 'Q5_K_M' | 'Q4_K_M' | 'Q5_K_XL'
SCOPE = 'all'                  # 'all' | 'dlc' | 'mods'
INPUT_ZIP = 'AUTO_LATEST'      # 'AUTO_LATEST' 或具体文件名，如 'TSW7-Full-Input.zip'
RUN_TAG = 'studio-v10-clean-Q5_K_M'

# --- 缓存隔离与策略（None 表示严格继承输入包内嵌 kb/policies/dlc_selection.json） ---
REUSE_DRIVE_TM = None
REUSE_OFFICIAL_TM = None
USE_GLOSSARY_EXACT = True
FORCE_RETRANSLATE_PAKS = []    # 可填 ['ALL'] 或包名列表
CANARY_PAKS = []               # 金丝雀验证包（优先于 PILOT_PAKS）
PILOT_PAKS = []                # 试点过滤包
EXCLUDE_DLC_PAKS = []
EXCLUDE_MOD_PAKS = []
INCLUDE_BINARY_PATCHES = True
MERGE_PREVIOUS_MODS = True
PRUNE_LIBRARY_TO_CURRENT = False
ALLOW_PARTIAL_PACK = False
STRICT_P1_GATE = True

# --- 模型与审核配置 ---
MAIN_MODEL = ''                # 留空按 GPU 档位自动选择（G4/A100/L4=qwen3.8-27b, T4=qwen3-14b）
REVIEW_MODEL = ''              # 留空按 GPU 档位自动选择（G4/A100/L4=gemma4-31b, T4=gemma4-12b）
REVIEW_ONLY = False
AI_REVIEW_ENABLED = True
AI_REVIEW_SCOPE = 'risky'      # 'risky' | 'prose' | 'all'
AI_REVIEW_TIERED = True
GEMMA_FAST_REVIEW = True
AI_REVIEW_ARBITER_ENABLED = True
LONG_PROSE_POLISH_ENABLED = False
REVIEW_STAGE_PROPOSALS = True
DOSSIER_ENABLED = False
BATCH_ROWS = 40
MAX_BATCH_CHARS = 3800
AI_REVIEW_BATCH_ROWS = 10
AI_REVIEW_ARBITER_BATCH_ROWS = 4
LONG_PROSE_BATCH_ROWS = 4
PREVIEW_ROWS = 12
MAX_HEAL_ROUNDS = 4

SAVE_TO_DRIVE = True
LOCAL_WORK_DIR = '.'
LLAMA_SERVER_BIN = 'llama-server'
REPAK_BIN = 'repak'
''').strip()

INIT_CELL_TAIL = dedent('''
import shutil
from pathlib import Path

try:
    from google.colab import drive, files
except ImportError:
    drive = files = None

IN_COLAB = files is not None and Path('/content').is_dir()
if IN_COLAB and SAVE_TO_DRIVE:
    drive.mount('/content/drive')
    WORK_ROOT = Path('/content/drive/MyDrive/TSW7-LocStudio')
else:
    WORK_ROOT = Path(LOCAL_WORK_DIR).expanduser().resolve()

INPUT_DIR = WORK_ROOT / 'inputs'
INPUT_DIR.mkdir(parents=True, exist_ok=True)
LOCAL_CACHE = (Path('/content') if IN_COLAB else Path.home() / '.cache') / 'tsw7-studio'
LOCAL_CACHE.mkdir(parents=True, exist_ok=True)

def _resolve_input_zip():
    if INPUT_ZIP and INPUT_ZIP != 'AUTO_LATEST':
        cand = Path(INPUT_ZIP)
        if not cand.is_file():
            cand = INPUT_DIR / INPUT_ZIP
        if cand.is_file():
            return cand
        raise FileNotFoundError(f'未找到指定输入包: {INPUT_ZIP}')
    zips = sorted(INPUT_DIR.glob('*.zip'), key=lambda p: p.stat().st_mtime, reverse=True)
    if zips:
        return zips[0]
    raise FileNotFoundError(f'请先将输入 ZIP 上传到 {INPUT_DIR}')

INPUT_FILE = _resolve_input_zip()
GPU_NAME, GPU_PROFILE = detect_gpu_tier(GPU_TIER)
EFFECTIVE_MAIN_MODEL = MAIN_MODEL or GPU_PROFILE['main_model']
EFFECTIVE_REVIEW_MODEL = REVIEW_MODEL or GPU_PROFILE['review_model']

ensure_python_dep('huggingface_hub')
_repak_path = ensure_repak(LOCAL_CACHE, preferred=REPAK_BIN)
_llama_bin, _llama_env = (
    ensure_llama_server(LOCAL_CACHE, preferred=LLAMA_SERVER_BIN)
    if IN_COLAB else (Path(shutil.which(LLAMA_SERVER_BIN) or LLAMA_SERVER_BIN), {})
)
CFG = WorkflowConfig(
    work_root=WORK_ROOT,
    input_zip=INPUT_FILE,
    run_tag=RUN_TAG,
    repak_bin=_repak_path,
    scope=SCOPE,
    canary_paks=CANARY_PAKS,
    pilot_paks=PILOT_PAKS,
    exclude_dlc_paks=EXCLUDE_DLC_PAKS,
    exclude_mod_paks=EXCLUDE_MOD_PAKS,
    force_retranslate_paks=FORCE_RETRANSLATE_PAKS,
    reuse_drive_tm=REUSE_DRIVE_TM,
    reuse_official_tm=REUSE_OFFICIAL_TM,
    use_glossary_exact=USE_GLOSSARY_EXACT,
    review_enabled=AI_REVIEW_ENABLED,
    review_scope=AI_REVIEW_SCOPE,
    review_tiered=AI_REVIEW_TIERED,
    review_fast=GEMMA_FAST_REVIEW,
    arbiter_enabled=AI_REVIEW_ARBITER_ENABLED,
    polish_enabled=LONG_PROSE_POLISH_ENABLED,
    stage_proposals=REVIEW_STAGE_PROPOSALS,
    include_binary_patches=INCLUDE_BINARY_PATCHES,
    merge_previous_mods=MERGE_PREVIOUS_MODS,
    prune_library=PRUNE_LIBRARY_TO_CURRENT,
    strict_p1_gate=STRICT_P1_GATE,
    max_heal_rounds=MAX_HEAL_ROUNDS,
    allow_partial=ALLOW_PARTIAL_PACK,
    batch_rows=BATCH_ROWS,
    max_batch_chars=MAX_BATCH_CHARS,
    review_batch_rows=AI_REVIEW_BATCH_ROWS,
    arbiter_batch_rows=AI_REVIEW_ARBITER_BATCH_ROWS,
    polish_batch_rows=LONG_PROSE_BATCH_ROWS,
    max_workers=GPU_PROFILE['slots'],
    review_max_workers=GPU_PROFILE['review_slots'],
    dossier_enabled=DOSSIER_ENABLED,
)
WF = TranslationWorkflow(CFG)
SERVER_MGR = LlamaServerManager(
    binary=_llama_bin,
    cache_dir=LOCAL_CACHE,
    drive_models_dir=(WORK_ROOT / 'models') if SAVE_TO_DRIVE else None,
    env_extra=_llama_env,
    auto_bootstrap=IN_COLAB,
)
print(f'工作流就绪 | GPU={GPU_NAME} | main={EFFECTIVE_MAIN_MODEL} | review={EFFECTIVE_REVIEW_MODEL}')
print(f'输入包={INPUT_FILE.name} | kb_sha256={WF.kb.sha256[:12]} | plan={WF.plan_summary()}')
''').strip()

SERVER_CELL = dedent('''
if not REVIEW_ONLY:
    MAIN_CLIENT = SERVER_MGR.start(
        EFFECTIVE_MAIN_MODEL,
        quant=L4_QUANT if 'qwen3.8' in EFFECTIVE_MAIN_MODEL else None,
        slots=GPU_PROFILE['slots'],
        ctx_per_slot=GPU_PROFILE['ctx_per_slot'],
        reasoning_effort='off',
    )
    WF.main_client = MAIN_CLIENT
    print(f'主译服务已就绪: {SERVER_MGR.active_model} slots={SERVER_MGR.active_slots}')
else:
    print('REVIEW_ONLY=True，跳过主译模型启动')
''').strip()

PREVIEW_CELL = dedent('''
if REVIEW_ONLY:
    print('REVIEW_ONLY=True，跳过试译预览')
else:
    WF.prepare_dossiers()
    PREVIEW_OUT = WF.preview(max_rows=PREVIEW_ROWS)
    for row in PREVIEW_OUT:
        print(f"[{row['pak']}|{row['role']}] {row['source']} -> {row['zh']}")
''').strip()

TRANSLATE_CELL = dedent('''
if REVIEW_ONLY:
    print('REVIEW_ONLY=True，跳过阶段 5a')
else:
    TR_RESULT = WF.run_translate()
    print('阶段 5a 完成:', {'remaining': TR_RESULT['remaining'], 'confirmed_stubborn': TR_RESULT['confirmed_stubborn']})
''').strip()

REVIEW_CELL = dedent('''
try:
    if AI_REVIEW_ENABLED:
        REV_CLIENT = SERVER_MGR.start(
            EFFECTIVE_REVIEW_MODEL,
            slots=GPU_PROFILE['review_slots'],
            ctx_per_slot=GPU_PROFILE['ctx_per_slot'],
            reasoning_effort='low',
            reasoning_budget=512,
        )
        WF.review_client = REV_CLIENT
    REV_RESULT = WF.run_review()
    print('阶段 5b 完成:', REV_RESULT)
finally:
    SERVER_MGR.stop()
''').strip()

PACK_CELL = dedent('''
PACK_RESULT = WF.run_pack()
print('打包完成:', [str(p) for p in PACK_RESULT['built_paks']])
print('归档目录:', PACK_RESULT['release_dir'])
print('构建报告:', PACK_RESULT['summary_path'])
''').strip()


def build() -> Path:
    bundle_code = bundle_tswloc_modules()
    cells: list[dict] = []

    def add(kind: str, source: str) -> None:
        content = dedent(source).strip() + '\n'
        cell = {
            'cell_type': kind,
            'id': f'cell-{len(cells) + 1:02d}',
            'metadata': {},
            'source': content.splitlines(keepends=True),
        }
        if kind == 'code':
            compile(content, cell['id'], 'exec')
            cell['execution_count'] = None
            cell['outputs'] = []
        cells.append(cell)

    add('markdown', '''
    # TSW7 简体中文工作台 · V10 统一核心版（交互式分阶段运行）

    本 Notebook 与无人值守版、本地 Studio CLI **共用同一套 `tswloc/` 12 模块核心与 `tswloc.workflow.TranslationWorkflow`**，并自动内嵌完整源码（单文件自包含，无需在 Colab 安装仓库）。
    ''')

    specs = [
        ('1. 配置范围、策略、GPU 档位与审核开关', CONFIG_CELL),
        ('2. 载入自包含 tswloc v10 核心包并初始化 TranslationWorkflow', bundle_code + '\n\n' + INIT_CELL_TAIL),
        ('3. 启动主译 GPU 推理服务（G4 / A100 / L4 / T4 自适应）', SERVER_CELL),
        ('4. 档案准备与只读试译预览', PREVIEW_CELL),
        ('5a. 正式翻译（Stage 1 站名 + Stage 2 语境优先分模块 + 自动补漏）', TRANSLATE_CELL),
        ('5b. 异构二审（Tier0/Tier1 + 独立仲裁 + 可选长文润色）', REVIEW_CELL),
        ('6. 双门禁终检、打包（DLC / OfficialOverhaul / Mods / Assets）与发布归档', PACK_CELL),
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
    NOTEBOOK_OUT.write_text(json.dumps(notebook, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'Built notebook: {NOTEBOOK_OUT} ({len(cells)} cells)')
    return NOTEBOOK_OUT


if __name__ == '__main__':
    build()
