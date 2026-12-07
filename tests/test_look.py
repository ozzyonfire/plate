import numpy as np
from PIL import Image, ImageCms, ImageDraw

from plate.look import _lab, compare_labels, edge_score, find_slivers, label_map, trace

PAL = [("Red", (202, 27, 11)), ("Cream", (250, 224, 188)), ("Ink", (19, 17, 13))]


def test_lab_decodes_signed_channels():
    # Pillow's LAB images hold a*/b* as signed bytes; numpy sees the raw values. Black and grey must be
    # neutral, red must have positive a*, green negative.
    for rgb, (L, a, b) in {(0, 0, 0): (0, 0, 0), (128, 128, 128): (53.7, 0, 0),
                           (255, 0, 0): (54.1, 81, 70), (0, 255, 0): (87.8, -79, 81)}.items():
        got = _lab(Image.new("RGB", (1, 1), rgb))[0, 0]
        assert np.allclose(got, (L, a, b), atol=1.5), (rgb, got)


def test_dark_pixels_label_as_ink_not_red():
    im = Image.new("RGB", (40, 40), (19, 16, 13))
    assert (label_map(im, PAL) == 2).all()


def _face(nose=0):
    im = Image.new("RGB", (200, 200), PAL[1][1])
    d = ImageDraw.Draw(im)
    d.rectangle([40, 40, 160, 160], fill=PAL[2][1])
    d.polygon([(160, 80), (185 + nose, 100), (160, 120)], fill=PAL[2][1])     # the "nose"
    d.rectangle([90, 70, 140, 90], fill=PAL[1][1])                               # an "eye"
    return label_map(im, PAL, smooth=0)


def test_edges_catch_details_that_area_misses():
    good, bad = _face(), _face(nose=-20)
    r = compare_labels(bad, good, PAL, mm_per_px=0.5)
    assert r["match"] > 0.95                          # areas barely change...
    assert edge_score(bad, good, 2.0) < 0.95          # ...but the outline does
    assert edge_score(good, good, 2.0) == 1.0


def test_trace_finds_corners(tmp_path):
    im = Image.new("RGB", (100, 100), PAL[1][1])
    ImageDraw.Draw(im).polygon([(10, 10), (90, 10), (50, 80)], fill=PAL[0][1])
    p = tmp_path / "ref.png"
    im.save(p)
    shapes = trace(p, PAL, min_area=20, out=tmp_path)
    red = [s for s in shapes if s["color"] == "Red"]
    assert len(red) == 1 and 3 <= len(red[0]["points"]) <= 7    # corners slightly rounded by smoothing
    x, y, w, h = red[0]["bbox"]
    assert abs(x - 10) <= 3 and abs(y - 10) <= 2 and abs(w - 80) <= 6 and abs(h - 70) <= 4
    assert (tmp_path / "trace.svg").exists()


def _cmyk_raster(gap_px):
    # 300 x 200 px page at 10 px/mm: red left half, yellow right half, `gap_px` of paper between them
    a = np.zeros((200, 300, 4), np.uint8)
    a[:, :150 - gap_px] = (0, 242, 255, 10)
    a[:, 150:] = (0, 97, 255, 0)
    return a


SW = [{"name": "Red", "cmyk": [0, 95, 100, 4]}, {"name": "Yellow", "cmyk": [0, 38, 100, 0]}]


def test_sliver_found_between_shapes_that_nearly_meet():
    sl = find_slivers(_cmyk_raster(3), 0, 0, 254, [30, 20], SW)
    assert len(sl) == 1
    s = sl[0]
    assert s["color"] == "paper" and set(s["between"]) == {"Red", "Yellow"}
    assert 0.2 <= s["width_mm"] <= 0.4 and s["length_mm"] > 15


def test_no_sliver_when_shapes_meet_or_overlap():
    assert find_slivers(_cmyk_raster(0), 0, 0, 254, [30, 20], SW) == []


