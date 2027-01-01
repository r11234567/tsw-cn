# 词典清洗待办与验收

**先修乘客座位漏义，冻结有歧义的全局定译，再按普通拼装任务的缺口核准站名。** 这份清单记录核验结果和下一步工作。词条、翻译规则和历史缓存均未修改。

|需要决定的事|核验结论|建议|
|---|---|---|
|先补哪些站名|原清单只列有 glossary 译名的 24 个名称，占新包未锁定引用的 40.3%。另有 1,755 个名称。|先审全体缺口的频次前 50，再处理别名和低频特例。|
|是否每个大包都需要 L3|任务量前 15 包中 10 包没有 L3。大量工作来自共享站名或必审项。|先分离共用地名，再抽取本包独有的车辆、控件和站场用语。|
|哪些短句可以固定|多数候选确实没有精确译文或术语提示。`Service {Service}` 的语境证据存在冲突。|先补明确的操作成就和菜单词组。禁止按频次统一“班次”。|
|能否清空人工覆盖表|236 个平铺键均有相同分层词对。空缓存下停用覆盖表后，173 项变更命中层，译文未变。跨批次复用测试中已有旧译优先返回。|先让获准的分层精确译文优先于跨批次旧记忆，再分批迁移。|

## 两波提交计划

P1、P2 标记影响程度。提交顺序还要考虑证据是否充分、是否依赖代码改动。两波都按可独立回读的批次提交，五张表用于筛选，首波无需审完 879 个固定中文键。

|波次|范围|提交前验收|
|---|---|---|
|第一波，确定性修正|修乘客座位漏义和信号指令措辞。统一 ÖBB 5022 两个变体的风格。核准 S-Bahn Steiermark 后同步模板与检查。核对前 50 个站名，移出 11 个零命中歧义短词。|ÖBB 先同步当前生效的两处来源，暂不移除覆盖。站名逐项标明核准或暂缓，只写入已核准项。复算实际锁定增量，验证 11 个词仍走上下文翻译，回读本批涉及的资源键。|
|第二波，规则与跨包复核|优先补强 `domain_bad_116`，再调整跨批次优先级并迁移覆盖表。核对 WCMLSouth 整包重译策略，按需补 L3。|规则和缓存分别用正反例及续跑测试验收。固定中文先审原文完全等于目标词组的 43 个 Parking Brake 键和 44 个 Regulator 键，其余按包及车型分批验收。|

## 核验基线

用代码 `9525d3d`、知识库 SHA 前缀 `4e74a37b6662` 在空工作目录关闭历史复用，分别运行 [TranslationWorkflow.plan()](../tswloc/workflow.py)。两包各有 46,361 条不同原文。逐表上下文和任务拆分有变化，不能用两次计数之差衡量词典修复量。下文默认用新包。未运行模型或对新译文做成品回读。

|输入标识|规划任务|人工覆盖|分层精确|glossary 精确|编组拼装|直接解决合计|硬拒绝 / 术语告警|
|---|---:|---:|---:|---:|---:|---:|---:|
|旧包 `ed6ee4f4a23eef5b`|60,738|169|549|684|101|1,503|0 / 4|
|新包 `a3fef9b763e66328`|62,187|173|582|806|101|1,662|0 / 4|
|第一波重建 `cef2067384fb3b5f`（KB `0a16f380bcf4`）|62,187|173|649|782|101|1,705|0 / 0|
|第二波重建 `28be4387cde5cf06`（KB `a281b07641df`）|62,187|0|832|928|101|1,861|0 / 0|

> 第一波已完成工具链小修、确定性词典与前 50 站名核准，以及三项复核收口。第二波已完成 `domain_bad_116` 五阶段制动语境校验与逐键德文保留（`DSNClass20` 判定为 `brake` 并剥离矛盾旧审计提示，`DSNClass31` 判定为 `conflict` 并强制必审）、`dict_exact` 优先级提升至同输入其他批次记忆之前、`curated_overrides.json` 236 个平铺重复键清零迁移（保留 `by_pak`/`by_region` 作用域机制）、`Possession` 移至 `L2/uk` 并加语境守卫、`Tunnel Portal`/`Head Shunt` 补入 `L1`、9 条无歧义短句补入 `glossary.csv`、4 个空白大包补入包独占 `L3`、以及 43 个精确 `Parking Brake` 固定中文修复（`repak` 打包回读 `43/43 OK`）。全部离线门禁（`check_kb` 0 错误、回归 `111/111` & `87/87`、金标 `72/72`、单测 `284/284 OK`，全量 `1,861` 条直接解决项 `blockers=0`、`glossary_warnings=0`、`audit_warnings=0`）已通过。报告见 [coverage-wave2](../tsw-cn/outputs/coverage-wave2/summary.json)。

