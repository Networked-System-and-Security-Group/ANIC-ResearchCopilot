"""Number normalization for table cells and text (±, %, scientific, thousands)."""
from __future__ import annotations

import re
from typing import Optional

_NUM = re.compile(r"^[\s(]*(?P<sign>[-+−–]?)\s*(?P<num>\d[\d,]*(?:\.\d+)?|\.\d+)(?:\s*[eE×x]\s*10\^?\s*(?P<exp2>[-+−]?\d+)|[eE](?P<exp>[-+−]?\d+))?"
                  r"\s*(?:(?:±|\+/-|\+-)\s*\d[\d.]*)?\s*(?P<unit>%|ms|s|gb|mb|k|m|b|x)?[\s)*†‡§¶]*$", re.I)


def parse_number(text: str) -> tuple[Optional[float], str]:
    """'78.4±0.2' -> (78.4, ''); '12.3%' -> (12.3, '%'); '1.2e-3' -> (0.0012, ''); '1,234' -> (1234, '')."""
    t = (text or "").strip().replace("−", "-")
    if not t or len(t) > 32:
        return None, ""
    m = _NUM.match(t)
    if not m:
        return None, ""
    num = float(m.group("num").replace(",", ""))
    exp = m.group("exp") or m.group("exp2")
    if exp:
        num *= 10 ** int(exp.replace("−", "-"))
    if m.group("sign") in ("-", "−", "–"):
        num = -num
    return num, (m.group("unit") or "").lower()
