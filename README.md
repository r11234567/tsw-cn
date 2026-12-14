# TSW7 简体中文动态本地化工作台 (`tsw-cn`)

面向 **Train Sim World 7（模拟火车世界 7）** 的全自动简体中文本地化提取、Colab L4 + Qwen4-35B-A3B 并发翻译与动态打包工作台。

---

## 核心特性

1. **零白名单全自动提取（[extract_pack.py](extract_pack.py)）**
   - 自动探测 Steam 库路径（读取注册表与 `libraryfolders.vdf`）与 Windows 文档下的 `UserContent` 社区模组目录，支持跨磁盘安装。
   - 全量扫描所有 DLC（含第三方缺失简中的 DLC 与 `coredata` 内容包），自动从 `.uexp` 恢复官方漏打包的 `unlisted_key`，并对 `Medway Valley Line` 等极少数 `CultureInvariant` 硬编码标题生成二进制资产修补（随 `TSW7-ZH-DLC.pak` 内嵌输出，不增加第 3 个补丁包）。
   - 扩大 Mod `.uexp` 路径扫描（含 `RouteOrganization/`、`FreeRoam/`、`RailDriver/`、`Widgets/`、`RouteDef`、`Theme` 等），覆盖 `Almtalbahn` 线路名、站名与各类自定义车厢/玩法包。
   - **精准筛选（`--dlc-scope missing-and-fixes`）**：默认仅导出真正缺乏中文（覆盖率 `< 70%`）的 DLC 表、存在官方错译/质量缺陷的定位条目（对照可选 `--fix-ref-dir` 仅定位 key 而不复用旧文，且防止不良官翻混入记忆库），以及官方更新导致哈希过期的条目；不污染健康的官方中文表。
   - **增量 Mod 提取**：支持 `--only-mods` 指定更新 Mod 与 `--changed-mods` 自动对比快照（含卸载清理同步）。

2. **安全文本拆解与数字模板压缩（[text_ops.py](text_ops.py)）**
   - **班次拆解**：严格要求车次/时刻前缀，安全拆分 `A to B` 始发终到站名并支持 `, Part N` / `- Part N` / `(Part N)` / 季节月份后缀，杜绝误拆英文教程句。
   - **模板压缩**：合并同构数字/时间/车次变体，支持中文自然语序调换与型号残余数字保留（如 `S3`、`Mk2D`），严格校验占位符与数字集合一致。
   - **内置语法与格式 QA**：`audit_translation()` 检测未译回退、占位符不一致、数字增删、模型废话/标记泄露（`⟦T`、```` ``` ```` 等）、长度异常与拉丁字符占比过高。

3. **动态 Google Drive 库 + 高吞吐 Colab L4 翻译（[TSW7-Colab-L4-Studio.ipynb](TSW7-Colab-L4-Studio.ipynb)）**
   - 内容寻址持久化存储于 `MyDrive/TSW7-LocStudio/`（`inputs/`、`imports/`、`library/`、`outputs/`），彻底摆脱静态行号断点与静态目录限制。
   - **高质量高算力优化**：L4 默认 `PARALLEL_SLOTS = 2`、`-np 2 -c 12288`（单槽 6144 tokens，减少 MoE 专家权重搬运膨胀且防长句截断，支持截断响应部分行抢救；显存不足自动降载）、启用 `--cache-ram 4096` 复用 KV Prefix Cache、Drive 写盘改本地 SSD 缓冲并去除 FUSE `os.fsync()` 阻塞；支持千分位/小数/中文数词校验与确定性中文标点空格后处理（`normalize_zh_punctuation`），内置特例词典拆至 `curated_overrides.json`（同步持久化至 `library/curated_overrides.json` 可直接编辑）。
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

### 5. 方案 B+ AI 二审校对（默认开启：一轮快翻 + 精准 `low` 思考二审，仅约 +0.3x–0.5x）

纯规则检查无法识别“没截断也没丢数字、但语境翻偏”的错误（例如把信号灯 `HEADLIGHTS` 错译为“标志灯”、把车载屏幕 `Switches page` 错译为“道岔页面”，或创意短标题 `1P07 - Saturday Night Crawl` 被直译腔带偏）。工作台默认采用 **方案 B+**：Stage 1–3 全程关思考（`enable_thinking: false`）稳态吞吐；随后由独立审校 Prompt `SYSTEM_CRITIC` 仅对高价值条目开启 Qwen4 原生 `low` 思考（服务端自动带 `--reasoning auto --reasoning-budget 512`，若 `json_schema` 语法约束与思考冲突则自动切换纯 JSON 容错解析）：

* `AI_REVIEW_ENABLED = True`（第 1 节默认开启；如只需一轮直出改为 `False` 即可）
* `AI_REVIEW_SCOPE`：
  * `'flagged'`：最快（~1 分钟），仅审校命中规则告警或跨文本地名漂移（`station_drift`）的条目。
  * `'prose'`（**默认推荐**，整体约 1.3x–1.5x）：精准分流，**跳过**无告警的单句 `Drive this...from...to / between...and` 模板发车简介与 `<55` 字符短标签，仅审校 `>= 55` 字符且 `>= 8` 个英文词的自然散文 + 带车次创意短标题（如 `1A26 - Blocked at Camden`、`1P07 - Saturday Night Crawl`）+ 全部告警/漂移项。
  * `'all'`：全量审校所有非班次文本。
* `AI_REVIEW_REASONING_EFFORT = 'low'`、`AI_REVIEW_BATCH_ROWS = 4`、`AI_REVIEW_TEMPERATURE = 0.6`、`AI_REVIEW_TOP_P = 0.95`（设为 `'off'` 可退回无思考二审）。
* `AI_REVIEW_SKIP_DONE = True`：已核验条目按 `(sid, text_sha16(zh))` 写入 `library/ai_review_done.jsonl`，断线续跑不重复审校；所有修正写入 `ai_tm.jsonl` 并导出 `outputs/ai_review_changes.csv` 供对照，且每条修正均强制通过质量硬闸门防改坏。
* CLI 用法：在 `--repair` 后追加 `--ai-review --ai-review-scope prose`。

---

## 目录说明

- `extract_pack.py`：Windows 端全自动 PAK 扫描、增量缓存与内容寻址 ZIP 提取器。
- `locres.py`：Unreal `.locres`（v0–v3 读、v1 写）、`FCrc::StrCrc32` 哈希与 `.uexp` GUID `FText` 解析器。
- `text_ops.py`：噪声过滤、班次拆解、数字模板压缩与 `audit_translation` 语法 QA 引擎。
- `colab_runtime.py` & `build_notebook.py`：Colab 运行时逻辑与 Notebook 构建器。
- `qa_check.py`：独立离线 `.pak` 质量验收工具。
- `audit_repair.py`：先核对后修补 CLI 工具（支持本机零 GPU 离线 PAK 缺陷审计与 Colab/Drive 缓存自动返修）。
- `glossary.csv` & `curated_overrides.json`：基础铁路术语表与可独立编辑的内置车型/站名特例词典。
- `test_studio.py`：端到端单元与集成测试套件。

---

## 许可证

本项目基于 [MIT License](LICENSE) 开源。

