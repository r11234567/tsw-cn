# TSWLoc Studio V4 分阶段实施与验收

目标是让新 DLC 和 Mod 可以增量汉化，让每一条被复用的译文都有出处。近期主力为 Colab L4，长期保留 Windows 离线运行能力和可选的商业 API。联络线汉化组的历史反馈用来设计核查清单。历史补丁、Gemini 和旧模型产物不参与构建官中库或术语定稿。

## 阶段一　官中来源筛选已接入正式提取

本机快照扫描了 171 个 DLC 包、7 个核心包、41 个 Mod。输入保留原来全部 140 张 DLC 表，新增 7 张修复表。37,023 条不同原文中，6,971 条能在新官中库找到，冷启动实际由官中层解决 6,944 条。此时还有 1,490 个待译端点和 19,019 个独立任务。批次耗时仍需在 L4 实测。

|本轮结果|数量|含义|
|---|---:|---|
|原始对齐|370,437|中英或德文回退记录与中文同表、同键、同哈希，中文含汉字|
|可引用记录|217,603|按来源、语言、格式、重算英文哈希、歧义和质量规则筛选|
|可复用的不同原文|87,586|旧包 94,110 条。减少的 6,524 条包含疑义、隔离及证据不足的条目|
|已知错误|94 键|Swansea、HC 和 Master Key 三类。旧库曾收录其中 22 组原译文对|

**查语料请用 approved 视图。** 数据库在 output/v4/TSW7-V4-Input.reports/official_evidence.sqlite。evidence 保存原始记录，valid 只验证格式，decisions 按 id 记录去留，origins 供按包汇总。例句查询如下。

~~~sql
SELECT pak,slot,loc_key,native_hash,source,de,zh
FROM approved WHERE source LIKE '%Master Key%' LIMIT 20;
~~~

- reference_policy.json 暂停大西快线和里维埃拉线供稿。缺译、过期、待修、共享来源不明的表不供稿。德文只作线索，29 个英文哈希无法从原文重算的键暂停供稿。其他独立合格来源仍可支持同一句。原始官中有多种译法的句子不会因筛掉其中一种而自动转正。
- 允许单个合格包供稿，仍需按语境审校。修改 min_paks 可提高门槛。来源报告为 sources.csv，已知错译见 blocked_keys.csv。filter_official.py 和 output/v4-pilot 是旧快照试验工具，正式包由 extract_pack.py 直接生成。
- 不读取历史译文作为官中。外部 --fix-ref-dir 必须显式指定，只定位差异。Colab 首次默认关闭历史翻译记忆与导入包，保持同一 RUN_TAG 可续跑。已有手工表和自建词典仍会参与，首次对照请使用独立工作目录。旧 ZIP 和旧 PAK 不会自动升级。

## 阶段二　官中修复、分包和历史问题回查

**单独试用官中修复** 可用 output/v4/stock-only/TSW7-ZH-StockFixes.pak。只含七张原版中文表，原有 13,305 键全部保留，其中 1,106 键按清单改动，其他 12,199 键的文本和哈希逐条相同。完整 V4 DLC 包已经含这些表，二者不要同时安装。其他汉化包如覆盖相同表也应分开测试。本次未改游戏目录或 UserContent。

|改动|键数|核查依据|
|---|---:|---|
|Swansea 目的地|27|7 个班次标题误写梅登黑德|
|HC|2|希思罗连接误译为遗产列车|
|Master Key|65|驾驶室语境改为主控钥匙|
|MU|34|27 个地图分块中与速度板自定义文字字段相符，见 speedboards.csv|
|班次分隔符|978|仅对可识别的大西快线班次标题统一格式，未逐一审定站名|

清单 official_fixes.json 绑定包名、表、键、重算哈希、原文和旧译。仅 apply 写入。更新时检查 fix_keys.csv 的 changed、already_fixed、shared_table 和 absent。--no-stock-fixes 仅停用内置修复。九条局部定稿见 key_decisions.csv，提取时按位置与版本匹配，不把铭牌保留规则扩散到所有同文位置。

