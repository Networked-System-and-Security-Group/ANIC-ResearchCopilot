"""S8 D3 measures on synthetic data with scripted models: four trust dimensions (E8), lineage against a human
survey (E9), question-card completeness (E10), trials / reproduction / traceability / rerun consistency (E11),
and the two human procedures (blind review, verification timing)."""
from __future__ import annotations

import csv
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT.parent / "research-core"
sys.path[:0] = [str(ROOT), str(CORE), str(CORE / "tests"), str(ROOT / "datasets" / "samples")]

from rc_eval import human, loop  # noqa: E402
from rc_eval.cli import main, run  # noqa: E402
from rc_eval.datasets import load  # noqa: E402
from rc_eval.first import _e9_case, _llm  # noqa: E402


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    import make_corpus
    d = tmp_path_factory.mktemp("s8samples")
    for f in ("E8.jsonl", "E10.jsonl"):
        shutil.copy(ROOT / "datasets" / "samples" / f, d / f)
    make_corpus.build(d / "corpus")
    return d


@pytest.fixture(scope="module")
def topic(tmp_path_factory):
    import sample_topic
    from research_core.workspace import Workspace
    root = tmp_path_factory.mktemp("s8topic") / "topic"
    ws = Workspace(str(root))
    ws.init(sample_topic.TOPIC)
    ids = sample_topic.build(ws)
    ws.close()
    return root, ids


async def test_e8_four_dimensions(samples, tmp_path):
    assert len(load("E8", samples / "E8.jsonl")) == 7
    out, s = await run("E8", str(samples / "E8.jsonl"), None, str(tmp_path), llm_factory=_llm, run_id="t-e8")
    full, self_check = s["S"], s["S-verify"]
    assert full["detection_rate"] == 1.0 and full["miss_rate"] == 0.0 and full["false_alarm_rate"] == 0.0
    assert {d: v["detection_rate"] for d, v in full["dims"].items()} == {"attribution": 1.0, "condition": 1.0, "strength": 1.0, "scope": 1.0}
    assert self_check["detection_rate"] == 0.0 and self_check["miss_rate"] == 1.0      # the scripted self-check flags nothing
    rows = {(r["case"], r["config"]): r for r in map(json.loads, (out / "cases.jsonl").read_text().splitlines())}
    assert rows[("e8-5", "S")]["pred"] == ["scope"] and rows[("e8-4", "S")]["pred"] == ["strength"]
    assert "attribution 1.000" in (out / "report.md").read_text() and "| S-verify |" in (out / "report.md").read_text()


async def test_e9_lineage_against_a_human_survey(topic, tmp_path):
    data = tmp_path / "E9.jsonl"
    data.write_text(json.dumps(_e9_case(topic[0]), ensure_ascii=False) + "\n")
    out, s = await run("E9", str(data), None, str(tmp_path), llm_factory=_llm, run_id="t-e9")
    r = json.loads((out / "cases.jsonl").read_text().splitlines()[0])
    assert [b["covered"] for b in r["branches"]] == [True, False, False]          # one gold paper per approximate branch; sparse not retrieved
    assert r["core"]["recall"] == 0.5 and r["core"]["gold_in_corpus"] == 3
    assert r["relation_recall"] == 1.0 and r["relation_type_accuracy"] == 0.8 and r["relation_located"] == 1.0
    assert s["S"]["branch_coverage"] == pytest.approx(0.3333, abs=1e-3)
    assert [x["in_corpus"] for x in r["relations"]].count(False) == 1


async def test_e10_question_card_completeness(samples, topic, tmp_path):
    data = tmp_path / "E10.jsonl"
    shutil.copy(samples / "E10.jsonl", data)
    with data.open("a") as f:
        f.write(json.dumps({"id": "e10-ws", "before": {"question": "长序列注意力怎么省显存"}, "workspace": str(topic[0])}) + "\n")
    out, s = await run("E10", str(data), None, str(tmp_path), llm_factory=_llm, run_id="t-e10")
    rows = {r["case"]: r for r in map(json.loads, (out / "cases.jsonl").read_text().splitlines())}
    assert rows["e10-1"]["before"] == 0.2 and rows["e10-1"]["after"] == 1.0 and rows["e10-1"]["complete_after"]
    assert rows["e10-2"]["missing_after"] == ["scope", "nearest"]
    assert rows["e10-ws"]["after"] == 1.0 and rows["e10-ws"]["confirmed"]
    assert s["S"]["complete_after"] == pytest.approx(0.6667, abs=1e-3)


