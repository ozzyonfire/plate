"""Looking tools: measure a reference image instead of eyeballing it.

- trace:   reference region -> per-colour polygons (corner coordinates), as JSON + SVG
- overlay: the reference's colour edges drawn over the build at full resolution
- regions: small areas scored at high resolution, per colour (overlap + offset in mm)
- preview: render one SVG asset in well under a second, over the reference, with the same scores

Everything works on a *label map*: each pixel classified to its nearest palette colour (CIELAB),
then median-filtered so paper grain and anti-aliasing don't count.
"""
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageDraw, ImageFilter

_SRGB, _LAB = ImageCms.createProfile("sRGB"), ImageCms.createProfile("LAB")
_T = ImageCms.buildTransform(_SRGB, _LAB, "RGB", "LAB")


def lab_array(v):
    """Pillow LAB image bytes -> CIELAB floats. Pillow stores a*/b* as *signed* bytes: getpixel() adds
    128, but numpy/tobytes expose the raw two's-complement values. Decoding them as offset-128 (an
    easy mistake) scrambles every colour that crosses a* = 0 or b* = 0, which includes black and greys."""
    v = np.asarray(v)
    L = v[..., 0].astype(float) * 100 / 255
    ab = v[..., 1:].astype(np.uint8).view(np.int8).astype(float)
    return np.concatenate([L[..., None], ab], -1)


def _lab(im):
    return lab_array(np.asarray(ImageCms.applyTransform(im.convert("RGB"), _T)))


