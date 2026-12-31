"""Build the self-contained 2-cell unattended Colab notebook (TSW7-Colab-Unattended-Full.ipynb).

Shares the exact same bundled `tswloc/` 12-module package & `TranslationWorkflow.run_unattended()` orchestrator.
Zero dependency on the archived legacy monolithic runtime.
"""
from __future__ import annotations

import json
from pathlib import Path
from textwrap import dedent

from build_notebook import bundle_tswloc_modules

ROOT = Path(__file__).resolve().parent
NOTEBOOK_OUT = ROOT / 'TSW7-Colab-Unattended-Full.ipynb'

UNATTENDED_CELL1 = dedent('''
import shutil
import time
from pathlib import Path

# === TSW7 v10 无人值守全自动配置 ===
GPU_TIER = 'auto'
L4_QUANT = 'Q5_K_M'
SCOPE = 'all'
INPUT_ZIP = 'AUTO_LATEST'
RUN_TAG = 'studio-v10-clean-Q5_K_M'

# 同一 RUN_TAG 和输入包自动续跑。取消下面两行注释可跨批次、跨 ZIP 复用通过复检的译文。
# import os
# os.environ['TSW_CN_REUSE_TM'] = '1'
REUSE_OFFICIAL_TM = None
USE_GLOSSARY_EXACT = True
DOSSIER_ENABLED = False
REVIEW_ONLY = False
AI_REVIEW_ENABLED = True
AI_REVIEW_SCOPE = 'risky'
AI_REVIEW_TIERED = True
GEMMA_FAST_REVIEW = True
AI_REVIEW_ARBITER_ENABLED = True  # 常规仲裁筛查
ALLOW_SHARED_ARBITER = None  # 默认跟随常规仲裁开关。False 时须另配 arbiter_client 才会请求裁决。
STATION_FALLBACK_LIMIT = 50  # 每个未译站名允许整句回退的最大关联任务数
LONG_PROSE_POLISH_ENABLED = False
REVIEW_STAGE_PROPOSALS = True
MAX_BATCH_CHARS = 3800  # 初译与审校共用的多条请求 JSON 字符上限
INCLUDE_BINARY_PATCHES = True
MERGE_PREVIOUS_MODS = True
STRICT_P1_GATE = True
UNATTENDED_MAX_HEAL_ROUNDS = 4
UNATTENDED_MAX_RECOVERIES = 2
UNATTENDED_STUBBORN_FALLBACK_MAX = 50
UNATTENDED_AUTO_UNASSIGN = True
UNATTENDED_UNASSIGN_FLUSH_SEC = 15
UNATTENDED_RELEASE_PREFIX = 'v10-clean-auto'
SAVE_TO_DRIVE = True
LOCAL_WORK_DIR = 'tsw-cn'
LLAMA_SERVER_BIN = 'llama-server'
REPAK_BIN = 'repak'

try:
    from google.colab import drive, files
except ImportError:
    drive = files = None

IN_COLAB = files is not None and Path('/content').is_dir()
if IN_COLAB and SAVE_TO_DRIVE:
    drive.mount('/content/drive')
    WORK_ROOT = Path('/content/drive/MyDrive/tsw-cn')
else:
    WORK_ROOT = Path(LOCAL_WORK_DIR).expanduser().resolve()

INPUT_DIR = WORK_ROOT / 'inputs'
INPUT_DIR.mkdir(parents=True, exist_ok=True)
LOCAL_CACHE = (Path('/content') if IN_COLAB else Path.home() / '.cache') / 'tsw-cn'
LOCAL_CACHE.mkdir(parents=True, exist_ok=True)

INPUT_FILE = resolve_input_zip(WORK_ROOT, INPUT_ZIP)
GPU_NAME, GPU_PROFILE = detect_gpu_tier(GPU_TIER)
EFFECTIVE_MAIN_MODEL = GPU_PROFILE['main_model']
EFFECTIVE_REVIEW_MODEL = GPU_PROFILE['review_model']
_FORCED_SLOTS = GPU_PROFILE['slots']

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
    reuse_official_tm=REUSE_OFFICIAL_TM,
    use_glossary_exact=USE_GLOSSARY_EXACT,
    dossier_enabled=DOSSIER_ENABLED,
    review_enabled=AI_REVIEW_ENABLED,
    review_scope=AI_REVIEW_SCOPE,
    review_tiered=AI_REVIEW_TIERED,
    review_fast=GEMMA_FAST_REVIEW,
    arbiter_enabled=AI_REVIEW_ARBITER_ENABLED,
    allow_shared_arbiter=ALLOW_SHARED_ARBITER,
    station_fallback_limit=STATION_FALLBACK_LIMIT,
    polish_enabled=LONG_PROSE_POLISH_ENABLED,
    stage_proposals=REVIEW_STAGE_PROPOSALS,
    include_binary_patches=INCLUDE_BINARY_PATCHES,
    merge_previous_mods=MERGE_PREVIOUS_MODS,
    strict_p1_gate=STRICT_P1_GATE,
    max_heal_rounds=UNATTENDED_MAX_HEAL_ROUNDS,
    max_recoveries=UNATTENDED_MAX_RECOVERIES,
    stubborn_fallback_max=UNATTENDED_STUBBORN_FALLBACK_MAX,
    max_workers=_FORCED_SLOTS,
    context_tokens=GPU_PROFILE['ctx_per_slot'],
    max_batch_chars=MAX_BATCH_CHARS,
    review_max_workers=GPU_PROFILE['review_slots'],
    release_prefix=UNATTENDED_RELEASE_PREFIX,
)
WF = TranslationWorkflow(CFG)
SERVER_MGR = LlamaServerManager(
    binary=_llama_bin,
    cache_dir=LOCAL_CACHE,
    drive_models_dir=(WORK_ROOT / 'models') if SAVE_TO_DRIVE else None,
    env_extra=_llama_env,
    auto_bootstrap=IN_COLAB,
)
if not REVIEW_ONLY:
    WF.main_client = SERVER_MGR.start(
        EFFECTIVE_MAIN_MODEL,
        quant=L4_QUANT if 'qwen3.8' in EFFECTIVE_MAIN_MODEL else None,
        slots=_FORCED_SLOTS,
        ctx_per_slot=GPU_PROFILE['ctx_per_slot'],
        reasoning_effort='off',
    )
    if DOSSIER_ENABLED:
        WF.prepare_dossiers()
    print('试译预览:', len(WF.preview(max_rows=6)))
print(f'无人值守初始化完成 | GPU={GPU_NAME} | kb_sha256={WF.kb.sha256[:12]} | plan={WF.plan_summary()}')
''').strip()

