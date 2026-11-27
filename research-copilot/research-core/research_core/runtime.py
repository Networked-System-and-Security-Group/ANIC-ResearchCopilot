"""Stage-graph runtime (design v0.2 §4.5): the program sets the skeleton, the model
fills it in.

A graph is a declarative YAML list of stages (agent / pipeline / fanout / gate /
checkpoint) with outputs, gates, checkpoints, round limits and anytime levels.
Runs keep their state in `.rc/runs/<run>/state.json`, a one-line-per-event ledger
and a state card (`card.md`) that the dsh plugin injects into the system prompt,
so a run survives session restarts and compaction. Stage transitions are decided
by the program: the agent submits outputs (gates decide) or proposes actions
(another round / back to a stage / skip / finalize), which are approved by rule.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Optional

import yaml
from pydantic import BaseModel, Field

from . import trace as _trace
from .budget import DEPTH_BUDGETS, Budget
from .gates import run_gate
from .memory import Memory, norm_alternatives
from .resilience import INPUT, RCError
from .schemas import Handoff, now_iso
from .textutil import clamp
from .workspace import Workspace

GRAPH_DIR = Path(__file__).resolve().parent / "graphs"
POLICIES = ("guided", "standard", "autonomous")
MAX_BACKTRACKS = 2
FINALIZERS: dict[str, Callable[[Workspace, dict], dict]] = {}


class CheckpointSpec(BaseModel):
    policies: list[str] = Field(default_factory=lambda: ["guided", "standard"])
    ask: str = ""
    when: str = ""
    #: why the researcher decides here: direction / irreversible / cost / evidence (insufficient evidence)
    nature: list[str] = Field(default_factory=list)
    #: program-built decision card used when the agent submits without one (name in CHECKPOINT_HOOKS)
    proposal: str = ""
    #: applied when the researcher approves or edits (name in CHECKPOINT_HOOKS), with the decision id
    on_confirm: str = ""


def _core_proposal(ws: Any) -> dict:
    from .survey.core import proposal
    return proposal(ws)


def _core_confirm(ws: Any, decision_id: str, state: dict) -> Any:
    from .survey.core import confirm
    return confirm(ws, decision_id)


def _lock_eval(ws: Any, decision_id: str, state: dict) -> Any:
    xid = (state.get("inputs") or {}).get("experiment", "")
    if not xid:
        return None
    from .exp.contract import lock_eval
    return lock_eval(ws, xid, stage="X0-spec", decision=decision_id)


def _idea_selection(ws: Any) -> dict:
    from .idea.trial import selection_proposal
    return selection_proposal(ws)


#: Program hooks a checkpoint may name: proposal(ws) -> decision card; confirm(ws, decision_id, run state).
CHECKPOINT_HOOKS: dict[str, Callable[..., Any]] = {"core_papers.proposal": _core_proposal, "core_papers.confirm": _core_confirm,
                                                   "exp.lock_eval": _lock_eval, "ideas.selection": _idea_selection}


#: A checkpoint is a decision card: the assistant's suggestion with its reason and evidence, at least
#: one alternative with its impact, and the points the researcher has to judge (overall plan §3.3).
DETAIL_FIELDS = ("suggestion", "reason", "evidence", "alternatives", "judge")
NATURES = ("direction", "irreversible", "cost", "evidence")


def _detail(proposal: Optional[dict]) -> dict:
    p = proposal or {}
    return {"suggestion": clamp(str(p.get("suggestion") or ""), 800), "reason": clamp(str(p.get("reason") or ""), 800),
            "evidence": [str(x) for x in (p.get("evidence") or []) if str(x).strip()][:20],
            "alternatives": norm_alternatives(p.get("alternatives")),
            "judge": [clamp(str(x), 300) for x in (p.get("judge") or []) if str(x).strip()][:6]}


def detail_complete(cp: dict) -> bool:
    return bool(cp.get("suggestion")) and bool(cp.get("reason")) and len(cp.get("alternatives") or []) >= 1


class StageSpec(BaseModel):
    id: str
    #: agent / dialog (an agent stage that advances one researcher reply at a time: waiting for the reply is
    #: its normal state between turns) / pipeline / fanout / gate / checkpoint
    type: str = "agent"
    title: str = ""
    goal: str = ""
    addresses: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    gates: list[str] = Field(default_factory=list)
    checkpoint: Optional[CheckpointSpec] = None
    pipeline: str = ""
    script: str = ""
    max_rounds: int = 1
    max_agents: int = 0
    optional: bool = False
    after: Optional[list[str]] = None
    tools: list[str] = Field(default_factory=list)


class GraphSpec(BaseModel):
    graph: str
    version: int = 1
    mode: str = ""
    title: str = ""
    budget_depth: str = "standard"
    shares: dict[str, float] = Field(default_factory=dict)
    degradable: list[str] = Field(default_factory=list)
    stages: list[StageSpec]
    finalize: str = "none"
    anytime_levels: dict[str, str] = Field(default_factory=dict)

    def stage(self, sid: str) -> StageSpec:
        for s in self.stages:
            if s.id == sid:
                return s
        raise RCError(INPUT, "unknown stage %s in %s@%d" % (sid, self.graph, self.version), field_name="stage")

    def deps(self, sid: str) -> list[str]:
        ids = [s.id for s in self.stages]
        st = self.stage(sid)
        if st.after is not None:
            return st.after
        i = ids.index(sid)
        return [ids[i - 1]] if i > 0 else []


def load_graph(name: str) -> GraphSpec:
    base = name.split("@", 1)[0]
    p = GRAPH_DIR / ("%s.yaml" % base)
    if not p.exists():
        raise RCError(INPUT, "unknown graph %s" % name, field_name="graph", expected=", ".join(sorted(x.stem for x in GRAPH_DIR.glob("*.yaml"))))
    g = GraphSpec.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")))
    ids = [s.id for s in g.stages]
    if len(set(ids)) != len(ids):
        raise RCError(INPUT, "duplicate stage ids in %s" % name)
    for s in g.stages:
        for d in g.deps(s.id):
            if d not in ids or ids.index(d) >= ids.index(s.id):
                raise RCError(INPUT, "stage %s depends on %s which is not an earlier stage" % (s.id, d))
    return g


MODE_GRAPH = {"chat": "chat", "research": "deep-research", "deep-research": "deep-research", "experiment": "experiment", "idea": "idea", "generic": "generic"}


class RunManager:
    def __init__(self, ws: Workspace):
        self.ws = ws

    # ── persistence ───────────────────────────────────────────────────────
    def _dir(self, run_id: str) -> Path:
        return self.ws.rc_dir / "runs" / run_id

    def load(self, run_id: Optional[str] = None) -> dict:
        run_id = run_id or self.active_id()
        if not run_id:
            raise RCError(INPUT, "no active run in this workspace; start one with rc_run_start", field_name="run_id")
        p = self._dir(run_id) / "state.json"
        if not p.exists():
            raise RCError(INPUT, "unknown run %s" % run_id, field_name="run_id")
        return json.loads(p.read_text(encoding="utf-8"))

    def save(self, state: dict) -> None:
        state["updated_at"] = now_iso()
        rel = ".rc/runs/%s/state.json" % state["run_id"]
        self.ws.write_json(rel, state)
        self.ws.write_text(".rc/runs/%s/card.md" % state["run_id"], self.card_text(state))
        # Machine-readable card for host adapters (the dsh rc-orchestrator plugin, UI panels).
        self.ws.write_json(".rc/runs/%s/card.json" % state["run_id"], self.card(state))
        if state["status"] == "running":
            self.ws.write_json(".rc/active_run.json", {"run_id": state["run_id"], "mode": state["mode"], "graph": state["graph"],
                                                        "card": str(self._dir(state["run_id"]) / "card.md")})
        elif (self.ws.read_json(".rc/active_run.json", {}) or {}).get("run_id") == state["run_id"]:
            self.ws.write_json(".rc/active_run.json", {"run_id": "", "last_run": state["run_id"]})

    def active_id(self) -> str:
        return (self.ws.read_json(".rc/active_run.json", {}) or {}).get("run_id", "")

    def ledger(self, state: dict, stage: str, event: str, summary: str = "") -> None:
        self.ws.append_jsonl(".rc/runs/%s/ledger.jsonl" % state["run_id"], [{"at": now_iso(), "stage": stage, "event": event, "summary": clamp(summary, 300)}])
        _trace.Trace.for_run(self.ws.root, state["run_id"]).event("stage", event, stage=stage, summary=clamp(summary, 300))

    def record_tool(self, tool: str, summary: str, outputs: Optional[list[str]] = None, run_id: str = "", update: bool = False) -> Optional[dict]:
        """Record a tool call that changed the topic during the running run as a step of its trace (stage: the
        first active stage), so the trajectory shows a turn's work even when no stage was submitted.
        `update=True` also counts one update on an active dialog stage (shown on the state card)."""
        rid = run_id or self.active_id()
        if not rid:
            return None
        try:
            state = self.load(rid)
        except RCError:
            return None
        if state.get("status") != "running":
            return None
        active = self.active_stages(state)
        sid = active[0] if active else ""
        if update and sid and state["stages"][sid]["status"] == "active":
            try:
                is_dialog = self.graph_of(state).stage(sid).type == "dialog"
            except RCError:
                is_dialog = False
            if is_dialog:
                st = state["stages"][sid]
                st["updates"] = int(st.get("updates") or 0) + 1
                self.save(state)
        return _trace.Trace.for_run(self.ws.root, rid).event("tool", tool, stage=sid, summary=clamp(summary, 300), outputs=list(outputs or []))

    def ledger_tail(self, run_id: str, n: int = 6) -> list[dict]:
        return self.ws.read_jsonl(".rc/runs/%s/ledger.jsonl" % run_id)[-n:]

    def graph_of(self, state: dict) -> GraphSpec:
        return load_graph(state["graph"])

    # ── lifecycle ─────────────────────────────────────────────────────────
    def start(self, mode: str, graph: Optional[str] = None, inputs: Optional[dict] = None, policy: str = "standard",
               depth: Optional[str] = None, session: str = "", replace_active: bool = False) -> dict:
        if not self.ws.exists():
            self.ws.init()
        gname = graph or MODE_GRAPH.get(mode, "generic")
        g = load_graph(gname)
        if policy not in POLICIES:
            raise RCError(INPUT, "policy must be one of %s" % (POLICIES,), field_name="policy")
        replaced = ""
        current = self.active_id()
        if current:
            old = self.load(current)
            if old.get("status") == "running":
                idle = self._idle_reason(old)
                if not idle and not replace_active:
                    raise RCError(INPUT, "workspace already has running %s (%s) with work in progress; continue with its run_id, finish it, or explicitly set replace_active=true to pause it" % (current, old.get("mode")), field_name="replace_active")
                replaced = current
                old["status"] = "paused"
                self.save(old)
                self.ledger(old, "", "paused", "superseded by a new %s run (%s)" % (mode, idle or "replace_active"))
        n = len([p for p in (self.ws.rc_dir / "runs").iterdir() if p.name.startswith("R-")]) + 1 if (self.ws.rc_dir / "runs").is_dir() else 1
        run_id = "R-%04d" % n
        depth = depth or (inputs or {}).get("depth") or g.budget_depth
        budget = Budget.for_depth(depth, g.shares, g.degradable)
        state = {
            "run_id": run_id, "mode": g.mode or mode, "graph": "%s@%d" % (g.graph, g.version), "title": g.title, "status": "running",
            "policy": policy, "depth": depth, "inputs": inputs or {}, "session": session, "created_at": now_iso(),
            "stages": {s.id: {"status": "pending", "rounds": 0, "gate_results": [], "best": None, "notes": []} for s in g.stages},
            "checkpoints": [], "proposals": [], "backtracks": 0, "budget": budget.to_dict(), "level": None,
        }
        self._activate_ready(g, state)
        self.save(state)
        self.ledger(state, "", "start", "mode=%s graph=%s policy=%s depth=%s" % (mode, state["graph"], policy, depth))
        return {"run_id": run_id, "replaced": replaced, "card": self.card(state)}

    def _idle_reason(self, state: dict) -> str:
        """Why a running run may be superseded without replace_active: it is waiting for the researcher at a
        pending checkpoint (that decision may well be "switch mode"), or it has no stage left to work on
        (every stage finished but the run was not finalized). A run with work in progress returns "" and
        keeps the explicit-replace guard."""
        if any(c.get("status") == "pending" for c in state.get("checkpoints") or []):
            return "waiting at a checkpoint"
        if not self.active_stages(state):
            return "no active stage"
        return ""

    def _activate_ready(self, g: GraphSpec, state: dict) -> list[str]:
        started = []
        for s in g.stages:
            st = state["stages"][s.id]
            if st["status"] != "pending":
                continue
            if all(state["stages"][d]["status"] in ("passed", "passed_with_issues", "skipped") for d in g.deps(s.id)):
                st["status"], st["started_at"] = "active", now_iso()
                started.append(s.id)
        return started

    def active_stages(self, state: dict) -> list[str]:
        return [k for k, v in state["stages"].items() if v["status"] in ("active", "awaiting_checkpoint")]

    def submit(self, stage: str, outputs: Optional[dict] = None, note: str = "", run_id: Optional[str] = None,
               proposal: Optional[dict] = None) -> dict:
        state = self.load(run_id)
        g = self.graph_of(state)
        spec = g.stage(stage)
        st = state["stages"][stage]
        if st["status"] not in ("active",):
            raise RCError(INPUT, "stage %s is %s, not active (active: %s)" % (stage, st["status"], self.active_stages(state)), field_name="stage")
        outputs = outputs or {}
        for key in ("experiment", "idea"):  # the object the whole run is about: later stages, gates and pipelines read it from the inputs
            if isinstance(outputs.get(key), str) and outputs[key] and not state["inputs"].get(key):
                state["inputs"][key] = outputs[key]
        st["rounds"] += 1
        results = [run_gate(name, self.ws, state, outputs) for name in spec.gates]
        st["gate_results"] = results
        ok = all(r["ok"] for r in results)
        best_rel = ".rc/runs/%s/stage-%s/best.json" % (state["run_id"], stage)
        if ok or st["best"] is None:
            self.ws.write_json(best_rel, {"outputs": outputs, "note": note, "round": st["rounds"], "gates": results, "at": now_iso()})
            st["best"] = best_rel
        if note:
            st["notes"].append(clamp(note, 300))
        if not ok and st["rounds"] < spec.max_rounds:
            self.save(state)
            self.ledger(state, stage, "gate_failed", "; ".join(r["message"] for r in results if not r["ok"]))
            return {"status": "fix", "stage": stage, "round": st["rounds"], "max_rounds": spec.max_rounds,
                    "fixes": [f for r in results for f in r["fixes"]] or [r["message"] for r in results if not r["ok"]], "gates": results}
        blocking = [r for r in results if not r["ok"] and r.get("blocking")]
        if blocking and stage not in g.degradable:
            # Nothing usable for the next stages: do not pass with issues (an empty screening must not
            # become an "L1 screened list"). The stage stays active; fix and resubmit, ask, or finalize.
            self.save(state)
            self.ledger(state, stage, "gate_blocked", "; ".join(r["message"] for r in blocking))
            return {"status": "blocked", "stage": stage, "round": st["rounds"], "max_rounds": spec.max_rounds,
                    "fixes": [f for r in blocking for f in r["fixes"]] or [r["message"] for r in blocking],
                    "next_actions": ["按 fixes 修正后重跑本阶段并再次 rc_stage_submit",
                                     "需要用户决定时 rc_checkpoint 并停下等待",
                                     "无法继续时 rc_run_finalize 交付已达级别，并向用户说明阻塞原因"],
                    "gates": results}
        final_status = "passed" if ok else "passed_with_issues"
        cp = spec.checkpoint
        if cp and state["policy"] in cp.policies and self._when(cp, state):
            st["status"] = "awaiting_checkpoint"
            obj_refs = [v for v in (outputs or {}).values() if isinstance(v, str) and re.fullmatch(r"[A-Z]{1,3}-\d+", v)]
            if not proposal and cp.proposal in CHECKPOINT_HOOKS:
                proposal = CHECKPOINT_HOOKS[cp.proposal](self.ws)
            cp_rec = self._new_checkpoint(state, stage, cp.ask or "确认 %s" % spec.title, ["approve", "edit", "reject"], [best_rel] + obj_refs,
                                          pending_status=final_status, detail=proposal, nature=cp.nature)
            self.save(state)
            self.ledger(state, stage, "checkpoint", cp_rec["question"])
            return {"status": "checkpoint", "stage": stage, "checkpoint": cp_rec, "gates": results,
                    "next_actions": self._checkpoint_next(cp_rec)}
        st["status"], st["ended_at"] = final_status, now_iso()
        started = self._activate_ready(g, state)
        self._update_level(g, state)
        done = all(v["status"] in ("passed", "passed_with_issues", "skipped") for v in state["stages"].values())
        self.save(state)
        self.ledger(state, stage, final_status, "; ".join(r["message"] for r in results))
        return {"status": "passed" if ok else "passed_with_issues", "stage": stage, "next": started, "run_complete": done,
                "gates": results, "card": self.card(state)}

    def _when(self, cp: CheckpointSpec, state: dict) -> bool:
        if cp.when == "compute_tier_c_or_above":
            xid = state.get("inputs", {}).get("experiment")
            spec = self.ws.get(xid) if xid else None
            return bool(spec) and getattr(spec, "compute_tier", "A") in ("C", "D")
        return True

    def _update_level(self, g: GraphSpec, state: dict) -> None:
        level = None
        for name, sid in g.anytime_levels.items():
            if state["stages"].get(sid, {}).get("status") in ("passed", "passed_with_issues"):
                level = name
        state["level"] = level

    # ── proposals ─────────────────────────────────────────────────────────
    def propose(self, action: str, reason: str = "", target: str = "", run_id: Optional[str] = None) -> dict:
        state = self.load(run_id)
        g = self.graph_of(state)
        budget = Budget.from_dict(state["budget"])
        decision, why = "rejected", ""
        active = self.active_stages(state)
        if action == "another_round":
            sid = target or (active[0] if active else "")
            if not sid:
                why = "没有进行中的阶段"
            else:
                spec, st = g.stage(sid), state["stages"][sid]
                if budget.exhausted():
                    why = "预算已用完"
                elif st["rounds"] >= spec.max_rounds + 1:
                    why = "已达轮次上限（%d）" % spec.max_rounds
                else:
                    decision = "approved"
                    if st["status"] in ("passed", "passed_with_issues"):
                        st["status"] = "active"
        elif action == "back_to":
            if target not in state["stages"]:
                why = "未知阶段 %s" % target
            elif state["backtracks"] >= MAX_BACKTRACKS:
                why = "回退次数已达上限（%d）" % MAX_BACKTRACKS
            elif state["stages"][target]["status"] not in ("passed", "passed_with_issues"):
                why = "只能回退到已完成的阶段"
            else:
                decision = "approved"
                state["backtracks"] += 1
                ids = [s.id for s in g.stages]
                for sid in ids[ids.index(target):]:
                    if sid == target:
                        state["stages"][sid]["status"] = "active"
                    elif state["stages"][sid]["status"] != "skipped":
                        state["stages"][sid]["status"] = "pending"
        elif action == "skip":
            sid = target or (active[0] if active else "")
            if not sid:
                why = "没有可跳过的阶段"
            elif g.stage(sid).optional or budget.exhausted():
                decision = "approved"
                state["stages"][sid]["status"] = "skipped"
                self._activate_ready(g, state)
            else:
                why = "%s 不是可选阶段，且预算未用完" % sid
        elif action == "finalize_now":
            decision = "approved"
        else:
            why = "未知动作 %s（可用：another_round / back_to / skip / finalize_now）" % action
        state["proposals"].append({"action": action, "target": target, "reason": clamp(reason, 300), "decision": decision, "why": why, "at": now_iso()})
        self.save(state)
        self.ledger(state, target or ",".join(active), "propose:%s:%s" % (action, decision), reason or why)
        out = {"decision": decision, "why": why, "card": self.card(state)}
        if action == "finalize_now" and decision == "approved":
            out["finalize"] = self.finalize(state["run_id"])
        return out

    # ── checkpoints ───────────────────────────────────────────────────────
    def _new_checkpoint(self, state: dict, stage: str, question: str, options: list[str], refs: list[str], pending_status: str = "",
                        detail: Optional[dict] = None, nature: Optional[list[str]] = None) -> dict:
        cp = {"id": "CP-%03d" % (len(state["checkpoints"]) + 1), "stage": stage, "question": question, "options": options, "refs": refs,
              "status": "pending", "pending_status": pending_status, "created_at": now_iso(), "mode": state.get("mode", ""),
              "run_id": state.get("run_id", ""), "nature": [n for n in (nature or []) if n in NATURES], **_detail(detail)}
        cp["complete"] = detail_complete(cp)
        state["checkpoints"].append(cp)
        return cp

    @staticmethod
    def _checkpoint_next(cp: dict) -> list[str]:
        out = []
        if not cp.get("complete"):
            out.append("用 rc_checkpoint_detail(cp_id=\"%s\") 补全决策卡：你的建议、理由（附证据 ID）、至少一个备选及其影响、需要研究者判断的点" % cp["id"])
        out.append("向研究者说明决策卡并停下等待；研究者决定后用 rc_checkpoint_resolve 记录选择与理由，不要替研究者决定")
        return out

    def checkpoint(self, question: str, options: Optional[list[str]] = None, refs: Optional[list[str]] = None, stage: str = "", run_id: Optional[str] = None,
                   proposal: Optional[dict] = None, nature: Optional[list[str]] = None) -> dict:
        state = self.load(run_id)
        cp = self._new_checkpoint(state, stage or ",".join(self.active_stages(state)), question, options or ["approve", "edit", "reject"], refs or [],
                                  detail=proposal, nature=nature)
        self.save(state)
        self.ledger(state, cp["stage"], "checkpoint", question)
        return {**cp, "next_actions": self._checkpoint_next(cp)}

    def checkpoint_detail(self, cp_id: str, proposal: dict, run_id: Optional[str] = None) -> dict:
        """Fill or revise the decision card of a pending checkpoint (fields left empty keep their value)."""
        state = self.load(run_id)
        cp = next((c for c in state["checkpoints"] if c["id"] == cp_id), None)
        if cp is None:
            raise RCError(INPUT, "unknown checkpoint %s" % cp_id, field_name="cp_id")
        if cp["status"] != "pending":
            raise RCError(INPUT, "checkpoint %s already %s" % (cp_id, cp["status"]), field_name="cp_id")
        new = _detail(proposal)
        for k in DETAIL_FIELDS:
            if new[k]:
                cp[k] = new[k]
        cp["complete"] = detail_complete(cp)
        self.save(state)
        self.ledger(state, cp["stage"], "checkpoint_detail", cp_id)
        return {**cp, "next_actions": self._checkpoint_next(cp)}

    def resolve(self, cp_id: str, decision: str, edits: str = "", remember: bool = False, note: str = "", run_id: Optional[str] = None,
                choice: str = "", reason: str = "", disagreement: str = "") -> dict:
        """Record the researcher's decision. `decision` drives the stage (approve / edit / reject; `choose`
        takes an alternative and counts as approve); `choice` says what was chosen (`suggestion`,
        `alternative:<n>` 1-based, `edit`, `reject` or free text); `reason` is the researcher's reason;
        `disagreement` is the assistant's dissent, recorded when the researcher overrode its suggestion.
        Every decision goes to topic memory."""
        state = self.load(run_id)
        cp = next((c for c in state["checkpoints"] if c["id"] == cp_id), None)
        if cp is None:
            raise RCError(INPUT, "unknown checkpoint %s" % cp_id, field_name="cp_id")
        if cp["status"] != "pending":
            raise RCError(INPUT, "checkpoint %s already %s" % (cp_id, cp["status"]), field_name="cp_id")
        if decision not in ("approve", "choose", "edit", "reject"):
            raise RCError(INPUT, "decision must be approve / choose / edit / reject", field_name="decision")
        kind, chosen = self._chosen(cp, decision, choice, edits)
        if decision == "choose":
            decision = "approve"
        cp.update(status=decision, edits=edits, note=note, resolved_at=now_iso(), choice=kind, chosen=chosen, reason_by_researcher=clamp(reason, 800),
                  disagreement=clamp(disagreement, 800))
        g = self.graph_of(state)
        sid = cp["stage"]
        started: list[str] = []
        if sid in state["stages"] and state["stages"][sid]["status"] == "awaiting_checkpoint":
            st = state["stages"][sid]
            if decision == "reject":
                st["status"] = "active"
                st["notes"].append("用户驳回：%s" % clamp(note or edits, 300))
            else:
                st["status"], st["ended_at"] = cp.get("pending_status") or "passed", now_iso()
                if decision == "edit":
                    st["notes"].append("用户修改：%s" % clamp(edits, 300))
                started = self._activate_ready(g, state)
                self._update_level(g, state)
        if remember and edits:
            self.ws.add_rule(edits, source="checkpoint:%s:%s" % (state["run_id"], cp_id))
        if decision in ("approve", "edit"):
            for ref in cp.get("refs") or []:
                if isinstance(ref, str) and ref.startswith("Q-"):
                    from .qcard import confirm
                    confirm(self.ws, ref)
        dec = Memory(self.ws).record(question=cp["question"], chosen=chosen, chosen_kind=kind, reason=reason or note,
                                     suggestion=cp.get("suggestion", ""), alternatives=cp.get("alternatives"), disagreement=disagreement,
                                     refs=list(cp.get("refs") or []) + list(cp.get("evidence") or []), run=state["run_id"], stage=sid,
                                     checkpoint=cp_id, mode=state.get("mode", ""), nature=cp.get("nature") or [])
        cp["decision_id"] = dec["id"]
        if decision in ("approve", "edit") and sid in state["stages"]:
            spec_cp = g.stage(sid).checkpoint
            if spec_cp is not None and spec_cp.on_confirm in CHECKPOINT_HOOKS:
                CHECKPOINT_HOOKS[spec_cp.on_confirm](self.ws, dec["id"], state)
        self.save(state)
        self.ledger(state, sid, "checkpoint:%s" % decision, edits or note or chosen)
        return {"checkpoint": cp, "decision": dec, "next": started, "card": self.card(state)}

    @staticmethod
    def _chosen(cp: dict, decision: str, choice: str, edits: str) -> tuple[str, str]:
        alts = cp.get("alternatives") or []
        c = (choice or "").strip()
        m = re.fullmatch(r"alternative:(\d+)", c)
        if m:
            i = int(m.group(1))
            if not 1 <= i <= len(alts):
                raise RCError(INPUT, "checkpoint %s has %d alternatives" % (cp["id"], len(alts)), field_name="choice")
            return "alternative", alts[i - 1]["option"]
        if decision == "choose":
            raise RCError(INPUT, "decision=choose needs choice=alternative:<n>", field_name="choice", example="alternative:1")
        if decision == "reject":
            return "reject", edits or c or "驳回"
        if decision == "edit":
            return "edit", edits or c
        if c in ("", "suggestion"):
            return "suggestion", cp.get("suggestion") or cp["question"]
        return "other", c

    # ── finalize ──────────────────────────────────────────────────────────
    def finalize(self, run_id: Optional[str] = None) -> dict:
        state = self.load(run_id)
        g = self.graph_of(state)
        self._update_level(g, state)
        result: dict[str, Any] = {"level": state["level"], "missing": [s for s, v in state["stages"].items() if v["status"] not in ("passed", "passed_with_issues", "skipped")]}
        if g.finalize and g.finalize not in FINALIZERS:
            from .pipelines import _load_builtin  # mode modules register their finalizers on import
            _load_builtin()
        fn = FINALIZERS.get(g.finalize)
        if fn is not None:
            try:
                result.update(fn(self.ws, state) or {})
            except Exception as exc:  # noqa: BLE001  - finalize must still deliver the best level reached
                result["finalizer_error"] = "%s: %s" % (type(exc).__name__, exc)
        state["status"] = "finalized"
        state["final"] = result
        from .pipelines import refresh_map
        refresh_map(self.ws)
        self.save(state)
        self.ledger(state, "", "finalize", "level=%s missing=%s" % (state["level"], result["missing"]))
        return result

    # ── cards ─────────────────────────────────────────────────────────────
    def card(self, state: Optional[dict] = None, run_id: Optional[str] = None) -> dict:
        state = state or self.load(run_id)
        g = self.graph_of(state)
        budget = Budget.from_dict(state["budget"])
        active = self.active_stages(state)
        stages = []
        for s in g.stages:
            v = state["stages"][s.id]
            stages.append({"id": s.id, "title": s.title, "type": s.type, "status": v["status"], "rounds": v["rounds"]})
        cur = []
        for sid in active:
            s = g.stage(sid)
            v = state["stages"][sid]
            entry = {"id": sid, "title": s.title, "type": s.type, "goal": s.goal, "outputs": s.outputs, "gates": s.gates,
                     "pipeline": s.pipeline, "status": v["status"], "round": v["rounds"], "max_rounds": s.max_rounds,
                     "last_gates": [r for r in v.get("gate_results", []) if not r["ok"]]}
            if s.type == "dialog" and v["status"] == "active":
                entry.update(self._dialog_status(state, s, v))
            entry["next_action"] = self._next_action(s, v, entry.get("ready"))
            cur.append(entry)
        pending_cp = [c for c in state["checkpoints"] if c["status"] == "pending"]
        done = sum(1 for v in state["stages"].values() if v["status"] in ("passed", "passed_with_issues", "skipped"))
        waiting = ""
        if state["status"] == "running":
            if pending_cp:
                waiting = "decision"
            elif cur and all(a["type"] == "dialog" and a["status"] == "active" for a in cur):
                waiting = "reply"
        return {"run_id": state["run_id"], "mode": state["mode"], "graph": state["graph"], "status": state["status"],
                "progress": "%d/%d" % (done, len(g.stages)), "level": state["level"], "policy": state["policy"],
                "waiting": waiting, "active": cur, "stages": stages, "pending_checkpoints": pending_cp,
                **{k: state["inputs"][k] for k in ("experiment", "idea") if isinstance(state.get("inputs", {}).get(k), str)},
                "budget": {k: (round(v) if isinstance(v, float) else v) for k, v in budget.remaining().items()},
                "ledger_tail": self.ledger_tail(state["run_id"]), "prefs": self.ws.prefs().get("rules", [])[-5:],
                "decisions": Memory(self.ws).card_lines(state.get("mode", ""))}

    def _dialog_status(self, state: dict, s: StageSpec, v: dict) -> dict:
        """A dialog stage advances one researcher reply at a time: how often the card was updated, and whether
        its gates already pass on the workspace as it is (then the agent may submit it)."""
        results = [run_gate(name, self.ws, state, {}) for name in s.gates]
        missing = [r["message"] for r in results if not r["ok"]]
        return {"updates": int(v.get("updates") or 0), "ready": not missing, "missing": missing[:3]}

    @staticmethod
    def _next_action(s: StageSpec, v: dict, ready: Optional[bool] = None) -> str:
        if v["status"] == "awaiting_checkpoint":
            return "等待用户在检查点确认（不要继续推进）"
        if s.type == "dialog":
            if ready:
                return "放行条件已满足：研究者没有新的补充时调用 rc_stage_submit(stage=\"%s\", outputs={…})；仍需追问则继续提问" % s.id
            return ("每轮向研究者问一两个关键问题，把研究者说清或同意的内容用 rc_qcard_update 写入问题卡，然后结束本轮等待回答；"
                    "只提问的回复不调用 rc_triage / rc_answer；放行条件满足后再 rc_stage_submit(stage=\"%s\")" % s.id)
        if any(r.get("blocking") and not r.get("ok") for r in v.get("gate_results", [])):
            return "上次提交被阻塞：按修正项处理后%s再 rc_stage_submit(stage=\"%s\")；需要用户决定时 rc_checkpoint" % (
                "重跑 rc_pipeline_start(kind=\"%s\", stage=\"%s\")，" % (s.pipeline, s.id) if s.type == "pipeline" else "", s.id)
        if s.type == "pipeline":
            return "调用 rc_pipeline_start(kind=\"%s\")，完成通知到达后 rc_stage_submit(stage=\"%s\")" % (s.pipeline, s.id)
        if s.type == "fanout":
            return "用 workflow 运行预置脚本 %s，完成后 rc_stage_submit(stage=\"%s\")" % (s.script, s.id)
        return "完成目标后调用 rc_stage_submit(stage=\"%s\", outputs={…})" % s.id

    def card_text(self, state: dict, max_chars: int = 2400) -> str:
        c = self.card(state)
        lines = ["## ResearchCopilot 运行状态（%s · %s · %s）" % (c["run_id"], c["graph"], c["status"]),
                 "进度 %s；可交付级别：%s；检查点策略：%s" % (c["progress"], c["level"] or "无", c["policy"])]
        for a in c["active"]:
            if a["type"] == "dialog" and a["status"] == "active":
                lines.append("当前阶段 %s %s（对话，问题卡已更新 %d 次；放行条件：%s）：%s" % (
                    a["id"], a["title"], a.get("updates", 0), "已满足" if a.get("ready") else "未满足——" + "；".join(a.get("missing") or []), a["goal"]))
            else:
                lines.append("当前阶段 %s %s（%s，第 %d/%d 轮）：%s" % (a["id"], a["title"], a["type"], a["round"] + (1 if a["status"] == "active" else 0), a["max_rounds"], a["goal"]))
            lines.append("  产出：%s；门槛：%s" % ("、".join(a["outputs"]) or "—", "、".join(a["gates"]) or "—"))
            for r in a["last_gates"][:3]:
                lines.append("  上次%s：%s" % ("被阻塞（不能放行，需修正后重跑）" if r.get("blocking") else "未通过", r["message"]))
                for f in r.get("fixes", [])[:2]:
                    lines.append("    修正：%s" % clamp(f, 200))
            lines.append("  下一步：%s" % a["next_action"])
        for cp in c["pending_checkpoints"]:
            lines.append("待确认检查点 %s：%s%s" % (cp["id"], cp["question"], "" if cp.get("complete") else "（决策卡未补全：rc_checkpoint_detail）"))
        if c.get("decisions"):
            lines.append("研究者此前的决定（须遵循；需复议的先请研究者确认）：")
            lines += ["  " + x for x in c["decisions"]]
        fb = self.ws.read_json(".rc/feedback.json", {}) or {}
        if fb.get("unseen"):
            lines.append("实验结果回流：%d 处文献结论变化尚未告知研究者，调用 rc_feedback 展示（加强、削弱或推翻了哪些论断，哪些决定需复议）" % len(fb["unseen"]))
        b = c["budget"]
        lines.append("剩余预算：tokens %s，调用 %s，时间 %ss" % (b.get("tokens"), b.get("calls"), b.get("wall_s")))
        for r in c["ledger_tail"][-4:]:
            lines.append("· %s %s %s" % (r.get("stage", ""), r.get("event", ""), r.get("summary", "")))
        for rule in c["prefs"]:
            lines.append("课题规则：%s" % rule.get("text", ""))
        lines.append("规则：阶段转移由程序决定；需要再来一轮、回退或跳过时调用 rc_stage_propose。")
        return clamp("\n".join(lines), max_chars)

    def list_runs(self) -> list[dict]:
        d = self.ws.rc_dir / "runs"
        out = []
        if d.is_dir():
            for p in sorted(d.iterdir()):
                f = p / "state.json"
                if f.exists():
                    s = json.loads(f.read_text(encoding="utf-8"))
                    out.append({"run_id": s["run_id"], "mode": s["mode"], "graph": s["graph"], "status": s["status"], "level": s.get("level"), "created_at": s.get("created_at")})
        return out

    # ── handoff ───────────────────────────────────────────────────────────
    def handoff(self, from_mode: str, to_mode: str, refs: list[str], brief: str, session: str = "") -> Handoff:
        missing = [r for r in refs if self.ws.get(r) is None]
        if missing:
            raise RCError(INPUT, "unknown object ids in refs: %s" % missing, field_name="refs")
        from .trust import handoff_block
        trust, summary = handoff_block(self.ws, refs)
        ho = self.ws.put(Handoff(from_mode=from_mode, to_mode=to_mode, refs=refs, brief=brief, session=session, trust=trust, trust_summary=summary),
                         by={"mode": from_mode, "stage": "handoff"})
        self.ws.write_json(".rc/pending_handoff.json", {"id": ho.id, "to_mode": to_mode, "brief": brief, "refs": refs, "trust": trust,
                                                        "trust_summary": summary, "at": now_iso()})
        return ho  # type: ignore[return-value]


def register_finalizer(name: str) -> Callable[[Callable[[Workspace, dict], dict]], Callable[[Workspace, dict], dict]]:
    def deco(fn: Callable[[Workspace, dict], dict]) -> Callable[[Workspace, dict], dict]:
        FINALIZERS[name] = fn
        return fn
    return deco
