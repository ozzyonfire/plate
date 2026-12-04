from pathlib import Path

from PIL import Image, ImageDraw

from plate.cli import reference_score


def _img(path, shift=0, colour=(200, 30, 10)):
    im = Image.new("RGB", (300, 424), (250, 224, 188))
    d = ImageDraw.Draw(im)
    d.rectangle([50 + shift, 60, 150 + shift, 200], fill=colour)
    im.save(path)
    return path


def test_identical_scores_full(tmp_path: Path):
    a = _img(tmp_path / "a.png")
    sc = reference_score(a, a, [210, 297], tmp_path)
    assert sc["match"] == 1.0 and sc["worst"][0]["match"] == 1.0
    assert (tmp_path / "compare-heat.png").exists()


def test_small_offset_is_forgiven_by_slack(tmp_path: Path):
    a, b = _img(tmp_path / "a.png"), _img(tmp_path / "b.png", shift=2)
    assert reference_score(a, b, [210, 297], tmp_path)["match"] > 0.99


def test_wrong_colour_is_localised(tmp_path: Path):
    a, b = _img(tmp_path / "a.png"), _img(tmp_path / "b.png", colour=(40, 80, 110))
    sc = reference_score(a, b, [210, 297], tmp_path)
    assert sc["match"] < 0.95
    x, y, w, h = sc["worst"][0]["region_mm"]
    assert x < 105 and y < 150          # worst cell is where the square is