### 旧版已有覆盖和待验证项

history.csv 按资产汇总，history_keys.csv 可查原文、两版回读与原生中文。旧版列取自 output/local_paks，另对照过 zhcn。只统计已缓存目标目录内可解析的 GUID 文本，按键与原文哈希去重。能在包内找到不代表游戏一定使用该键。以下结果未进游戏验证。

|对象|本机证据|还需测试|
|---|---|---|
|特伦特河谷 Reduced|两份旧包和新回归包均含 996/996 键。新包 986 个有中文，10 个为 LS5564 等编号|选 Reduced 进入班次核对菜单与目标|
|805|Evero 精简和完整时刻表分别 2,542、2,084 个唯一键，GJR 两版分别 1,367、1,177 个，旧包已有覆盖，含此前补的 4 键|单验时刻表名称及可能无键的文本|
|171|训练目录 184 键旧包已有。本轮新增的 2 个 O/W Peak 键来自 RailFans 票务界面|教程字幕和目标需进游戏比对|
|BR 145、利贝雷茨、HST 告别|已查训练、场景、旅程中的目标键旧包已有。BR 145 仅 4 个 LZB、PZB、HBU 标签精确保留|核实面板、任务和故障提示是否一致|
|里维埃拉|当前官中有线路名、Exeter St Davids、Plymouth 和两版 HST 告别条目|分别检查线路选择、站牌和班次。暂不覆盖线路资产|
|英铁 90|定位到带尾空格的 ClipBoard 片段，既有两条漏列键是奖励标题|完整 Clipboard Light F 仍未定位，不能据片段宣告修好|
|梅德韦河谷|沿用旧版标题补丁，将两份文件拆到可选 TSW7-ZH-Assets.pak，验证原资产 SHA-256 和打包前后字节|先禁用再单独启用测试。游戏更新后重新提取，可用 --no-binary-patches 跳过|

### TXT 回归验收

- 旧差异 791 条中，778 条命中同源其他 TXT 译法，6 条为班次分隔符，5 条为其他覆盖，2 条退回英文。明细见 regression/txt_comparison.csv，其中还包括本轮主动定稿造成的新差异。
- Gemini 历史 TXT 仅做回归。35,690 条中 35,687 条原样回读，1 条恢复三个制表符，2 条由逐键定稿替代。其中尾灯提示原译颠倒占位符，已拒收并按原顺序修正。覆盖正确不代表语义正确。
- 重打包回读检查 122,810 条，结构错误 0。regression/fallback.csv 完整记录尚无译文的 722 键、292 条不同原文。regression/audit.csv 有 586 条不同原文触发硬性告警，可能和缺译重叠。regression 下的包仅作测试，不能直接发布。
- 可编辑表头为 scope,pak,slot,key,hash,source,zh。scope 使用 dlc 或 mod。按包定稿时 slot、key、hash 同时留空，逐键定稿时三项均填，保留原文控制字符。固定官中先锁定，其余优先用逐键定稿、分包定稿、同包 TXT，再查普通记忆与词典。同包同文有歧义时在 TXT 留空，改用逐键表。--overrides 指定本地定稿，Colab 用 library/scoped_overrides.csv。unique_candidates.csv 仅供检查。正式打包可加 --strict 拦截拒收和缺译。

### 在项目根目录复现

以下命令使用本机现有游戏、旧 ZIP、历史 TXT 和诊断文件。仅生成官中修复包时运行前两条即可。旧 TXT 对照依赖同一基准快照。历史核查脚本还会从本机原包读取大西快线地图分块。更换版本请用新输出目录，保留旧成果。