def _hex(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def parse_palette(s):
    """'Red=#ca1b0b,Ink=#13110d' -> [(name, rgb)]"""
    out = []
    for part in s.split(","):
        name, _, h = part.partition("=")
        out.append((name.strip(), _hex(h.strip())))
    return out


def job_palette(swatches):
    """Palette from a resolved job: each swatch's sRGB `ref`, else its soft-proofed CMYK."""
    from .cli import _cms, _proof
    C = None
    pal = []
    for name, sw in swatches.items():
        if name in ("Registration", "Dieline", "Plate Guide", "None") or not isinstance(sw, dict) or sw.get("spot"):
            continue
        if sw.get("ref"):
            from .cli import parse_rgb
            pal.append((name, tuple(parse_rgb(sw["ref"]))))
        elif sw.get("cmyk"):
            C = C or _cms()
            pal.append((name, tuple(_proof(sw["cmyk"], C))))
    return pal


def label_map(im, palette, smooth=5):
    """Index of the nearest palette colour per pixel (median-filtered)."""
    lab = _lab(im)
    cols = np.array([_lab(Image.new("RGB", (1, 1), c))[0, 0] for _, c in palette])
    d = np.linalg.norm(lab[:, :, None, :] - cols[None, None], axis=-1)
    lbl = d.argmin(-1).astype(np.uint8)
    if smooth:
        lbl = np.asarray(Image.fromarray(lbl).filter(ImageFilter.ModeFilter(smooth)))
    return lbl


def _edges(lbl):
    e = np.zeros(lbl.shape, bool)
    e[:, 1:] |= lbl[:, 1:] != lbl[:, :-1]
    e[1:, :] |= lbl[1:, :] != lbl[:-1, :]
    return e


# ------------------------------------------------------------------ trace

def trace(ref_path, palette, box=None, epsilon=1.5, min_area=40, units="px", page_mm=None, out=None):
    """Per-colour outlines of a reference region. `box` and the output are in reference pixels
    (units='px') or trim mm (units='mm', needs page_mm). Returns shapes; writes trace.json/.svg."""
    import cv2
    ref = Image.open(ref_path).convert("RGB")
    k = (ref.width / page_mm[0]) if page_mm else 1.0          # ref px per mm
    if box:
        bx, by, bw, bh = (v * k for v in box) if units == "mm" else box
    else:
        bx, by, bw, bh = 0, 0, ref.width, ref.height
    bx, by, bw, bh = int(bx), int(by), int(round(bw)), int(round(bh))
    lbl = label_map(ref.crop((bx, by, bx + bw, by + bh)), palette)
    shapes = []
    for i, (name, rgb) in enumerate(palette):
        m = (lbl == i).astype(np.uint8)
        if not m.any():
            continue
        cs, hier = cv2.findContours(m, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        for c, h in zip(cs, hier[0]):
            if cv2.contourArea(c) < min_area:
                continue
            p = cv2.approxPolyDP(c, epsilon, True)[:, 0, :].astype(float)
            p += (bx, by)
            if units == "mm":
                p /= k
            shapes.append({"color": name, "hole": bool(h[3] >= 0),
                           "area": round(float(cv2.contourArea(c)) / (k * k if units == "mm" else 1), 1),
                           "bbox": [round(float(v), 1) for v in (*p.min(0), *(p.max(0) - p.min(0)))],
                           "points": [[round(float(x), 1), round(float(y), 1)] for x, y in p]})
    shapes.sort(key=lambda s: -s["area"])
    if out:
        out = Path(out)
        (out / "trace.json").write_text(json.dumps({"units": units, "box": [bx, by, bw, bh], "shapes": shapes}))
        hexes = {n: "#%02x%02x%02x" % c for n, c in palette}
        vb = [bx / k, by / k, bw / k, bh / k] if units == "mm" else [bx, by, bw, bh]
        body = "\n".join(
            f'<path d="M {" L ".join(f"{x} {y}" for x, y in s["points"])} Z" fill="{hexes[s["color"]]}"'
            f' fill-opacity="0.85" stroke="#ff00aa" stroke-width="{0.3 if units == "mm" else 1}"/>'
            for s in sorted(shapes, key=lambda s: (s["hole"], -s["area"])))
        (out / "trace.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{" ".join(str(round(v, 2)) for v in vb)}" '
            f'width="{bw}" height="{bh}">\n{body}\n</svg>\n')
    return shapes


# ------------------------------------------------------------------ compare two label maps

def compare_labels(a, b, palette, mm_per_px, slack_px=1, footprint=None, edge_within=1.0):
    """Per-colour overlap (IoU) and centroid offset of build `a` vs reference `b` (same shape).
    `footprint` limits the comparison (e.g. to what an asset actually paints)."""
    if footprint is None:
        footprint = np.ones(a.shape, bool)
    # agreement with a little positional slack: a pixel agrees if the reference has its label nearby
    agree = np.zeros(a.shape, bool)
    pb = np.pad(b, slack_px, mode="edge")
    for dy in range(-slack_px, slack_px + 1):
        for dx in range(-slack_px, slack_px + 1):
            agree |= a == pb[slack_px + dy:slack_px + dy + a.shape[0], slack_px + dx:slack_px + dx + a.shape[1]]
    match = float(agree[footprint].mean()) if footprint.any() else 0.0
    colors = []
    for i, (name, _) in enumerate(palette):
        ma, mb = (a == i) & footprint, (b == i) & footprint
        na, nb = int(ma.sum()), int(mb.sum())
        if na + nb < 20:
            continue
        iou = (ma & mb).sum() / max(1, (ma | mb).sum())
        r = {"color": name, "iou": round(float(iou), 3),
             "area_diff_pct": round(100 * (na - nb) / max(1, nb), 1)}
        if na and nb:
            ya, xa = np.nonzero(ma)
            yb, xb = np.nonzero(mb)
            r["offset_mm"] = [round(float((xa.mean() - xb.mean()) * mm_per_px), 1),
                              round(float((ya.mean() - yb.mean()) * mm_per_px), 1)]
        # where it's wrong: the biggest blob of "build has it, reference doesn't" and vice versa
        r["extra_at"] = _blob(ma & ~mb, mm_per_px)
        r["missing_at"] = _blob(mb & ~ma, mm_per_px)
        colors.append(r)
    colors.sort(key=lambda r: r["iou"])
    return {"match": round(match, 3), "edges": edge_score(a, b, 1.0 / mm_per_px, footprint, edge_within), "colors": colors}


def edge_score(a, b, px_per_mm, footprint=None, within_mm=1.0):
    """Do the outlines agree? F-score of colour boundaries: share of the build's edges within
    `within_mm` of a reference edge (precision) and of the reference's edges reproduced (recall).
    Flat areas don't count, so a wrong nose or glasses can't hide behind a correct mass of hair."""
    import cv2
    ea, eb = _edges(a), _edges(b)
    if footprint is not None:
        ea &= footprint
        eb &= footprint
    if ea.sum() < 10 or eb.sum() < 10:
        return None
    da = cv2.distanceTransform((~ea).astype(np.uint8), cv2.DIST_L2, 3)
    db = cv2.distanceTransform((~eb).astype(np.uint8), cv2.DIST_L2, 3)
    r = within_mm * px_per_mm
    precision = float((db[ea] <= r).mean())
    recall = float((da[eb] <= r).mean())
    return round(2 * precision * recall / max(1e-9, precision + recall), 3)


def _blob(m, mm_per_px):
    """Bounding box (mm, local) of the largest connected error area, or None if negligible."""
    if m.sum() < 30:
        return None
    import cv2
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8))
    i = 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())
    x, y, w, h, area = stats[i]
    if area < 30:
        return None
    return [round(float(v * mm_per_px), 1) for v in (x, y, w, h)]