UNATTENDED_CELL2 = dedent('''
import os

def _ensure_stage_model(model_kind: str, slots_override: int | None = None, force_restart: bool = False):
    if model_kind == 'review':
        if not AI_REVIEW_ENABLED:
            return WF.main_client
        target_model = EFFECTIVE_REVIEW_MODEL
        target_slots = int(slots_override or GPU_PROFILE['review_slots'])
        effort, budget = 'low', 512
        quant = None
    else:
        target_model = EFFECTIVE_MAIN_MODEL
        target_slots = int(slots_override or _FORCED_SLOTS)
        effort, budget = 'off', 0
        quant = L4_QUANT if 'qwen3.8' in target_model else None

    if (
        not force_restart
        and SERVER_MGR.active_model == target_model
        and SERVER_MGR.active_slots == target_slots
        and SERVER_MGR.proc is not None
        and SERVER_MGR.proc.poll() is None
    ):
        return WF.review_client if model_kind == 'review' else WF.main_client
    SERVER_MGR.stop()
    time.sleep(2)
    cli = SERVER_MGR.start(
        target_model,
        quant=quant,
        slots=target_slots,
        ctx_per_slot=GPU_PROFILE['ctx_per_slot'],
        reasoning_effort=effort,
        reasoning_budget=budget,
    )
    if model_kind == 'review':
        WF.active_review_max_workers = int(SERVER_MGR.active_slots or target_slots)
    else:
        WF.active_max_workers = int(SERVER_MGR.active_slots or target_slots)
    return cli

def _on_recover(stage_name: str, action: str, reason: str):
    print(f'[自动恢复] stage={stage_name} action={action} reason={reason}', flush=True)

def _on_finalize(hard_err):
    try:
        SERVER_MGR.stop()
    except Exception:
        pass
    if IN_COLAB and UNATTENDED_AUTO_UNASSIGN and not isinstance(hard_err, KeyboardInterrupt):
        print(f'[收尾] 等待 {UNATTENDED_UNASSIGN_FLUSH_SEC}s 同步 Google Drive...', flush=True)
        try:
            os.sync()
        except Exception:
            pass
        time.sleep(UNATTENDED_UNASSIGN_FLUSH_SEC)
        try:
            if SAVE_TO_DRIVE and drive is not None:
                drive.flush_and_unmount()
        except Exception as e:
            print(f'[收尾] flush_and_unmount 提示: {e}', flush=True)
        try:
            from google.colab import runtime as _rt
            _rt.unassign()
        except Exception as e:
            print(f'[收尾] runtime.unassign() 失败: {e}', flush=True)

RESULT = WF.run_unattended(
    review_only=REVIEW_ONLY,
    on_ensure_stage_model=_ensure_stage_model,
    on_recover=_on_recover,
    on_finalize=_on_finalize,
)
print('无人值守完成:', RESULT['pack']['release_dir'], [p.name for p in RESULT['pack']['built_paks']])
''').strip()


def build_unattended() -> Path:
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
    # TSW7 简体中文工作台 · V10 无人值守全自动版（点「全部运行」即可挂机）

    与交互版 Notebook 和本地 Studio CLI **共用同一套自包含 `tswloc/` 12 模块核心与 `TranslationWorkflow.run_unattended()`**。
    - Cell 1：载入 `tswloc`、挂载 Drive、加载输入包与内嵌 `kb/` 快照、按 GPU 档位启动主译服务并预览。
    - Cell 2：执行 `WF.run_unattended()`（一译+自动补漏+异常自愈 → 异构二审+仲裁+可选润色 → 审后回补 → Fail-Closed 双门禁 → DLC/Overhaul/Mods/Assets 打包与归档 → 刷盘后自动销毁 Runtime）。
    ''')
    add('markdown', '## Cell 1：全自动初始化、挂载 Drive、启动模型并试译')
    add('code', bundle_code + '\n\n' + UNATTENDED_CELL1)
    add('markdown', '## Cell 2：无人值守闭环（翻译 → 补漏 → 二审/仲裁/润色 → 打包归档 → 销毁 Runtime）')
    add('code', UNATTENDED_CELL2)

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
    print(f'Built unattended notebook: {NOTEBOOK_OUT} ({len(cells)} cells)')
    return NOTEBOOK_OUT


if __name__ == '__main__':
    build_unattended()
