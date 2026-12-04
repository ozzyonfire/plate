"""Composition tests: no Scribus needed."""
from pathlib import Path

import pytest
import yaml

from plate import workspace as ws


def write(p: Path, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(data) if not isinstance(data, str) else data)


@pytest.fixture
def space(tmp_path):
    write(tmp_path / "plate.yaml", {"defaults": {"printer": "std"}})
    write(tmp_path / "printers/std.yaml", {"bleed": 3, "safe": 3, "output": {"tac": 300, "min_text_pt": 6}})
    write(tmp_path / "brands/acme/brand.yaml", {
        "swatches": {"Forest": {"cmyk": [80, 20, 90, 30]}},
        "swatch_aliases": {"Primary": "Forest"},
        "styles": {"title": {"font": "F", "size": 20}},
        "logos": {"primary": {"src": "brand:logos/l.svg", "colors": {"#000001": "Forest"}}},
        "rules": ["not merged"],
    })
    write(tmp_path / "templates/t.yaml", {
        "slots": {"title": "doc"},
        "trim": {"shape": "rect", "width": 50, "height": 50},
        "elements": [
            {"id": "logo", "logo": "primary", "x": 0, "y": 0, "w": 10},
            {"id": "title", "type": "text", "style": "title", "text": "{{title}}", "x": 0, "y": 10, "w": 40},
            {"id": "list", "type": "text", "style": "title", "text": "{{items.1}}", "x": 0, "y": 20, "w": 40},
            {"id": "opt", "type": "vector", "optional": True, "src": "{{partner.src}}", "colors": "{{partner.colors}}"},
            {"id": "box", "type": "rect", "x": 0, "y": 30, "w": 5, "h": 5, "fill": "Primary"},
        ],
    })
    return tmp_path


def job(space, data):
    d = space / "jobs/J1"
    d.mkdir(parents=True, exist_ok=True)
    return ws.compose(data, d)


def test_merge_order_and_slots(space):
    j, fonts, prov = job(space, {"brand": "acme", "template": "t", "content": {"title": "Hi", "items": ["a", "b"]}})
    assert prov == {"workspace": str(space), "printer": "std", "brand": "acme", "template": "t"}
    assert j["bleed"] == 3 and j["output"]["tac"] == 300
    assert j["swatch_aliases"] == {"Primary": "Forest"}
    assert "rules" not in j and "slots" not in j
    ids = [e["id"] for e in j["elements"]]
    assert ids == ["logo", "title", "list", "box"]          # optional element dropped (no partner)
    els = {e["id"]: e for e in j["elements"]}
    assert els["title"]["text"] == "Hi" and els["list"]["text"] == "b"
    assert els["logo"]["type"] == "vector"
    assert els["logo"]["src"] == str(space / "brands/acme/logos/l.svg")
    assert j["job"] == "J1"


def test_whole_slot_keeps_raw_value(space):
    j, *_ = job(space, {"brand": "acme", "template": "t",
                        "content": {"title": "x", "items": ["a", "b"], "partner": {"src": "p.svg", "colors": {"#ff0000": "Forest"}}}})
    opt = next(e for e in j["elements"] if e["id"] == "opt")
    assert opt["colors"] == {"#ff0000": "Forest"} and opt["src"] == "p.svg"


def test_patch_remove_add(space):
    j, *_ = job(space, {"brand": "acme", "template": "t", "content": {"title": "x", "items": ["a", "b"]},
                        "patch": {"title": {"y": 12}}, "remove": ["list"],
                        "add": [{"id": "new", "type": "rect", "after": "logo"}]})
    ids = [e["id"] for e in j["elements"]]
    assert ids == ["logo", "new", "title", "box"]
    assert next(e for e in j["elements"] if e["id"] == "title")["y"] == 12


def test_missing_slot_is_an_error(space):
    with pytest.raises(ws.CompositionError, match="title"):
        job(space, {"brand": "acme", "template": "t", "content": {"items": ["a", "b"]}})


def test_job_overrides_brand(space):
    j, *_ = job(space, {"brand": "acme", "template": "t", "content": {"title": "x", "items": ["a", "b"]},
                        "styles": {"title": {"size": 30}}, "output": {"tac": 280}})
    assert j["styles"]["title"] == {"font": "F", "size": 30}
    assert j["output"] == {"tac": 280, "min_text_pt": 6}


def test_no_workspace_passthrough(tmp_path):
    d = tmp_path / "solo"
    d.mkdir()
    j, fonts, prov = ws.compose({"trim": {"shape": "rect", "width": 1, "height": 1}}, d)
    assert j["job"] == "solo" and fonts == [] and prov == {}


def test_brand_without_workspace_errors(tmp_path):
    with pytest.raises(ws.CompositionError, match="plate init"):
        ws.compose({"brand": "x"}, tmp_path)