## P1　修正直接漏义，隔离有冲突的译法

### 完整句与格式变体

- [x] [glossary.csv](../kb/dictionaries/glossary.csv) 的 `Sit In Passenger Seat → 坐在座椅上` 被 `BCC_Class170_VP01`、`ECWClass171` 各直接采用一次。已补回“乘客”改为“坐到乘客座位上”，并新增 `Sit in Passenger Seat → 坐到乘客座位上`；驾驶座、一等座保持不变，`Sit in Seat` 继续走待译队列。
- [x] `Proceed as signals indicate.` 已统一为“依照信号指示行驶”（无句末中文句号 `。`），与 `glossary.csv` 中其余全部 8 条以英文句号结尾的 HUD/无线电指令保持风格一致，并与无句号版“依照信号指示行驶”措辞统一。
- [x] `ÖBB 5022 (CityShuttle)`、`ÖBB 5022 CityShuttle` 与 `ÖBB 5022 (Cityjet)` 已在 [德奥 L2](../kb/dictionaries/L2_region/de_at.json) 和 [curated_overrides.json](../kb/dictionaries/curated_overrides.json) 两处同步统一为无括号空格风格（“奥铁 5022 型 CityShuttle” / “奥铁 5022 型 Cityjet”，避免无括号原文触发 `unsolicited_paren_gloss`），暂未移除覆盖键。

### 先核准语境，再决定是否定译

**暂缓把 `Service {Service}` 写成全局“班次 {Service}”。** 新包 26 项均为 `cab_ui`，其中 23 项必审。旧包 26 项共享同一份德文，不能当作 26 份独立证据。

|新包逐表证据|任务|下一步|
|---|---:|---|
|`Bremsleistung {Service}` / `Bremsen {Service}`|16 / 6|先按制动控件核对档位、数值及占位符。|
|`Anlegen {Service}`|1|核对 `BostonProvidenceGameplayPack` 的施加动作。|
|`Zug {Service}`|1|核对 `BRHeavyFreightPack` 的实际控件和资源键。|
|同表德文有冲突，规划时未提供 `ref`|2|核对 `DSNClass20`、`DSNClass31` 各两个键。历史审计提示班次含义，见下文原始资源对照。|

[硬拒绝规则 domain_bad_116](../kb/rules/hard_reject.json) 明示制动语境，但实际拦截模式只查“服务”。实测“班次 {Service}”和“常用制动 {Service}”均通过 `translation_blockers`。核准前保持待译并检查必审结果。验收时分别测试制动档位、真实列车班次和 `Service {%}`，保留占位符。

**逐键回查结果。** 从本机原版 PAK 只读提取英文和德文 locres，以下四键的英文均为 `Service {Service}`，英德源哈希均为 `1463860688`。[旧审计](../data/audit_retranslate_clean.json) 把四项都标为班次，原始德文并不支持这个统一结论。

|包|资源键前缀与原版德文|处理|
|---|---|---|
|DSNClass20|`/7DEC2DBF` 为 Bremsen，`/8F75DFE8` 为 Bremsleistung|两键均指向制动。保留为旧审计与德文冲突的测试样本。|
|DSNClass31|`/CE6416CB` 为 Bremsen，`/EA3B3952` 为 Leistung|前者指向制动，后者仍需确认控件。禁止整包豁免。|

- [x] **补强 `domain_bad_116` 的制动语境校验。** 在 [hard_reject.json](../kb/rules/hard_reject.json) 保留原有 `"bad_zh_regex": "服务"`，改用 `service_brake_context` 算子并新增 `brake_bad_zh_regex` / `de_brake_regex` / `approved_brake_keys` / `approved_train_service_keys`（禁止全局正则扩成 `服务|班次`）。已在 [规则引擎](../tswloc/rules_engine.py)、[text_ops.py](../tools/text_ops.py) 及 [check_kb.py](../check_kb.py) 完成预编译与参数透传。
- [x] `cab_ui` 仅用于缩小范围，以核准键或同源哈希德文为据。提取期 [extract_pack.py](../extract_pack.py) 对同槽多键冲突记录完整 `key_de`（不再丢失逐键证据），规划期 [planner.py](../tswloc/planner.py) 保留 `key_ref`；`DSNClass20` 两键均为制动故判定为 `brake` 并剥离矛盾的旧审计提示，`DSNClass31` 混合冲突判定为 `conflict` 并强制送必审。提取分流、初译、记忆复用、二审写回与打包五阶段共用同一 `evidence` 判断。
- [x] 回归与单测已覆盖：明确制动拦“班次”、放“常用制动”；`Leistung` / `Zug` / 无证据时不自动拒“班次”；合成已核准班次语境放“班次”；`{Service}` 与 `{%}` 占位符均严格校验。`eval/regression_cases.jsonl` 已收录 4 个 DSN 键、`BRHeavyFreightPack` `Zug {Service}`、合成班次及 `Service {%}` 样本（`BRHeavyFreightPack` 的实机界面含义仍待游戏内核实后决定是否晋升金标）。

