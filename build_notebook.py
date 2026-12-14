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
    # TSW7 简体中文动态工作台 · Colab L4 + Qwen3.8-27B / Gemma 4 31B

    本 Notebook 配合本地 `extract_pack.py` 与 `glossary_workbench.py` 生成的**内容寻址输入 ZIP + 三层静态词典（L1/L2/L3）**使用，主力翻译采用 **Qwen3.8-27B（纯文本 `--no-mmproj`）**，异构二审采用 **Gemma 4 31B（纯文本 `--no-mmproj`）**，全程零付费 API；所有译文、站名、模板和 Mod 状态均以持久化形式保存在你的 Google Drive `MyDrive/TSW7-LocStudio/` 下：
    - `inputs/`：上传 `TSW7-Full-Input.zip` 或增量的 `TSW7-Mods-Delta-Input.zip`。
    - `imports/`：可随时放入任意已有的汉化 `.pak`（如 `ZHLoc.pak`、自己或他人制作的补丁），将 `USE_IMPORTED_PAKS = True` 后自动按原文哈希校验拼装。
    - `library/`：持久化保存 `ai_tm.jsonl`（含领域隔离缓存与 `Stage 1 -> Stage 3` 站名反哺）、`station_tm.jsonl`、`template_tm.jsonl`、`manual_overrides.csv`、`curated_overrides.json`、`dictionaries/`（可编辑 L1/L2/L3 词典）和 `mod_state.json`。
    - `outputs/`：直接输出适配 `UserContent` 的 `TSW7-ZH-DLC.pak`（含梅德韦河谷线硬编码标题安全修补，不新增第 3 个包）与 `TSW7-ZH-Mods.pak`（不带 `_P` 后缀；Mods 默认自动挂载至本机已安装且未被改动的小型官方已汉化 DLC `.locres` 载体槽位，保留官方原文并注入全部 Mod 词条，100% 保证游戏加载且零冲突；无可用官方载体时自动回退为带 `.upluginmanifest`/`.ugc` 的独立插件包）。

    ### 常用场景参数速查（第 1 节）
    1. **v3 稠密双模型高质路线（当前默认设置）**：`MODEL = 'qwen3.8-27b'`（`--no-mmproj`，L4 默认 `PARALLEL_SLOTS = 2` / `-np 2 -c 12288`，显存吃紧时自动降级到 1 路）、`AI_REVIEW_MODEL = 'gemma4-31b'`（`--no-mmproj`，第 5 节末尾自动释放一审服务、清盘下载并切换至 Gemma 4 31B 异构校对）、`REUSE_DRIVE_TM = True`、`AUTO_HEAL_DRIVE_TM = True`、`BATCH_ROWS = 10`、`MAX_BATCH_CHARS = 1200`；结构化股道（`kolej`/`Platform`/`Siding`/`Portal`）与编组公式（`2x CD 750 + 15x Roos [Wood]`）前置拆解/直出，专码（北美 7 字母/信号机/车辆代号）自动占位锁死，Stage 3 按词干聚类（`Open/Close` 同批）并注入 `ctx` 微上下文与作用域隔离词典。
    2. **从零全新强制重译**：将 `REUSE_DRIVE_TM = False`，并改一个新的 `RUN_TAG`（例如 `'v3-dense-20261214'`）；断线重连后保持同一 `RUN_TAG` 不变即可无缝续跑。
    3. **只更新了几个 Mod**：在本机运行 `python extract_pack.py --only-mods <Mod名>` 或 `--changed-mods`，上传生成的 Delta ZIP 并保持 `MERGE_PREVIOUS_MODS = True`，即可只翻新 Mod、自动同步清理已卸载 Mod 与纠偏，并合并输出完整 `TSW7-ZH-Mods.pak`。
    4. **指定 DLC 强制重译 / 删除排除 / 库清理**：设置 `FORCE_RETRANSLATE_PAKS = ['Neckartalbahn']`、`EXCLUDE_DLC_PAKS = [...]`、`PRUNE_LIBRARY_TO_CURRENT = True`（安全拦截：仅在 `full + all` 模式下生效，清理前轮转保留多份 `.jsonl.bak`）。
    5. **只拼装 `imports/*.pak` 或手工修改 `manual_overrides.csv`**：运行第 1、2 节后**直接跳到第 6 节**即可无 GPU 秒级重打 PAK 并输出变动表对比与 QA 复核表。
    6. **高危精准异构二审（`AI_REVIEW_SCOPE = 'risky'`，默认开启）**：一轮 `qwen3.8-27b` 关闭思考稳态直出后，自动切换 `gemma4-31b`（或可选 `'gemma4-12b'` / `'same'`）对高危短操作指令（`Unisolate`/`Deactivate`/`Bumper`/`AC`/`Shoes`/`Blind`/`Switch` 等）、含全大写缩写/括号专码条、带车次创意短标题以及软告警条（`bare_foreign_word`、`unsolicited_paren_gloss`、`station_drift` 等）开启轻量思考校对；不需要二审时在第 1 节改 `AI_REVIEW_ENABLED = False` 即可。
    ''')

    cell_specs = [
        ('1. 配置范围、模型切换与并发策略', rt['config']),
        ('2. 挂载 Drive、读取输入 ZIP 与三层静态词典引擎', rt['load'] + '\n\n' + locres_core + '\n\n' + text_ops_core + '\n\n' + rt['engine']),
        ('3. 检测 GPU 并启动 Qwen3.8-27B 纯文本服务（不载 mmproj）', rt['backend']),
        ('4. 计算待译队列（规则前置拆解/编组直出/词干聚类）并试译预览', rt['preview']),
        ('5. 并发翻译、Stage1 站名反哺与 Gemma 4 31B 异构二审', rt['translate']),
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
