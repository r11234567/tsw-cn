import json
from pathlib import Path
from textwrap import dedent

ROOT = Path(__file__).resolve().parent
NOTEBOOK_OUT = ROOT / 'TSW7-Colab-L4-Studio.ipynb'


def load_sections(path: Path) -> dict[str, str]:
    text = path.read_text(encoding='utf-8')
    parts = text.split('# %% ')[1:]
    out = {}
    for part in parts:
        name, body = part.split('\n', 1)
        out[name.strip()] = body.strip()
    return out


def build():
    rt = load_sections(ROOT / 'colab_runtime.py')
    locres_core = (ROOT / 'locres.py').read_text(encoding='utf-8').split('\ndef asset_text(')[0].strip()
    text_ops_core = (ROOT / 'text_ops.py').read_text(encoding='utf-8').strip()

    cells = []

    def add(kind: str, source: str):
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
    # TSW7 简体中文动态工作台 · Colab L4 + Qwen4-35B-A3B

    本 Notebook 配合本地 `extract_pack.py` 生成的**内容寻址输入 ZIP**使用，所有译文、站名、模板和 Mod 状态均以持久化形式保存在你的 Google Drive `MyDrive/TSW7-LocStudio/` 下：
    - `inputs/`：上传 `TSW7-Full-Input.zip` 或增量的 `TSW7-Mods-Delta-Input.zip`。
    - `imports/`：可随时放入任意已有的汉化 `.pak`（如 `ZHLoc.pak`、自己或他人制作的补丁），将 `USE_IMPORTED_PAKS = True` 后自动按原文哈希校验拼装。
    - `library/`：持久化保存 `ai_tm.jsonl`、`station_tm.jsonl`、`template_tm.jsonl`、`manual_overrides.csv`、`curated_overrides.json`（可直接编辑的内置特例词典）和 `mod_state.json`。
    - `outputs/`：直接输出适配 `UserContent` 的 `TSW7-ZH-DLC.pak`（含梅德韦河谷线硬编码标题安全修补，不新增第 3 个包）与 `TSW7-ZH-Mods.pak`（不带 `_P` 后缀；Mods 默认自动挂载至本机已安装且未被改动的小型官方已汉化 DLC `.locres` 载体槽位，保留官方原文并注入全部 Mod 词条，100% 保证游戏加载且零冲突；无可用官方载体时自动回退为带 `.upluginmanifest`/`.ugc` 的独立插件包）。

    ### 常用场景参数速查（第 1 节）
    1. **先核对后修补 / 日常增量 / 导入精简补充包（当前默认设置）**：`REUSE_DRIVE_TM = True`、`AUTO_HEAL_DRIVE_TM = True`、`USE_TEMPLATE_COMPRESSION = False`（默认关闭数字挖空压缩以保证完整语境高质量翻译）、`BATCH_ROWS = 10`、`MAX_BATCH_CHARS = 1200`、`PARALLEL_SLOTS = 2`（L4 `-np 2 -c 12288` 单槽 6144 tokens + `--cache-ram 4096` Prefix Cache + 本机缓冲同步 Drive，防截断、稳且快；A100 等高显存可调至 3~4）。
    2. **从零全新强制重译**：将 `REUSE_DRIVE_TM = False`，并改一个新的 `RUN_TAG`（例如 `'fresh-20261213'`）；断线重连后保持同一 `RUN_TAG` 不变即可无缝续跑。
    3. **只更新了几个 Mod**：在本机运行 `python extract_pack.py --only-mods <Mod名>` 或 `--changed-mods`，上传生成的 Delta ZIP 并保持 `MERGE_PREVIOUS_MODS = True`，即可只翻新 Mod、自动同步清理已卸载 Mod 与纠偏，并合并输出完整 `TSW7-ZH-Mods.pak`。
    4. **指定 DLC 强制重译 / 删除排除 / 库清理**：设置 `FORCE_RETRANSLATE_PAKS = ['Neckartalbahn']`、`EXCLUDE_DLC_PAKS = [...]`、`PRUNE_LIBRARY_TO_CURRENT = True`（安全拦截：仅在 `full + all` 模式下生效，清理前轮转保留多份 `.jsonl.bak`）。
    5. **只拼装 `imports/*.pak` 或手工修改 `manual_overrides.csv`**：运行第 1、2 节后**直接跳到第 6 节**即可无 GPU 秒级重打 PAK 并输出变动表对比与 QA 复核表。
    6. **方案 B+ AI 二审校对（默认已开启，一轮快翻 + 精准 `low` 思考二审，整体控制在 <=1.5x 耗时）**：Stage 1–3 全程关闭思考稳态直出；第 5 节末尾自动以 `AI_REVIEW_SCOPE = 'prose'`、`AI_REVIEW_BATCH_ROWS = 4`、`AI_REVIEW_REASONING_EFFORT = 'low'` 仅对长散文（`>=55` 字符且 `>=8` 词，自动跳过单句 `Drive this...` 模板简介）、创意带车次短标题（如 `1P07 - Saturday Night Crawl`）与告警/漂移项启用轻量思考润色（若检测到 `llama-server` 的 `json_schema` 与思考冲突会自动回退纯 JSON 容错解析）；支持 `library/ai_review_done.jsonl` 断点续审且修改明细写入 `outputs/ai_review_changes.csv`；不需要二审时在第 1 节改 `AI_REVIEW_ENABLED = False` 即可。
    ''')

    cell_specs = [
        ('1. 配置范围、复用/重译策略与并发参数', rt['config']),
        ('2. 挂载 Drive、读取输入 ZIP 并加载动态译文引擎', rt['load'] + '\n\n' + locres_core + '\n\n' + text_ops_core + '\n\n' + rt['engine']),
        ('3. 检测 GPU 并启动 Qwen4-35B-A3B 服务（L4 推荐 2 路大上下文并发）', rt['backend']),
        ('4. 计算待译队列（自动核对缓存坏条/拆解）并试译预览', rt['preview']),
        ('5. 先核对后修补：三阶段并发翻译、清理坏缓存并前后对比', rt['translate']),
        ('6. 校验、合并并导出 TSW7-ZH-DLC.pak 与 TSW7-ZH-Mods.pak', rt['pack_lib'] + '\n\n' + rt['pack_run']),
    ]

    for title, code in cell_specs:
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


if __name__ == '__main__':
    build()
