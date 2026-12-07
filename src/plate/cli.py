"""plate — agent-native print production.

    plate build   <job>                 compile job.yaml -> .sla + PDF/X-4 + proof.png
    plate verify  <job>                 build + preflight; exits 1 on errors
    plate render  <job> [--zoom x,y,w,h] [--dpi N] [--layer proof|art|content|press]
    plate tree    <job>                 resolved items: frame, ink bbox, overflow
    plate measure <job> <a> <b>         gaps / alignment between two items (ink + frame)
    plate compare <job> [ref.png] [--zoom x,y,w,h]  side by side + score; --zoom scores one area per colour
    plate look    <job> [--zoom "x,y,w,h;..."]   whole page + zoomed tiles of every warning and region
    plate look    <job> --tiles [--tile-mm 100 --mm-per-px 0.2]   coverage scan: every part of the page
    plate trace   <job|ref.png> [--box x,y,w,h] [--units px|mm]   reference -> per-colour outlines (measure)
    plate preview <asset.svg> [--job <job>|--ref ref.png]   one SVG in ~1 s, over the reference, scored
    plate fonts   [query]               exact font names Scribus can use
    plate match   <r,g,b|#hex> ...      closest printable CMYK for sRGB colours (press profile)

  workspace
    plate init    [dir]                 create a workspace (plate.yaml, brands/, printers/, templates/, jobs/)
    plate new     <job-dir> [--brand B] [--template T] [--printer P]   scaffold a job
    plate compose <job>                 print the job after brand/printer/template inheritance
    plate snapshot <job> <label>        copy job.yaml + proof.png into the job's history/
    plate doctor                        check Scribus, Ghostscript, poppler, qpdf, zbar, press profile

<job> is a job directory containing job.yaml (or the yaml path itself).
All geometry is millimetres from the TRIM top-left unless a unit is given ("9pt", "0.5in").
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageOps

from . import codes, workspace  # noqa: E402

HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("PLATE_CACHE", Path.home() / ".cache" / "plate"))


def find_scribus():
    for c in (os.environ.get("SCRIBUS_BIN"), "/Applications/Scribus.app/Contents/MacOS/Scribus",
              shutil.which("scribus"), shutil.which("scribus-ng")):
        if c and Path(c).exists():
            return c
    return os.environ.get("SCRIBUS_BIN", "scribus")


SCRIBUS = find_scribus()
EXTRA_FONTS: list = []
PT = 25.4 / 72.0  # mm per point
DEFAULT_PROFILE = "ISO Coated v2 300% (basICColor)"
LAYERS = ["Background", "Content", "Dieline", "Guides"]
NONPRINTING = ["Guides"]
BUILTIN_COLORS = {"Black", "White", "Registration", "None", "none"}


ROOT = [Path(".")]
CROPS: list = []


class SpecError(Exception):
    pass


# ---------------------------------------------------------------- units

def _cms():
    from PIL import ImageCms
    iso = ImageCms.getOpenProfile(str(press_profile()))
    srgb = ImageCms.createProfile("sRGB")
    lab = ImageCms.createProfile("LAB")
    return (ImageCms, ImageCms.buildTransform(iso, srgb, "CMYK", "RGB", renderingIntent=1),
            ImageCms.buildTransform(srgb, lab, "RGB", "LAB"),
            ImageCms.buildTransform(srgb, iso, "RGB", "CMYK", renderingIntent=1))


def _lab(rgb, C):
    v = C[0].applyTransform(Image.new("RGB", (1, 1), tuple(rgb)), C[2]).getpixel((0, 0))
    return np.array([v[0] * 100 / 255, v[1] - 128, v[2] - 128])


def _proof(cmyk, C):
    return C[0].applyTransform(Image.new("CMYK", (1, 1), tuple(int(round(v * 2.55)) for v in cmyk)), C[1]).getpixel((0, 0))


def parse_rgb(ref):
    if isinstance(ref, str) and "," in ref:
        return [int(v) for v in ref.split(",")]
    if isinstance(ref, str):
        h = ref.lstrip("#")
        return [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    return [int(v) for v in ref]


def swatch_drift(cmyk, ref, C=None):
    """Delta-E (CIE76) between a CMYK swatch as printed (press profile) and an sRGB reference."""
    C = C or _cms()
    p = _proof(cmyk, C)
    return float(np.linalg.norm(_lab(p, C) - _lab(parse_rgb(ref), C))), list(p)


def best_cmyk(ref, C=None):
    """Closest printable CMYK (whole %) to an sRGB colour: profile conversion, then local search."""
    C = C or _cms()
    target = _lab(parse_rgb(ref), C)
    start = [round(v / 2.55) for v in C[0].applyTransform(Image.new("RGB", (1, 1), tuple(parse_rgb(ref))), C[3]).getpixel((0, 0))]
    best, bd = start, np.linalg.norm(_lab(_proof(start, C), C) - target)
    for step in (8, 4, 2, 1):
        improved = True
        while improved:
            improved = False
            for i in range(4):
                for d in (-step, step):
                    cand = list(best)
                    cand[i] = min(100, max(0, cand[i] + d))
                    if sum(cand) > 300:
                        continue
                    dd = np.linalg.norm(_lab(_proof(cand, C), C) - target)
                    if dd < bd - 1e-6:
                        best, bd, improved = cand, dd, True
    return best, float(bd), start


def mm(v, what="value"):
    if isinstance(v, (int, float)):
        return float(v)
    m = re.fullmatch(r"\s*(-?[\d.]+)\s*(mm|pt|in|cm)?\s*", str(v))
    if not m:
        raise SpecError(f"{what}: cannot parse length {v!r}")
    n, u = float(m.group(1)), m.group(2) or "mm"
    return n * {"mm": 1, "pt": PT, "in": 25.4, "cm": 10}[u]


def pt(v, what="value"):
    if isinstance(v, (int, float)):
        return float(v)  # bare numbers for type sizes are points
    return mm(v, what) / PT


# ---------------------------------------------------------------- job loading

def job_paths(arg):
    p = Path(arg).resolve()
    yml = p / "job.yaml" if p.is_dir() else p
    if not yml.exists():
        sys.exit(f"plate: no job.yaml at {yml}")
    root = yml.parent
    out = root / "out"
    (out / ".plate").mkdir(parents=True, exist_ok=True)
    return yml, root, out


def load_job(yml, root):
    """job.yaml after workspace inheritance (brand -> printer -> template -> job)."""
    try:
        j, fonts, prov = workspace.compose(yaml.safe_load(yml.read_text()), root)
    except workspace.CompositionError as ex:
        raise SpecError(str(ex))
    EXTRA_FONTS[:] = fonts
    j.setdefault("_provenance", prov)
    return j


INLINE = re.compile(r"\{([A-Za-z0-9_-]+)\|([^{}]*)\}")


def parse_spans(text, style):
    spans, pos = [], 0
    for m in INLINE.finditer(text):
        if m.start() > pos:
            spans.append({"text": text[pos:m.start()], "style": None})
        spans.append({"text": m.group(2), "style": m.group(1)})
        pos = m.end()
    if pos < len(text):
        spans.append({"text": text[pos:], "style": None})
    return spans or [{"text": "", "style": None}]


def resolve(yml, root, out):
    """job.yaml -> fully resolved, absolute spec for the Scribus builder."""
    j = load_job(yml, root)
    ROOT[0] = root
    errs = []
    trim = j["trim"]
    shape = trim.get("shape", "rect")
    if shape == "circle":
        W = H = mm(trim["diameter"])
    else:
        W, H = mm(trim["width"]), mm(trim["height"])
    bleed = mm(j.get("bleed", 3))
    safe = mm(j.get("safe", 3))
    o = j.get("output", {})
    output = {"profile": o.get("profile", DEFAULT_PROFILE), "tac": float(o.get("tac", 300)),
              "crop_marks": bool(o.get("crop_marks", True)),
              "min_text_pt": float(o.get("min_text_pt", 6)),
              "min_stroke_pt": float(o.get("min_stroke_pt", 0.25)),
              "min_ppi": float(o.get("min_ppi", 300)),
              "min_clearance": float(mm(o.get("min_clearance", 0.5))),
              "min_feature_mm": float(mm(o.get("min_feature", 0.6)))}

    swatches = [{"name": "Dieline", "cmyk": [0, 100, 0, 0], "spot": True},
                {"name": "Plate Guide", "cmyk": [0, 0, 100, 0]}]
    names = set(BUILTIN_COLORS) | {"Dieline", "Plate Guide"}
    for name, sw in (j.get("swatches") or {}).items():
        if "cmyk" not in sw:
            errs.append({"code": "E-SWATCH-NOT-CMYK", "severity": "error",
                         "message": f"Swatch '{name}' must be defined as cmyk: [c,m,y,k] (0-100) for press.",
                         "hint": "Convert with the output profile; RGB is only allowed in images."})
            continue
        swatches.append({"name": name, "cmyk": sw["cmyk"], "spot": bool(sw.get("spot"))})
        names.add(name)
        if sw.get("ref"):
            de, proof_rgb = swatch_drift(sw["cmyk"], sw["ref"])
            tol = float(sw.get("tolerance", 3))
            if de > tol:
                errs.append({"code": "W-SWATCH-DRIFT", "severity": "warning", "item": name,
                             "message": f"Swatch '{name}' prints ΔE {de:.1f} from its reference {sw['ref']} "
                                        f"(press simulation {proof_rgb}).",
                             "hint": "Run `plate match <r,g,b>` for the closest printable CMYK, or accept the "
                                     "gamut limit with tolerance: <n>."})

    aliases = j.get("swatch_aliases") or {}
    for role, target in aliases.items():
        if target in names:
            names.add(role)

    def color(c, where):
        if c is None:
            return None
        c = aliases.get(c, c)
        if c not in names:
            errs.append({"code": "E-UNKNOWN-SWATCH", "severity": "error",
                         "message": f"{where}: swatch '{c}' is not defined.", "hint": f"Known: {sorted(names)}"})
            return "Black"
        return c

    styles = []
    style_meta = {}
    for name, st in (j.get("styles") or {}).items():
        size = pt(st["size"], f"style {name}.size")
        s = {"name": name, "font": st["font"], "size_pt": size,
             "leading_pt": pt(st.get("leading", size * 1.2)),
             "color": color(st.get("color", "Black"), f"style {name}"),
             "align": st.get("align", "left"),
             "tracking": st.get("tracking", 0),
             "space_before_pt": pt(st.get("space_before", 0)),
             "space_after_pt": pt(st.get("space_after", 0))}
        styles.append(s)
        style_meta[name] = s
        if size < output["min_text_pt"]:
            errs.append({"code": "E-TEXT-TOO-SMALL", "severity": "error",
                         "message": f"Style '{name}' is {size:.1f}pt; minimum is {output['min_text_pt']}pt."})
        sw = next((x for x in swatches if x["name"] == s["color"]), None)
        if sw and size < 12 and sw["cmyk"][3] >= 90 and sum(sw["cmyk"][:3]) > 0:
            errs.append({"code": "W-RICH-BLACK-TEXT", "severity": "warning",
                         "message": f"Style '{name}' uses rich black '{s['color']}' at {size:.1f}pt; registration will blur it.",
                         "hint": "Use 100K (Black) for small text."})

    items = []
    ids = set()

    def place(e, eid):
        w = mm(e["w"], f"{eid}.w") if "w" in e else None
        h = mm(e["h"], f"{eid}.h") if "h" in e and e["h"] != "auto" else None
        if e.get("type") == "text" and e.get("h", "auto") == "auto":
            h = 1.0  # grown to fit by the builder
        if e.get("type") == "vector" and h is None and w is not None:
            h = w  # provisional; the builder scales to w and reports the real frame
        if e.get("size"):
            w = h = mm(e["size"])
        if e.get("type") == "image" and h is None and w is not None:
            with Image.open((ROOT[0] / e["src"]).resolve()) as im:
                iw, ih = ImageOps.exif_transpose(im).size
            h = w * ih / iw
        if e.get("bleed"):  # full-bleed background: trim box grown by bleed
            return -bleed, -bleed, W + 2 * bleed, H + 2 * bleed
        if w is None or h is None:
            raise SpecError(f"{eid}: needs w and h (or size)")
        if "cx" in e:
            x = mm(e["cx"]) - w / 2
        elif e.get("x") == "center":
            x = (W - w) / 2
        else:
            x = mm(e.get("x", 0))
        if "cy" in e:
            y = mm(e["cy"]) - h / 2
        elif e.get("y") == "center":
            y = (H - h) / 2
        else:
            y = mm(e.get("y", 0))
        return x, y, w, h

    def stroke(e, eid):
        s = e.get("stroke")
        if not s:
            return None
        if isinstance(s, str):
            s = {"color": s}
        r = {"color": color(s.get("color", "Black"), eid), "width_pt": pt(s.get("width", 0.5)),
             "dash": bool(s.get("dash")), "cap": s.get("cap", "butt"), "join": s.get("join", "miter")}
        if r["width_pt"] < output["min_stroke_pt"]:
            errs.append({"code": "W-HAIRLINE", "severity": "warning", "item": eid,
                         "message": f"Stroke {r['width_pt']:.2f}pt is below {output['min_stroke_pt']}pt and may not print."})
        return r

    images_meta = {}
    for e in j.get("elements") or []:
        eid = e.get("id")
        if not eid or eid in ids:
            raise SpecError(f"every element needs a unique id (got {eid!r})")
        ids.add(eid)
        t = e["type"]
        layer = e.get("layer", "Background" if e.get("bleed") else "Content")
        if layer not in LAYERS:
            raise SpecError(f"{eid}: layer must be one of {LAYERS}")
        base = {"id": eid, "type": t, "layer": layer, "allow_overlap": list(e.get("allow_overlap", [])),
                "importance": e.get("importance"), "ref_box": [mm(v) for v in e["ref_box"]] if e.get("ref_box") else None,
                "thin_ok": bool(e.get("thin_ok")) or t in ("upca", "ean13", "qr") or bool(e.get("finished_art"))
                or (t == "vector" and str(e.get("src", "")).lower().endswith((".ai", ".pdf", ".eps")))}
        # ^ fine detail that isn't ours to fix: codes, brand logos, placed .ai/.pdf/.eps artwork

        if t in ("line", "polyline", "check"):
            if t == "check":  # tick mark inside a w x h box
                x, y, w, h = place(e, eid)
                pts = [x, y + h * 0.55, x + w * 0.38, y + h * 0.92, x + w, y + h * 0.08]
                t = "polyline"
                st = stroke({"stroke": {"cap": "round", "join": "round", **(e.get("stroke") or {})}}, eid)
            else:
                raw = e["points"]
                pts = [mm(v) for v in raw]
                st = stroke(e, eid) or {"color": "Black", "width_pt": 0.5, "dash": False, "cap": "butt", "join": "miter"}
            xs, ys = pts[0::2], pts[1::2]
            items.append({**base, "type": t, "points": pts, "stroke": st,
                          "x": min(xs), "y": min(ys), "w": max(xs) - min(xs), "h": max(ys) - min(ys)})
            continue

        if t == "path":
            items.append(path_item(e, eid, base, color, stroke, out))
            continue
        if t in ("upca", "ean13", "qr"):
            if t == "qr":
                svg, w, h, n, mod = codes.qr_svg(str(e["data"]), mm(e.get("size", 15)), e.get("ecc", "M"),
                                                   backing=bool(e.get("backing", True)))
                value = str(e["data"])
                if mod < 0.33:
                    errs.append({"code": "W-QR-MODULE-SMALL", "severity": "warning", "item": eid,
                                 "message": f"QR module is {mod:.2f}mm (< 0.33mm); may not scan reliably.",
                                 "hint": "Increase size or shorten the data."})
            else:
                value, problem = codes.validate(e["value"], t)
                if problem:
                    raise SpecError(f"{eid}: {problem}")
                mag = float(e.get("magnification", 0.8))
                if mag < 0.8:
                    errs.append({"code": "E-BARCODE-TOO-SMALL", "severity": "error", "item": eid,
                                 "message": f"{t.upper()} at {mag:.0%} is below the 80% GS1 minimum."})
                svg, w, h = codes.upc_svg(value, mag, mm(e.get("bwr", 0)), t)
            f = codes.write(out / ".plate" / f"code_{eid}.svg", svg)
            x, y, _, _ = place({**e, "w": w, "h": h}, eid)
            items.append({**base, "type": "vector", "file": f, "native": True, "x": x, "y": y, "w": w, "h": h,
                          "colors": {"#000000": "Black", "#ffffff": "White"},
                          "code": {"kind": t, "value": value}})
            continue
        if t == "placeholder" and e.get("kind") == "upca":
            # GS1 UPC-A nominal symbol incl. quiet zones and digits: 37.29 x 25.91 mm
            mag = float(e.get("magnification", 0.8))
            e = {**e, "w": 37.29 * mag, "h": 25.91 * mag}
            if mag < 0.8:
                errs.append({"code": "E-BARCODE-TOO-SMALL", "severity": "error", "item": eid,
                             "message": f"UPC-A at {mag:.0%} is below the 80% GS1 minimum."})
        x, y, w, h = place(e, eid)
        it = {**base, "x": x, "y": y, "w": w, "h": h}

        if t in ("rect", "ellipse"):
            it["fill"] = color(e.get("fill"), eid)
            it["stroke"] = stroke(e, eid)
            if e.get("radius"):
                it["radius_pt"] = pt(mm(e["radius"]) / PT)
            if "opacity" in e:
                it["opacity"] = e["opacity"]
        elif t == "text":
            style = e.get("style")
            content = e.get("text", "")
            paras = content if isinstance(content, list) else str(content).rstrip("\n").split("\n")
            ps = []
            for p in paras:
                if isinstance(p, dict):
                    pst, ptxt = p.get("style", style), p["text"]
                else:
                    pst, ptxt = style, p
                if pst not in style_meta:
                    raise SpecError(f"{eid}: unknown style {pst!r}")
                spans = parse_spans(str(ptxt), pst)
                for s in spans:
                    if s["style"] and s["style"] not in style_meta:
                        raise SpecError(f"{eid}: unknown inline style {s['style']!r}")
                ps.append({"style": pst, "spans": spans})
            it.update(paragraphs=ps, valign=e.get("valign", "top"), fill=color(e.get("fill"), eid),
                      auto_h=e.get("h", "auto") == "auto")
        elif t == "image":
            it["file"], images_meta[eid] = prep_image(e, root, out, w, h, eid)
            if images_meta[eid]["ppi"] < output["min_ppi"]:
                sev = "error" if images_meta[eid]["ppi"] < output["min_ppi"] / 2 else "warning"
                errs.append({"code": "E-IMAGE-LOW-PPI" if sev == "error" else "W-IMAGE-LOW-PPI",
                             "severity": sev, "item": eid,
                             "message": f"Effective resolution {images_meta[eid]['ppi']:.0f} ppi (< {output['min_ppi']:.0f}).",
                             "hint": "Supply a larger original, or reduce the frame size / zoom."})
            if e.get("stroke"):
                ring = {"id": eid + "__stroke", "type": "ellipse" if e.get("shape") == "ellipse" else "rect",
                        "layer": layer, "x": x, "y": y, "w": w, "h": h, "fill": None, "stroke": stroke(e, eid)}
                items.append(it)
                items.append(ring)
                continue
        elif t == "vector":
            src = (root / e["src"]).resolve()
            if not src.exists():
                raise SpecError(f"{eid}: missing file {src}")
            if src.suffix.lower() in (".ai", ".pdf"):
                # Illustrator/PDF: convert the chosen artboard (page, 1-based) to SVG.
                page = int(e.get("page", 1))
                svg = out / ".plate" / f"vec_{eid}.svg"
                r = subprocess.run(["pdftocairo", "-svg", "-f", str(page), "-l", str(page), str(src), str(svg)],
                                   capture_output=True, text=True)
                if r.returncode or not svg.exists():
                    raise SpecError(f"{eid}: could not convert {src.name} page {page}: {r.stderr.strip()}")
                if "<image" in svg.read_text():
                    errs.append({"code": "W-VECTOR-HAS-RASTER", "severity": "warning", "item": eid,
                                 "message": f"{src.name} page {page} contains embedded raster images."})
                src = svg
            elif src.suffix.lower() != ".svg":
                raise SpecError(f"{eid}: vector src must be .svg, .ai or .pdf (got {src.suffix})")
            else:
                over = svg_overflow(src)
                if over:
                    errs.append({"code": "W-SVG-OUTSIDE-VIEWBOX", "severity": "warning", "item": eid,
                                 "message": f"{src.name}: drawing reaches {over} px outside its viewBox. Scribus places "
                                            f"SVG by what is drawn, not by the viewBox, so this artwork lands scaled "
                                            f"and shifted.",
                                 "hint": "Widen the viewBox (and the element's w) to contain everything drawn, or "
                                         "trim the drawing."})
            it["file"] = str(src)
            cmap = {k.lower(): color(v, eid) for k, v in (e.get("colors") or {}).items()}
            it["colors"] = {"#000000": "Black", "#ffffff": "White", **cmap}
        elif t == "placeholder":
            # Dashed box + label, on Content, flagged by preflight as not final.
            kind = e.get("kind", "generic")
            items.append({**base, "id": eid, "type": "rect", "x": x, "y": y, "w": w, "h": h, "fill": None,
                          "stroke": {"color": "Black", "width_pt": 0.5, "dash": True, "cap": "butt", "join": "miter"}})
            label = e.get("label", eid.upper())
            items.append({**base, "id": eid + "__label", "type": "text", "x": x, "y": y, "w": w, "h": h,
                          "paragraphs": [{"style": "__placeholder", "spans": [{"text": label, "style": None}]}],
                          "valign": "middle", "fill": None})
            errs.append({"code": "E-PLACEHOLDER", "severity": "error", "item": eid,
                         "message": f"Placeholder '{label}' ({kind}, {w:.1f}x{h:.1f}mm) must be replaced before press."})
            continue
        else:
            raise SpecError(f"{eid}: unknown type {t!r}")
        items.append(it)

    styles.append({"name": "__placeholder", "font": j.get("placeholder_font", "Avenir Next Demi Bold"),
                   "size_pt": 7, "leading_pt": 8.5, "color": "Black", "align": "center", "tracking": 0,
                   "space_before_pt": 0, "space_after_pt": 0})

    # Dieline + safe-zone guides are generated from the trim, never hand-drawn.
    dl = {"color": "Dieline", "width_pt": 0.5, "dash": False, "cap": "butt", "join": "miter"}
    gd = {"color": "Plate Guide", "width_pt": 0.5, "dash": True, "cap": "butt", "join": "miter"}
    kind = "ellipse" if shape == "circle" else "rect"
    rad = {"radius_pt": mm(trim["radius"]) / PT} if trim.get("radius") else {}
    items.append({"id": "__dieline", "type": kind, "layer": "Dieline", "x": 0, "y": 0, "w": W, "h": H,
                  "fill": None, "stroke": dl, **rad})
    items.append({"id": "__safe", "type": kind, "layer": "Guides", "x": safe, "y": safe,
                  "w": W - 2 * safe, "h": H - 2 * safe, "fill": None, "stroke": gd})

    errs += CROPS
    resolved = {
        "job": j["job"], "title": j.get("title", j["job"]), "author": j.get("author", ""),
        "description": j.get("notes", ""), "page_mm": [W, H], "bleed_mm": bleed, "safe_mm": safe,
        "shape": shape, "trim_radius_mm": mm(trim.get("radius", 0)),
        "output": output, "swatches": swatches, "styles": styles, "items": items,
        "layers": LAYERS, "nonprinting_layers": NONPRINTING, "out": str(out),
        "images": images_meta,
        "reference": _reference_spec(j, root),
        "accepted": _accepted_spec(j),
    }
    return resolved, errs


PATH_FILL, PATH_STROKE = "#204060", "#604020"   # placeholder colours, remapped to swatches on import


def path_item(e, eid, base, color, stroke, out):
    """Arbitrary shape from SVG path data in page millimetres (trim origin).

    Optional `x`/`y` translate and `scale` (uniform, around the path's own origin) make a path reusable.
    Arcs are converted to cubic Béziers before import. The frame is the path's bounding box, so
    preflight measures this shape's own ink.
    """
    from svgelements import Matrix, Path as SPath
    try:
        p = SPath(str(e["d"]))
    except Exception as ex:  # noqa: BLE001
        raise SpecError(f"{eid}: cannot parse path d: {ex}")
    s = float(e.get("scale", 1))
    p *= Matrix(f"translate({mm(e.get('x', 0))},{mm(e.get('y', 0))}) scale({s})")
    p = p.reify()
    p.approximate_arcs_with_cubics()
    bb = p.bbox()
    if bb is None:
        raise SpecError(f"{eid}: path is empty")
    fill = color(e.get("fill"), eid)
    st = stroke(e, eid)
    sw = st["width_pt"] * PT if st else 0.0
    pad = sw * 2 + 0.01
    x0, y0, x1, y1 = bb[0] - pad, bb[1] - pad, bb[2] + pad, bb[3] + pad
    w, h = x1 - x0, y1 - y0
    attrs = [f'fill="{PATH_FILL if fill and fill != "None" else "none"}"',
             f'fill-rule="{e.get("fill_rule", "nonzero")}"']
    cmap = {}
    if fill and fill != "None":
        cmap[PATH_FILL] = fill
    if st and st["color"] not in (None, "None"):
        attrs += [f'stroke="{PATH_STROKE}"', f'stroke-width="{sw:.4f}"',
                  f'stroke-linecap="{st["cap"]}"', f'stroke-linejoin="{st["join"]}"']
        cmap[PATH_STROKE] = st["color"]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.4f}mm" height="{h:.4f}mm" '
           f'viewBox="{x0:.4f} {y0:.4f} {w:.4f} {h:.4f}">\n'
           # Invisible frame: Scribus positions an imported SVG by its drawn geometry and ignores the
           # viewBox, so without this a stroked path lands 2 x stroke width up and left of its data.
           f'<rect x="{x0:.4f}" y="{y0:.4f}" width="{w:.4f}" height="{h:.4f}" fill="none"/>\n'
           f'<path d="{p.d()}" {" ".join(attrs)}/>\n</svg>\n')
    f = out / ".plate" / f"path_{eid}.svg"
    f.write_text(svg)
    return {**base, "type": "vector", "file": str(f), "native": True, "x": x0, "y": y0, "w": w, "h": h,
            "colors": {"#000000": "Black", "#ffffff": "White", **cmap}}


def _accepted_spec(j):
    """`accepted: [{code: W-SLIVER, box: [x,y,w,h], reason: "..."}]`: findings a person has looked at
    and decided are intended. A reason is required; errors (E-*) can't be accepted."""
    out = []
    for n, a in enumerate(j.get("accepted") or []):
        if not isinstance(a, dict) or not a.get("code") or not str(a.get("reason", "")).strip():
            raise SpecError(f"accepted[{n}]: needs code and a reason")
        if str(a["code"]).startswith("E-"):
            raise SpecError(f"accepted[{n}]: errors can't be accepted ({a['code']}); fix them")
        box = a.get("box")
        if box is not None and len(box) != 4:
            raise SpecError(f"accepted[{n}]: box must be [x, y, w, h] in mm")
        out.append({"code": a["code"], "box": [mm(v) for v in box] if box else None, "reason": str(a["reason"]).strip(),
                    "item": a.get("item")})
    return out


def apply_accepted(diags, accepted):
    """Turn matching warnings into I-ACCEPTED (reason kept), so they stay visible but don't block."""
    def inside(b, a):   # finding box b within accepted box a (with 1 mm grace)
        return (b[0] >= a[0] - 1 and b[1] >= a[1] - 1 and b[0] + b[2] <= a[0] + a[2] + 1
                and b[1] + b[3] <= a[1] + a[3] + 1)
    for d in diags:
        if d["severity"] != "warning":
            continue
        for a in accepted:
            if a["code"] != d["code"]:
                continue
            if a["item"] and a["item"] != d.get("item"):
                continue
            if a["box"] and not (d.get("box_mm") and inside(d["box_mm"], a["box"])):
                continue
            d["accepted_from"] = d["code"]
            d["code"], d["severity"] = "I-ACCEPTED", "info"
            d["message"] = f'{d["message"]} Accepted: {a["reason"]}'
            break
    return diags


def _reference_spec(j, root):
    """`reference: { src: ref.png, min_match: 0.85, min_region: 0.75 }` (or a path). Reference only: never placed."""
    r = j.get("reference")
    if not r:
        return None
    r = {"src": r} if isinstance(r, str) else dict(r)
    src = (root / r["src"]).resolve()
    if not src.exists():
        raise SpecError(f"reference: missing {src}")
    from .look import job_palette
    pal = ([(n, tuple(parse_rgb(h))) for n, h in r["palette"].items()] if r.get("palette")
           else job_palette(j.get("swatches") or {}))
    regions = {}
    for name, reg in (r.get("regions") or {}).items():
        reg = {"box": reg} if isinstance(reg, list) else dict(reg)
        if len(reg.get("box", [])) != 4:
            raise SpecError(f"reference.regions.{name}: box must be [x, y, w, h] in mm")
        regions[name] = {"box": [mm(v) for v in reg["box"]], "min": float(reg.get("min", 0.9)),
                         "min_edges": float(reg.get("min_edges", 0.8))}
    return {"src": str(src), "palette": pal, "regions": regions, "min_match": float(r.get("min_match", 0.85)),
            "min_region": float(r.get("min_region", 0.75)), "slack_mm": float(r.get("slack_mm", 3)),
            "tolerance": float(r.get("tolerance", 12)), "cell_mm": float(r.get("cell_mm", 30)),
            "min_cell_edges": float(r.get("min_cell_edges", 0.5)), "max_cells": int(r.get("max_cells", 12)),
            "margin": float(mm(r.get("margin", 0)))}


def reference_score(proof_png, ref_path, page_mm, out, tolerance=12.0, grid=(6, 8), slack_mm=3.0):
    """How closely the build matches a reference image, region by region.

    Both images are reduced to ~300 px on the long side and blurred, so paper texture, print grain and
    anti-aliasing don't count; then compared in CIELAB. `match` = share of pixels within `tolerance`
    ΔE of the reference *somewhere within `slack_mm`*, so a shape a few millimetres off its reference
    position isn't punished along every edge. `regions` lists the worst grid cells in trim millimetres. A heatmap is written to
    out/compare-heat.png (red = different)."""
    from PIL import ImageCms, ImageFilter
    a = Image.open(proof_png).convert("RGB")
    b = Image.open(ref_path).convert("RGB")
    long_side = 300
    sz = (long_side, round(long_side * a.height / a.width)) if a.width >= a.height else \
         (round(long_side * a.width / a.height), long_side)
    a = a.resize(sz, Image.LANCZOS).filter(ImageFilter.GaussianBlur(1.2))
    b = b.resize(sz, Image.LANCZOS).filter(ImageFilter.GaussianBlur(1.2))
    srgb, lab = ImageCms.createProfile("sRGB"), ImageCms.createProfile("LAB")
    t = ImageCms.buildTransform(srgb, lab, "RGB", "LAB")

    def L(im):
        v = np.asarray(ImageCms.applyTransform(im, t))
        from .look import lab_array
        return lab_array(v)
    la, lb = L(a), L(b)
    r = max(0, round(slack_mm * sz[0] / page_mm[0]))
    pad = np.pad(lb, ((r, r), (r, r), (0, 0)), mode="edge")
    de = np.full(la.shape[:2], np.inf)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            shifted = pad[r + dy:r + dy + la.shape[0], r + dx:r + dx + la.shape[1]]
            de = np.minimum(de, np.linalg.norm(la - shifted, axis=-1))
    ok = de < tolerance
    W, H = page_mm
    gx, gy = grid
    cells = []
    for j in range(gy):
        for i in range(gx):
            ys, ye = j * sz[1] // gy, (j + 1) * sz[1] // gy
            xs, xe = i * sz[0] // gx, (i + 1) * sz[0] // gx
            cells.append({"cell": f"{'ABCDEFGHIJ'[i]}{j + 1}",
                          "region_mm": [round(W * i / gx, 1), round(H * j / gy, 1), round(W / gx, 1), round(H / gy, 1)],
                          "match": round(float(ok[ys:ye, xs:xe].mean()), 3)})
    cells.sort(key=lambda c: c["match"])
    heat = np.asarray(a.convert("L").convert("RGB")).astype(float) * 0.55 + 115
    k = np.clip((de - tolerance / 2) / tolerance, 0, 1)[..., None]
    heat = heat * (1 - 0.85 * k) + np.array([236, 0, 140]) * 0.85 * k
    hm = Image.fromarray(heat.astype("uint8")).resize((sz[0] * 3, sz[1] * 3), Image.NEAREST)
    d = ImageDraw.Draw(hm)
    for i in range(1, gx):
        d.line([(i * hm.width / gx, 0), (i * hm.width / gx, hm.height)], fill=(0, 120, 255))
    for j in range(1, gy):
        d.line([(0, j * hm.height / gy), (hm.width, j * hm.height / gy)], fill=(0, 120, 255))
    for c in cells:
        i, jj = "ABCDEFGHIJ".index(c["cell"][0]), int(c["cell"][1:]) - 1
        d.text((i * hm.width / gx + 4, jj * hm.height / gy + 3), f'{c["cell"]} {c["match"]:.0%}', fill=(0, 60, 200))
    hm.save(out / "compare-heat.png")
    return {"match": round(float(ok.mean()), 3), "worst": cells[:5], "heatmap": str(out / "compare-heat.png")}


def prep_image(e, root, out, w, h, eid):
    """Crop (cover) to the frame aspect at native resolution; optional ellipse mask."""
    src = (root / e["src"]).resolve()
    if not src.exists():
        raise SpecError(f"{eid}: missing image {src}")
    im = ImageOps.exif_transpose(Image.open(src))
    fit = e.get("fit", "cover")
    fx, fy = e.get("focus", [0.5, 0.5])
    zoom = float(e.get("zoom", 1.0))
    iw, ih = im.size
    aspect = w / h
    if fit == "cover":
        cw = min(iw, ih * aspect) / zoom
        ch = cw / aspect
        cx = min(max(fx * iw, cw / 2), iw - cw / 2)
        cy = min(max(fy * ih, ch / 2), ih - ch / 2)
        box = tuple(int(round(v)) for v in (cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2))
        im = im.crop(box)
        lost = 1 - (cw * ch) / (iw * ih)
        if lost > 0.02:
            CROPS.append({"code": "I-IMAGE-CROPPED", "severity": "info", "item": eid,
                          "message": f"fit: cover crops {lost:.0%} of the source (kept {box} of {iw}x{ih}px).",
                          "hint": "Omit h to use the image's natural aspect, or set fit: contain / focus / zoom."})
    ppi = im.size[0] / (w / 25.4) if fit == "cover" else min(iw / (w / 25.4), ih / (h / 25.4))
    mode = "RGBA" if e.get("shape") == "ellipse" else ("CMYK" if im.mode == "CMYK" else "RGB")
    if e.get("shape") == "ellipse":
        im = im.convert("RGBA")
        ss = 4
        mask = Image.new("L", (im.size[0] * ss, im.size[1] * ss), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, mask.size[0] - 1, mask.size[1] - 1], fill=255)
        im.putalpha(mask.resize(im.size, Image.LANCZOS))
    elif im.mode not in ("RGB", "CMYK"):
        im = im.convert("RGB")
    dst = out / ".plate" / f"img_{eid}.{'tif' if mode == 'CMYK' else 'png'}"
    im.save(dst)
    return str(dst), {"src": str(src), "px": list(im.size), "ppi": ppi, "mode": im.mode,
                      "frame_mm": [w, h]}