- [x] `FTS_SBN4024Expansion` 的 4 项编组告警已清零。已核准 `S-Bahn Steiermark → 施蒂利亚州城市快铁`（兼容 `S-Bahn → 城市快铁`），同步写入 [德奥 L2](../kb/dictionaries/L2_region/de_at.json)（并汉化 `Regiobahn → 区域列车` 消除 L2 句内 `bare_foreign_word` 冲突）、[编组模板](../tswloc/text_utils.py) 与 [继承过滤](../kb/rules/inherit_filters.json)，覆盖单组、双组各自的空载和载客版，普通 `S-Bahn` 仍匹配“城市快铁”。
- [x] 已核验 `GB Railfreight → GBRf`。第二波通过 `audit_translation` 与 `translation_blockers` 精确整串豁免收口（`is_valid_non_han_override`、`translation_blockers`、`audit_translation` 三者均通过），`Drs → DRS`、`Gbrf → GBRf` 同样全部通过；长句漏译反例 `GB Railfreight service to Crewe → GBRf` 仍命中 `missing_han`。
- [x] 已复核非汉字译文分母：第二波平铺人工覆盖清零迁移后，有效 L1/L2/L3 共 `101` 条，加 glossary 为 `118` 条，连同人工覆盖共 `118` 条，按原文与译文去重仍为 `118` 对。已抽查并单测确认 `AWS`、`BP`、`DRA`、`GSMR -> GSM-R`、`18c -> 18℃`、`Vectron`、`Railjet` 均干净通过，且未放宽普通英文反回声拦截（`STOP`、`WAIT`、`Car 10`、`open window`、`mph limit` 仍拦截）。

## P1　按全部未锁定引用安排站名核准

[规划器](../tswloc/planner.py) 将班次和股道拆出站名、站场或其他地点。完整文本精确表 glossary 不参与站名锁定。查找顺序为本包 L3、限定作用域的人工覆盖、地区及允许继承的 L2、地区匹配的专用站名。必审项主动绕过站名锁定。

两包均有 2,389 个站名键，214 个已锁定，队列 2,175 个。扣除 395 个必审键后剩 1,780 个普通缺口键，按原文合并为 **1,779 个名称**。`Station One` 横跨 `uk` 和 `de_at` 两个键。名称包括车场和占位地名，不能直接当作可锁定的真实车站数。

|缺口分组|名称|旧包引用 / 涉及任务|新包引用 / 涉及任务|新包引用占比|
|---|---:|---:|---:|---:|
|glossary 已有译名|24|12,505 / 9,270|12,525 / 9,280|40.3%|
|glossary 没有译名|1,755|18,456 / 13,588|18,517 / 13,624|59.7%|
|合计，任务去重|1,779|30,961 / 18,957|31,042 / 19,003|100%|

同一任务对相同站名键只计一次，两端不同则分别计。新包有 21,096 个普通拼装任务，其中 2,093 个没有缺失站名。同一任务可同时出现在上表两组。

|新包候选方案|名称|可覆盖引用|涉及任务|可补齐全部缺失站名的任务|
|---|---:|---:|---:|---:|
|只核准 glossary 已有项|24|12,525|9,280|5,379|
|上述 24 项加表外前 25|49|20,130|13,520|10,504|
|全体按未锁定引用排序取前 50|50|20,610|13,749|10,896|

**建议按全体前 50 开始核准。** 24 加 25 是 49 项。改用真正的前 50，多覆盖 480 次引用、392 个可补齐全部缺口的任务。表中假设入选名称在相应地区全部获准，覆盖上限约为 66.4% 的缺失引用。站名缓存按键复用，引用次数不能换算成模型请求数、错译数或必然节省的成本。

### 候选明细