def _shift(r, ox, oy):
    for c in r["colors"]:
        for key in ("extra_at", "missing_at"):
            if c.get(key):
                c[key] = [round(c[key][0] + ox, 1), round(c[key][1] + oy, 1), c[key][2], c[key][3]]
    return r


def region_score(proof_pdf, ref_path, page_mm, box_mm, palette, out, name="region", ppmm=4, page_png=None,
                 overlay=True):
    """Score one trim-mm box of the build against the same box of the reference.
    `page_png`: an already-rendered trim-only proof at `ppmm` (to score many boxes from one render)."""
    from .cli import render_png
    out = Path(out)
    x, y, w, h = box_mm
    if page_png is not None:
        full = page_png if isinstance(page_png, Image.Image) else Image.open(page_png).convert("RGB")
        q = full.width / page_mm[0]
        a = full.crop((round(x * q), round(y * q), round((x + w) * q), round((y + h) * q)))
    else:
        png = render_png(proof_pdf, out / ".plate" / f"region-{name}.png", int(ppmm * 25.4), zoom=box_mm)
        a = Image.open(png).convert("RGB")
    ref = Image.open(ref_path).convert("RGB")
    k = ref.width / page_mm[0]
    b = ref.crop((round(x * k), round(y * k), round((x + w) * k), round((y + h) * k))).resize(a.size, Image.LANCZOS)
    la, lb = label_map(a, palette), label_map(b, palette)
    r = _shift(compare_labels(la, lb, palette, 1 / ppmm, slack_px=max(1, round(ppmm * 0.5))), x, y)
    if overlay:
        overlay_image(a, lb).save(out / f"overlay-{name}.png")
        r["overlay"] = str(out / f"overlay-{name}.png")
    return r


# ------------------------------------------------------------------ overlay

def overlay_image(build_im, ref_labels):
    """Build, slightly faded, with the reference's colour edges drawn on top in magenta."""
    a = build_im.convert("RGB")
    e = _edges(ref_labels)
    e = np.asarray(Image.fromarray(e.astype(np.uint8) * 255).resize(a.size, Image.NEAREST)
                   .filter(ImageFilter.MaxFilter(3))) > 0
    v = np.asarray(a).astype(float) * 0.75 + 255 * 0.25
    v[e] = (236, 0, 140)
    return Image.fromarray(v.astype(np.uint8))


# ------------------------------------------------------------------ preview (no Scribus)

