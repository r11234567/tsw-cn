# TSWLoc Studio · Train Sim World 7 简体中文工作台

从本机游戏提取 DLC 和 Mod 文本，复用经过筛选的官中，按包翻译和审校，再在本地生成 PAK。新版共用一份输入 ZIP、翻译记忆、术语和校验规则。

|模式|入口|默认设置|
|---|---|---|
|Colab L4|[运行笔记本](TSW7-Colab-L4-Studio.ipynb) 或 Linux 下的 --mode l4|Qwen3.8-27B Q5 最多六路，Gemma 4 31B 独立审校|
|Windows RTX 4060 Laptop|--mode 4060|Qwen3-4B Q4_K_M，双路 1350 字符，显存不足退到单路|
|商业 API|--mode api|OpenAI 及兼容接口、Gemini、Anthropic。默认不外发|

[阶段一、二验收和历史问题](V4_ROADMAP.md) · [新增铁路词典](dictionaries/rail_terms.tsv) · [官中来源策略](reference_policy.json)

## 1. 在 Windows 生成输入

需要 Python 3.11+，将 [repak](https://github.com/trumank/repak/releases) 的 repak.exe 放入 tools。下列命令在仓库根目录运行。

~~~powershell
python -m pip install requests tqdm
python extract_pack.py --out output/v8/TSW7-V8-Input.zip
python studio.py plan
python studio.py plan --mode 4060 --pak BRClass805
~~~

自动发现 Steam 游戏与 UserContent，也可传 --dlc-dir、--core-dir、--mod-dir。增量更新可使用 --changed-mods 或 --only-mods，替换输入时请显式传 --input。旧的 V4 ZIP 需要重新提取才能获得新增术语。输入 ZIP 含游戏文本和可选资产，供本人使用，避免公开上传。

官中记忆只从当前安装的原始表生成。完整提取的同名 .reports 目录有以下文件。

- official_evidence.sqlite 的 approved 视图可查同键英文、德文、中文和来源。evidence 和 valid 含未准入数据。
- terms.csv 可查新增词条的例句、原译、包、表、键与异译。reference 表示译名出现在官中例句里，editorial 表示项目校订。pending 缺少可引用例句，完整提取时暂不加载。Mod 单独提取沿用项目的固定词表。
- top_endpoints.csv 按班次起讫点频次排序。blind_300.csv 分组抽取待人工盲评的原文，保留空白参考与备注。它不参与术语例句匹配。尚未做独立语义评分。
- fix_keys.csv 和 key_decisions.csv 记录逐键修复与铭牌保留，recovered.csv 记录漏列键。游戏更新后先查状态再打包。

### V8 增量打包与排错

同一个请求只处理同一包的文本，站名、正文、模板和审校均按包隔离。年代资料见 [线路表](dictionaries/routes.json)，只填有依据的值。一个包包含多套时刻表时，无法判断所属时刻表的条目会带可选年代。预审的 route_research.csv 列出线路、运营方、年代及待查词。自动联网仍只发送公开术语。未审核的模型站名可拼接本包班次，不进入跨包词典或二审标准。官翻精确匹配和例句须有同国家的获准供稿包。

以下示例使用自己的上版输入和本地成品。所有文件留在 output 下。--edits 可省略，指定后会核对每条已定稿译文。--output 生成的新输入 ZIP 需要使用新的文件名。

~~~powershell
python baseline.py --previous output/v5/TSW7-V5-Input.zip --folder output/v5/rc1 --current output/v8/TSW7-V8-Input.zip --edits output/v5/rc1/scoped_overrides.csv --output output/v8/TSW7-V8-RC1-Input.zip
python studio.py plan --input output/v8/TSW7-V8-RC1-Input.zip --pak BirminghamShrewsbury
python studio.py run --input output/v8/TSW7-V8-RC1-Input.zip --pak BirminghamShrewsbury
python studio.py pack --input output/v8/TSW7-V8-RC1-Input.zip
python baseline.py --folder output/v8/work/outputs --current output/v8/TSW7-V8-RC1-Input.zip --edits output/v5/rc1/scoped_overrides.csv --output output/v8/verified.csv
~~~

只有包、逻辑槽位、键、原文和源哈希均与旧输入相符才会继承。Mod 回读使用实际载体。基线会固定未变化的译文，适合增量更新。全新重译使用普通输入，不带 baseline.json。基线包也可直接用于 Colab，避免重跑旧包。机器译文与逐键定稿的审核状态不同，只有指定的定稿键在强制重译时仍受保护。

默认完整打包遇到缺口会停止，并写出 fallback.csv。诊断时可用 --partial。outputs/failure_events.jsonl 按失败尝试记录阶段、会话、上下文、键、原因和被拒译文，重试成功后旧事件仍然保留。最终缺口以本次完整打包报告为准。举例来说，truncated 表示截断，marker_restore 表示保护标记还原失败，no_usable_translation 表示打包未命中。旧版失败不会凭空补出原因。

## 2. 选择运行模式

### Colab L4

请重新提取 V8 输入。旧版 ZIP 缺少官中供稿包信息，读取时会跳过无法确定路网的官翻。放入 MyDrive/TSW7-LocStudio/inputs/，打开[新版 Notebook](https://colab.research.google.com/github/r11234567/tsw-cn/blob/main/TSW7-Colab-L4-Studio.ipynb)，从第 1 节按顺序运行到第 4 节检查试译。

| L4_PROFILE | 翻译模型 | 最大并发 | 默认续跑名 |
|---|---|---:|---|
| quality（默认） | Qwen3.8-27B UD-Q5_K_M，约 19.87 GB | 6 | studio-v8-Q5_K_M |
| quality，另设 L4_QUANT='Q5_K_XL' | 27B UD-Q5_K_XL | 3 | studio-v8-Q5_K_XL |
| throughput | 27B UD-Q4_K_M | 8 | studio-v8-throughput |
| balanced | Qwen3-14B Q4_K_M | 3 | studio-v8-balanced |

**第 2 节预审**。先按现有记忆与规则排除已完成项，再按地区统计待查铁路词。只读当前输入中的官中对照，按英文和中文摘要、供稿包及拒用策略核对 42 条精选整句。命中后最多提供一条例句作为语序参考，过滤相反动作、术语冲突，将例句中的线路起讫点改成 A 和 B。可通过 USE_OFFICIAL_EXAMPLES=False 关闭。实际可用例句及供稿包见 outputs/official_examples.csv。仓库只存摘要和供稿包，未提交游戏语料库。

预审内含按英国语境核查的术语提示，出处见 outputs/term_research.csv，例如 [Network Rail 的线路方向标记](https://www.networkrail.co.uk/wp-content/uploads/2025/02/Anglia-Sectional-Appendix-December-2024.pdf#page=57) 和 [OLE 说明](https://www.networkrail.co.uk/rail-travel/delays-explained/overhead-line-equipment-failures/)。WEB_LOOKUP 默认关闭。开启后按频次用 [MediaWiki 搜索](https://www.mediawiki.org/wiki/API:Search) 查询固定词表中的术语，默认最多 8 个，硬上限 20 个。只发送公开词和 railway，缓存链接，不下载网页正文。请求失败时继续离线运行。自动搜索的链接只用于查证，未审内容不会进入模型。要补充术语，将确认后的条目复制到 library/reviewed_terms.csv，保留 region、term、zh、url、approved 列，填入简短释义、HTTPS 出处和 yes，再运行第 2 节。只接受候选词表和明确地域，冲突的释义会被忽略。查证释义不写入翻译记忆，不能覆盖已有术语。

**第 3–4 节启动和试译**。每路 4096 上下文，内存不足先逐路降低并发，再尝试较小量化，查看实际文件名。预览分开展示规则和模型试译，显示官中例句、参考释义、额外请求、每秒生成 token、显存峰值和 GPU 利用率。试译不写正式进度。填入 CU_PER_HOUR 后可估算当前阶段剩余 CU，未含下载、切模及其他阶段。

测速默认关闭。CALIBRATE=True 会按当前容量比较 2、3、4、6、8 路中的可用档，固定每批上限 1800 字符，每档最多 192 个站名和 96 条普通文本。COMPARE_QUANTS=True 会依次加载[三档 27B 权重](https://huggingface.co/unsloth/Qwen3.8-27B-GGUF/tree/main)并测试，合计下载约 57 GB，额外消耗 CU。显存不足的量化会标为跳过。每个模型只在两类结构通过率均达到 90% 的配置中选吞吐最高者，最后使用指定量化。按 outputs/bench/comparison-*.json 的 folder 查看同批译文和性能，人工对照译意再选模型。测速不写正式记忆。

**第 5a 节正式翻译，第 5b 节独立审校**。默认卸载 Qwen，按需加载 [Gemma 4 31B IQ4_XS](https://huggingface.co/unsloth/gemma-4-31B-it-GGUF/tree/main)（约 16.37 GB），只审高风险项和告警。没有待审项时跳过下载。AI_REVIEW_SCOPE 可设为 prose、flagged 或 all，人工锁定条目不参与。审校修改需通过格式和硬性质量检查，变更见 outputs/ai_review_changes.csv。只续审时设置 REVIEW_ONLY=True，保留原 RUN_TAG，运行 1、2、3、5b。第 6 节打包。仅打包可跳过 3–5b。Linux 托管 L4 同步支持 --quant、--web-lookup、--no-review，外接 --endpoint 不自动切换模型。4060 保持精简提示，付费 API 不发送额外官中例句。

同一包内只差大小写的英式车次情景标题会共用译文，相应的情景引用也随之更新。若包内同一车次只有一个标题和一段可匹配的说明，会将该说明作为语境。USE_GERMAN_REF 默认 auto，仅在短标题和易混铁路词上提供德语参考。预览会显示实际发送的参考文本。程序通过后仍需抽查站名、行车指令和车型。

### Gemma 31B 快速审校与续跑

Colab 非思考模式默认启用 GEMMA_FAST_REVIEW，审校范围仍由 AI_REVIEW_SCOPE 决定。GEMMA_REVIEW_SLOTS 默认 6 路，每路至少 4096 上下文，模型服务启动时显存不足会逐路回退。GEMMA_REVIEW_BATCH_ROWS 默认上限 8 条，超过 1800 字符提前分批。每个编号都要独立确认，合格项只返回 ["OK"]，改译项返回完整译文和简短原因。缺失、重复或未通过质检的结果按原格式重试，重试失败的项留待续审。设置 GEMMA_FAST_REVIEW=False 可恢复完整输出。

旧版 Gemma 31B 非思考审校可在原会话切换。先用本地 python build_notebook.py 生成 output/fast_review.py。点一次 5b 的停止按钮，等原单元格完全停止，保持运行时连接。新建代码格，运行以下代码并只选择刚生成的 fast_review.py。

~~~python
from google.colab import files
_patch = files.upload()
exec(_patch['fast_review.py'], globals())
~~~

只需重跑 5b。服务重新加载后按原 RUN_TAG 和译文摘要续审。检查启动行的 slots、batch、compact，以及完成数百条后的条/秒、未通过和额外请求。若推理过程中显存不足，停止该格，设置 GEMMA_REVIEW_SLOTS=4 和 serving_model=None，再运行 5b。补丁只影响当前会话。

### 第 5a 节结束时回读缓存报 UnicodeDecodeError

如果旧版在 load_jsonl_tm 报错，请保留当前会话、输入和 RUN_TAG，暂停其他写入同一份记忆的任务。在原 Notebook 新建代码格，运行下面的代码，只选择本仓库的 [recover_colab.py](recover_colab.py)。

~~~python
import sys
_tsw_saved_tb = (globals().get('_tsw_saved_tb') or getattr(sys, 'last_traceback', None)
                 or getattr(getattr(sys, 'last_exc', None), '__traceback__', None))
from google.colab import files
_repair = files.upload()
exec(_repair['recover_colab.py'], globals())
~~~

脚本先把原文件按字节备份到 library/recovery-随机编号，再隔离无法解析的行。若能找到与输入、批次和会话匹配的异常现场，会从内存补回当前批次缺失且通过校验的站名和独立译文。会话已丢失时只能使用磁盘记录，需先在相同配置下加载输入。脚本只做恢复和核对，不调用模型。

查看“恢复核对完成”和 outputs/audit_recovery.csv。待补为零直接运行 5b，少量缺口运行 5a 后再运行 5b。若缺口远超上次未通过数，先检查输入、RUN_TAG、RESUME_CURRENT_RUN 和备份，不要直接全量重跑。

新版对翻译记忆和审校进度按行严格解码并报告损坏行号。Drive 翻译阶段结束时从挂载目录回读核对，缺失的记录从本阶段内存补写一次。若仍失败，先保留会话并检查 Drive 连接，未同步的本地暂存文件会随运行时销毁而丢失。

### Windows 4060 Laptop

~~~powershell
python setup_4060.py
python studio.py bench --mode 4060 --slots 2
python studio.py run --mode 4060 --pak BRClass805
python studio.py run --mode 4060
~~~

首次下载约 3.3 GB 的 [Windows CUDA 推理程序](https://github.com/ggml-org/llama.cpp/releases/tag/b13170) 和 [4B 模型](https://huggingface.co/Qwen/Qwen3-4B-GGUF)，按 SHA-256 校验后放到 cache/4060。后续运行不需要联网。已有权重可加 --gguf 和 --binary，也可传 --endpoint http://127.0.0.1:8080 --model 服务模型名。请确保外部服务实际开启了所需槽位。

bench 比较单路 900、单路 1350 和双路 1350 字符，参数 --stations 与 --general 控制样本量。默认权重运行会优先使用当前工作目录 bench/winner.json，--slots 与 --chars 可明确覆盖。若显存不足，先关闭其他占显存的软件。模型体积超过可用显存时停止，无付费后备路径。

### 商业 API

plan 完全离线。按服务商填写实际输入、输出每百万 token 的单价，预算单位与单价一致。下方使用变量，运行前设置为服务商实际值。凭据只通过进程环境变量提供，避免写入脚本和笔记本。

|--provider|环境变量|协议|
|---|---|---|
|openai|OPENAI_API_KEY|Chat Completions，JSON Schema|
|openai 加 --api-base|TSW_API_KEY|兼容地址须含版本路径，例如 https://example.com/v1|
|gemini|GEMINI_API_KEY|generateContent|
|anthropic|ANTHROPIC_API_KEY|Messages|

~~~powershell
python studio.py plan --mode api --pak BRClass805 --prices $inputPrice $outputPrice
python studio.py run --mode api --provider openai --model $model --pak BRClass805 --prices $inputPrice $outputPrice --budget $budget --max-calls 20 --slots 2 --send
~~~

调用需同时指定模型、包、正数单价、预算和 --send。--pak 可重复。默认并发 2，默认单次启动最多 20 个请求。仅发送所选包的待译行、相关语境与匹配术语，可能含既有错误译文和反馈。要求模型支持相应的结构化输出协议。接口出错时停止，不自动重发。拒收行留待下次显式启动。限额退出码为 3，已完成批次保留。

plan 粗估仅供选范围。执行时按请求字节数和输出上限预留费用，服务商返回用量后按用户单价折算。缺失用量或网络错误保留未确认部分。每次启动重新计算，统计写入工作目录 api_usage.json。实际计费可能包含额外项目，请同时配置服务商端限额。不同提供商的模型与参数支持有差异，切换时先小批验证。

## 3. 切换、续跑与打包

默认工作目录 output/v8/work。L4 的续跑名见上表。4060 和 API 默认续跑名由 studio-v8、模式和模型名组成。跨模式续跑要显式使用同一 --run-tag、同一 --work、同一输入，例如在本机接着跑新版 27B 的进度时传入 --run-tag studio-v8-Q5_K_M。打包也要使用对应批次名。在 Colab 和 Windows 之间切换，先停止写入，再同步两个工作目录的 library 子目录。手工词典与定稿在同一目录中共享。需完全隔离时用新 --work。

~~~powershell
python studio.py plan
python studio.py pack
python studio.py pack --partial --work output/v8/work
python audit_repair.py --input output/v8/TSW7-V8-Input.zip --dlc-pak output/v8/work/outputs/TSW7-ZH-DLC.pak --mods-pak output/v8/work/outputs/TSW7-ZH-Mods.pak --out output/v8/audit.csv
~~~

默认严格打包，--partial 允许回退原文供检查。fallback.csv 为完整回退清单，review_report.csv 为质检提示。PAK 在 outputs 内逐表回读，DLC 和 Mods 分包，梅德韦资产单独放在可选的 Assets 包内。原版更新后重新提取。勿同时安装覆盖相同表的完整包与官中修复包。挂载和实际显示需要游戏内验证。

已有成品可用 patch_paks.py 离线合入逐键勘误。输入 CSV 应包含 file、slot、key、hash、source、old_zh 和 zh 列。工具核对底包的键、哈希和旧译，保留其他资源，并回读拆包验证。使用一个新目录存放结果。逐键勘误也可按 scope、pak、slot、key、hash、source、zh 列保存到工作区的 library/scoped_overrides.csv，供后续同版本输入重新打包使用。

按包人工翻译与独立打包仍可用以下命令。重复导出会刷新指定目录的 TXT，已填稿请另存。

~~~powershell
python export_pending.py export --input output/v8/TSW7-V8-Input.zip --out-dir output/v8/pending --with-de
python pack_from_txt.py --input output/v8/TSW7-V8-Input.zip --txt-dir output/v8/pending --out-dir output/v8/edited
~~~

## 4. 验证与维护

~~~powershell
python build_notebook.py
python -m unittest discover
python verify_v4.py --input output/v8/TSW7-V8-Input.zip
~~~

最后一条需有本机提取缓存和适用的官中修复。可追溯数据库、原始游戏文件、模型、缓存、密钥、输出包和日志都不应提交到 Git。新增词表最多 180 条，通用专业词和站名分开处理，每行提示最多八条术语。更新前核对 terms.csv 的例句，尤其留意同词多义、地区和车型差异。

## 目录说明

- `extract_pack.py`：Windows 端全自动 PAK 扫描、增量缓存、三层词典打包与内容寻址 ZIP 提取器。
- export_pending.py 和 pack_from_txt.py 支持分包 TXT、scoped_candidates.csv 候选表和免 GPU 打包。
- `glossary_workbench.py`：零付费网页旗舰辅助脚本，按 DLC 导出未知地名/车型/缩写核查清单并导回 `dictionaries/L3_dlc/`。
- `dictionaries/`：三层静态词典（`L1_global.json` 全局铁律、`L2_region/*.json` 国别隔离词表、`L3_dlc/*.json` 单 DLC 专有词表）。
- `locres.py`：Unreal `.locres`（v0–v3 读、v1 写）、`FCrc::StrCrc32` 哈希与 `.uexp` GUID `FText` 解析器。
- `text_ops.py`：噪声过滤、专码占位锁死、股道/班次拆解、编组直出、反义门禁与 `audit_translation` QA 引擎。
- `colab_runtime.py` & `build_notebook.py`：Colab 运行时逻辑（默认 Qwen3.8-27B）与 Notebook 构建器。
- `qa_check.py`：独立离线 `.pak` 质量验收工具。
- `audit_repair.py`：先核对后修补 CLI 工具（支持本机零 GPU 离线 PAK 缺陷审计与 Colab/Drive 缓存自动返修）。
- `glossary.csv` & `curated_overrides.json`：基础铁路术语表与可独立编辑的内置车型/站名特例词典。
- `test_studio.py`：端到端单元与集成测试套件。

---

## 许可证

本项目基于 [MIT License](LICENSE) 开源。

