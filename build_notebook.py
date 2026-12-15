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
    bench = (ROOT / 'benchmark.py').read_text(encoding='utf-8')
    calibrate = """
if CALIBRATE:
    profiles = [(2,1200),(2,1800),(3,1800)] if active_slots>=2 else [(1,1200),(1,1800)]
    result = sweep(globals(),(STRINGS,DLC_TABLES,MOD_TABLES,OFFICIAL_MEM,GLOSSARY),
                   base_url,chosen,active_slots,profiles,OUTPUT_DIR/'bench')
    if result is None:
        raise RuntimeError('各组通过率均低于 90%，请先检查测速样本和日志')
    active_slots, MAX_BATCH_CHARS = result['slots'], result['chars']
"""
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
    # TSW7 简体中文工作台 · V5 / Colab L4

    1. 将 TSW7-V5-Input.zip 放到 MyDrive/TSW7-LocStudio/inputs/，有多个包时在第 1 节设置 INPUT_ZIP。第 2 节按 L4_PROFILE 载入参数。
    2. balanced 使用 Qwen3-14B Q4_K_M、三路并发、关闭思考和异构二审。legacy 使用第 1 节的旧模型配置。
    3. 首次建议将 CALIBRATE 设为 True，运行到第 3 节。比较相同的 96 个站名和 48 个普通任务。查看 outputs/bench 下的样本、耗时和 GPU 记录。测速消耗 CU，测试输出不写入正式记忆。通过率只表示通过程序检查。
    4. 第 4 节预览后再执行第 5 节。断线续跑保持同一 RUN_TAG 并关闭重复测速。首次默认隔离历史记忆和外部 PAK。可将已审定的分包 CSV 放到 library/scoped_overrides.csv。
    5. 第 6 节生成 DLC 和 Mods 包，梅德韦资产单独打包。检查 outputs/fallback.csv 与 review_report.csv。游戏版本更新后重新提取。
    6. Windows 和付费 API 模式见仓库中的 studio.py。跨设备续跑需同步同一份输入和 library 下的记忆文件，避免两端同时写入。
    ''')

    cell_specs = [
        ('1. 配置范围、模型切换与并发策略', rt['config']),
        ('2. 挂载 Drive、读取输入 ZIP 与三层静态词典引擎', rt['load'] + '\n\n' + locres_core + '\n\n' + text_ops_core + '\n\n' + rt['engine']),
        ('3. 启动 GPU 推理服务，按需校准并发和批量', rt['backend']+'\n\n'+bench+'\n'+calibrate),
        ('4. 计算待译队列（规则前置拆解/编组直出/词干聚类）并试译预览', rt['preview']),
        ('5. 并发翻译、站名复用与可选二审', rt['translate']),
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
