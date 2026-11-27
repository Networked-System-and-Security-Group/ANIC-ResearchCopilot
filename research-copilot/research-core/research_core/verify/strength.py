"""Strength calibration (design v0.2 §4.4.2): the evidence decides how strong the
wording may be; stronger wording is downgraded by the program."""
from __future__ import annotations

import re
from typing import Optional

ORDER = ["conjecture", "suggest", "show", "establish"]
WORDS = {
    "establish": {"zh": ["证实", "一致表明", "确立"], "en": ["establish", "consistently show", "demonstrate conclusively", "prove"]},
    "show": {"zh": ["表明", "报告", "显示"], "en": ["show", "report", "demonstrate", "find"]},
    "suggest": {"zh": ["提示", "可能", "或许"], "en": ["suggest", "may", "might", "indicate"]},
    "conjecture": {"zh": ["推测", "我们假设", "猜想"], "en": ["hypothesize", "conjecture", "speculate"]},
}
_STRONG_ZH = re.compile(r"证实|一致表明|确立|证明|显著(?:提升|优于|高于)")
_SHOW_ZH = re.compile(r"表明|报告|显示|发现")
_SUGGEST_ZH = re.compile(r"提示|可能|或许|似乎")
_CONJ_ZH = re.compile(r"推测|假设|猜想")
_STRONG_EN = re.compile(r"\b(establish(?:es|ed)?|prove[sn]?|consistently show|significantly (?:improve|outperform)s?)\b", re.I)
_SHOW_EN = re.compile(r"\b(shows?|reports?|demonstrates?|finds?|found|achieves?)\b", re.I)
_SUGGEST_EN = re.compile(r"\b(suggests?|may|might|indicates?|appears?)\b", re.I)
_CONJ_EN = re.compile(r"\b(hypothesi[sz]e|conjecture|speculate)\b", re.I)
DOWNGRADE = [(re.compile(r"证实|确立|证明"), "表明"), (re.compile(r"一致表明"), "表明"), (re.compile(r"显著(提升|优于|高于)"), r"\1"),
             (re.compile(r"\bproves?\b", re.I), "shows"), (re.compile(r"\bestablish(es)?\b", re.I), "shows"),
             (re.compile(r"\bsignificantly (improve|outperform)s?\b", re.I), r"\1s")]
DOWN_TO_SUGGEST = [(re.compile(r"表明|报告|显示|证实|证明"), "提示"), (re.compile(r"\b(shows?|demonstrates?|proves?|establish(es)?)\b", re.I), "suggests")]


def wording_strength(sentence: str) -> str:
    s = sentence or ""
    if _CONJ_ZH.search(s) or _CONJ_EN.search(s):
        return "conjecture"
    if _STRONG_ZH.search(s) or _STRONG_EN.search(s):
        return "establish"
    if _SUGGEST_ZH.search(s) or _SUGGEST_EN.search(s):
        return "suggest"
    if _SHOW_ZH.search(s) or _SHOW_EN.search(s):
        return "show"
    return "show"


def allowed_strength(n_verified_sources: int, any_abstract_only: bool = False, stats_significant: Optional[bool] = None,
                     indirect: bool = False, broken_chain: bool = False) -> str:
    if broken_chain or n_verified_sources == 0:
        return "conjecture"
    if any_abstract_only or indirect or stats_significant is False:
        return "suggest"
    if n_verified_sources >= 2 or stats_significant:
        return "establish"
    return "show"


def exceeds(written: str, allowed: str) -> bool:
    return ORDER.index(written) > ORDER.index(allowed)


def downgrade(sentence: str, allowed: str) -> str:
    out = sentence
    rules = DOWNGRADE if allowed == "show" else DOWN_TO_SUGGEST + DOWNGRADE
    for pat, rep in rules:
        out = pat.sub(rep, out)
    if allowed == "conjecture" and wording_strength(out) != "conjecture":
        out = ("我们推测：" + out) if re.search(r"[一-鿿]", out) else "We conjecture that " + out[:1].lower() + out[1:]
    return out


#: Absolute claims no retrieval can back (overall plan §3.3, academic norms): "first", "nobody has done", "proves".
#: Novelty is stated as "not found in the retrieved works"; whether something is first is the researcher's call.
OVERCLAIM = [
    (re.compile(r"首创(?:性)?|开创性地?首次|首次提出|首次实现|首次|前所未有|史无前例"), "在检索到的工作中未见"),
    (re.compile(r"(?:尚|从)?无人(?:做过|提出过?|研究过)|没有人(?:做过|提出过?)"), "在检索到的工作中未见"),
    (re.compile(r"证明了"), "表明"),
    (re.compile(r"\b(?:the )?first(?: ever| to| time)?\b(?= (?:to |time|work|method|approach|study|paper))", re.I), "not found in the retrieved works:"),
    (re.compile(r"\b(?:no one|nobody) has (?:ever )?(?:done|proposed|studied)\b", re.I), "not found in the retrieved works"),
    (re.compile(r"\bunprecedented\b", re.I), "not found in the retrieved works"),
    (re.compile(r"\bprove[sd]?\b", re.I), "shows"),
]


def overclaims(sentence: str) -> list[str]:
    """The over-claiming phrases in a sentence."""
    out = []
    for pat, _ in OVERCLAIM:
        out += [m.group(0) for m in pat.finditer(sentence or "")]
    return out


def soften(sentence: str) -> str:
    """Replace over-claiming phrases with what the evidence can carry."""
    out = sentence or ""
    for pat, rep in OVERCLAIM:
        out = pat.sub(rep, out)
    return out