# ---------------------------------------------------------------- scribus run

def font_dirs(start):
    """Every `fonts/` dir from the job dir up to the filesystem root (project-local fonts)."""
    dirs, p = list(EXTRA_FONTS), Path(start).resolve()
    for d in [p, *p.parents]:
        if (d / "fonts").is_dir() and str(d / "fonts") not in dirs:
            dirs.append(str(d / "fonts"))
    return dirs


def scribus_cmd(script, arg, workdir, start):
    """Scribus headless with a private prefs dir that adds project font folders."""
    prefs = Path(workdir) / "prefs"
    prefs.mkdir(parents=True, exist_ok=True)
    rows = "".join(f"<row><col>{d}</col></row>" for d in font_dirs(start))
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<preferences><level name="application">'
           f'<context name="Fonts"><table name="ExtraFontDirs">{rows}</table></context>'
           '</level></preferences>\n')
    for name in ("prefs150.xml", "prefs160.xml", "prefs172.xml"):
        (prefs / name).write_text(xml)
    return [SCRIBUS, "-g", "-ns", "-pr", str(prefs), "-py", str(HERE / script), str(arg)]


def run_scribus(resolved, out):
    rp = out / ".plate" / "resolved.json"
    rp.write_text(json.dumps(resolved, indent=1))
    bj = out / ".plate" / "build.json"
    if bj.exists():
        bj.unlink()
    r = subprocess.run(scribus_cmd("scribus_builder.py", rp, out / ".plate", out.parent),
                       capture_output=True, text=True, timeout=300)
    if not bj.exists():
        sys.exit(f"plate: Scribus produced no build report.\n{r.stderr[-2000:]}")
    return json.loads(bj.read_text())


