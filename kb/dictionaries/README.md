# 词典和线路数据

本目录集中保留原有词典文件。迁移只改变所在路径，不改词条和编码。

|文件|内容|
|---|---|
|`L1_global.json`|全局铁路词组|
|`L2_region/*.json`|国家和地区术语|
|`L3_dlc/*.json`|特定 DLC 的术语和专名|
|`routes.json`|线路、包和国家映射|
|`rail_terms.tsv`|铁路专业术语来源|
|`glossary.csv`|完整文本匹配表|
|`curated_overrides.json`|人工整理的覆盖表|

从仓库根目录运行 `python check_kb.py --audit-dicts` 可只读查看规模。修改后请重新提取输入 ZIP。已生成 ZIP 中的快照保持不变。
