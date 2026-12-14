# TSW7 简体中文动态本地化工作台 (`tsw-cn`)

面向 **Train Sim World 7（模拟火车世界 7）** 的全自动简体中文本地化提取、三层静态词典工作台、Colab L4 + **Qwen3.8-27B（一审）& Gemma 4 31B（异构二审）**并发翻译与动态打包工作台（全程本地/Colab 免费推理，零付费 API，双方均以 `--no-mmproj` 纯文本挂载）。

---

## 核心特性

1. **零白名单全自动提取（[extract_pack.py](extract_pack.py)）**
   - 自动探测 Steam 库路径（读取注册表与 `libraryfolders.vdf`）与 Windows 文档下的 `UserContent` 社区模组目录，支持跨磁盘安装。
   - 全量扫描所有 DLC（含第三方缺失简中的 DLC 与 `coredata` 内容包），自动从 `.uexp` 恢复官方漏打包的 `unlisted_key`，并对 `Medway Valley Line` 等极少数 `CultureInvariant` 硬编码标题生成二进制资产修补（随 `TSW7-ZH-DLC.pak` 内嵌输出，不增加第 3 个补丁包）。
   - 扩大 Mod `.uexp` 路径扫描（含 `RouteOrganization/`、`FreeRoam/`、`RailDriver/`、`Widgets/`、`RouteDef`、`Theme` 等），覆盖 `Almtalbahn` 线路名、站名与各类自定义车厢/玩法包。
   - **精准筛选（`--dlc-scope missing-and-fixes`）**：默认仅导出真正缺乏中文（覆盖率 `< 70%`）的 DLC 表、存在官方错译/质量缺陷的定位条目（对照可选 `--fix-ref-dir` 仅定位 key 而不复用旧文，且防止不良官翻混入记忆库），以及官方更新导致哈希过期的条目；不污染健康的官方中文表。
   - **增量 Mod 提取**：支持 `--only-mods` 指定更新 Mod 与 `--changed-mods` 自动对比快照（含卸载清理同步）。

2. **结构化规则前置、三层静态词典与安全 QA（[text_ops.py](text_ops.py)、[dictionaries/](dictionaries/)、[glossary_workbench.py](glossary_workbench.py)）**
   - **三层动态作用域词典（零付费网页旗舰建库）**：按 `L1_global.json`（全游戏公共手柄/控制台铁律）、`L2_region/{uk,de_at,us,cz}.json`（国别铁路术语隔离，防止英铁/德铁/美铁词条串线污染）、`L3_dlc/<DLC>.json`（单 DLC 专属绰号与地名）分层按作用域匹配。配合 `glossary_workbench.py` 一键导出每个 DLC 的未知地名/车型/缩写清单，贴入免费网页旗舰大模型联网查证后导回 `dictionaries/L3_dlc/`。
   - **结构化文本规则接管**：
     - 股道/站台/调车线/Portal 原子化拆解（`kolej \d+`、`Platform \d+`、`Siding \d+`、`Track \d+`、`Portal - From/To X`），先统一翻译纯地名表再确定性拼回；
     - 编组公式（`2x CD 750 + 15x Roos [Wood]`）优先规则直出，杜绝模型改动编组数量；
     - 专码占位锁死（北美 7 字母车次 `HWATBAR`/`ZLPKLAC`、信号机编号 `H-BARKAI`、常见车辆代号 `BFK`/`Roos`/`Bpmmbdzf`），防止强行脑补音译；
     - 班次拆解严格要求车次前缀，支持 `, Part N` / `- Part N` / 季节后缀；Stage 1 翻译完的站名自动反哺 Stage 3 `match_terms`；Stage 3 按词干聚类排序（`Open X` / `Close X`、`Bright/Dim` 同批翻译）并注入极简 `ctx` 微上下文与作用域隔离 TM 缓存。
   - **反义/幻觉门禁 + 软硬告警分层**：`hard_rejection_reasons` 拦截 `Unisolate`/`Deactivate`/`Left Bumper`/`Shoes Down`/`Low Cool`/`BFK` 错译及编组倍数 `15x -> 2` 丢数，但将 `bare_foreign_word` 与 `unsolicited_paren_gloss` 降级为软告警（`audit_translation`），防止含德铁调度令/专业缩写的长句整段漏翻，交由异构二审裁决。