# ---------------------------------------------------------------- raster helpers

def pdf_boxes(pdf):
    info = subprocess.run(["pdfinfo", "-box", str(pdf)], capture_output=True, text=True).stdout
    boxes = {}
    for line in info.splitlines():
        m = re.match(r"(\w+Box):\s+([\d.\s-]+)", line)
        if m:
            boxes[m.group(1)] = [float(v) for v in m.group(2).split()]
    return boxes


def raster_cmyk(pdf, dpi):
    """Ghostscript CMYK raster -> (H,W,4) uint8, plus trim origin in pixels."""
    tmp = Path(str(pdf) + f".{dpi}.pam")
    prof = Path(SCRIBUS).parents[1] / "share/scribus/profiles/ISOcoated_v2_300_bas.icc"
    subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pamcmyk32",
                    f"-sOutputICCProfile={prof}", f"-r{dpi}", "-dUseTrimBox=false", f"-sOutputFile={tmp}", str(pdf)], check=True)
    data = tmp.read_bytes()
    hdr_end = data.index(b"ENDHDR\n") + 7
    hdr = data[:hdr_end].decode()
    Wp = int(re.search(r"WIDTH (\d+)", hdr).group(1))
    Hp = int(re.search(r"HEIGHT (\d+)", hdr).group(1))
    arr = np.frombuffer(data[hdr_end:hdr_end + Wp * Hp * 4], dtype=np.uint8).reshape(Hp, Wp, 4)
    tmp.unlink()
    b = pdf_boxes(pdf)
    mb, tb = b["MediaBox"], b["TrimBox"]
    ox = (tb[0] - mb[0]) / 72 * dpi
    oy = (mb[3] - tb[3]) / 72 * dpi
    return arr, ox, oy