括号为新包普通任务未锁定引用次数。地区来自任务，最终写入前仍需核对线路与站点类型。

|来源|优先核准的名称|
|---|---|
|glossary 已有，前 50 内的 18 项|London Euston（4,486）、Manchester Piccadilly（1,327）、Birmingham New Street（1,265）、Liverpool Lime Street（970）、Crewe（866）、Leeds（479）、Sheffield（402）、Manchester Airport（381）、Glasgow Central（358）、Preston（322）、Edinburgh（280）、Blackpool North（273）、Carlisle（271）、Turnov（165）、Lancaster（155）、Holyhead（139）、Doncaster（132）、Wigan North Western（86）|
|表外前 25 中的英国 19 项|Elephant & Castle（1,618）、Watford Junction（1,076）、Harrow & Wealdstone（893）、Cardiff Central（375）、Tring（336）、Nottingham（308）、Milton Keynes Central（306）、Lichfield Trent Valley（210）、London Victoria（194）、Chester（176）、East Croydon（170）、Walsall（164）、Bromsgrove（158）、Milton Keynes（149）、Penarth（126）、Shrewsbury（124）、St Albans Abbey（119）、Leicester（117）、Windsor & Eton Central（112）|
|表外前 25 中的德奥 6 项|Dresden Hbf（245）、München Hbf（145）、Leipzig Hbf（138）、Bludenz（123）、Bregenz（115）、Meißen Triebischtal（108）|
|全体前 50 还包括的 7 项|Morecambe（106）、Cardiff Bay（102）、Redditch（100）、Parkgate（87）、Sheffield Cathedral（87）、Rugeley Trent Valley（85）、Manchester Victoria（81）|
|glossary 已有，排在前 50 之后的 6 项|Stafford（50）、Semily（45）、Leamington Spa（36）、Birmingham Int（32）、Doncaster IEP（3）、Doncaster Iport（2）|

- [x] 对照 `London Euston` 与 `Euston`、`Manchester Piccadilly` 与 `Manchester Picc`、`Birmingham New Street` 与 `Birmingham NS`。全称、简称分别通过回归测试；`Crewe` 锁定不会误覆盖 `Crewe Electric Depot`。
- [x] `Shrewsbury`（什鲁斯伯里）已扩展到英国通用站名表与 `routes.json`；`Milton Keynes Central`（米尔顿凯恩斯中央）和 `Milton Keynes`（米尔顿凯恩斯）已成对核准并保留全称与简称区别。
- [x] 德奥 `Hbf` 已统一为“地名＋总站”：`Dresden Hbf → 德累斯顿总站`、`München Hbf → 慕尼黑总站`、`Leipzig Hbf → 莱比锡总站`（同步写入 `rail_terms.tsv`、`routes.json` 与 `de_at.json`）。
- [x] 全体前 50 站名已全部写入 [rail_terms.tsv](../kb/dictionaries/rail_terms.tsv) 的 `station` 类并同步 [routes.json](../kb/dictionaries/routes.json)（英国 43 项、德国 4 项、奥地利 2 项、捷克 `Turnov` 1 项）；除多词专名站与 `Turnov` 外，已按白名单将 18 个零歧义英国单词纯地名站（`Crewe`、`Preston`、`Sheffield`、`Carlisle`、`Leeds`、`Shrewsbury`、`Tring`、`Nottingham`、`Doncaster`、`Edinburgh`、`Walsall`、`Lancaster`、`Leicester`、`Bromsgrove`、`Redditch`、`Holyhead`、`Penarth`、`Morecambe`）和 2 个奥地利站（`Bludenz`、`Bregenz`）同步写入对应 `L2_region/*.json` 以覆盖长句与独立标签，`Euston`、`Liverpool`、`York`、`Reading`、`Parkgate`、`Chester` 等保守留在 `rail_terms.tsv`（仅 `station` 域），`Bregenz` 与 `St. Margrethen` 跨境测试通过。
- [x] 已在 `tests/test_dict_remediation.py` 与 `tsw-cn/outputs/coverage-wave1/` 验证 `locked_stations` 从 `214` 增至 `264`，且 `Turnov` 仅在捷克锁定、不在英国锁定。

## P1　清理重复来源与跨语境提示

### 人工覆盖迁移

**代码侧决定，第二波实施。** 对通过现有作用域、歧义、必审和译文合法性筛选的 `dict_exact`，将其提到同输入、其他批次 AI 记忆之前。理由是人工覆盖迁到分层表后，已核准的译法应继续生效。当前批次的有效续跑结果仍优先，避免覆盖本轮已经审校的改写。

