import json

from investor_fit.demo import run_demo
from investor_fit.mindmaps import build_mind_maps, node_count, render_html, render_markdown


def _walk(node):
    yield node
    for child in node["children"]:
        yield from _walk(child)


def test_maps_cover_desktop_scope_without_matching(tmp_path):
    summary = run_demo(tmp_path)
    maps = json.loads((tmp_path / "mind-maps.json").read_text())
    assert set(maps["maps"]) == {"company", "model", "valuation", "brainstorm", "issues"}
    assert maps["investor_matching"] is False
    assert summary["mind_maps"]["investor_matching"] is False
    assert "investor_link" not in summary
    assert node_count(maps) == summary["mind_maps"]["node_count"] >= 50
    text = json.dumps(maps).lower()
    assert "funder" not in text and "shortlist" not in text


def test_nodes_carry_evidence_and_model_refs(tmp_path):
    run_demo(tmp_path)
    maps = json.loads((tmp_path / "mind-maps.json").read_text())
    nodes = [n for root in maps["maps"].values() for n in _walk(root)]
    refs = [r for n in nodes for r in n["refs"]]
    assert any(r.startswith("evidence:") and "page 1" in r for r in refs)
    assert any(r.startswith("model") for r in refs)
    assert any(r.startswith("valuation:") for r in refs)
    brainstorm = list(_walk(maps["maps"]["brainstorm"]))
    assert any(n["kind"] == "question" for n in brainstorm)


def test_html_and_mermaid_exports_are_self_contained(tmp_path):
    run_demo(tmp_path)
    html = (tmp_path / "mind-maps.html").read_text()
    markdown = (tmp_path / "mind-maps.md").read_text()
    assert "No investor matching" in html
    assert "id=\"search\"" in html and "Expand all" in html
    assert "http://" not in html and "https://" not in html
    assert markdown.count("```mermaid") == 5
    assert "## Brainstorm map" in markdown
    maps = build_mind_maps(company="Example <Co>")
    assert "Example &lt;Co&gt;" in render_html(maps)
    assert "No investor matching" in render_markdown(maps)