def press_profile():
    """ICC used for soft proofs and colour matching. PLATE_PROFILE_ICC overrides."""
    cands = [os.environ.get("PLATE_PROFILE_ICC"),
             Path(SCRIBUS).resolve().parents[1] / "share/scribus/profiles/ISOcoated_v2_300_bas.icc",
             "/usr/share/scribus/profiles/ISOcoated_v2_300_bas.icc",
             "/usr/local/share/scribus/profiles/ISOcoated_v2_300_bas.icc"]
    for c in cands:
        if c and Path(c).is_file():
            return Path(c)
    return Path(cands[1])


def render_png(pdf, png, dpi, zoom=None, trim_only=False):
    """Colour-managed soft proof: CMYK is rendered through the press profile to sRGB
    (Ghostscript), like Affinity/Acrobat's proof view. pdftoppm's naive CMYK->RGB is
    far too saturated (Delta-E 40-70 on brand colours) and must not be used for proofs."""
    full = Path(str(png) + ".full.png")
    subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", f"-r{dpi}",
                    "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4",
                    f"-sDefaultCMYKProfile={press_profile()}", "-dRenderIntent=1",
                    f"-sOutputFile={full}", str(pdf)], check=True)
    im = Image.open(full)
    if zoom or trim_only:
        b = pdf_boxes(pdf)
        mb, tb = b["MediaBox"], b["TrimBox"]
        ox, oy = (tb[0] - mb[0]) / 72 * dpi, (mb[3] - tb[3]) / 72 * dpi
        if zoom:
            zx, zy, zw, zh = zoom
        else:
            zx, zy, zw, zh = 0, 0, (tb[2] - tb[0]) * PT, (tb[3] - tb[1]) * PT
        px = dpi / 25.4
        im = im.crop((int(ox + zx * px), int(oy + zy * px), int(ox + (zx + zw) * px), int(oy + (zy + zh) * px)))
    im.save(png)
    full.unlink()
    return png


# ---------------------------------------------------------------- preflight

def inside_shape(xs, ys, R, inset):
    """Boolean mask: point (mm, trim coords) inside trim shape inset by `inset` mm."""
    W, H = R["page_mm"]
    if R["shape"] == "circle":
        r = W / 2 - inset
        return (xs - W / 2) ** 2 + (ys - H / 2) ** 2 <= r * r
    return (xs >= inset) & (xs <= W - inset) & (ys >= inset) & (ys <= H - inset)


