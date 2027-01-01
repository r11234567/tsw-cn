# TSWLoc Studio · Train Sim World 7 简体中文工作台

从本地游戏提取 DLC 和 Mod 文本，在本机或 Colab 完成翻译、二审、仲裁与打包。两个 Notebook 和本机 Studio 共用 [TranslationWorkflow](tswloc/workflow.py)。输入 ZIP 包含提取时的文库快照。

## 生成 DLC 输入

在 Windows 仓库根目录使用 Python 3.11 或更高版本。将 [repak](https://github.com/trumank/repak/releases) 的 `repak.exe` 放入 `tools/`。程序会尝试发现 Steam 游戏路径，也可指定 `--core-dir`、`--dlc-dir`、`--mod-dir`。

~~~powershell
python -m pip install requests tqdm
python check_kb.py --audit-dicts
python extract_pack.py --mode dlc --out tsw-cn/inputs/TSW7-DLC-Input.zip
$job = @('--input', 'tsw-cn/inputs/TSW7-DLC-Input.zip', '--run-tag', 'v10-dlc-01')
python studio.py plan @job
~~~

要同时提取 Mod，改用 `--mode all`。增量 Mod 提取使用 `--changed-mods` 或 `--only-mods`，二者只能选一个。重新提取前检查 [官中筛选策略](kb/policies/dlc_selection.json) 及 [审计数据](data/)。导入新的官中审计结果会更新数据，请先运行 `python import_official_audit.py --help` 确认输入和输出路径。

## 运行翻译

### 断点续跑和跨批次复用

工作目录默认是本机仓库下的 `tsw-cn/` 或 Colab 的 `MyDrive/tsw-cn/`。旧工作目录不读取、不迁移。输入包放在 `inputs/`，翻译记忆在 `library/`，每批的断点和报告在 `outputs/runs/`。本机提取缓存写在 `tsw-cn/cache/extract/`。Colab 跨会话续跑要保持 `SAVE_TO_DRIVE=True`。

| 想做什么 | 怎么设置 |
| --- | --- |
| 断线后续跑 | 工作目录、`RUN_TAG` 和 ZIP 内容保持不变。文件改名不影响进度。 |
| 开新批次，沿用译文 | 换一个 `RUN_TAG`，设 `TSW_CN_REUSE_TM=1`。同一输入的历史译文和站名可复用，本批次已保存的版本优先。 |
| 重新提取 ZIP 后复用 | 保留工作目录，设 `TSW_CN_REUSE_TM=1` 或加 `--reuse-drive-tm`。即使批次名相同，也要按新输入逐条复检。 |
| 开新批次，重新翻译 | 换一个 `RUN_TAG`，设 `TSW_CN_REUSE_TM=0`。只关闭跨批次复用会保留本批次进度。 |

在创建工作流前设置环境变量。PowerShell 用 `$env:TSW_CN_REUSE_TM = '1'`，Notebook 在配置格用 `import os` 和 `os.environ['TSW_CN_REUSE_TM'] = '1'`。改成 `'0'` 可明确关闭。命令行 `--reuse-drive-tm`、`--no-reuse-drive-tm` 或 Python 显式设置优先于环境变量。未设置时沿用输入包、文库的策略，仓库默认关闭。官中记忆另行控制。

查看启动摘要中的 `run_tag`、`input_sha`、`reuse_tm` 和 `cache_hits`。`resumed` 表示同批次同输入命中的译文数，`reused` 表示采用其他批次或其他输入的译文数。切换入口时请显式使用相同的 `--run-tag` 或 `RUN_TAG`。有多个 ZIP 时建议明确指定 `--input` 或 `INPUT_ZIP`。

跨 ZIP 复用时，新词典定译优先。普通译文按原文、包、角色、模块、参考信息和命中术语等复检。没有上下文指纹的旧记录只考虑同包同角色同模块、无额外语境和术语的非隔离初译。必审项重新处理，站名按作用域和地区复检，班次和股道重新拼装。采用的记录保存来源批次与输入标识。

站名和初译按成功的小批次落盘。二审和润色中断后，完全相同的模型请求可重用已校验的响应，仍须执行写回检查。仲裁的待办和裁决单独保存。正在请求、尚未写盘的部分会重试。更换批次或 ZIP 后不会继承审核通过记录。未决必审项继续阻止正式打包。

### 长文本、站名失败与必审提案

- Stage 2 优先使用传入的 `token_counter`，缺省时估算输入并预留回复和模板空间。长单条按需移除滚动窗口、邻句、重试旧稿、包档案和德文参考，保留原文、占位符和术语。仍超限的 ID 记录在 `budget_blocked`，其他任务继续保存。增大模型实际上下文并同步 `context_tokens` 后续跑。
- Stage 3 二审、仲裁和润色共享上述预算。每批按实际系统提示、档案、完整 JSON、回复预留和模板开销计算。条数和 `max_batch_chars` 限制多条请求。单条可超过字符上限，仍受上下文限制。服务端返回明确的超窗 400 或请求过大的 413 时自动拆批。单条精简可选参考后仍失败会列入审校结果的 `budget_blocked`，不会标记完成。必审或待裁决项继续阻止发布，普通润色失败保留现有译文。
- 二审、仲裁、润色和打包共享同一套最终译文处理。标点和格式先统一再送审，打包仍按实际输出核验。旧的审核记录若与最终译文不一致，需重新审校。
- 站名重试失败后，最多用三条班次或股道原文辅助重译。每个站名缓存键关联的未完成任务超过 `station_fallback_limit`（默认 50）时，整组暂缓，其他任务继续。后续轮次重试站名，耗尽轮次仍未解决时在 `blocked_stations` 列出站名和任务数，阻止自动发布。小范围整句回退仍须必审。命令行用 `--station-fallback-limit 0` 可关闭整句回退。
- `arbiter_enabled` 控制常规改写筛查。`allow_shared_arbiter` 默认为 `None`，跟随该开关。关闭常规仲裁时，必审提案保留在队列中，默认不会调用二审客户端裁决。提供单独的 `arbiter_client` 或显式设 `allow_shared_arbiter=True` 后续跑二审。独立客户端是否使用不同模型取决于实际配置。待裁决数量见 `arbiter.deferred`。
- 计划摘要的 `context` 统计含逐表信息、邻句的原文数及带邻句的任务数。旧 ZIP 仍可运行，缺少逐表数据的短词只在能定位到同包同表唯一位置时尝试恢复邻句。完整的德文及位置证据需要重新提取。

### Colab

1. 上传 [交互版](TSW7-Colab-L4-Studio.ipynb) 或 [无人值守版](TSW7-Colab-Unattended-Full.ipynb)。选择 GPU 运行时。
2. 使用 Google Drive 时，把输入 ZIP 放到 `MyDrive/tsw-cn/inputs/`。如果有多个 ZIP，建议显式填写 `INPUT_ZIP`。默认 `AUTO_LATEST` 取最后修改的翻译输入包，跳过损坏的 ZIP 和无关文件。
3. 在配置格核对 `RUN_TAG` 和复用开关。仅二审模式 `REVIEW_ONLY` 跳过初译，不会补齐漏译。
4. 在交互版按顺序执行，或用无人值守版全部运行。核对 `releases/` 下的成品及 `RUN_SUMMARY.md`。

Notebook 已内嵌核心模块。改动 Python 核心后须重新生成两本。只改文库时，重新提取 ZIP 才会带入新的快照。

### 本机 Studio

下列 PowerShell 示例沿用前面的 `$job`。请将包名替换成输入中实际存在的 DLC。

~~~powershell
python studio.py plan @job --pak BRClass805
python -m tools.setup_4060
python studio.py bench @job --mode 4060 --pak BRClass805
python studio.py run @job --mode 4060 --pak BRClass805
python studio.py pack @job
~~~

`tools.setup_4060` 会下载本机推理组件和模型。已有服务时可传入 `--endpoint http://127.0.0.1:8080`。Studio 的自动二审默认只在托管 L4 模式启用。4060、外部端点或商业模式产生的必审项，请以相同输入、工作目录及标签在支持二审的流程中完成。全量正式打包前去掉 `--pak`。

商业模式支持 OpenAI 兼容接口、Gemini 和 Anthropic。先用 `plan` 查看范围。付费运行需要明确指定 `--mode api --send --pak`、模型、预算和每百万输入与输出的价格。密钥通过对应服务的环境变量提供。使用 `--max-calls` 限制调用次数。请勿把密钥写进仓库。

## 复核与发布

- **站名和参考资料**　低置信度起讫站会让关联车次进入风险二审。德文 `de` 作为 `ref` 提供给模型。铁路释义 `rail_ref` 来自输入中的提示、原有已查证的区域资料，或工作目录 `library/reviewed_terms.csv` 的审批记录。CSV 字段为 `region,term,zh,url,approved`，需 HTTPS 来源和 `approved=yes`。参考资料不直接写入译文。
- **维基档案**　默认关闭。开启 `DOSSIER_ENABLED` 或 `--web-lookup` 后，模型根据包名和样例提出词条，程序向维基百科请求词条摘要。请求只携带查询词和 API 参数。模型只可核准实际返回的候选。断网、空证据、全部被否决或旧版无来源缓存均不能为翻译提供已核实背景。可在本次运行目录的 `dossiers/` 查阅来源和摘要。
- **必审改译**　候选进入 `ai_review_proposals.csv` 后仍是待办。启用仲裁时，明确接受或改写且通过规则检查后才会写回。明确保留旧译也会记录裁决。未裁决或规则拦截时检查 `mandatory_audit_state.json` 与 `pending_arbiter.json`，恢复二审并重新运行。成功写回的译文在出包前还会核对内容摘要。
- **诊断包**　显式使用 `--partial` 或 `ALLOW_PARTIAL_PACK` 时，文件名带 `DIAGNOSTIC-`，单独写入本次运行的 `diagnostics/`，不要作为正式版本发布。无人值守模式对少量普通漏译的有限回退仍须通过必审检查。
- **续跑与回滚**　工作目录的 `library/` 存放翻译记忆和人工覆盖，`outputs/runs/` 保存本批次报告。不要跨输入复制审核台账。旧译文不会因为代码升级而被自动纠正。保留旧批次可供复核。

## 工具和验证

辅助工具从仓库根目录用 `python -m tools.模块名` 调用。离线核对会解包并检查文本、哈希和结构。

~~~powershell
python -m tools.audit_paks --input tsw-cn/inputs/TSW7-DLC-Input.zip --dlc-pak tsw-cn/outputs/TSW7-ZH-DLC.pak --out output/audit_report.csv
python -m tools.qa_check --help
python -m tools.glossary_workbench --help
~~~

提交前可按以下顺序验证。测试使用模拟模型和临时小包，本机须有 repak。金标脚本不传预测结果时只验证参考译文。

~~~powershell
$env:PYTHONUTF8 = '1'
python -B build_notebook.py
python -B build_unattended_notebook.py
python -B -m unittest discover
python -B check_kb.py --audit-dicts
python -B eval/run_regression.py
python -B eval/score_golden.py
~~~

## 仓库布局

|位置|用途|
|---|---|
|[tswloc](tswloc/)|提取后的翻译、审核、状态管理及打包核心|
|[kb](kb/)|提示词、示例、规则、策略和[词典](kb/dictionaries/)|
|[词典清洗待办与验收](docs/dictionary-cleanup.md)|站名缺口与优先级、L3 覆盖、短句和歧义词、固定中文及[覆盖核验工具](tools/audit_dictionary_coverage.py)|
|[data](data/)|官方修复、重译清单、按键决策和参考来源策略|
|[tools](tools/)|本机安装、基准测试、官中审计和 PAK 核对工具|
|[tests](tests/)|现行回归、打包回读和历史兼容测试|
|[eval](eval/)|独立金标与历史问题回归|
|[archive_legacy](archive_legacy/)|旧运行时、TXT 流程、返修脚本和显式选择的 V9 对照工具|

原根目录的词典文件移至 `kb/dictionaries/`，四份审计和策略输入移至 `data/`。旧的 `audit_repair.py` 离线读包功能由 `tools.audit_paks` 提供。旧版自动返修和 TXT 打包仅保留作历史对照，请勿用来生成 V10 正式包。

本项目基于 [MIT License](LICENSE) 开源。
