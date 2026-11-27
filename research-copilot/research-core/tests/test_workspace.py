import json

from research_core.schemas import Anchor, Claim, Evidence, NumberRef, Passage, Source, Table, Cell
from research_core.textutil import extract_json, fts_query, normalize, tokenize
from research_core.workspace import Workspace, pid_of_scoped_id


def test_init_layout(ws):
    for d in ["brief", "corpus/papers", "evidence", "analysis", "report", ".rc/runs"]:
        assert (ws.root / d).is_dir()
    assert ws.status()["initialized"]
    assert ws.prefs()["rules"] == []


def test_ids_and_revisions(ws):
    src = ws.put(Source(title="FlashAttention", authors=["Tri Dao"], year=2022), by={"mode": "chat", "stage": "import"})
    assert src.id == "P-0001" and src.rev == 1 and src.created_by.mode == "chat"
    assert (ws.root / "corpus/papers/P-0001/meta.json").exists()
    src.title = "FlashAttention: Fast and Memory-Efficient Exact Attention"
    again = ws.put(src)
    assert again.rev == 2 and again.created_at == src.created_at
    ev = ws.put(Evidence(pid=src.id, quote="speeds up GPT-2 by 3x", anchor=Anchor(page=1)))
    assert ev.id == "EV-0001"
    ps = ws.new_id("passage", pid="P-0001")
    assert ps == "PS-0001-1" and pid_of_scoped_id(ps) == "P-0001"


def test_rebuild_index_from_files(ws):
    src = ws.put(Source(title="Paper A"))
    ws.put_many([Evidence(pid=src.id, quote="q%d" % i) for i in range(3)])
    ev = ws.query("evidence")[0]
    ev.quote = "updated"
    ws.put(ev)
    ws.delete(ws.query("evidence")[-1].id)
    # Windows keeps the sqlite file open until the workspace is closed: delete it afterwards
    ws.close()
    (ws.root / ".rc/rc.db").unlink()
    w2 = Workspace(ws.root)
    counts = w2.rebuild_index()
    assert counts["evidence"] == 2 and counts["source"] == 1
    assert w2.get(ev.id).quote == "updated" and w2.get(ev.id).rev == 2
    w2.compact()
    lines = (ws.root / "evidence/evidence.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    w2.close()


def test_edges_and_search(ws):
    src = ws.put(Source(title="Paper A"))
    ps = ws.replace_paper_objects(src.id, "passage", [Passage(page=2, text="我们提出了一种新的注意力机制，速度提升三倍"), Passage(page=3, text="Results on ImageNet top-1 accuracy")])
    assert ps[0].id.startswith("PS-0001-")
    t = ws.replace_paper_objects(src.id, "table", [Table(page=4, n_rows=2, n_cols=2, cells=[Cell(row=0, col=0, text="Method"), Cell(row=0, col=1, text="Acc"), Cell(row=1, col=0, text="Ours"), Cell(row=1, col=1, text="78.4", value=78.4)])])
    ev = ws.put(Evidence(pid=src.id, quote="Ours 78.4", numbers=[NumberRef(value=78.4, dataset="EN-0001", metric="EN-0002")]))
    cl = ws.put(Claim(text="A reaches 78.4", evidence=[ev.id]))
    assert cl.id in ws.index.neighbors(ev.id, "supports")
    assert "EN-0001" in ws.index.neighbors(src.id, "uses_dataset")
    hits = [h for h, _ in ws.index.search("注意力机制")]
    assert ps[0].id in hits
    hits = [h for h, _ in ws.index.search("Ours accuracy", types=["table"])]
    assert t[0].id in hits
    # re-parse replaces per-paper objects
    ws.replace_paper_objects(src.id, "passage", [Passage(page=1, text="new text only")])
    assert len(ws.query("passage", pid=src.id)) == 1


def test_textutil():
    assert normalize("Efﬁcient  Trans-\nformer") == "efficient transformer"
    assert "注意" in tokenize("注意力")
    assert fts_query("the attention") == '"attention"'
    assert extract_json('```json\n{"a": [1, 2,]}\n```') == {"a": [1, 2]}
    assert extract_json('prefix {"items": [{"x": 1}, {"x": 2}, {"x": "trunc') == {"items": [{"x": 1}, {"x": 2}]}
