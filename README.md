# TSWLoc Studio · Train Sim World 7 简体中文工作台

从本机游戏提取 DLC 和 Mod 文本，复用经过筛选的官中，按包翻译和审校，再在本地生成 PAK。新版共用一份输入 ZIP、翻译记忆、术语和校验规则。

|模式|入口|默认设置|
|---|---|---|
|Colab L4|[运行笔记本](TSW7-Colab-L4-Studio.ipynb) 或 Linux 下的 --mode l4|Qwen3.8-27B UD-Q4_K_M，最多三路，关闭思考和二审|
|Windows RTX 4060 Laptop|--mode 4060|Qwen3-4B Q4_K_M，双路 1350 字符，显存不足退到单路|
|商业 API|--mode api|OpenAI 及兼容接口、Gemini、Anthropic。默认不外发|

[阶段一、二验收和历史问题](V4_ROADMAP.md) · [新增铁路词典](dictionaries/rail_terms.tsv) · [官中来源策略](reference_policy.json)

## 1. 在 Windows 生成输入

需要 Python 3.11+，将 [repak](https://github.com/trumank/repak/releases) 的 repak.exe 放入 tools。下列命令在仓库根目录运行。

~~~powershell
python -m pip install requests tqdm
python extract_pack.py --out output/v5/TSW7-V5-Input.zip
python studio.py plan
python studio.py plan --mode 4060 --pak BRClass805
~~~

自动发现 Steam 游戏与 UserContent，也可传 --dlc-dir、--core-dir、--mod-dir。增量更新可使用 --changed-mods 或 --only-mods，替换输入时请显式传 --input。旧的 V4 ZIP 需要重新提取才能获得新增术语。输入 ZIP 含游戏文本和可选资产，供本人使用，避免公开上传。

官中记忆只从当前安装的原始表生成。完整提取的同名 .reports 目录有以下文件。

- official_evidence.sqlite 的 approved 视图可查同键英文、德文、中文和来源。evidence 和 valid 含未准入数据。
- terms.csv 可查新增词条的例句、原译、包、表、键与异译。reference 表示译名出现在官中例句里，editorial 表示项目校订。pending 缺少可引用例句，完整提取时暂不加载。Mod 单独提取沿用项目的固定词表。
- top_endpoints.csv 按班次起讫点频次排序。blind_300.csv 分组抽取待人工盲评的原文，保留空白参考与备注。它不参与术语例句匹配。尚未做独立语义评分。
- fix_keys.csv 和 key_decisions.csv 记录逐键修复与铭牌保留，recovered.csv 记录漏列键。游戏更新后先查状态再打包。

## 2. 选择运行模式

### Colab L4

原有 V5 ZIP 可直接放在 MyDrive/TSW7-LocStudio/inputs/。打开新版笔记本，先按顺序运行第 1–4 节。第 1 节的 L4_PROFILE 默认 quality，使用 [Qwen3.8-27B UD-Q4_K_M](https://huggingface.co/unsloth/Qwen3.8-27B-GGUF) 量化权重，文件约 16.56 GB。切到 balanced 可运行 Qwen3-14B（CLI 使用 --mode l4 --model qwen3-14b）。legacy 保留自定义模型和二审选项。切换后需从第 1 节重新执行。

27B 在空闲显存充足的 L4 上先尝试三路、每路 4096 上下文，显存不足会降低并发和上下文总量，必要时会另下载较小的 IQ4_XS。第 3 节打印实际加载的文件和槽位。模型占用、整卡利用率和每秒合格条数分别衡量不同指标，短预览包含冷启动开销，建议用相同样本比较。

首次有足够 CU 时设 CALIBRATE = True，运行到第 3 节。固定同一模型和样本，依次比较 2 路 1200 字符、2 路 1800 字符、3 路 1800 字符。显存不足会尝试较低槽位。每组最多 96 个端点和 48 条普通文本。两类程序检查通过率都至少 90% 才参与排名，取每秒合格条数最高的配置。测试记录写到 outputs/bench，包括请求数、重试、P95 耗时、GPU 采样和译文，不写正式记忆。测速本身消耗 CU，续跑可关闭。未通过时先看样本再决定是否开展全量翻译。

第 4 节将已命中条目和新试译分开展示，默认对 12 条待译原文并发试译，不写入正式记忆。第 5 节执行翻译，第 6 节打包。只重新拼装已有结果可跳过第 3–5 节。运行中查看进度条的通过数量和有效条数/秒。吞吐记录在 outputs/throughput.jsonl。需要修改默认配置时编辑 colab_runtime.py 和 build_notebook.py 后重新生成笔记本。

同一包内只差大小写的英式车次情景标题会共用译文，相应的情景引用也随之更新。若包内同一车次只有一个标题和一段可匹配的说明，会将该说明作为语境。USE_GERMAN_REF 默认 auto，仅在短标题和易混铁路词上提供德语参考。预览会显示实际发送的参考文本。程序通过后仍需抽查站名、行车指令和车型。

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

默认工作目录 output/v5/work。L4 的 quality 与 balanced 分别使用 studio-v6-quality 和 studio-v6-balanced，隔离旧版进度。4060 和 API 保持 studio-v5。跨模式续跑要显式使用同一 --run-tag、同一 --work、同一输入，例如在本机接着跑新版 27B 的进度时传入 --run-tag studio-v6-quality。打包也要使用对应批次名。在 Colab 和 Windows 之间切换，先停止写入，再同步两个工作目录的 library 子目录。手工词典与定稿在同一目录中共享。需完全隔离时用新 --work。

~~~powershell
python studio.py plan
python studio.py pack
python studio.py pack --partial --work output/v5/work
python audit_repair.py --input output/v5/TSW7-V5-Input.zip --dlc-pak output/v5/work/outputs/TSW7-ZH-DLC.pak --mods-pak output/v5/work/outputs/TSW7-ZH-Mods.pak --out output/v5/audit.csv
~~~

默认严格打包，--partial 允许回退原文供检查。fallback.csv 为完整回退清单，review_report.csv 为质检提示。PAK 在 outputs 内逐表回读，DLC 和 Mods 分包，梅德韦资产单独放在可选的 Assets 包内。原版更新后重新提取。勿同时安装覆盖相同表的完整包与官中修复包。挂载和实际显示需要游戏内验证。

按包人工翻译与独立打包仍可用以下命令。重复导出会刷新指定目录的 TXT，已填稿请另存。

~~~powershell
python export_pending.py export --input output/v5/TSW7-V5-Input.zip --out-dir output/v5/pending --with-de
python pack_from_txt.py --input output/v5/TSW7-V5-Input.zip --txt-dir output/v5/pending --out-dir output/v5/edited
~~~

## 4. 验证与维护

~~~powershell
python build_notebook.py
python -m unittest discover
python verify_v4.py --input output/v5/TSW7-V5-Input.zip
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

