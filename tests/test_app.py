from fastapi.testclient import TestClient

from inkpress import render
from inkpress.app import create_app


def client(tmp_path):
    return TestClient(create_app(tmp_path))


def test_front_page_renders_all_pages(tmp_path):
    html = client(tmp_path).get("/").text
    from markupsafe import escape
    assert str(escape(render.load_edition(render.SAMPLE_EDITION)["title"])) in html
    for page_id in ("p-front", "p-politik", "p-redaktion", "a-pol-1"):
        assert f'id="{page_id}"' in html


def test_feedback_is_appended_and_listed(tmp_path):
    c = client(tmp_path)
    assert c.post("/api/feedback", json={"story": "pol-1", "kind": "up", "edition": "2026-12-10"}).status_code == 200
    assert c.post("/api/feedback", json={"story": "pol-1", "kind": "note", "note": "mehr davon", "edition": "2026-12-10"}).status_code == 200
    items = c.get("/api/feedback").json()
    assert [i["kind"] for i in items] == ["up", "note"]
    assert (tmp_path / "feedback.jsonl").read_text().count("\n") == 2


def test_feedback_rejects_unknown_kind_and_bad_ids(tmp_path):
    c = client(tmp_path)
    assert c.post("/api/feedback", json={"story": "pol-1", "kind": "delete", "edition": "2026-12-10"}).status_code == 422
    assert c.post("/api/feedback", json={"story": "../etc", "kind": "up", "edition": "2026-12-10"}).status_code == 422


def test_feed_text_is_escaped():
    ed = render.load_edition()
    ed["stories"][0]["headline"] = "<script>alert(1)</script>"
    html = render.render_document(ed, "# p")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_truncate_words_ends_on_sentence():
    text = "Eins zwei drei. Vier fünf sechs. Sieben acht."
    assert render.truncate_words(text, 4) == "Eins zwei drei. Vier fünf sechs."
    assert render.truncate_words(text, 50) == text


def test_slug():
    assert render.slug("Wirtschaft & Finanzen") == "wirtschaft-finanzen"
    assert render.slug("Köln & Düsseldorf") == "koeln-duesseldorf"


def test_ingress_only_blocks_other_clients(tmp_path):
    from fastapi.testclient import TestClient
    c = TestClient(create_app(tmp_path, ingress_only=True))  # TestClient's address is "testclient"
    assert c.get("/").status_code == 403
    assert c.post("/api/feedback", json={"story": "a", "kind": "up", "edition": "2026-12-10"}).status_code == 403


def test_newest_edition_and_run_button(tmp_path):
    import json
    from pathlib import Path
    from fastapi.testclient import TestClient
    day = tmp_path / "editions" / "2026-12-10"
    day.mkdir(parents=True)
    ed = render.load_edition()
    ed["stories"][0]["headline"] = "Neueste Ausgabe"
    (day / "edition-raw.json").write_text(json.dumps(ed))

    class R:
        running = False
        last_error = None
        def start(self, mode=None):
            self.mode = mode
            return True
    r = R()
    c = TestClient(create_app(tmp_path, runner=r))
    html = c.get("/").text
    assert "Neueste Ausgabe" in html and 'id="run-now"' in html
    assert c.post("/api/run").json() == {"started": True} and r.mode == "sync"
    assert c.get("/api/status").json()["running"] is False


def test_cost_table_from_run_json(tmp_path):
    import json
    from pathlib import Path
    from fastapi.testclient import TestClient
    from inkpress.app import create_app
    day = tmp_path / "editions" / "2026-12-09"
    day.mkdir(parents=True)
    (day / "edition.json").write_text((Path(__file__).parent.parent / "fixtures" / "edition-sample.json").read_text())
    (day / "run.json").write_text(json.dumps({"date": "2026-12-09", "ok": True, "cost_usd": 0.62, "calls": [
        {"call": "select", "in": 20000, "out": 4000, "usd": 0.16, "batch": False},
        {"call": "s0", "in": 5000, "out": 2000, "usd": 0.06, "batch": False}]}))
    (tmp_path / "runs.jsonl").write_text(json.dumps({"date": "2026-12-09", "ok": True, "cost_usd": 0.62}) + "\n")
    c = TestClient(create_app(tmp_path))
    html = c.get("/").text
    assert "Kosten letzter Lauf" in html and "Zusammenfassungen" in html and "20.000" in html
    assert c.get("/api/status").json()["detail"]["calls"][0]["call"] == "select"


def test_paper_identity_comes_from_paper_yaml(tmp_path):
    from inkpress import paper
    f = tmp_path / "paper.yaml"
    f.write_text('title: "Test Tribune"\nplace: Musterstadt\n', encoding="utf-8")
    p = paper.load_paper(f)
    assert p == {"title": "Test Tribune", "place": "Musterstadt", "reader": ""}
    assert paper.load_paper(tmp_path / "missing.yaml") == paper.DEFAULTS
    ed = {**render.load_edition(render.SAMPLE_EDITION), **p}
    html = render.render_document(ed, "")
    assert "Musterstadt, " in html and "Für " not in html.split("</header>")[0]