def dilate(m, r):
    """Binary dilation by a (2r+1)^2 square, numpy only."""
    H, W = m.shape
    p = np.pad(m, r)
    o = np.zeros_like(m)
    for dy in range(2 * r + 1):
        for dx in range(2 * r + 1):
            o |= p[dy:dy + H, dx:dx + W]
    return o


def probe_masks(build, out, dpi):
    """Merge probe PDFs, rasterise in one Ghostscript pass, return {item_id: bool mask}."""
    ids = build.get("probes", [])
    pdir = out / ".plate" / "probe"
    pdfs = [str(pdir / f"{n:03d}.pdf") for n in range(len(ids))]
    if not pdfs:
        return {}, 0, 0
    merged = pdir / "all.pdf"
    subprocess.run(["qpdf", "--empty", "--pages", *pdfs, "--", str(merged)], check=True)
    for f in pdir.glob("*.pam"):
        f.unlink()
    subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pamcmyk32", f"-r{dpi}",
                    f"-sOutputFile={pdir}/p%03d.pam", str(merged)], check=True)
    b = pdf_boxes(pdfs[0])
    mb, tb = b["MediaBox"], b["TrimBox"]
    ox, oy = (tb[0] - mb[0]) / 72 * dpi, (mb[3] - tb[3]) / 72 * dpi
    masks = {}
    for n, iid in enumerate(ids):
        data = (pdir / f"p{n + 1:03d}.pam").read_bytes()
        e = data.index(b"ENDHDR\n") + 7
        hdr = data[:e].decode()
        Wp = int(re.search(r"WIDTH (\d+)", hdr).group(1))
        Hp = int(re.search(r"HEIGHT (\d+)", hdr).group(1))
        arr = np.frombuffer(data[e:e + Wp * Hp * 4], dtype=np.uint8).reshape(Hp, Wp, 4)
        masks[iid] = arr.astype(np.uint16).sum(axis=2) > 0.06 * 255
    return masks, ox, oy


def preflight(R, build, out):
    diags = []
    W, H = R["page_mm"]
    dpi = 150
    px = dpi / 25.4
    tol = 0.25  # mm of anti-aliasing tolerance
    ink_thr = 0.06 * 255 * 4  # ~6% total coverage counts as ink

    # --- per-item ink masks from probe PDFs (one Content item per page)
    masks, ox, oy = probe_masks(build, out, dpi)
    if not masks:
        return diags
    Hp, Wp = next(iter(masks.values())).shape
    yy, xx = np.mgrid[0:Hp, 0:Wp]
    xs, ys = (xx - ox) / px, (yy - oy) / px
    outside_safe = ~inside_shape(xs, ys, R, R["safe_mm"] - tol)
    if R["shape"] == "circle":
        depth_map = np.sqrt((xs - W / 2) ** 2 + (ys - H / 2) ** 2) - (W / 2 - R["safe_mm"])
    else:
        depth_map = np.maximum.reduce([R["safe_mm"] - xs, xs - (W - R["safe_mm"]),
                                       R["safe_mm"] - ys, ys - (H - R["safe_mm"])])
    recs = {r["id"]: r for r in build["items"]}
    for iid, m in masks.items():
        if not m.any():
            continue
        rows, cols = np.where(m.any(axis=1))[0], np.where(m.any(axis=0))[0]
        x0, y0 = (cols[0] - ox) / px, (rows[0] - oy) / px
        x1, y1 = (cols[-1] + 1 - ox) / px, (rows[-1] + 1 - oy) / px
        recs[iid]["ink"] = [round(x0, 2), round(y0, 2), round(x1 - x0, 2), round(y1 - y0, 2)]
        bad = m & outside_safe
        if bad.any():
            d = np.where(bad, depth_map, -1e9)
            k = np.unravel_index(int(np.argmax(d)), d.shape)
            mx, my = float(xs[k]), float(ys[k])
            diags.append({"code": "E-SAFE-ZONE", "severity": "error", "item": iid,
                          "message": f"Ink {d[k]:.2f}mm past the safe zone near ({mx:.1f}, {my:.1f})mm.",
                          "hint": "Move/shrink the item toward the centre, or reduce its width.",
                          "at_mm": [round(mx, 2), round(my, 2)], "depth_mm": round(float(d[k]), 2)})

    # --- collisions / clearance: text ink must keep min_clearance from any other ink
    kinds = {i["id"]: i["type"] for i in R["items"]}
    allow = {(i["id"], b) for i in R["items"] for b in i.get("allow_overlap", [])}
    clear = R["output"]["min_clearance"]
    r_px = max(1, int(round(clear * px)))
    ids = [k for k in masks if masks[k].any()]
    grown = {k: dilate(masks[k], r_px) for k in ids if kinds.get(k) == "text"}
    seen = set()
    for a in grown:
        for b in ids:
            if b == a or (b, a) in seen or (a, b) in allow or (b, a) in allow:
                continue
            seen.add((a, b))
            hit = grown[a] & masks[b]
            if int(hit.sum()) <= 2:
                continue
            overlap = int((masks[a] & masks[b]).sum())
            r_, c_ = np.where(hit)
            where = f"({(c_.mean() - ox) / px:.1f}, {(r_.mean() - oy) / px:.1f})mm"
            what = (f"overlaps '{b}'" if overlap > 2 else f"is closer than {clear}mm to '{b}'")
            diags.append({"code": "E-COLLISION", "severity": "error", "item": a, "other": b,
                          "message": f"Ink of '{a}' {what} around {where}.",
                          "hint": "Check line wraps (`plate tree` → lines), move or resize; "
                                  "add allow_overlap: [other] to the element if intentional."})

    # --- art raster: TAC + bleed continuity
    arr, ox, oy = raster_cmyk(out / ".plate" / "art.pdf", 100)
    px100 = 100 / 25.4
    tac = arr.astype(np.uint16).sum(axis=2) / 2.55
    peak = float(tac.max())
    if peak > R["output"]["tac"] + 2:
        yy_, xx_ = np.unravel_index(int(np.argmax(tac)), tac.shape)
        diags.append({"code": "E-TAC", "severity": "error",
                      "message": f"Total ink {peak:.0f}% exceeds {R['output']['tac']:.0f}% near "
                                 f"({(xx_ - ox) / px100:.1f}, {(yy_ - oy) / px100:.1f})mm.",
                      "hint": "Reduce rich blacks / dark image areas or convert images with the press profile."})
    sampler = arr.astype(np.uint16).sum(axis=2)
    missing = []
    b = R["bleed_mm"]
    if R["shape"] == "circle":
        for a in np.linspace(0, 2 * math.pi, 360, endpoint=False):
            def at(r):
                x = W / 2 + r * math.cos(a)
                y = H / 2 + r * math.sin(a)
                return sampler[int(oy + y * px100), int(ox + x * px100)]
            if at(W / 2 - 0.4) > ink_thr and at(W / 2 + b - 0.4) <= ink_thr:
                # Skip where an art edge itself crosses the trim (inked on one side only).
                d = 1.5 / (W / 2)
                def at_a(r, aa):
                    return sampler[int(oy + (H / 2 + r * math.sin(aa)) * px100),
                                   int(ox + (W / 2 + r * math.cos(aa)) * px100)]
                if at_a(W / 2 - 0.4, a - d) > ink_thr and at_a(W / 2 - 0.4, a + d) > ink_thr:
                    missing.append(round(math.degrees(a)))
    if missing and len(missing) <= 2:
        diags.append({"code": "W-SHALLOW-TRIM-CROSSING", "severity": "warning",
                      "message": f"An art edge meets the trim at a shallow angle near {missing} deg; "
                                 "trim tolerance may show a sliver.",
                      "hint": "Let the edge cross the trim more steeply, or keep it >= 2mm away."})
    elif missing:
        diags.append({"code": "E-BLEED-MISSING", "severity": "error",
                      "message": f"Ink at the trim edge does not continue into the bleed at {len(missing)} of 360 angles "
                                 f"(e.g. {missing[:6]} deg).",
                      "hint": "Extend edge artwork with `bleed: true` or past the trim by the bleed amount."})

    # --- machine-readable codes: scan the press render with zbar
    press_pdf = out / f"{R['job']}.pdf"
    for it in R["items"]:
        c = it.get("code")
        if not c:
            continue
        png = out / ".plate" / f"scan_{it['id']}.png"
        pad = 1.0
        render_png(press_pdf, png, 600, zoom=[it["x"] - pad, it["y"] - pad, it["w"] + 2 * pad, it["h"] + 2 * pad])
        r = subprocess.run(["zbarimg", "-q", "--raw", str(png)], capture_output=True, text=True)
        got = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
        norm = [g[1:] if c["kind"] == "upca" and len(g) == 13 and g[0] == "0" else g for g in got]
        if not got:
            diags.append({"code": "E-CODE-UNREADABLE", "severity": "error", "item": it["id"],
                          "message": f"{c['kind'].upper()} did not scan from the press render.",
                          "hint": "Check quiet zones, contrast, size; nothing may overlap the symbol."})
        elif c["value"] not in norm:
            diags.append({"code": "E-CODE-MISMATCH", "severity": "error", "item": it["id"],
                          "message": f"Scanned {got} but expected {c['value']}."})
        else:
            diags.append({"code": "I-CODE-OK", "severity": "info", "item": it["id"],
                          "message": f"{c['kind'].upper()} scans as {c['value']}."})

    # --- PDF checks on the press file
    press = out / f"{R['job']}.pdf"
    fonts = subprocess.run(["pdffonts", str(press)], capture_output=True, text=True).stdout.splitlines()[2:]
    for line in fonts:
        cols = line.split()
        if len(cols) >= 7 and cols[-5] != "yes":
            diags.append({"code": "E-FONT-NOT-EMBEDDED", "severity": "error", "message": f"Font not embedded: {cols[0]}"})
    raw = press.read_bytes()
    if b"GTS_PDFX" not in raw:
        diags.append({"code": "E-NOT-PDFX", "severity": "error", "message": "Press PDF has no PDF/X output intent."})
    tb = pdf_boxes(press)["TrimBox"]
    tw, th = (tb[2] - tb[0]) * PT, (tb[3] - tb[1]) * PT
    if abs(tw - W) > 0.05 or abs(th - H) > 0.05:
        diags.append({"code": "E-TRIMBOX", "severity": "error",
                      "message": f"TrimBox is {tw:.2f}x{th:.2f}mm, spec says {W:.2f}x{H:.2f}mm."})
    for eid, m in R["images"].items():
        if m["mode"] not in ("CMYK",):
            diags.append({"code": "I-RGB-IMAGE", "severity": "info", "item": eid,
                          "message": f"Image is {m['mode']}; it is tagged sRGB and converted by the RIP (allowed in PDF/X-4).",
                          "hint": "Ask the printer whether they want CMYK-converted images."})
    return diags