def test_excluded_boxes_are_ignored():
    assert find_slivers(_cmyk_raster(3), 0, 0, 254, [30, 20], SW, exclude_mm=[[13, 0, 3, 20]]) == []


def test_tile_grid_covers_the_page_with_overlap():
    from plate.look import tile_grid
    (nx, ny), cells = tile_grid([420, 594], 100, 0.1)
    assert (nx, ny) == (5, 7) and len(cells) == 35
    xs = sorted({c[1][0] for c in cells})
    assert xs[0] == 0 and abs(xs[-1] + 100 - 420) < 0.2              # reaches both edges
    assert all(b - a <= 90.01 for a, b in zip(xs, xs[1:]))           # >= 10 % overlap
    (nx, ny), cells = tile_grid([80, 60], 100, 0.1)                  # page smaller than a tile
    assert (nx, ny) == (1, 1) and cells[0][1] == [0, 0, 80, 60]


def test_accepted_findings_need_a_reason_and_stay_visible():
    import pytest
    from plate.cli import SpecError, _accepted_spec, apply_accepted
    acc = _accepted_spec({"accepted": [{"code": "W-SLIVER", "box": [10, 10, 10, 10], "reason": "sharp point, as designed"}]})
    d = [{"code": "W-SLIVER", "severity": "warning", "message": "4 mm sliver.", "box_mm": [12, 12, 3, 2]},
         {"code": "W-SLIVER", "severity": "warning", "message": "elsewhere.", "box_mm": [50, 50, 3, 2]}]
    out = apply_accepted(d, acc)
    assert out[0]["code"] == "I-ACCEPTED" and "sharp point" in out[0]["message"]
    assert out[1]["code"] == "W-SLIVER"                                  # outside the box: still a warning
    with pytest.raises(SpecError):
        _accepted_spec({"accepted": [{"code": "W-SLIVER", "box": [0, 0, 1, 1]}]})          # no reason
    with pytest.raises(SpecError):
        _accepted_spec({"accepted": [{"code": "E-SAFE-ZONE", "reason": "nah"}]})           # errors can't be


def test_svg_overflow(tmp_path):
    from plate.cli import svg_overflow
    ok = tmp_path / "ok.svg"
    ok.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50" viewBox="10 10 100 50">'
                  '<rect x="10" y="10" width="100" height="50" fill="none"/>'
                  '<rect x="20" y="20" width="80" height="30" fill="#000"/></svg>')
    assert svg_overflow(ok) == 0
    wide = tmp_path / "wide.svg"   # drawn 3 units past the right edge, as the robot was
    wide.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50" viewBox="10 10 100 50">'
                    '<rect x="10" y="10" width="100" height="50" fill="none"/>'
                    '<rect x="20" y="20" width="93" height="30" fill="#000"/></svg>')
    assert svg_overflow(wide) == 3.0
    stroked = tmp_path / "stroked.svg"   # stroke reaches 2 units below the bottom
    stroked.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50" viewBox="0 0 100 50">'
                       '<rect x="10" y="10" width="50" height="38" fill="#000" stroke="#fff" stroke-width="8"/></svg>')
    assert svg_overflow(stroked) == 2.0


def test_ink_metrics():
    """_ink: box and mean stroke width of one colour; border-touching solid areas are dropped."""
    import numpy as np
    from plate.cli import _ink
    lbl = np.zeros((100, 200), np.uint8)
    lbl[30:70, 20:28] = 1          # an 8 px stroke
    lbl[30:70, 60:76] = 1          # a 16 px stroke
    lbl[0:10, :] = 1               # background strip along the border: not ink
    r = _ink(lbl, 1)
    x, y, w, h = r["box"]
    assert 19 <= x <= 21 and 29 <= y <= 31 and 54 <= w <= 57 and 38 <= h <= 40
    assert 9 <= r["stroke"] <= 13