- [x] 在 [planner.py](../tswloc/planner.py) 复用现有 `dict_allowed` 判定（并排除 `service_conflict`），已将同输入历史复用移到合法分层精确匹配 `dict_exact` 之后、glossary 之前；保留用户手工覆盖、当前批次续跑、作用域人工覆盖的原有优先级，跨输入导入保留兼容性检查和顺序。
- [x] 已提交六格优先级矩阵及边界回归（[test_dict_remediation.py](../tests/test_dict_remediation.py)）：下表第二行右侧已改为 `('dict_exact', '奥铁 5022 型 CityShuttle')`，其余五格不变；同时验证无精确命中时复用旧译、无效当前译文被拒、必审不跳过、跨包隔离。

- [x] [curated_overrides.json](../kb/dictionaries/curated_overrides.json) 的 236 个平铺重复键已验证在有效 L1/L2/L3 有 100% 同值词对（`zh_diffs=0`、`st_diffs=0`），第二波已清空平铺重复键并保留 `by_pak`/`by_region` 作用域机制（全量 `curated_override=0`，`dict_exact` 升至 `832`）。
- [x] 已区分用户手工覆盖、当前批次续跑、分层精确表、其他批次复用与跨输入导入五层顺序；[长段润色](../tswloc/reviewer.py) 已补充跳过 `dict_exact`（含超长合成 `lore` 单测）。

复现实例取 `FTS_OEBB5022` 的 `ÖBB 5022 CityShuttle`，在临时目录注入通过校验的模拟旧译。下表后两行使用同一输入并启用历史复用。

|缓存状态|保留人工覆盖|在内存停用人工覆盖|
|---|---|---|
|空缓存|奥铁 5022 型 CityShuttle（人工覆盖）|奥铁 5022 型 CityShuttle（分层表）|
|其他批次旧译|奥铁 5022 型 CityShuttle（人工覆盖）|奥地利铁路 5022 型 CityShuttle（记忆）|
|当前批次续跑|奥地利铁路 5022 型 CityShuttle（记忆）|奥地利铁路 5022 型 CityShuttle（记忆）|

- [x] 已保留有依据的地域差异：`Conductor` 在美国 L2 仍为“车长”，在 `BirminghamShrewsbury` L3 仍为“列车长”（已入单测保护）。

### L1 单词及地域边界

[加载器](../tswloc/kb_loader.py) 将 TSV 的 `operation`、`cab`、`traction`、`brake` 四类按原键补进 L1，已有 JSON 值优先。L1 从 105 条扩到 213 条。L2 共 9 个文件 893 条，L3 共 10 个文件 161 条，glossary 183 条。

**两条风险词直接来自 [L1_global.json](../kb/dictionaries/L1_global.json)。** 只改 TSV 对 `Possession` 和 `Portal` 无效。相反，只把 TSV 词复制到 L2，保留原合并来源，仍会在其他地区匹配。迁移后要检查加载结果和实际 `match_terms_for`。

|词条|新包匹配证据|待办与反例|
|---|---|---|
|`Possession → 封锁施工`|35 项均在英国，含 11 项叙事。模拟 `in your possession` 仍命中“封锁施工”。|测试施工封锁、持有物品两种语义。只下沉英国 L2 仍会误伤英国叙事，优先用工程短语或语境限制。|
|`Portal → 地图边界`|275 项，英国 254、德奥 13、日本 5、美国 3。134 项为时刻表角色。模拟 `tunnel portal` 仍命中“地图边界”。|保留地图边界点测试。核准 `Tunnel Portal → 隧道洞门` 后测长词优先和复数形式，不按地区整体移动。|
|`British Rail`、`British Railways`、`TPWS Isolation`|来自 TSV，各命中 60、10、17 项，当前均在英国。|核准是否限定英国。保留其他地区叙事明确提到英国铁路的正例。|

新增 108 条中有 8 个单词。下表按规划任务调用 [术语匹配器](../tswloc/text_utils.py)，同一任务每词计一次。匹配量包括已直接解决和可拼装任务，实际发给模型的次数取决于后续分流。模拟反例证明匹配边界，不能据此判定成品已误译。

