"""Compared configurations (design v0.2 §7.3). Each set lists the configurations that apply to it; a
configuration that cannot run in this environment is reported as skipped, never silently dropped."""
from __future__ import annotations

CONFIGS: dict[str, str] = {
    "B0": "通用大模型：不检索，直接回答",
    "B1": "Naive RAG：段落切块 + top-k 检索 + 生成，模型自带引用；不做程序核验",
    "S": "本系统完整配置",
    "S-rog": "去研究对象图谱：只检索段落，无实体别名、表格对象与关系边扩展",
    "S-chain": "去证据链：单次混合检索后直接作答",
    "S-mm": "去多模态解析：纯文本按页切块，无表格/图/公式对象",
    "S-verify": "去程序核验：由模型自查引用是否支持",
    "S-conflict": "去冲突处理：不检测冲突",
    "S-probe": "去召回探针与饱和停止：固定查询、单轮、无滚雪球",
    "S-heal": "去自愈层：不分类的简单重试，无 JSON 修复",
}

APPLIES: dict[str, list[str]] = {
    "E1": ["B0", "B1", "S", "S-rog", "S-chain"],
    "E2": ["S", "S-mm"],
    "E3": ["B1", "S", "S-verify", "S-mm"],
    "E4": ["S", "S-conflict"],
    "E5": ["S", "S-probe"],
    "E6": ["S", "S-heal"],
    "E8": ["S", "S-verify"],
    "E9": ["S"],
    "E10": ["S"],
}


def pick(set_id: str, wanted: list[str] | None) -> list[str]:
    allowed = APPLIES[set_id]
    if not wanted:
        return list(allowed)
    bad = [c for c in wanted if c not in allowed]
    if bad:
        raise ValueError("%s does not apply to %s (allowed: %s)" % (", ".join(bad), set_id, ", ".join(allowed)))
    return list(wanted)