~~~powershell
python extract_pack.py --out output/v4/TSW7-V4-Input.zip --diff-against output/TSW7-Clean-Input.zip
python verify_v4.py
python pack_from_txt.py --input output/v4/TSW7-V4-Input.zip --txt-dir output/exported --out-dir output/v4/regression
python audit_repair.py --input output/v4/TSW7-V4-Input.zip --dlc-pak output/v4/regression/TSW7-ZH-DLC.pak --mods-pak output/v4/regression/TSW7-ZH-Mods.pak --out output/v4/regression/audit.csv
python verify_v4.py --regression output/v4/regression --diagnosis output/diagnosis
python check_history.py
python build_notebook.py
python -m unittest discover
~~~

本轮另导出 output/v4/pending 下的空白分包 TXT，含同键德文参考。它只跳过官中命中和逐键锁定，尚未应用完整词典和模板。请将填写稿另存，重复导出会刷新目标目录的 TXT。Colab 直接使用 TSW7-V4-Input.zip，明确指定 INPUT_ZIP 可避免自动选错旧包。

## 阶段三　适量扩充术语

已接入 160 条，含 50 个限定站名用法的条目和 110 个专业词条。126 条译名在 approved 例句中出现，另 34 条按项目用语校订。站名候选和专业词都保留英文原句、德文、来源包、定位键、官方译文和可用的异译。每行最多提示八项，新增表上限 180 项。冻结 300 条人工评估样本，按五组各 60 条记录。未完成独立盲评，后续审校仍应查专业资料及车辆手册。

本机 V5 冷启动待译端点 1,447 个，独立任务 18,943 条。输入与报告位于 output/v5，V4 对照结果保留。主用命令见 [README](README.md)。

## 阶段四　L4 吞吐校准

Notebook 默认 quality 使用 Qwen3.8-27B，balanced 使用 Qwen3-14B，legacy 保留自定义参数。各模式默认使用独立的 RUN_TAG。第 2 节核查官中例句与术语，第 3 节可选同样本测试 Q4、Q5 和 Q5 XL，分别最多 8、6、3 路。第 5b 节由 Gemma 4 31B 审校。每组采集 GPU、P95 延迟、重复提交和有效吞吐。第 4 节按实际可用槽位拆分试译，不写入正式记忆。未执行云端 L4 真机测试。结构通过率不能用于评价意义和语境。

## 阶段五　三模运行

Windows 本地 CUDA、Colab L4 和商业 API 共用翻译引擎、进度、质检和打包。默认 4060 使用 4B 量化模型，允许替换更大的 GGUF。商业 API 支持 OpenAI 兼容、Gemini 和 Anthropic，请求前限定包名、并发、次数和预算。已验证协议模拟、预算停止和跨模式续跑。没有使用用户密钥或发起付费请求。

### 4060 Laptop 本机校准

Qwen3-4B Q4_K_M，固定同一批 96 个端点与 48 条普通文本，逐组预热后计时。服务容量为两个槽位，表中并发表示同时在途的请求数量。测试样本不写入正式记忆。

|并发|字符上限|端点通过|普通文本通过|合计秒数|每秒通过条数|
|---:|---:|---:|---:|---:|---:|
|1|900|92|47|37.07|3.75|
|1|1350|91|45|37.89|3.59|
|2|1350|91|46|20.55|6.67|

本机采用双路 1350。4B 模型曾把上下文与相邻站名混进译文，现使用精简输入和额外校验。样本仍有生硬直译与专名误译，需人工核对。上表不含下载、模型加载、建队、打包和二审耗时，不用于估算整库正确率或 L4 性能。

## 阶段六　审校、发布与维护

本地管理界面显示英文、德文、可信例句、来源、差异及回读结果。独立统计可译、已审、原样保留、无可用键、等待游戏验证。先测试 BRClass805、BR145Expert、LiberecStaraPaka 和一个 Mod，再回归大西快线和里维埃拉线。普通 locres 与高风险资产修改分开验收。保留上个可用包和词库快照。记录项目沿革、社区贡献和手册来源，发布前核对实际沿用内容及授权。只在有足够已确认样本且盲测证明收益后考虑微调。
