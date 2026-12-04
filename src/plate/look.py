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


def region_score(proof_pdf, ref_path, page_mm, box_mm, palette, out, name="region", ppmm=4):
    """Score one trim-mm box of the build against the same box of the reference."""
    from .cli import render_png
    out = Path(out)
    x, y, w, h = box_mm
    png = render_png(proof_pdf, out / ".plate" / f"region-{name}.png", int(ppmm * 25.4), zoom=box_mm)
    a = Image.open(png).convert("RGB")
    ref = Image.open(ref_path).convert("RGB")
    k = ref.width / page_mm[0]
    b = ref.crop((round(x * k), round(y * k), round((x + w) * k), round((y + h) * k))).resize(a.size, Image.LANCZOS)
    la, lb = label_map(a, palette), label_map(b, palette)
    r = _shift(compare_labels(la, lb, palette, 1 / ppmm, slack_px=max(1, round(ppmm * 0.5))), x, y)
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