3. **动态 Google Drive 库 + Colab L4 稠密双模型流水线（[TSW7-Colab-L4-Studio.ipynb](TSW7-Colab-L4-Studio.ipynb)）**
   - 内容寻址持久化存储于 `MyDrive/TSW7-LocStudio/`（`inputs/`、`imports/`、`library/`、`outputs/`），彻底摆脱静态行号断点与静态目录限制；对 `<28` 字符及含 `Tanks`/`Gas`/`AC`/`Blind`/`Switch`/`Bar` 等多义短词按 `ctx_domain::sid` 作用域隔离写入 `ai_tm.jsonl`。
   - **L4 纯文本稠密模型配置**：一审默认 `MODEL = 'qwen3.8-27b'`（`unsloth/Qwen3.8-27B-GGUF` `UD-Q4_K_M` / 降级 `UD-IQ4_XS`、`--no-mmproj`、精简 `SYSTEM_GENERAL` 去个案补丁、L4 默认 `PARALLEL_SLOTS = 2` / `-np 2 -c 12288` 显存吃紧时自动降级 1 路 + `--cache-ram 4096` + 本地 SSD 缓冲去 FUSE `fsync`）；二审自动释放一审进程并清理临时模型缓存，切换至 `AI_REVIEW_MODEL = 'gemma4-31b'`（`unsloth/gemma-4-31B-it-GGUF` `IQ4_XS` / 降级 `UD-Q3_K_XL`、`--no-mmproj`；显存或磁盘紧张时可选 `'gemma4-12b'` 或 `'same'`）。
   - **安全清理防护**：`PRUNE_LIBRARY_TO_CURRENT = True` 仅在 `BUNDLE_MODE == 'full'` 且 `SCOPE == 'all'` 时生效，并在清理前轮转保留多份 `.jsonl.bak`，防止增量或单侧模式下误删历史库。
   - **可插拔外部 `.pak` 拼装**：随时将他人或旧版 `.pak` 放入 `imports/` 并设 `USE_IMPORTED_PAKS = True`，自动按 `native_hash` 校验复用、剔除过期项；配合 `manual_overrides.csv` 与 `EXCLUDE_DLC_PAKS` / `PRUNE_LIBRARY_TO_CURRENT` 实现一键删减、纠偏与版本对比。
   - 直接输出适配 TSW7 `UserContent` 加载规则的两个统一包（**不带 `_P` 后缀**，避免被 `UserContent` 拒载）：`TSW7-ZH-DLC.pak`（内嵌梅德韦河谷线硬编码标题修补，无额外第 3 个补丁包）与 `TSW7-ZH-Mods.pak`。`TSW7-ZH-Mods.pak` 默认采用**官方 DLC 载体挂载机制**：自动挑选本机一个已安装、汉化完整且不被 `TSW7-ZH-DLC.pak` 修改的官方小型 DLC 槽位（保留其 100% 官方中文词条并注入全部 Mod 词条，利用 UE4 `FTextLocalizationManager` 全局合并机制直接加载），彻底解决本体 `CSXHeavyHaul.locres` 加载顺序过早及 `UserContent` 忽略裸 `.uplugin` 的问题；无官方载体时自动回退为附带 `.upluginmanifest` 与 `.ugc` 的独立插件包。

---

## 快速使用

