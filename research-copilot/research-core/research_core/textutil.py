"""Text helpers: normalization, tokenization, numbers, JSON repair, sentences.

Pure functions, shared by parsing, retrieval and verification.
"""
from __future__ import annotations

import json
import re
import unicodedata

_WS = re.compile(r"\s+")
_HYPHEN_BREAK = re.compile(r"(\w)-\s*\n\s*(\w)")
_EN_TOKEN = re.compile(r"[a-z0-9][a-z0-9\-\.]*[a-z0-9]|[a-z0-9]")
_CJK_RUN = re.compile(r"[一-鿿]+")
_NUMBER = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?%?")
_YEAR = re.compile(r"^(19|20)\d{2}$")
_SENT_SPLIT = re.compile(r"(?<=[。！？；!?;])\s*|(?<=\.)\s+(?=[A-Z一-鿿\"'(\[])")
_INVISIBLE = re.compile("[­​‌‍⁠﻿]")
_DASHES = str.maketrans({c: "-" for c in "‐‑‒–—―−﹣－"})
_QUOTES = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "´": "'", "`": "'",
                         "“": '"', "”": '"', "„": '"', "″": '"', "«": '"', "»": '"'})
_STOP = frozenset("a an the of and or in on for to with by from as at is are was were be been this that these those we our it its".split())


def normalize(s: str) -> str:
    """Lower-case, NFKC (ligatures, full-width), unify dashes/quotes, join hyphenated
    line breaks, drop invisible characters and collapse whitespace."""
    s = unicodedata.normalize("NFC", s or "")
    s = _INVISIBLE.sub("", s)
    s = _HYPHEN_BREAK.sub(r"\1\2", s)
    s = unicodedata.normalize("NFKC", s)
    s = s.translate(_DASHES).translate(_QUOTES)
    return _WS.sub(" ", s).strip().lower()


def tokenize(s: str, drop_stop: bool = False) -> list[str]:
    """English words plus CJK bigrams (single CJK characters stay as unigrams)."""
    s = normalize(s)
    toks = _EN_TOKEN.findall(s)
    if drop_stop:
        toks = [t for t in toks if t not in _STOP]
    for m in _CJK_RUN.finditer(s):
        run = m.group(0)
        if len(run) == 1:
            toks.append(run)
        toks.extend(run[i:i + 2] for i in range(len(run) - 1))
    return toks


def fts_text(s: str) -> str:
    """Pre-tokenized text for the SQLite FTS5 unicode61 tokenizer (works for CJK)."""
    return " ".join(t.replace("-", "_").replace(".", "_") for t in tokenize(s))


def fts_query(s: str) -> str:
    toks = list(dict.fromkeys(t.replace("-", "_").replace(".", "_") for t in tokenize(s, drop_stop=True)))
    return " OR ".join('"%s"' % t for t in toks if t)


def extract_numbers(s: str) -> list[str]:
    out = []
    for m in _NUMBER.finditer(s or ""):
        tok = m.group(0).strip("+-")
        core = tok.rstrip("%").replace(",", "")
        if not core or core == "." or _YEAR.match(core):
            continue
        out.append(tok)
    return out


def number_key(tok: str) -> str:
    return str(tok).rstrip("%").replace(",", "").lstrip("+-")


def to_float(tok: str) -> float | None:
    try:
        return float(number_key(tok))
    except ValueError:
        return None


def split_sentences(s: str) -> list[str]:
    return [p.strip() for p in _SENT_SPLIT.split(s or "") if p and p.strip()]


def clamp(s: str, limit: int) -> str:
    return s if len(s) <= limit else s[: max(0, limit - 1)] + "…"


_LETTER = re.compile(r"[A-Za-z一-鿿]")
_STAMP = re.compile(r"^(arxiv:\S+|preprint|under review|copyright|©|doi:|https?://)", re.I)


def clean_text(text: str) -> str:
    """Drop extraction noise lines (axis ticks, number-only rows, stamps, links)."""
    out: list[str] = []
    for line in (text or "").splitlines():
        s = line.strip()
        if not s:
            if out and out[-1] != "":
                out.append("")
            continue
        letters = len(_LETTER.findall(s))
        if letters < 3 or (letters < 0.4 * len(s.replace(" ", "")) and len(s) < 60):
            continue
        if _STAMP.match(s):
            continue
        out.append(s)
    return "\n".join(out).strip()


def extract_json(text: str) -> dict | list | None:
    """First balanced JSON object/array in model output, with light repair; falls
    back to salvaging the longest complete prefix of a truncated object."""
    if not text:
        return None
    t = re.sub(r"^```(?:json)?\s*", "", text.strip())
    t = re.sub(r"\s*```\s*$", "", t)
    try:
        return json.loads(t)
    except ValueError:
        pass
    starts = [i for i in (t.find("{"), t.find("[")) if i >= 0]
    if not starts:
        return None
    start = min(starts)
    depth, in_str, esc = 0, False, False
    for i in range(start, len(t)):
        c = t[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c in "{[":
            depth += 1
        elif c in "}]":
            depth -= 1
            if depth == 0:
                chunk = t[start:i + 1]
                for cand in (chunk, _repair(chunk)):
                    try:
                        return json.loads(cand)
                    except ValueError:
                        continue
                break
    return salvage_json_prefix(t[start:])


def salvage_json_prefix(text: str) -> dict | list | None:
    """Recover a truncated JSON value: cut at the last complete element and close brackets."""
    t = text
    stack: list[str] = []
    cuts: list[tuple[int, str]] = []
    in_str = esc = False
    for i, c in enumerate(t):
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c in "{[":
            stack.append("}" if c == "{" else "]")
        elif c in "}]":
            if not stack:
                break
            stack.pop()
            cuts.append((i + 1, "".join(reversed(stack))))
        elif c == ",":
            cuts.append((i, "".join(reversed(stack))))
    for idx, closing in reversed(cuts[-300:]):
        cand = t[:idx] + closing
        for c2 in (cand, _repair(cand)):
            try:
                return json.loads(c2)
            except ValueError:
                continue
    return None


def _repair(s: str) -> str:
    s = re.sub(r",\s*([}\]])", r"\1", s)
    s = re.sub(r"(?<=[{,])\s*'([^']*)'\s*:", r'"\1":', s)
    return s
