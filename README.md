# TSWLoc Studio · Train Sim World 7 简体中文工作台

从本地游戏提取 DLC 和 Mod 文本，在本机或 Colab 完成翻译、二审、仲裁与打包。两个 Notebook 和本机 Studio 共用 [TranslationWorkflow](tswloc/workflow.py)。输入 ZIP 包含提取时的文库快照。

## 生成 DLC 输入

在 Windows 仓库根目录使用 Python 3.11 或更高版本。将 [repak](https://github.com/trumank/repak/releases) 的 `repak.exe` 放入 `tools/`。程序会尝试发现 Steam 游戏路径，也可指定 `--core-dir`、`--dlc-dir`、`--mod-dir`。

~~~powershell
python -m pip install requests tqdm
python check_kb.py --audit-dicts
python extract_pack.py --mode dlc --out output/TSW7-DLC-Input.zip
$job = @('--input', 'output/TSW7-DLC-Input.zip', '--work', 'output/v10/work', '--run-tag', 'v10-dlc-01')
python studio.py plan @job
~~~

要同时提取 Mod，改用 `--mode all`。增量 Mod 提取使用 `--changed-mods` 或 `--only-mods`，二者只能选一个。重新提取前检查 [官中筛选策略](kb/policies/dlc_selection.json) 及 [审计数据](data/)。导入新的官中审计结果会更新数据，请先运行 `python import_official_audit.py --help` 确认输入和输出路径。

## 运行翻译

### Colab

1. 上传 [交互版](TSW7-Colab-L4-Studio.ipynb) 或 [无人值守版](TSW7-Colab-Unattended-Full.ipynb)。选择 GPU 运行时。
2. 使用 Google Drive 时，把输入 ZIP 放到 `MyDrive/TSW7-LocStudio/inputs/`。如果有多个 ZIP，建议显式填写 `INPUT_ZIP`。默认 `AUTO_LATEST` 取最后修改的 ZIP。
3. 新一轮全量翻译使用新的 `RUN_TAG`，关闭历史记忆复用。中断续跑保持输入 ZIP 和标签不变。仅二审模式 `REVIEW_ONLY` 跳过初译，不会补齐漏译。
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
python -m tools.audit_paks --input output/TSW7-DLC-Input.zip --dlc-pak output/v10/work/outputs/TSW7-ZH-DLC.pak --out output/audit_report.csv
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
|[data](data/)|官方修复、重译清单、按键决策和参考来源策略|
|[tools](tools/)|本机安装、基准测试、官中审计和 PAK 核对工具|
|[tests](tests/)|现行回归、打包回读和历史兼容测试|
|[eval](eval/)|独立金标与历史问题回归|
|[archive_legacy](archive_legacy/)|旧运行时、TXT 流程、返修脚本和显式选择的 V9 对照工具|

原根目录的词典文件移至 `kb/dictionaries/`，四份审计和策略输入移至 `data/`。旧的 `audit_repair.py` 离线读包功能由 `tools.audit_paks` 提供。旧版自动返修和 TXT 打包仅保留作历史对照，请勿用来生成 V10 正式包。

本项目基于 [MIT License](LICENSE) 开源。
