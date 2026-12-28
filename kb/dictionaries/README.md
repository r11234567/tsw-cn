# `kb/dictionaries/`（占位说明）

按重构规划与用户指令，**现有词典及非代码数据文件在本阶段（Phase 1）保持原样、不做任何修改**，留待后续专门的“词典清洗专项”一次性处理并迁入本目录：

- `L1_global.json` — 跨国通用铁路词组（≥2 词或无歧义专词，严禁单字/地名）
- `L2_region/*.json` — 9 个国家主词典（`uk / de_at / us / fr / jp / cz / ch / nl / ca`）
- `L3_dlc/*.json` — 仅放单 DLC 独有小站/剧情标题/错拼别名（严禁重复抄写 L2）
- `exact_only.json` — 替代原 `glossary.csv`，仅整句完全相等时命中，严禁进 Prompt 子串扫描
- `allowed_variants.json` — 显式备案的合法区域差异（如美铁 `Conductor=车长` vs 英/日铁 `列车长`）
- `routes.json` — 包→国家映射、线路背景、可信站名国别

在迁入完成前，`tswloc/kb_loader.py` 会自动以**只读方式**回退读取仓库根目录下的 `dictionaries/` 与 `glossary.csv`。