|TSV 新增单词|匹配任务|地区数|其中叙事任务|核验重点|
|---|---:|---:|---:|---|
|Signaller|118|5|9|英国以外有 24 项，核对岗位，避免直接缩到英国。|
|Handbrake|57|6|1|完整手制动词组及手柄名称。|
|Headshunt|48|1|0|牵出线与地点专名，另测分写 `Head Shunt`。|
|Compressor|45|4|0|与 `Air Compressor` 长词对照。|
|Coupling|42|5|13|区分连挂动作和实体连接装置。|
|Taillights|28|2|0|尾灯开关与状态。|
|Uncoupling|20|4|13|区分解挂动作和机构名称。|
|Overspeed|8|1|1|超速状态与保护系统名称。|

## P2　按实际任务补 L3 和完整短句

### L3 集中度

[BirminghamShrewsbury](../kb/dictionaries/L3_dlc/BirminghamShrewsbury.json) 占 130/161 条（80.7%），其余 9 包共 31 条。新旧包按 `item_meta[wid].pak` 主包计数，前 15 均有 10 包 L3 为零。排名包括 Mod，共享任务仅归入一个主包。一个包没有专用表，仍可使用 L1、地区表、通用站名、glossary 和模型上下文。

|优先检查的空白包|旧包任务|新包任务|其中待拼装 / 必审拼装|驾驶室角色|优先抽查|
|---|---:|---:|---:|---:|---|
|PrestonCrewe|3,147|3,227|1,025 / 0|709|Springs Branch TMD 等场站及本线编组。|
|BRClass805|2,761|2,766|1,966 / 0|192|先共用伦敦通勤站名，再看 805 专属系统。|
|WCMLSouth|2,441|2,566|1,427 / 1,427|608|整包重译有两个触发条件，全部拼装任务绕过站名锁定。|
|BR145Expert|2,200|2,200|562 / 0|423|德铁专家模式控件，德语站名先走地区核准。|
|CreweManchester|2,141|2,168|1,022 / 0|457|曼彻斯特地区共用站名与局部站场分开。|
|BirminghamCrewe|1,688|1,787|561 / 0|612|跨线共用地名和本包车辆功能分开。|

其余四个空白包为 `CL-Intermodal`（1,840）、`Flukey_WCMLCP_2026_TT`（1,817）、`TSW7-SY-SouthYorkshireCommuter`（1,716）、`CL-Nuclear`（1,548）。角色与拼装维度可重叠。

**WCMLSouth 的触发原因已查明。** [DLC 策略](../kb/policies/dlc_selection.json) 把它列入强制整包重译名单。新包 `meta.json` 的 `dlc_selection.overhaul_comparison` 同时记录 `force_list` 和 `threshold`。审计重译键为 365/6,573（约 5.55%），超过 5% 阈值。分母是提取时纳入阈值计算的可译资源键，不能和规划任务数混用。[提取器](../extract_pack.py) 把 7 张表全部标为整包重译，因而 1,427 个拼装任务全部必审。只移出强制名单仍会触发阈值。

- [x] **已复核 `WCMLSouth` 365 个审计命中键与非命中班次对照**：去重后共 19 类问题，其中 `336` 条为 `Drive part of this Bakerloo line service.` 机翻腔、`8` 条为 `stopped short of` 语义相反、`12` 条缺中文，其余 9 条为术语/方向/拼接错误；非命中时刻表服务虽多数可拼装但存在部分 `Station` 冗余与错译（如 `Wembley H.S. -> 温布利停车侧线`）。确认保留 `WCMLSouth` 在 `force_overhaul_paks`，不取消必审。

- [x] **已为 4 个空白大包补充包独占核准 L3**（[PrestonCrewe.json](../kb/dictionaries/L3_dlc/PrestonCrewe.json) 7 项、[CreweManchester.json](../kb/dictionaries/L3_dlc/CreweManchester.json) 5 项、[BR145Expert.json](../kb/dictionaries/L3_dlc/BR145Expert.json) 2 项、[BRClass805.json](../kb/dictionaries/L3_dlc/BRClass805.json) 2 项），`locked_stations` 由 `264` 增至 `274`（站名缺口键 `1,730 -> 1,720`，未锁定引用 `10,432 -> 10,147`）。单测已验证本包命中、邻包不误用，以及必审项强制绕过站名锁定。
- [x] **已分开验证精确整句与强制复审站名拼装**：必审项命中 L3 整句仍记入 `required_mandatory`，强制复审站名拆分不继承 `locked_stations`。

### 高频短句反查

新包按原键统计，未直接解决、非拼装、长度不超过 60 字符且至少 10 项待译的有 238 种，其中 194 种没有匹配到 `terms`。这包括歧义词及代码。下面各组都没有直接译文和术语命中，仍可能有德文、审计证据或其他规则。

