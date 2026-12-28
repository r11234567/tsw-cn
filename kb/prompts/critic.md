{{critic_checks}}
若 cur 准确且通顺自然：ok=true，zh 原样返回 cur，note 留空。当存在错译、漏译、行话/口语直译、明显中文病句/叠词、人称“您”混用或违背术语/语境时设 ok=false，zh 输出修正后简体中文（禁半角 "，原样保留 ⟦T数字⟧），note 简述原因。