def test_e11_loop_and_rerun_consistency(topic, tmp_path):
    root, ids = topic
    before = sorted(p.name for p in (root / "experiments").iterdir())
    rr = loop.rerun(root, ids["experiment"], tmp_path)
    assert rr["failed"] == 0 and rr["pairs"] == 18 and rr["rate"] == 1.0
    assert sorted(p.name for p in (root / "experiments").iterdir()) == before          # the topic workspace is untouched
    rep = loop.loop_report([root], {str(root): rr})
    assert rep["trial_results"] == {"supported": 1} and rep["reproduction_success"] == 0.5 and rep["gap_causes"] == {"unknown": 1}
    assert rep["report_traceable"] == 1.0 and rep["bundle_traceable"] == 1.0 and rep["rerun_consistency"] == 1.0
    assert main(["loop", str(root)]) == 0


def test_blind_review_procedure(tmp_path):
    items = tmp_path / "items.jsonl"
    items.write_text("\n".join(json.dumps({"id": "c%d" % i, "kind": "qcard", "arms": {"system": {"question": "清晰的问题 %d" % i, "scope": "单卡"},
                                                                                     "baseline": {"question": "模糊方向 %d" % i}}}) for i in range(4)))
    made = human.blind_make(items, tmp_path / "review", seed=3)
    key = json.loads((tmp_path / "review" / "key.json").read_text())["key"]
    packets = (tmp_path / "review" / "packets.md").read_text()
    assert made["cases"] == 4 and "system" not in packets and "baseline" not in packets
    rows = list(csv.DictReader((tmp_path / "review" / "ratings.csv").open()))
    assert len(rows) == 8 and all(r["clarity"] == "" for r in rows)                     # nothing is pre-filled
    for r in rows:                                                                       # a rater who prefers the system arm
        arm = key[r["case"]][r["option"]]
        r.update(clarity="5" if arm == "system" else "2", researchability="4" if arm == "system" else "2", novelty="3",
                 preferred=next(o for o, a in key[r["case"]].items() if a == "system"))
    filled = tmp_path / "review" / "ratings-1.csv"
    with filled.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    sc = human.blind_score(tmp_path / "review" / "key.json", [filled, filled])
    assert sc["scores"]["system"]["clarity"]["mean"] == 5.0 and sc["scores"]["baseline"]["clarity"]["mean"] == 2.0
    assert sc["win_rate"] == {"system": 1.0} and sc["agreement"] == 1.0 and sc["raters"] == 2


def test_verification_timing_procedure(topic, tmp_path):
    made = human.timing_make(topic[0], tmp_path / "timing", n=10, seed=1)
    rows = list(csv.DictReader((tmp_path / "timing" / "tasks.csv").open()))
    assert made["tasks"] == len(rows) == 3 and {r["condition"] for r in rows} <= {"system", "raw"}
    assert all(r["started_at"] == "" and r["verdict"] == "" for r in rows)
    for i, r in enumerate(rows):
        r.update(started_at="10:00:00", ended_at="10:00:%02d" % (20 if r["condition"] == "system" else 50), verdict="supported")
    rows[-1]["note"] = "中断：电话"
    with (tmp_path / "timing" / "tasks.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=human.TIMING_FIELDS)
        w.writeheader()
        w.writerows(rows)
    sc = human.timing_score(tmp_path / "timing" / "tasks.csv")
    assert sc["skipped"] == 1 and sum(v["n"] for v in sc["by_condition"].values()) == 2
    for c, v in sc["by_condition"].items():
        assert v["median_s"] == (20 if c == "system" else 50)