|原文|任务 / 必审|处理建议|
|---|---:|---|
|`Used the Horn`、`Used the Window Wipers`|28 / 6、28 / 10|先核准成就完成语气，分别与祈使句和控件名对照。|
|`You applied all the Route Maps!`|26 / 23|核对收集玩法中的张贴动作，新增 glossary 最多直接覆盖 3 项。|
|`Headout Right`、`Headout Left`|各 26 / 8|成对核对探头视角、左右方向与车窗控制。各有 24 项德文写作右窗或左窗。|
|`Switch Line Head Shunt`|20 / 18，另有尾空格版 4 / 3|合并统计是 24 项。德文指向调车及牵出线，先确认地点名与动作含义，保留原始空格。|
|`Service {Service}`|26 / 23|见 P1 的逐表证据，暂缓全局定译。|
|`PAUSE MENU`、`INTERACTIVE ELEMENTS`|23 / 4、21 / 4|额外发现的菜单候选，核对同类标题。|
|`EXTERNAL CAMERA`、`INTERNAL CAMERA`|18 / 2、17 / 2|额外发现的视角候选，成对核准。|

- [ ] 选择整句表时检查必审比例。glossary 跳过必审项及歧义短词。带德文的必审项通常也跳过 L1/L2 精确定译。若希望给模型提示，应检查实际 `terms`。例如 `Contact Signaller` 的 26 项都有 `Signaller` 提示，不能算零覆盖。
- [x] **已补入 9 条无歧义完整短句到 [glossary.csv](../kb/dictionaries/glossary.csv)**：`PAUSE MENU → 暂停菜单`、`INTERACTIVE ELEMENTS → 交互元素`、`EXTERNAL CAMERA → 外部视角`、`INTERNAL CAMERA → 内部视角`、`Used the Horn → 已鸣笛`、`Used the Window Wipers → 已使用车窗雨刷`、`You applied all the Route Maps! → 你已张贴所有线路图！`、`Headout Right → 右车窗探出视角`、`Headout Left → 左车窗探出视角`（`glossary_exact` 由 `782` 增至 `928`）。`Switch Line Head Shunt` 已由 L1 新增 `Head Shunt → 牵出线` 提供术语提示；`Service {Service}` 继续保持按证据上下文翻译。

### 禁止按频次给歧义短词新增全局直译

下列次数为新包按原文大小写、去两端空白后统计的规划任务。原始键仍需分开保存。`Locked` 的 44 项由 23 个无尾空格、17 个单尾空格和 4 个双尾空格组成。旧包的 `Open` 为 44 项、`Release` 为 30 项，不能直接沿用。

- [x] **已在 glossary、当前直接命中为零**。Released（35）、Low（35）、Off（34）、Isolated（33）、Forward（32）、Reverse（30）、High（29）、Neutral（27）、Normal（27），另有 On（31）、Set（16）。已从 `glossary.csv` 移出这 11 项，并在单测确认全部继续进入 `individual_queue` 上下文翻译。
- [ ] **不新增全局直译**。COASTING（47）、Locked（44）、Open（40）、Pressed（37）、Closed（36）、Release（26）。其中 COASTING、Locked、Pressed、Closed 当前均没有邻句。核验上下文前不能假定所有短词都已获得邻句。
- [ ] 对照车门开关、断路器分合、截断塞门、制动缓解、设备隔离或切除。先看资源键、角色、德文和可靠邻句。只有本包语义确实唯一时才考虑 L3。

### 无邻句时的抽检顺序

新包四组共 164 个任务，均无邻句，162 个有非共享德文对照。对应资源键均为十六进制标识，键本身没有控件语义。表名通常能定位车型，不能单凭车型判定操作。

|原文|任务|有德文|抽检重点|
|---|---:|---:|---|
|COASTING|47|47|先看 2 项 `SCHUBBETRIEB` 与 1 项 `ROLLEN LASSEN`，对照 44 项 `AUSROLLEN`。|
|Locked|44|44|对照 42 项 `Verriegelt` 和 2 项 `Gesperrt`，核对锁闭与禁用。|
|Pressed|37|35|35 项为 `Gedrückt`，先查下列两个无德文键。|
|Closed|36|36|均为 `Geschlossen`，仍须分设备核对关闭、闭合等状态。|