# ---------------------------------------------------------------- commands

def cmd_build(job, verify=False):
    yml, root, out = job_paths(job)
    try:
        R, diags = resolve(yml, root, out)
    except SpecError as ex:
        print(json.dumps({"ok": False, "diagnostics": [{"code": "E-SPEC", "severity": "error", "message": str(ex)}]}, indent=1))
        return 1
    build = run_scribus(R, out)
    if not build.get("ok"):
        print(build.get("error", "Scribus build failed"))
        return 1
    diags += build["diagnostics"]
    proof = render_png(out / ".plate" / "proof.pdf", out / "proof.png", 150)
    # Write this build's geometry before any check reads it (the checks used to see the previous build's).
    tree = {"job": R["job"], "trim_mm": R["page_mm"], "shape": R["shape"], "bleed_mm": R["bleed_mm"],
            "safe_mm": R["safe_mm"], "items": [i for i in build["items"] if not i["id"].startswith("__")],
            "images": R["images"]}
    (out / ".plate" / "tree.json").write_text(json.dumps(tree, indent=1))
    if verify:
        diags += preflight(R, build, out)
        diags += sliver_diags(R, out)
        ref = R.get("reference")
        if ref:
            trim = render_png(out / ".plate" / "proof.pdf", out / ".plate" / "proof-trim.png", 150, trim_only=True)
            sc = reference_score(trim, ref["src"], R["page_mm"], out, ref["tolerance"], slack_mm=ref["slack_mm"])
            worst = ", ".join(f'{c["cell"]} {c["match"]:.0%} at {c["region_mm"]}' for c in sc["worst"][:3])
            ok = sc["match"] >= ref["min_match"] and sc["worst"][0]["match"] >= ref["min_region"]
            diags.append({"code": "I-REFERENCE-MATCH" if ok else "W-REFERENCE-MATCH-LOW",
                          "severity": "info" if ok else "warning",
                          "message": f'Matches the reference {sc["match"]:.0%} overall (target {ref["min_match"]:.0%}), '
                                     f'weakest region {sc["worst"][0]["match"]:.0%} (target {ref["min_region"]:.0%}). '
                                     f"Weakest: {worst}.",
                          "hint": f'Look at {sc["heatmap"]} and zoom into the weakest regions '
                                  "(plate compare <job> --zoom x,y,w,h).", "score": sc})
            diags += object_diags(R, ref, out)
            from .look import region_score
            for name, reg in ref["regions"].items():
                rs = region_score(out / ".plate" / "proof.pdf", ref["src"], R["page_mm"], reg["box"],
                                  ref["palette"], out, name)
                ok = rs["match"] >= reg["min"] and (rs["edges"] or 0) >= reg["min_edges"]
                worst = rs["colors"][0] if rs["colors"] else None
                detail = ""
                if worst and not ok:
                    bits = [f'{worst["color"]} overlaps {worst["iou"]:.0%}']
                    if worst.get("offset_mm") and max(map(abs, worst["offset_mm"])) >= 1:
                        bits.append(f'centre off by {worst["offset_mm"]} mm')
                    if worst.get("extra_at"):
                        bits.append(f'extra at {worst["extra_at"]}')
                    if worst.get("missing_at"):
                        bits.append(f'missing at {worst["missing_at"]}')
                    detail = " Worst colour: " + ", ".join(bits) + "."
                diags.append({"code": "I-REFERENCE-REGION" if ok else "W-REFERENCE-REGION-LOW",
                              "severity": "info" if ok else "warning", "item": name,
                              "message": f'Region "{name}": area {rs["match"]:.0%} (target {reg["min"]:.0%}), '
                                         f'outlines {(rs["edges"] or 0):.0%} (target {reg["min_edges"]:.0%}).{detail}',
                              "hint": f'Open {rs["overlay"]}: magenta lines are the reference\'s edges. '
                                      "Boxes are [x, y, w, h] in trim mm.", "score": rs})
    diags = apply_accepted(diags, R.get("accepted") or [])
    errors = [d for d in diags if d["severity"] == "error"]
    rep = {"ok": not errors, "job": R["job"],
           "files": {"press_pdf": str(out / f"{R['job']}.pdf"), "sla": str(out / f"{R['job']}.sla"),
                     "proof_png": str(proof)},
           "summary": {s: sum(d["severity"] == s for d in diags) for s in ("error", "warning", "info")},
           "diagnostics": diags}
    (out / "report.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))
    return 1 if (verify and errors) else 0


def load_tree(job):
    _, _, out = job_paths(job)
    p = out / ".plate" / "tree.json"
    if not p.exists():
        sys.exit("plate: run `plate verify` first")
    return json.loads(p.read_text()), out


def svg_overflow(path, tol=0.5):
    """How far (in SVG units) the drawn geometry extends outside the viewBox, or 0.
    Strokes count: half the stroke width is added around each shape."""
    try:
        import svgelements as se
    except ImportError:
        return 0
    doc = se.SVG.parse(str(path), reify=True)
    vb = doc.viewbox
    if vb is None:
        return 0
    # parsed shapes come back in viewport units (viewBox already applied): compare with 0..width, 0..height
    vx0, vy0, vx1, vy1 = 0, 0, doc.width, doc.height
    worst = 0.0
    for el in doc.elements():
        if not isinstance(el, se.Shape):
            continue
        fill = el.fill is not None and el.fill.value is not None
        sw = (el.stroke_width or 0) if (el.stroke is not None and el.stroke.value is not None) else 0
        if not fill and not sw:
            continue   # invisible frame rects don't count (and are what keeps placement right)
        bb = el.bbox()
        if not bb:
            continue
        x0, y0, x1, y1 = bb[0] - sw / 2, bb[1] - sw / 2, bb[2] + sw / 2, bb[3] + sw / 2
        worst = max(worst, vx0 - x0, vy0 - y0, x1 - vx1, y1 - vy1)
    return round(worst, 1) if worst > tol else 0


OBJECT_TARGETS = {"high": (0.92, 0.85), "normal": (0.85, 0.7)}   # (area, outlines) by importance
TYPE_TOL = {"size": 0.08, "weight": 0.15, "offset_mm": 2.0}       # text ink vs the reference


def _ink(lbl, idx):
    """Ink of one palette colour in a label map: bbox (px), area, mean stroke width (2*area/perimeter)."""
    import cv2
    m = (lbl == idx).astype(np.uint8)
    # glyphs sit inside the padded box: colour touching the border is background (cream page round a bar)
    n, cc = cv2.connectedComponents(m)
    # (but only solid areas: a glyph that touches a rule running off the box is still a glyph)
    border = set(np.unique(np.concatenate([cc[0], cc[-1], cc[:, 0], cc[:, -1]]))) - {0}
    drop = []
    for i in border:
        ys, xs = np.nonzero(cc == i)
        h, w = np.ptp(ys) + 1, np.ptp(xs) + 1
        thin = (h < 0.15 * m.shape[0] and w > 0.3 * m.shape[1]) or (w < 0.15 * m.shape[1] and h > 0.3 * m.shape[0])
        if thin or len(ys) > 0.6 * h * w:    # an edge strip (ragged paper) or a solid area
            drop.append(i)
    m = (m > 0) & ~np.isin(cc, drop)
    if m.sum() < 30:
        return None
    ys, xs = np.nonzero(m)
    x0, x1, y0, y1 = np.percentile(xs, 0.5), np.percentile(xs, 99.5), np.percentile(ys, 0.5), np.percentile(ys, 99.5)
    edge = m.copy()
    edge[1:-1, 1:-1] &= ~(m[:-2, 1:-1] & m[2:, 1:-1] & m[1:-1, :-2] & m[1:-1, 2:])
    return {"box": (x0, y0, x1 - x0, y1 - y0), "area": int(m.sum()), "stroke": 2 * m.sum() / max(1, edge.sum())}


def type_metrics(R, it, crop_a, crop_b, ppmm):
    """Compare a text frame's ink with the reference's: width, height, stroke weight and position."""
    from .look import label_map
    styles = {s["name"]: s for s in R["styles"]}
    colors = {styles[p["style"]]["color"] for p in it["paragraphs"] if p["style"] in styles}
    names = [n for n, _ in R["reference"]["palette"]]
    if len(colors) != 1 or next(iter(colors)) not in names:
        return None
    idx = names.index(next(iter(colors)))
    pal = R["reference"]["palette"]
    a, b = _ink(label_map(crop_a, pal, smooth=3), idx), _ink(label_map(crop_b, pal, smooth=3), idx)
    if not a or not b:
        return None
    (ax, ay, aw, ah), (bx, by, bw, bh) = a["box"], b["box"]
    return {"width": round(float(aw / max(1, bw)), 3), "height": round(float(ah / max(1, bh)), 3),
            "weight": round(float(a["stroke"] / max(1e-6, b["stroke"])), 3),
            "offset_mm": [round(float(ax - bx) / ppmm, 1), round(float(ay - by) / ppmm, 1)],
            "color": next(iter(colors))}


def _type_diag(it, tm, box):
    bad = []
    for k, word in (("width", ("wider", "narrower")), ("height", ("taller", "shorter")),
                    ("weight", ("heavier", "lighter"))):
        tol = TYPE_TOL["weight" if k == "weight" else "size"]
        if abs(tm[k] - 1) > tol:
            bad.append(f'{abs(tm[k] - 1):.0%} {word[0] if tm[k] > 1 else word[1]}'
                       + (" strokes" if k == "weight" else ""))
    dx, dy = tm["offset_mm"]
    if max(abs(dx), abs(dy)) > TYPE_TOL["offset_mm"]:
        bad.append(f"ink off by [{dx}, {dy}] mm")
    desc = (f'width {tm["width"]:.0%}, height {tm["height"]:.0%}, stroke weight {tm["weight"]:.0%} of the '
            f'reference, ink offset {tm["offset_mm"]} mm')
    if not bad:
        return {"code": "I-REFERENCE-TYPE", "severity": "info", "item": it["id"], "box_mm": box,
                "message": f'"{it["id"]}" type matches the reference: {desc}.'}
    return {"code": "W-REFERENCE-TYPE", "severity": "warning", "item": it["id"], "box_mm": box,
            "message": f'"{it["id"]}" type differs from the reference: {", ".join(bad)} ({desc}).',
            "hint": "Width and height are of the inked text, weight is mean stroke thickness. Too light or too "
                    "narrow usually means the wrong typeface or weight (change the style in the brand); "
                    "height alone means size; offset means x/y."}


def object_diags(R, ref, out, ppmm=4):
    """Per-object fidelity: every element is compared with the reference in its own box (`ref_box`, else its
    frame + 1.5 mm), on area and outlines; text also on its ink (width, height, stroke weight, position).
    importance: high | normal (the default) | low (reported, never warns). Page-sized backgrounds are left to
    the page score."""
    from .look import region_score
    tree = {t["id"]: t for t in json.loads((out / ".plate" / "tree.json").read_text())["items"]}
    page = render_png(out / ".plate" / "proof.pdf", out / ".plate" / "objects-page.png", int(ppmm * 25.4), trim_only=True)
    page = Image.open(page).convert("RGB")
    refim = Image.open(ref["src"]).convert("RGB")
    W, H = R["page_mm"]
    k = refim.width / W
    diags, rows = [], []
    for it in R["items"]:
        if it["id"].endswith("__label") or it["id"].endswith("__stroke") or it.get("layer") in ("Dieline", "Guides"):
            continue
        imp = it.get("importance") or "normal"
        frame = tree.get(it["id"], {}).get("frame")
        if it.get("ref_box"):
            box = it["ref_box"]
        elif frame:
            x, y, w, h = frame
            pad = 3 if it["type"] == "text" else 1.5
            box = [x - pad, y - pad, w + 2 * pad, h + 2 * pad]
        else:
            continue
        x0, y0 = max(0, box[0]), max(0, box[1])
        box = [x0, y0, min(box[0] + box[2], W) - x0, min(box[1] + box[3], H) - y0]
        if box[2] < 2 or box[3] < 2 or box[2] * box[3] > 0.4 * W * H:
            continue
        rs = region_score(None, ref["src"], R["page_mm"], box, ref["palette"], out, f'obj-{it["id"]}', ppmm, page)
        edges = rs["edges"] or 0
        row = {"id": it["id"], "importance": imp, "area": rs["match"], "outlines": edges, "box_mm": box}
        tm = None
        if it["type"] == "text":
            q = page.width / W
            ca = page.crop(tuple(round(v * q) for v in (box[0], box[1], box[0] + box[2], box[1] + box[3])))
            cb = refim.crop(tuple(round(v * k) for v in (box[0], box[1], box[0] + box[2], box[1] + box[3])))
            tm = type_metrics(R, it, ca, cb.resize(ca.size, Image.LANCZOS), q)
            row["type"] = tm
        rows.append(row)
        if imp == "low":
            continue
        if tm:
            diags.append(_type_diag(it, tm, box))
        amin, emin = OBJECT_TARGETS.get(imp, OBJECT_TARGETS["normal"])
        if tm:
            emin = 0   # letterforms in a reference image are rarely a real typeface: the type check judges text
        ok = rs["match"] >= amin and edges >= emin
        worst = rs["colors"][0] if rs["colors"] else {}
        hint = (f'Open {rs["overlay"]} (magenta = the reference\'s edges). Redraw with plate trace + plate preview.'
                + (f' Worst colour: {worst["color"]} overlaps {worst["iou"]:.0%}.' if worst and not ok else ""))
        diags.append({"code": "I-REFERENCE-OBJECT" if ok else "W-REFERENCE-OBJECT-LOW",
                      "severity": "info" if ok else "warning", "item": it["id"], "box_mm": box,
                      "message": f'"{it["id"]}" ({imp}): area {rs["match"]:.0%} (target {amin:.0%}), '
                                 f'outlines {edges:.0%}' + (f' (target {emin:.0%}).' if emin else ' (text: see the type check).'),
                      "hint": hint})
    rows.sort(key=lambda r: r["outlines"])
    (out / ".plate" / "objects.json").write_text(json.dumps(rows, indent=1))
    acc = {a["item"] for a in R.get("accepted") or [] if a["code"] == "W-REFERENCE-OBJECT-LOW" and a.get("item")}
    skip = [r["box_mm"] for r in rows if r["id"] in acc]
    return diags + cell_diags(R, ref, out, page, ppmm, tree, skip)


def cell_diags(R, ref, out, page, ppmm, tree, skip=()):
    """The page in `cell_mm` squares (default 30), each scored on outlines. Catches what no element covers:
    shapes that were never built, and seams between objects. Lists cells under `min_cell_edges`, worst first.
    Text frames (judged by the type check) and `skip` boxes (accepted objects) are left out of each cell."""
    from .look import label_map, edge_score, region_score
    W, H = R["page_mm"]
    q = page.width / W
    refim = Image.open(ref["src"]).convert("RGB").resize(page.size, Image.LANCZOS)
    la, lb = label_map(page, ref["palette"]), label_map(refim, ref["palette"])
    keep = np.ones(la.shape, bool)
    masked = [v["frame"] for v in tree.values() if v.get("type") == "text" and v.get("frame")] + list(skip)
    for x, y, w, h in masked:
        keep[max(0, round(y * q)):round((y + h) * q), max(0, round(x * q)):round((x + w) * q)] = False
    mg = round(ref.get("margin", 0) * q)   # the reference's own paper border, where our art runs into the bleed
    if mg:
        keep[:mg], keep[-mg:], keep[:, :mg], keep[:, -mg:] = False, False, False, False
    c = ref.get("cell_mm", 30)
    cells = []
    for gy in range(int(np.ceil(H / c))):
        for gx in range(int(np.ceil(W / c))):
            box = [gx * c, gy * c, min(c, W - gx * c), min(c, H - gy * c)]
            if box[2] < c / 3 or box[3] < c / 3:
                continue
            sl = (slice(round(box[1] * q), round((box[1] + box[3]) * q)), slice(round(box[0] * q), round((box[0] + box[2]) * q)))
            fp = keep[sl]
            if fp.mean() < 0.4:
                continue
            e = edge_score(la[sl], lb[sl], q, fp)
            if e is None:
                continue
            cells.append({"box_mm": box, "area": round(float((la[sl] == lb[sl])[fp].mean()), 3), "outlines": e})
    cells.sort(key=lambda r: r["outlines"])
    (out / ".plate" / "cells.json").write_text(json.dumps(cells, indent=1))
    lim = ref.get("min_cell_edges", 0.5)
    (out / "cells").mkdir(exist_ok=True)
    for f in (out / "cells").glob("*.png"):
        f.unlink()
    diags = []
    for cell in [x for x in cells if x["outlines"] < lim][:ref.get("max_cells", 12)]:
        b = cell["box_mm"]
        name = f"x{b[0]:.0f}-y{b[1]:.0f}"
        rs = region_score(None, ref["src"], R["page_mm"], b, ref["palette"], out / "cells", name, ppmm, page)
        who = [t for t, v in tree.items() if v.get("frame") and _overlaps(v["frame"], b)
               and not t.startswith("__") and not t.endswith("__label") and v["frame"][2] * v["frame"][3] < 0.4 * W * H]
        wc = rs["colors"][0] if rs["colors"] else {}
        where = ""
        if wc.get("missing_at"):
            where += f' Missing {wc["color"]} at {wc["missing_at"]}.'
        if wc.get("extra_at"):
            where += f' Extra {wc["color"]} at {wc["extra_at"]}.'
        diags.append({"code": "W-REFERENCE-CELL-LOW", "severity": "warning", "box_mm": b,
                      "message": f'Cell {b}: outlines {cell["outlines"]:.0%} (target {lim:.0%}), area {cell["area"]:.0%}. '
                                 f'Elements here: {", ".join(who[-6:]) or "none"}.{where}',
                      "hint": f'Open {rs["overlay"]} (magenta = the reference\'s edges). Something here is missing, '
                              "extra or misplaced, possibly not an element at all yet."})
    return diags


def _overlaps(f, b):
    return f[0] < b[0] + b[2] and f[0] + f[2] > b[0] and f[1] < b[1] + b[3] and f[1] + f[3] > b[1]


def sliver_diags(R, out, dpi=254):
    """W-SLIVER: thin gaps, seams and double edges in the flattened art (see look.find_slivers)."""
    from .look import find_slivers
    tree = json.loads((out / ".plate" / "tree.json").read_text())
    thin_ok = {i["id"] for i in R["items"] if i.get("thin_ok")}
    excl = [t["frame"] for t in tree["items"] if t["type"] == "text" or t["id"] in thin_ok]
    arr, ox, oy = raster_cmyk(out / ".plate" / "art.pdf", dpi)
    sl = find_slivers(arr, ox, oy, dpi, R["page_mm"], R["swatches"], excl,
                      R["output"].get("min_feature_mm", 0.6))
    (out / ".plate" / "slivers.json").write_text(json.dumps(sl))
    return [{"code": "W-SLIVER", "severity": "warning",
             "message": f'{s["length_mm"]} mm sliver of {s["color"]} ({s["width_mm"]} mm wide) between '
                        f'{" and ".join(s["between"]) or "?"} at {s["box_mm"]}.',
             "hint": "Shapes that meet should share coordinates or overlap (extend the one behind under the "
                     "one in front). `plate look <job>` zooms into each. Intentional thin art: thin_ok: true.",
             "box_mm": s["box_mm"]} for s in sl]


def cmd_sheet(job, extra=None, tiles=None):
    """plate look <job>: whole page + zoomed tiles of every warning box and reference region.
    --tiles: systematic scan instead: overlapping tiles over the whole page, on contact sheets."""
    from .look import look_sheet, tile_scan
    yml, root, out = job_paths(job)
    if tiles is not None:
        tree = json.loads((out / ".plate" / "tree.json").read_text())
        cov = tile_scan(out / ".plate" / "proof.pdf", tree["trim_mm"], out / "tiles", **tiles)
        todo = sum(c["status"] == "to check" for c in cov["cells"])
        print(json.dumps({"sheets": cov["sheets"], "grid": cov["grid"], "to_check": todo,
                          "skipped": len(cov["cells"]) - todo, "coverage": str(out / "tiles" / "coverage.json")}, indent=1))
        return 0
    rep = json.loads((out / "report.json").read_text())
    tree = json.loads((out / ".plate" / "tree.json").read_text())
    proof = render_png(out / ".plate" / "proof.pdf", out / ".plate" / "look.png", 200, trim_only=True)
    spots = []
    for d in rep["diagnostics"]:
        box = d.get("box_mm") or (d.get("score") or {}).get("box_mm")
        if box and d["severity"] in ("error", "warning"):
            spots.append({"label": d["code"] + " " + d["message"][:40], "box_mm": box})
    spec = _reference_spec(load_job(yml, root), yml.parent)
    for name, reg in ((spec or {}).get("regions") or {}).items():
        spots.append({"label": f"region {name}", "box_mm": reg["box"]})
    for z in extra or []:
        spots.append({"label": "zoom", "box_mm": z})
    png = look_sheet(proof, tree["trim_mm"], spots[:12], out / "look.png")
    print(json.dumps({"look": str(png), "tiles": len(spots[:12]), "more": max(0, len(spots) - 12)}))
    return 0


def cmd_tree(job):
    tree, _ = load_tree(job)
    print(json.dumps(tree, indent=1))


def cmd_measure(job, a, b):
    tree, _ = load_tree(job)
    items = {i["id"]: i for i in tree["items"]}
    W, H = tree["trim_mm"]
    res = {}
    for key in ("frame", "ink"):
        A = items[a].get(key) if a in items else None
        B = items[b].get(key) if b in items else None
        if not A or not B:
            continue
        ax0, ay0, ax1, ay1 = A[0], A[1], A[0] + A[2], A[1] + A[3]
        bx0, by0, bx1, by1 = B[0], B[1], B[0] + B[2], B[1] + B[3]
        res[key] = {"gap_x": round(max(bx0 - ax1, ax0 - bx1), 2), "gap_y": round(max(by0 - ay1, ay0 - by1), 2),
                    "left_delta": round(bx0 - ax0, 2), "center_x_delta": round((bx0 + bx1 - ax0 - ax1) / 2, 2),
                    "center_y_delta": round((by0 + by1 - ay0 - ay1) / 2, 2), "top_delta": round(by0 - ay0, 2)}
    for n in (a, b):
        if n in items:
            f = items[n].get("ink") or items[n]["frame"]
            res.setdefault("vs_trim", {})[n] = {"center_x_offset": round(f[0] + f[2] / 2 - W / 2, 2)}
    print(json.dumps(res, indent=1))


def cmd_render(job, zoom=None, dpi=None, layer="proof"):
    yml, _, out = job_paths(job)
    if layer == "press":
        pdf = out / f"{load_job(yml, yml.parent)['job']}.pdf"
    else:
        pdf = out / ".plate" / f"{layer}.pdf"
    name = f"render-{layer}" + ("-zoom" if zoom else "") + ".png"
    dpi = dpi or (400 if zoom else 150)
    png = render_png(pdf, out / name, dpi, zoom=zoom)
    print(png)


def cmd_compare(job, ref=None, zoom=None):
    yml, root, out = job_paths(job)
    spec = _reference_spec(load_job(yml, root), yml.parent)
    ref = ref or (spec and spec["src"])
    if not ref:
        print("plate: no reference: pass an image or set reference: in the job", file=sys.stderr)
        return 2
    if zoom:
        from .look import region_score, job_palette
        tree = json.loads((out / ".plate" / "tree.json").read_text())
        pal = spec["palette"] if spec else job_palette(load_job(yml, root).get("swatches") or {})
        rs = region_score(out / ".plate" / "proof.pdf", ref, tree["trim_mm"], zoom, pal, out, "zoom")
        print(json.dumps(rs, indent=1))
        return 0
    proof = render_png(out / ".plate" / "proof.pdf", out / ".plate" / "proof-trim.png", 150, trim_only=True)
    a = Image.open(proof).convert("RGB")
    b = Image.open(ref).convert("RGB")
    b = b.resize((int(b.width * a.height / b.height), a.height), Image.LANCZOS)
    canvas = Image.new("RGB", (a.width + b.width + 20, a.height + 30), "white")
    canvas.paste(a, (0, 30))
    canvas.paste(b, (a.width + 20, 30))
    d = ImageDraw.Draw(canvas)
    d.text((5, 8), "BUILD (trim)", fill="black")
    d.text((a.width + 25, 8), "REFERENCE", fill="black")
    dst = out / "compare.png"
    canvas.save(dst)
    tree = out / ".plate" / "tree.json"
    page = json.loads(tree.read_text())["trim_mm"] if tree.exists() else [1, 1]
    sc = reference_score(proof, ref, page, out)
    print(json.dumps({"compare": str(dst), **sc}, indent=1))


def cmd_look(cmd, pos, opts):
    """plate trace <job|image> [--box x,y,w,h] [--units px|mm] [--palette N=#hex,...] [--epsilon 1.5]
    plate preview <asset.svg> [--ref image] [--job job] [--scale px-per-unit]"""
    from .look import trace, preview, parse_palette, job_palette
    target = Path(pos[0])
    spec, page, out = None, None, Path(opts.get("out", "."))
    job = opts.get("job") or (pos[0] if cmd == "trace" and not target.suffix else None)
    if job:
        yml, root, out = job_paths(job)
        spec = _reference_spec(load_job(yml, root), yml.parent)
        j = load_job(yml, root)
        page = [mm(j["trim"].get("width", j["trim"].get("diameter"))),
                mm(j["trim"].get("height", j["trim"].get("diameter")))]
        out.mkdir(parents=True, exist_ok=True)
    pal = parse_palette(opts["palette"]) if "palette" in opts else (spec["palette"] if spec else None)
    if not pal:
        print("plate: need --palette Name=#hex,... (or --job with a reference: block)", file=sys.stderr)
        return 2
    if cmd == "trace":
        ref = spec["src"] if (job and spec) else str(target)
        units = opts.get("units", "px")
        box = [float(v) for v in opts["box"].split(",")] if "box" in opts else None
        shapes = trace(ref, pal, box, float(opts.get("epsilon", 1.5)), float(opts.get("min-area", 40)),
                       units, page, out)
        for s in shapes[:int(opts.get("top", 25))]:
            print(f'{s["color"]:<10}{" hole" if s["hole"] else "     "} area {s["area"]:>9}  bbox {s["bbox"]}  '
                  f'{len(s["points"])} pts')
        print(f"{len(shapes)} shapes ({units}); points in {out / 'trace.json'}, picture in {out / 'trace.svg'}")
        return 0
    ref = opts.get("ref") or (spec and spec["src"])
    # outline tolerance in the SVG's own units (default 2.5 = 1 mm when units are ~0.4 mm, as in the poster)
    r = preview(target, out if job else target.parent, ref, pal, float(opts.get("scale", 2)),
                float(opts.get("within", 2.5)))
    print(json.dumps(r, indent=1))
    return 0


def cmd_fonts(q=None, start="."):
    tmp = CACHE / "fonts"
    tmp.mkdir(parents=True, exist_ok=True)
    rp = tmp / "q.json"
    rp.write_text(json.dumps({"out": str(tmp), "list_fonts_only": True}))
    (tmp / ".plate").mkdir(exist_ok=True)
    subprocess.run(scribus_cmd("scribus_builder.py", rp, tmp, start), capture_output=True)
    fonts = json.loads((tmp / ".plate" / "build.json").read_text())["fonts_available"]
    for f in fonts:
        if not q or q.lower() in f.lower():
            print(f)


def cmd_match(rgbs):
    """Closest printable CMYK for sRGB colours: plate match 235,12,140 '#652d90' ..."""
    C = _cms()
    for r in rgbs:
        best, de, start = best_cmyk(r, C)
        sd, _ = swatch_drift(start, r, C)
        print(f"{r:>16}  profile conv {start} ΔE {sd:.1f}   best {best} ΔE {de:.1f}")


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if len(argv) < 2 or argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = argv[1], argv[2:]
    opts = {}
    pos = []
    i = 0
    while i < len(rest):
        if rest[i].startswith("--"):
            if i + 1 < len(rest) and not rest[i + 1].startswith("--"):
                opts[rest[i][2:]] = rest[i + 1]
                i += 2
            else:                       # bare flag, e.g. --tiles
                opts[rest[i][2:]] = "1"
                i += 1
        else:
            pos.append(rest[i])
            i += 1
    if cmd == "build":
        return cmd_build(pos[0])
    if cmd == "verify":
        return cmd_build(pos[0], verify=True)
    if cmd == "tree":
        return cmd_tree(pos[0])
    if cmd == "measure":
        return cmd_measure(*pos[:3])
    if cmd == "render":
        zoom = [float(v) for v in opts["zoom"].split(",")] if "zoom" in opts else None
        return cmd_render(pos[0], zoom, int(opts["dpi"]) if "dpi" in opts else None, opts.get("layer", "proof"))
    if cmd == "compare":
        zoom = [float(v) for v in opts["zoom"].split(",")] if "zoom" in opts else None
        return cmd_compare(pos[0], pos[1] if len(pos) > 1 else None, zoom)
    if cmd == "look":
        zooms = [[float(v) for v in z.split(",")] for z in opts["zoom"].split(";")] if "zoom" in opts else None
        tiles = None
        if "tiles" in opts:
            tiles = {k.replace("-", "_"): float(opts[k]) for k in ("mm-per-px", "tile-mm", "overlap") if k in opts}
        return cmd_sheet(pos[0], zooms, tiles)
    if cmd in ("trace", "preview"):
        return cmd_look(cmd, pos, opts)
    if cmd == "match":
        return cmd_match(pos)
    if cmd == "fonts":
        return cmd_fonts(pos[0] if pos else None)
    if cmd in ("init", "new", "compose", "snapshot", "doctor"):
        from . import scaffold
        if cmd == "compose":
            yml, root, _ = job_paths(pos[0])
            try:
                print(yaml.safe_dump(load_job(yml, root), sort_keys=False, allow_unicode=True))
            except SpecError as ex:
                print(f"plate: {ex}", file=sys.stderr)
                return 1
            return 0
        if cmd == "doctor":
            return scaffold.doctor(SCRIBUS, press_profile())
        if cmd == "init":
            return scaffold.init(pos[0] if pos else ".")
        if cmd == "new":
            return scaffold.new(pos[0], opts.get("brand"), opts.get("template"), opts.get("printer"))
        if cmd == "snapshot":
            return scaffold.snapshot(pos[0], pos[1] if len(pos) > 1 else "snapshot")
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main() or 0)