### 1. Windows 前置准备
- 安装 Python 3.11+ 与 `requests`（`pip install requests`）。
- 将 [repak](https://github.com/trumank/repak/releases) 的 `repak.exe` 放入 `tools/repak.exe`。

### 2. 本机提取待译包

```powershell
# 默认全量精准提取（缺失中文的 DLC + 官翻问题键 + 全部 UserContent Mod）
python .\extract_pack.py

# 与上一版输入包做差异对比，并输出干净的补充/精简包
python .\extract_pack.py --diff-against .\output\TSW7-Full-Input.zip --out .\output\TSW7-Clean-Input.zip

# 仅提取指定的几个更新 Mod（秒级完成）
python .\extract_pack.py --only-mods Flukey_WCMLCP_2026_TT TSW7-SY-SouthYorkshireCommuter

# 自动检测自上次快照后新增、修改或卸载的 Mod
python .\extract_pack.py --changed-mods

# 零成本三层词典工作台：导出指定 DLC 的未知地名/车型/缩写供网页旗舰核查，校验后导回 L3
python .\glossary_workbench.py export --input .\output\TSW7-Clean-Input.zip --out-dir .\output\glossary_prompts --dlc LiberecStaraPaka
python .\glossary_workbench.py import --dlc LiberecStaraPaka --json .\checked_liberec.json

# 纯人工本地攒语料闭环：按 DLC / Mod 导出 EN/ZH TXT -> 手工填完 ZH -> 免 GPU 直接打包 .pak
python .\export_pending.py export --input .\output\TSW7-Clean-Input.zip --out-dir .\output\pending_export
python .\pack_from_txt.py --input .\output\TSW7-Clean-Input.zip --txt-dir .\output\pending_export --out-dir .\output\local_paks
# 可选：只打包已填写过 ZH 的包 / 汇总 manual_overrides.csv / 复用已有 .pak 作为底座
python .\pack_from_txt.py --only-touched --import-pak .\zhcn\TSW7-ZH-DLC.pak

# 额外选项：不借助参考库定位官翻问题键 / 强制补全所有官方表零碎英文缩写
python .\extract_pack.py --no-fix-ref
python .\extract_pack.py --dlc-scope all-gaps
```

### 3. Colab L4 云端翻译与打包
1. 将 [TSW7-Colab-L4-Studio.ipynb](TSW7-Colab-L4-Studio.ipynb) 上传至 Google Colab，运行时选择 **L4 GPU**（或更高显存 GPU）。
2. 第 1 节常用参数：
   - **首次全量从零重译**：`REUSE_DRIVE_TM = False`、`RUN_TAG = 'fresh-20261213'`。
   - **日常增量/续跑/导入精简包**：`REUSE_DRIVE_TM = True`（默认）。
   - **指定 DLC 重译**：`FORCE_RETRANSLATE_PAKS = ['Neckartalbahn']`。
   - **排除/删除特定 DLC 或清理库**：`EXCLUDE_DLC_PAKS = [...]`、`PRUNE_LIBRARY_TO_CURRENT = True`。
3. 依次运行第 1–6 节；若仅需基于 `imports/*.pak` 或 `manual_overrides.csv` 重新拼装 PAK，运行第 1、2 节后直接运行第 6 节即可（无需启动 GPU）。
4. 将生成的 `TSW7-ZH-DLC.pak` 和 `TSW7-ZH-Mods.pak` 放入游戏 `Documents\My Games\TrainSimWorld7\Saved\UserContent`（注意文件名不要带 `_P` 或 `(1)` 后缀）。

### 4. 先核对后修补与离线 QA 校验

```powershell
# 对已生成的 DLC + Mods .pak 做“结构/截断/丢数字/夹杂英文/专名误译”全量核对并导出 CSV
python .\audit_repair.py --input .\output\TSW7-Clean-Input.zip --dlc-pak ".\zhcn\TSW7-ZH-DLC.pak" --mods-pak ".\zhcn\TSW7-ZH-Mods.pak" --out .\output\audit_report.csv

# 对生成的 .pak 做轻量 QA 校验
python .\qa_check.py --input .\output\TSW7-Clean-Input.zip --pak C:\path\to\TSW7-ZH-DLC.pak

# 运行单元测试并重建 Colab Notebook
python .\test_studio.py
python .\build_notebook.py
```

在 Colab 中，`AUTO_HEAL_DRIVE_TM = True` 已默认开启：第 5 节会自动**先核对** Google Drive 中已有的 `ai_tm.jsonl` / `station_tm.jsonl` / `template_tm.jsonl`，**仅将半截截断、漏数字、漏整句、夹杂英文、专名误译等缺陷条目携带出错原因 (`prev_bad` + `defect`) 定向返修**，并自动备份清除旧坏条目，无需全部重译。也可以直接运行：

```bash
python audit_repair.py --repair --work-root /content/drive/MyDrive/TSW7-LocStudio --input TSW7-Clean-Input.zip --endpoint http://127.0.0.1:8080 --prune
```

### 5. 高危精准异构二审（默认 `MODEL = 'qwen3.8-27b'` 一审 + `AI_REVIEW_MODEL = 'gemma4-31b'` 二审）

纯规则检查无法识别语义误译与语境错位（例如 `Shoes Down` 误作“鞋跟”、`Low Cool` 误作“冷却液”、`Select AC mode` 误作“空调”、或车次创意短标题 `1P07 - Saturday Night Crawl`）。工作台采用 **稠密一审 + 异构二审**：Stage 1–3 由 `Qwen3.8-27B`（关思考、`--no-mmproj`）快速稳态出稿；第 5 节末尾由独立审校 Prompt `SYSTEM_CRITIC` 自动切换 `Gemma 4 31B`（`--no-mmproj`）进行精准异构校对：

* `AI_REVIEW_ENABLED = True`（第 1 节默认开启；如只需一轮直出改为 `False` 即可）
* `AI_REVIEW_MODEL = 'gemma4-31b'`（可选 `'gemma4-31b'` / `'gemma4-12b'` / `'same'`）
* `AI_REVIEW_SCOPE`：
  * `'risky'`（**默认推荐**）：翻转旧版“只审长散文”策略，精准覆盖高危操作/电控短指令（`Unisolate`/`Deactivate`/`Bumper`/`AC`/`Shoes`/`Blind`/`Switch`）、含连续大写缩写或括号专码条、带车次非 `A to B` 创意短标题（如 `1P07 - Saturday Night Crawl`）与全量软告警/漂移项（含 `bare_foreign_word`、`unsolicited_paren_gloss`）。
  * `'flagged'`：最快（~1 分钟），仅审校命中规则告警或跨文本地名漂移（`station_drift`）的条目。
  * `'prose'`：审校 `>= 55` 字符且 `>= 8` 个英文词的自然散文（自动跳过单句模板发车简介）+ 创意短标题 + 告警/漂移项。
  * `'all'`：全量审校所有非班次文本。
* `AI_REVIEW_REASONING_EFFORT = 'low'`、`AI_REVIEW_BATCH_ROWS = 4`、`AI_REVIEW_TEMPERATURE = 0.6`、`AI_REVIEW_TOP_P = 0.95`（Gemma 模型请求自动传 `{'enable_thinking': True}` 不混入 `reasoning_effort`；设为 `'off'` 可退回无思考二审）。
* `AI_REVIEW_SKIP_DONE = True`：已核验条目按 `(sid, text_sha16(zh))` 写入 `library/ai_review_done.jsonl`，断线续跑不重复审校；所有修正写入 `ai_tm.jsonl`（短词同步写入领域隔离键）并导出 `outputs/ai_review_changes.csv` 供对照，且每条修正均强制通过质量硬闸门防改坏。
* CLI 用法：在 `--repair` 后追加 `--ai-review --ai-review-scope risky`。

---

## 目录说明

- `extract_pack.py`：Windows 端全自动 PAK 扫描、增量缓存、三层词典打包与内容寻址 ZIP 提取器。
- `export_pending.py` & `pack_from_txt.py`：按 DLC / Mod 一包一 `.txt` 导出待译 `EN:/ZH:` 语料、回导 `manual_overrides.csv` 及本机免 GPU 直接打包 `.pak`。
- `glossary_workbench.py`：零付费网页旗舰辅助脚本，按 DLC 导出未知地名/车型/缩写核查清单并导回 `dictionaries/L3_dlc/`。
- `dictionaries/`：三层静态词典（`L1_global.json` 全局铁律、`L2_region/*.json` 国别隔离词表、`L3_dlc/*.json` 单 DLC 专有词表）。
- `locres.py`：Unreal `.locres`（v0–v3 读、v1 写）、`FCrc::StrCrc32` 哈希与 `.uexp` GUID `FText` 解析器。
- `text_ops.py`：噪声过滤、专码占位锁死、股道/班次拆解、编组直出、反义门禁与 `audit_translation` QA 引擎。
- `colab_runtime.py` & `build_notebook.py`：Colab 运行时逻辑（Qwen3.8-27B + Gemma 4 31B）与 Notebook 构建器。
- `qa_check.py`：独立离线 `.pak` 质量验收工具。
- `audit_repair.py`：先核对后修补 CLI 工具（支持本机零 GPU 离线 PAK 缺陷审计与 Colab/Drive 缓存自动返修）。
- `glossary.csv` & `curated_overrides.json`：基础铁路术语表与可独立编辑的内置车型/站名特例词典。
- `test_studio.py`：端到端单元与集成测试套件。

---

## 许可证

本项目基于 [MIT License](LICENSE) 开源。