- [ ] 在 `short-text.csv` 筛 `no_local_context > 0`，从 `review_examples` 查包、模块、表和原始资源键。没有邻句时优先看同作用域德文，再看能指明控件的键名或表名。共享参考、证据冲突或仅有车型信息时保留人工复核，不能按高频译法自动定译。
- [ ] **首批成品必查这两个 Pressed 键**。一是 `NRMBR101` 的 `NRM_DB_BR101` 表 `/A1EC96B048CF8D289471758792150571`，二是 `Wuppertal` 的 `WPH_MRCE_BR185-5` 表 `/1039CD6F4C368DCFDC9B09A1C9A3D089`。回读成品并对照游戏中按下和松开时的状态，记录实际控件、译文和结论。无法确认则继续待审。

## P2　固定中文另表验收

统计 DLC 表中无待译 SID、保留原文且中英文同时匹配的资源键。分层词表变动无法自动改写这些保留项。下列数量是筛查量。

|筛查条件|资源键 / 包 / 不同原文|原文仅为该词组，忽略大小写|处理|
|---|---:|---:|---|
|`Parking Brake` 含“驻车制动”|537 / 80 / 90|43|有效 L1 用“停放制动”。逐键核准施加、缓解和开关状态，保留合理例外。|
|`Regulator` 含“节流阀”|342 / 9 / 66|44|先分蒸汽、电力、内燃及设备语境。有效 L1 的 `Throttle → 牵引手柄` 不能代替逐车型判断。|

- [x] 已完成 43 个精确 `Parking Brake` / `PARKING BRAKE` 键（德文全部为 `Parkbremse`/`Federspeicherbremse`/`Handbremse`）的修复（写入 [official_fixes.json](../data/official_fixes.json) 31 组，`extract_pack.py` `fix_keys` 由 `11,065` 增至 `11,108`，经真实 `repak.exe` 打包解包回读 `43/43 OK`），并复核全部 44 个精确 `Regulator` / `REGULATOR` 键（德文全部为蒸汽机车 `Regler`/`REGLER`）保留原官中“节流阀”为例外。明细见 [fixed_exact_87_audit.csv](../tsw-cn/outputs/coverage-wave2/fixed_exact_87_audit.csv)。
- [ ] 其余短语级固定中文（`coverage-wave2/fixed.csv` 共 836 行：含 `Parking Brake` 494 行（精确 0）、`Regulator` 342 行（精确 44））待后续分包、分车型批次验收。

## 复测与交付

在仓库根目录运行 [覆盖核验工具](../tools/audit_dictionary_coverage.py)。它读取 ZIP 快照，在临时工作目录建计划，不连接模型。输出目录必须是新目录，避免覆盖已填写的验收结果。

~~~powershell
$env:PYTHONUTF8 = '1'
python -B -m tools.audit_dictionary_coverage tsw-cn/inputs/TSW7-Full-Input.zip tsw-cn/outputs/coverage-check
python -B check_kb.py --audit-dicts
python -B eval/run_regression.py
python -B eval/score_golden.py
~~~

|输出|用途|
|---|---|
|`summary.json`、`stations.csv`|记录输入、知识库和命中层，列出普通未锁定名称、地区、引用、glossary 译名及是否入选表外前 25。|
|`packages.csv`、`short-text.csv`|按主包统计工作量，按保留原始空格的精确键列短句、必审、术语、邻句、德文覆盖和抽检位置。|
|`L1.csv`、`fixed.csv`|核对 L1 来源、匹配地区和叙事任务，另附 879 行固定中文待验收记录。|

`short-text.csv` 仅在筛选时去掉两端空白，保留大小写。合计至少 10 个待译任务的 240 组共导出 257 行原键，包含低频尾空格变体。按 `pending >= 10` 可还原原口径 238 行。`ref` 包含 `shared_ref`，后者标记共享参考。`no_local_context` 统计既无邻句又没有非共享德文的任务，其他上下文仍可能存在。`review_examples` 每个原键最多列 3 个任务，每个任务最多列主包内 2 个资源位置，仅供定位。

本次知识库检查 0 错误，104 条正例通过，80 条反例全部拦截，金标参考译文自检 72/72。金标脚本未提供 `--pred` 时使用参考译文。验证模型必须提供预测文件并核对金标 ID 完整性。

1. 改词后按 [提取说明](../README.md#生成-dlc-输入) 重建 ZIP。对照两次输入标识、知识库 SHA 和任务身份，逐项解释增减及改译。
2. 用空缓存跑全量，再用同一批样本跑单包、同批次续跑、跨输入复用。检查 `resolved_layers`、`locked_stations`、实际请求中的 `terms` 和必审完成记录。
3. 打包后回读目标资源键，核对地点、车型、动作方向、占位符及原始格式。通过硬规则检查仍需语义验收。
