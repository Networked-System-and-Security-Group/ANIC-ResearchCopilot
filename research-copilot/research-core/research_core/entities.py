"""Entity normalization (design v0.2 §4.1.2): methods, datasets, metrics, tasks.

Names are normalized by rule (case, separators, unicode), resolved against an
alias table and merged only after a conflict check; every merge or split is
logged so a wrong merge can be undone from the panel. Entities are the bridges
of multi-hop reasoning and parts of comparability keys.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable, Optional

from .resilience import INPUT, RCError
from .schemas import Entity, Table, now_iso
from .workspace import Workspace

_SEP = re.compile(r"[\s\-_/.,:;()\[\]{}'\"`~*†‡§]+")
_ABBR = {"acc": "accuracy", "accuracy": "accuracy", "top1": "top1accuracy", "top1acc": "top1accuracy", "top1accuracy": "top1accuracy",
         "top5": "top5accuracy", "top5acc": "top5accuracy", "ppl": "perplexity", "em": "exactmatch", "f1score": "f1", "auroc": "auc",
         "rocauc": "auc", "wer": "worderrorrate", "cer": "charactererrorrate", "map": "map", "miou": "miou"}
METRIC_RE = re.compile(r"\b(acc(uracy)?|top-?[15]|f1|bleu|rouge(-?[l12])?|meteor|cider|map|miou|iou|auc|auroc|ppl|perplexity|"
                       r"error|err|precision|recall|em|exact match|wer|cer|psnr|ssim|fid|latency|throughput|speed(up)?|mse|mae|rmse|"
                       r"准确率|召回率|精确率|困惑度|错误率)\b", re.I)
OURS_RE = re.compile(r"\(ours\)|\bours\b|\bproposed\b|本文|我们的", re.I)
DATASET_IN_CAPTION = re.compile(r"\b(?:on|for|using)\s+(?:the\s+)?([A-Z][A-Za-z0-9\-]+(?:[ -](?:\d+[kKmM]?|[A-Z][A-Za-z0-9\-]+))?)")


def norm_key(name: str) -> str:
    s = unicodedata.normalize("NFKC", name or "").lower().strip()
    s = OURS_RE.sub("", s)
    k = _SEP.sub("", s)
    return _ABBR.get(k, k)


def guess_kind(name: str, context: str = "") -> str:
    if METRIC_RE.search(name or ""):
        return "metric"
    return "other"


class EntityRegistry:
    def __init__(self, ws: Workspace):
        self.ws = ws
        self._by_key: Optional[dict[str, str]] = None

    def _keys(self) -> dict[str, str]:
        if self._by_key is None:
            self._by_key = {}
            for e in self.ws.query("entity"):
                for n in [e.canonical] + e.aliases:
                    self._by_key.setdefault(norm_key(n), e.id)
        return self._by_key

    def find(self, name: str, kind: Optional[str] = None) -> Optional[Entity]:
        eid = self._keys().get(norm_key(name))
        if not eid:
            return None
        e = self.ws.get(eid)
        if e is None or (kind and e.kind != kind and e.kind != "other" and kind != "other"):
            return None
        return e  # type: ignore[return-value]

    def resolve(self, name: str, kind: str = "other", occurrence: str = "", by: Optional[dict] = None) -> Entity:
        """Find or create the entity for `name`; records the occurrence and keeps the surface form as alias."""
        name = re.sub(r"\s+", " ", OURS_RE.sub("", name or "")).strip(" :")
        if not norm_key(name):
            raise RCError(INPUT, "empty entity name", field_name="name")
        e = self.find(name, kind)
        if e is None:
            e = Entity(kind=kind, canonical=name, aliases=[], occurrences=[occurrence] if occurrence else [])
            e = self.ws.put(e, by=by)
            self._keys()[norm_key(name)] = e.id
            return e
        changed = False
        if name != e.canonical and name not in e.aliases:
            e.aliases.append(name)
            changed = True
        if occurrence and occurrence not in e.occurrences:
            e.occurrences.append(occurrence)
            changed = True
        if e.kind == "other" and kind != "other":
            e.kind, changed = kind, True
        return self.ws.put(e, by=by) if changed else e

    def aliases_of(self, name: str) -> list[str]:
        e = self.find(name)
        return [e.canonical] + list(e.aliases) if e else [name]

    def merge(self, ids: list[str], canonical: Optional[str] = None, reason: str = "") -> Entity:
        """Merge entities after a conflict check (same kind or 'other'); logs to `.rc/entity_log.jsonl`."""
        ents = [e for e in self.ws.get_many(ids) if e.type == "entity"]
        if len(ents) < 2:
            raise RCError(INPUT, "merge needs at least two entity ids", field_name="ids")
        kinds = {e.kind for e in ents if e.kind != "other"}
        if len(kinds) > 1:
            raise RCError(INPUT, "refusing to merge entities of different kinds: %s" % sorted(kinds), field_name="ids")
        keep = ents[0]
        for e in ents[1:]:
            for n in [e.canonical] + e.aliases:
                if n != keep.canonical and n not in keep.aliases:
                    keep.aliases.append(n)
            keep.occurrences += [o for o in e.occurrences if o not in keep.occurrences]
            self.ws.delete(e.id)
        if kinds:
            keep.kind = kinds.pop()
        if canonical:
            if keep.canonical != canonical:
                keep.aliases = [a for a in keep.aliases if a != canonical] + [keep.canonical]
                keep.canonical = canonical
        keep = self.ws.put(keep)
        self.ws.append_jsonl(".rc/entity_log.jsonl", [{"op": "merge", "into": keep.id, "from": [e.id for e in ents[1:]], "reason": reason, "at": now_iso()}])
        self._by_key = None
        return keep

    def split(self, eid: str, aliases: list[str], reason: str = "") -> Entity:
        e = self.ws.get(eid)
        if e is None or e.type != "entity":
            raise RCError(INPUT, "unknown entity %s" % eid, field_name="id")
        move = [a for a in aliases if a in e.aliases]
        if not move:
            raise RCError(INPUT, "none of the aliases belong to %s" % eid, field_name="aliases")
        e.aliases = [a for a in e.aliases if a not in move]
        self.ws.put(e)
        new = self.ws.put(Entity(kind=e.kind, canonical=move[0], aliases=move[1:]))
        self.ws.append_jsonl(".rc/entity_log.jsonl", [{"op": "split", "from": eid, "new": new.id, "aliases": move, "reason": reason, "at": now_iso()}])
        self._by_key = None
        return new

    def from_table(self, table: Table, paper_title: str = "") -> dict[str, list[str]]:
        """Register methods (row headers), metrics and datasets (column headers / caption) of a table."""
        out: dict[str, list[str]] = {"method": [], "metric": [], "dataset": []}
        if not table.reliable:
            return out
        by = {"stage": "entities"}
        caption_ds = [m.group(1) for m in DATASET_IN_CAPTION.finditer(table.caption or "") if not METRIC_RE.fullmatch(m.group(1))]
        for ds in caption_ds[:2]:
            out["dataset"].append(self.resolve(ds, "dataset", table.id, by).id)
        for j in range(1, table.n_cols):
            for h in table.col_header(j):
                if METRIC_RE.search(h):
                    out["metric"].append(self.resolve(re.sub(r"\(.*?\)", "", h).strip() or h, "metric", table.id, by).id)
                elif h.strip() and table.header_rows > 1:
                    out["dataset"].append(self.resolve(h, "dataset", table.id, by).id)
        for i in range(table.header_rows, table.n_rows):
            rh = table.row_header(i)
            if rh and not re.fullmatch(r"[\d.\s%±]+", rh):
                out["method"].append(self.resolve(rh, "method", table.id, by).id)
        return out


def method_name_of_paper(title: str) -> str:
    """'FastAttn: An Efficient Attention Kernel' -> 'FastAttn' (the usual short name before a colon)."""
    head = (title or "").split(":", 1)[0].strip()
    return head if 0 < len(head) <= 30 and len(head.split()) <= 3 else ""


def iter_names(entities: Iterable[Entity]) -> Iterable[str]:
    for e in entities:
        yield e.canonical
        yield from e.aliases
