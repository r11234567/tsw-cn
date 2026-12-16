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
    refs = (ROOT/'reference_pass.py').read_text(encoding='utf-8')
    prepare = """
_data = (STRINGS,DLC_TABLES,MOD_TABLES,OFFICIAL_MEM,GLOSSARY)
prepare_references(globals(),_data,online=WEB_LOOKUP and not REVIEW_ONLY,limit=WEB_LIMIT)
print('预审清单',OUTPUT_DIR/'term_research.csv','官中例句',OUTPUT_DIR/'official_examples.csv')
"""
    calibrate = """
if (CALIBRATE or COMPARE_QUANTS) and not REVIEW_ONLY:
    calibrate_l4(globals(),_data)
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
    # TSW7 简体中文工作台 · L4 / 兼容 V5 输入

    1. 将 TSW7-V5-Input.zip 放到 MyDrive/TSW7-LocStudio/inputs/，有多个包时在第 1 节设置 INPUT_ZIP。第 2 节按 L4_PROFILE 载入参数。
    2. 默认 quality 使用 Qwen3.8-27B Q5_K_M，最多六路。throughput 是 Q4_K_M，最多八路，可续跑旧版 27B Q4。balanced 为 14B。切换模式后从第 1 节重新执行。
    3. 第 2 节离线预审，输出官中例句和待查术语。WEB_LOOKUP=True 时额外检索有限个公开术语，候选链接只写入 outputs/term_research.csv。已核实的新术语可放到 library/reviewed_terms.csv 再运行第 2 节。
    4. 第一次保持 CALIBRATE=False 和 COMPARE_QUANTS=False，先试译到第 4 节。校准使用相同的 192 个站名、96 条普通文本，跨量化比较额外下载多个模型并消耗 CU。第 5a 节正式翻译，第 5b 节由 Gemma 4 31B 审核高风险项。续审可保持 RUN_TAG 不变，设 REVIEW_ONLY=True 后运行 1、2、3、5b。
    5. 第 6 节生成 DLC 和 Mods 包，梅德韦资产单独打包。检查 outputs/fallback.csv 与 review_report.csv。游戏版本更新后重新提取。
    6. Windows 和付费 API 模式见仓库中的 studio.py。跨设备续跑需指定相同的 --run-tag，使用同一份输入并同步 library 下的记忆文件，避免两端同时写入。
    7. 发现缓存坏行会报告行号，5a 在 Drive 挂载目录回读本批译文并尝试补写缺失记录。旧版 5a 回读出错时保留原会话，按仓库 README 使用 recover_colab.py 核对待补数。
    ''')

    cell_specs = [
        ('1. 配置范围、模型切换与并发策略', rt['config']),
        ('2. 读取输入、预审待译文本、集中查词与核验官中例句', '\n\n'.join([rt['load'],locres_core,text_ops_core,rt['engine'],refs,prepare])),
        ('3. 启动 GPU 推理服务，按需校准并发和批量', rt['backend']+'\n\n'+bench+'\n'+calibrate),
        ('4. 计算待译队列（规则前置拆解/编组直出/词干聚类）并试译预览', rt['preview']),
        ('5a. 正式翻译并保存进度', rt['translate']),
        ('5b. Gemma 审校，断线后可单独续审', rt['review']),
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