def raster_svg(svg_path, px_per_unit=2.0, ss=2):
    """Rasterise a simple SVG (fills + strokes, no gradients/text) with PIL. Returns (RGBA, viewBox)."""
    from svgelements import SVG, Shape, Path as SPath, Color
    svg = SVG.parse(str(svg_path), reify=True)
    vb = svg.viewbox
    vx, vy, vw, vh = (vb.x, vb.y, vb.width, vb.height) if vb else (0, 0, svg.width, svg.height)
    s = px_per_unit * ss
    W, H = max(1, round(vw * s)), max(1, round(vh * s))
    # svgelements already applied the viewBox->width/height transform; undo it to work in user units
    scale_x = svg.width / vw if vw else 1
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    def pts(sub):
        n = max(8, int(sub.length(error=1e-2) / scale_x * s / 3))
        p = sub.npoint(np.linspace(0, 1, n))
        return [(x / scale_x * s, y / scale_x * s) for x, y in p]

    for e in svg.elements():
        if not isinstance(e, Shape):
            continue
        path = abs(SPath(e))
        if len(path) == 0:
            continue
        fill = e.fill if e.fill is not None and e.fill.value is not None else None
        stroke = e.stroke if e.stroke is not None and e.stroke.value is not None else None
        subs = [list(sp) for sp in path.as_subpaths()]
        polys = []
        for sp in subs:
            sp = SPath(*sp)
            if len(sp) == 0:
                continue
            polys.append(pts(sp))
        if fill is not None and Color(fill).alpha > 0:
            fc = Color(fill)
            col = (fc.red, fc.green, fc.blue)
            # even-odd via XOR of each subpath's mask
            mask = np.zeros((H, W), bool)
            for p in polys:
                if len(p) >= 3:
                    m = Image.new("1", (W, H), 0)
                    ImageDraw.Draw(m).polygon(p, fill=1)
                    mask ^= np.asarray(m)
            layer = Image.new("RGBA", (W, H), col + (255,))
            im.paste(layer, (0, 0), Image.fromarray(mask.astype(np.uint8) * 255))
        if stroke is not None and Color(stroke).alpha > 0:
            sw = (e.stroke_width or 1) / scale_x * s
            sc = Color(stroke)
            col = (sc.red, sc.green, sc.blue, 255)
            for p in polys:
                if len(p) >= 2:
                    d.line(p + ([p[0]] if e.__class__.__name__ in ("Rect", "Circle", "Ellipse") else []),
                           fill=col, width=max(1, round(sw)), joint="curve")
                    r = sw / 2
                    for q in (p[0], p[-1]):
                        d.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r], fill=col)
    # svgelements maps the viewBox origin to (0, 0) already
    im = im.resize((max(1, W // ss), max(1, H // ss)), Image.LANCZOS)
    return im, (vx, vy, vw, vh)


def preview(svg_path, out_dir, ref_path=None, palette=None, px_per_unit=2.0, edge_within=1.0):
    """Render an asset alone; with a reference whose pixels share the SVG's user units (as the poster's
    assets do), also overlay the reference's edges and score what the asset paints."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    im, (vx, vy, vw, vh) = raster_svg(svg_path, px_per_unit)
    stem = Path(svg_path).stem
    res = {"preview": str(out_dir / f"preview-{stem}.png")}
    if not ref_path:
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, (0, 0), im)
        bg.save(res["preview"])
        return res
    ref = Image.open(ref_path).convert("RGB")
    crop = ref.crop((round(vx), round(vy), round(vx + vw), round(vy + vh))).resize(im.size, Image.LANCZOS)
    comp = crop.copy()
    comp.paste(im, (0, 0), im)
    lb = label_map(crop, palette)
    la = label_map(comp, palette)
    foot = np.asarray(im.split()[3]) > 128
    r = compare_labels(la, lb, palette, 1 / px_per_unit, slack_px=1, footprint=foot, edge_within=edge_within)
    r = _shift(r, vx, vy)     # positions in the SVG's user units (= reference px)
    side = Image.new("RGB", (im.width * 2 + 10, im.height), "white")
    side.paste(overlay_image(comp, lb), (0, 0))
    side.paste(crop, (im.width + 10, 0))
    side.save(res["preview"])
    res.update(r)
    res["units"] = "reference px (offsets/boxes)"
    for c in res["colors"]:
        if "offset_mm" in c:
            c["offset"] = c.pop("offset_mm")
    return res


# ------------------------------------------------------------------ slivers (gaps, seams, double edges)

def find_slivers(arr, ox, oy, dpi, page_mm, swatches, exclude_mm=(), min_feature_mm=0.6, min_length_mm=3.0):
    """Thin visible slivers in the flattened artwork: background peeking through a gap between two
    shapes, a hairline seam where shapes were meant to meet, or a double edge where two shapes nearly
    share a line. On flat-colour art these read as mistakes, and on press misregistration widens them.

    `arr` is the un-anti-aliased CMYK raster (every pixel is exactly a swatch), so colours are labels.
    A sliver is part of a colour region that disappears under a morphological opening of
    `min_feature_mm` and is at least `min_length_mm` long. `exclude_mm` boxes (text, items marked
    `thin_ok`) are ignored."""
    import cv2
    ppm = dpi / 25.4
    x0, y0 = int(round(ox)), int(round(oy))
    W, H = int(page_mm[0] * ppm), int(page_mm[1] * ppm)
    a = np.ascontiguousarray(arr[y0:y0 + H, x0:x0 + W])
    packed = a.view(np.uint32)[..., 0]
    uniq, lbl = np.unique(packed, return_inverse=True)
    lbl = lbl.reshape(packed.shape).astype(np.int32)
    cm = uniq.view(np.uint8).reshape(-1, 4).astype(float) / 2.55

    inks = [s for s in swatches if not s.get("spot")]

    def name(c):   # the raster is colour-managed, so values drift a little from the swatch: nearest wins
        if c.sum() < 1:
            return "paper"
        return min(inks, key=lambda s: sum((p - q) ** 2 for p, q in zip(c, s["cmyk"])))["name"]

    names = [name(c) for c in cm]
    excl = np.zeros(lbl.shape, bool)
    for x, y, w, h in exclude_mm:
        excl[max(0, int(y * ppm)):max(0, int((y + h) * ppm)), max(0, int(x * ppm)):max(0, int((x + w) * ppm))] = True
    k = max(3, int(round(min_feature_mm * ppm)) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    found = []
    for i in range(len(uniq)):
        m = (lbl == i).astype(np.uint8)
        if m.sum() < 10:
            continue
        thin = m & ~cv2.morphologyEx(m, cv2.MORPH_OPEN, kernel).astype(bool) & ~excl
        n, cc, stats, _ = cv2.connectedComponentsWithStats(thin.astype(np.uint8), connectivity=8)
        for j in range(1, n):
            x, y, w, h, area = stats[j]
            length = max(w, h) / ppm
            if length < min_length_mm:
                continue
            width = area / max(w, h) / ppm
            # what's on either side: the most common other colours around it
            pad = 3
            ys, ye, xs, xe = max(0, y - pad), y + h + pad, max(0, x - pad), x + w + pad
            ring = cv2.dilate((cc[ys:ye, xs:xe] == j).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
            around = lbl[ys:ye, xs:xe][ring & (lbl[ys:ye, xs:xe] != i)]
            sides = [names[v] for v, _ in sorted(zip(*np.unique(around, return_counts=True)),
                                                    key=lambda t: -t[1])[:2]] if around.size else []
            found.append({"color": names[i], "between": sides, "length_mm": round(float(length), 1),
                          "width_mm": round(float(width), 2),
                          "box_mm": [round(float(v) / ppm, 1) for v in (x, y, w, h)]})
    found.sort(key=lambda s: -s["length_mm"])
    return found


# ------------------------------------------------------------------ look: overview + automatic zooms

def look_sheet(proof_png, page_mm, spots, out_png, overview_h=900, tile=360, zoom_mm=40):
    """One image at two levels: the whole page (with numbered boxes) and a zoomed tile per spot.
    `spots` = [{"label": str, "box_mm": [x,y,w,h]}]. Zoom tiles are at least `zoom_mm` wide."""
    im = Image.open(proof_png).convert("RGB")
    ppm = im.width / page_mm[0]
    s = overview_h / im.height
    ov = im.resize((round(im.width * s), overview_h), Image.LANCZOS)
    d = ImageDraw.Draw(ov)
    tiles = []
    for n, sp in enumerate(spots, 1):
        x, y, w, h = sp["box_mm"]
        cx, cy, side = x + w / 2, y + h / 2, max(zoom_mm, w * 1.4, h * 1.4)
        bx, by = max(0, cx - side / 2), max(0, cy - side / 2)
        d.rectangle([bx * ppm * s, by * ppm * s, (bx + side) * ppm * s, (by + side) * ppm * s], outline=(236, 0, 140), width=2)
        d.text((bx * ppm * s + 3, by * ppm * s + 2), str(n), fill=(236, 0, 140))
        t = im.crop((round(bx * ppm), round(by * ppm), round((bx + side) * ppm), round((by + side) * ppm)))
        t = t.resize((tile, tile), Image.LANCZOS)
        td = ImageDraw.Draw(t)
        k = tile / (side * ppm)
        td.rectangle([(x - bx) * ppm * k, (y - by) * ppm * k, (x - bx + w) * ppm * k, (y - by + h) * ppm * k],
                     outline=(236, 0, 140), width=2)
        td.rectangle([0, 0, tile, 16], fill=(255, 255, 255))
        td.text((4, 2), f"{n}. {sp['label']}"[:60], fill=(0, 0, 0))
        tiles.append(t)
    cols = max(1, min(3, len(tiles)))
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (ov.width + 10 + cols * (tile + 6), max(overview_h, rows * (tile + 6))), "white")
    sheet.paste(ov, (0, 0))
    for n, t in enumerate(tiles):
        sheet.paste(t, (ov.width + 10 + (n % cols) * (tile + 6), (n // cols) * (tile + 6)))
    sheet.save(out_png)
    return out_png


# ------------------------------------------------------------------ tiles: a systematic coverage scan

def tile_grid(page_mm, tile_mm=100.0, overlap=0.1):
    """Square tiles covering the page edge to edge, spaced evenly with at least `overlap` between
    neighbours. Returns ((nx, ny), [((i, j), [x, y, w, h]), ...]) in mm."""
    W, H = page_mm
    step = tile_mm * (1 - overlap)
    nx = max(1, int(np.ceil((W - tile_mm) / step - 1e-9)) + 1) if W > tile_mm else 1
    ny = max(1, int(np.ceil((H - tile_mm) / step - 1e-9)) + 1) if H > tile_mm else 1
    sx = (W - tile_mm) / (nx - 1) if nx > 1 else 0
    sy = (H - tile_mm) / (ny - 1) if ny > 1 else 0
    w, h = min(tile_mm, W), min(tile_mm, H)
    return (nx, ny), [((i, j), [round(i * sx, 1), round(j * sy, 1), round(w, 1), round(h, 1)])
                      for j in range(ny) for i in range(nx)]


def tile_scan(proof_pdf, page_mm, out_dir, mm_per_px=0.2, tile_mm=100.0, overlap=0.1, per_sheet=6,
              min_edges=0.002):
    """Cover the whole trim with overlapping square tiles at a fixed detail level (`mm_per_px`), skip
    tiles with almost no edges (flat colour), and pack the rest into numbered contact sheets.
    Writes out_dir/sheet-N.png and out_dir/coverage.json (every cell: checked or skipped, and why)."""
    from .cli import render_png
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("sheet-*.png"):
        f.unlink()
    dpi = 25.4 / mm_per_px
    png = render_png(proof_pdf, out_dir / "page.png", round(dpi), trim_only=True)
    im = Image.open(png).convert("RGB")
    ppm = im.width / page_mm[0]
    g = np.asarray(im.convert("L")).astype(float)
    edges = (np.abs(np.diff(g, axis=0, prepend=g[:1])) > 40) | (np.abs(np.diff(g, axis=1, prepend=g[:, :1])) > 40)
    (nx, ny), grid = tile_grid(page_mm, tile_mm, overlap)
    cells, todo = [], []
    for (i, j), (x, y, w, h) in grid:
        box = (round(x * ppm), round(y * ppm), round((x + w) * ppm), round((y + h) * ppm))
        dens = float(edges[box[1]:box[3], box[0]:box[2]].mean())
        cell = {"cell": f"{'ABCDEFGHIJKLMNOP'[i]}{j + 1}", "box_mm": [x, y, round(w, 1), round(h, 1)],
                "edge_density": round(dens, 4)}
        if dens < min_edges:
            cell["status"] = "skipped: flat colour"
        else:
            cell["status"] = "to check"
            todo.append((cell, im.crop(box)))
        cells.append(cell)
    todo.sort(key=lambda t: -t[0]["edge_density"])   # busiest first
    side = round(tile_mm / mm_per_px)
    cols = 3
    sheets = []
    for n in range(0, len(todo), per_sheet):
        batch = todo[n:n + per_sheet]
        rows = (len(batch) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * (side + 8), rows * (side + 26)), "white")
        d = ImageDraw.Draw(sheet)
        for k, (cell, t) in enumerate(batch):
            ox, oy = (k % cols) * (side + 8), (k // cols) * (side + 26)
            d.text((ox + 2, oy + 4), f'{cell["cell"]}  x {cell["box_mm"][0]}-{cell["box_mm"][0] + cell["box_mm"][2]:.0f}'
                                     f'  y {cell["box_mm"][1]}-{cell["box_mm"][1] + cell["box_mm"][3]:.0f} mm', fill=(0, 0, 0))
            sheet.paste(t.resize((side, side), Image.LANCZOS), (ox, oy + 22))
            # 10 mm tick marks along the top and left edge, so positions can be read off the tile
            for m in range(0, int(tile_mm) + 1, 10):
                p = m / mm_per_px
                d.line([(ox + p, oy + 18), (ox + p, oy + 22)], fill=(236, 0, 140))
                d.line([(ox - 0, oy + 22 + p), (ox + 4, oy + 22 + p)], fill=(236, 0, 140))
            cell["sheet"] = len(sheets) + 1
        path = out_dir / f"sheet-{len(sheets) + 1}.png"
        sheet.save(path)
        sheets.append(str(path))
    cov = {"mm_per_px": mm_per_px, "tile_mm": tile_mm, "overlap": overlap, "grid": [nx, ny],
           "sheets": sheets, "cells": cells}
    (out_dir / "coverage.json").write_text(json.dumps(cov, indent=1))
    return cov
