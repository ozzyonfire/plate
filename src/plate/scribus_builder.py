# -*- coding: utf-8 -*-
"""Runs INSIDE Scribus (scribus -g -ns -py scribus_builder.py <resolved.json>).

Builds the whole document from a resolved spec in one pass, saves the .sla,
and exports every PDF variant plate needs. Writes <outdir>/build.json with
geometry, text-fit and font diagnostics. Never prompts, never needs a GUI.

The host side (plate.py) does all unit parsing, layout resolution and image
pre-processing; this file only translates resolved items into Scribus calls.
"""
import json
import re
import sys
import traceback

import scribus

MM_TO_PT = 72.0 / 25.4

spec = json.load(open(sys.argv[1], encoding="utf-8"))
out = spec["out"]
report = {"ok": False, "items": [], "diagnostics": [], "fonts_available": []}


def diag(code, severity, msg, item=None, **extra):
    d = {"code": code, "severity": severity, "message": msg}
    if item:
        d["item"] = item
    d.update(extra)
    report["diagnostics"].append(d)


def color_name(c):
    if c is None or c == "none":
        return "None"
    return c


def apply_stroke(name, it):
    stroke = it.get("stroke")
    if stroke and stroke.get("color", "none") != "none":
        scribus.setLineColor(color_name(stroke["color"]), name)
        scribus.setLineWidth(float(stroke.get("width_pt", 0.5)), name)
        if stroke.get("dash"):
            scribus.setLineStyle(scribus.LINE_DASH, name)
        cap = stroke.get("cap", "butt")
        scribus.setLineCap({"butt": scribus.CAP_FLAT, "round": scribus.CAP_ROUND,
                            "square": scribus.CAP_SQUARE}[cap], name)
        join = stroke.get("join", "miter")
        scribus.setLineJoin({"miter": scribus.JOIN_MITTER, "round": scribus.JOIN_ROUND,
                             "bevel": scribus.JOIN_BEVEL}[join], name)
    else:
        scribus.setLineColor("None", name)


def apply_fill(name, it):
    scribus.setFillColor(color_name(it.get("fill")), name)
    if it.get("opacity") is not None:
        scribus.setFillTransparency(1.0 - float(it["opacity"]), name)


def make_text(it, fonts):
    name = it["id"]
    scribus.createText(it["x"], it["y"], it["w"], it["h"], name)
    scribus.setTextFlowMode(name, 0)
    scribus.setTextDistances(0, 0, 0, 0, name)
    scribus.setFillColor(color_name(it.get("fill")), name)
    scribus.setLineColor("None", name)
    paras = it["paragraphs"]
    full = "\n".join("".join(span["text"] for span in p["spans"]) for p in paras)
    scribus.setText(full, name)
    # Base: apply first paragraph style to everything so no default font leaks in.
    pos = 0
    for p in paras:
        plen = sum(len(s["text"]) for s in p["spans"])
        scribus.selectText(pos, max(plen, 1) if plen else 0, name)
        scribus.setParagraphStyle("p_" + p["style"], name)
        # Char style for the paragraph body (explicit so inline spans can differ)
        if plen:
            scribus.selectText(pos, plen, name)
            scribus.setCharacterStyle("c_" + p["style"], name)
        spos = pos
        for s in p["spans"]:
            if s.get("style") and s["text"]:
                scribus.selectText(spos, len(s["text"]), name)
                scribus.setCharacterStyle("c_" + s["style"], name)
            spos += len(s["text"])
        pos += plen + 1
    scribus.selectText(0, 0, name)
    va = {"top": 0, "middle": 1, "bottom": 2}[it.get("valign", "top")]
    scribus.setTextVerticalAlignment(va, name)
    if it.get("auto_h"):
        fit_height(name, it["w"])
    return name


def fits(name, w, h):
    scribus.sizeObject(w, h, name)
    scribus.layoutText(name)
    return not scribus.textOverflows(name)


def fit_height(name, w):
    """Smallest frame height (0.05 mm) at which the text no longer overflows."""
    lo, hi = 0.5, 4.0
    while not fits(name, w, hi):
        lo, hi = hi, hi * 2
        if hi > 400:
            return
    while hi - lo > 0.05:
        mid = (lo + hi) / 2
        if fits(name, w, mid):
            hi = mid
        else:
            lo = mid
    # Slack: a frame that *just* fits makes Scribus lay out the last line degenerately
    # (collapsed word spaces, alignment ignored). 1 mm extra is invisible and safe.
    fits(name, w, round(hi + 1.0, 2))


def make_item(it, fonts):
    t = it["type"]
    x, y, w, h = it["x"], it["y"], it["w"], it["h"]
    name = it["id"]
    if t == "rect":
        scribus.createRect(x, y, w, h, name)
        apply_fill(name, it)
        apply_stroke(name, it)
        if it.get("radius_pt"):
            scribus.setCornerRadius(int(round(it["radius_pt"])), name)  # API takes whole points
    elif t == "ellipse":
        scribus.createEllipse(x, y, w, h, name)
        apply_fill(name, it)
        apply_stroke(name, it)
    elif t == "line":
        p = it["points"]
        scribus.createLine(p[0], p[1], p[2], p[3], name)
        apply_stroke(name, it)
    elif t == "polyline":
        scribus.createPolyLine([float(v) for v in it["points"]], name)
        scribus.setFillColor("None", name)
        apply_stroke(name, it)
    elif t == "text":
        make_text(it, fonts)
    elif t == "image":
        scribus.createImage(x, y, w, h, name)
        scribus.loadImage(it["file"], name)
        scribus.setScaleImageToFrame(True, True, name)
        scribus.setLineColor("None", name)
        scribus.setFillColor("None", name)
    elif t == "vector":
        before = set(scribus.getAllObjects())
        colors_before = set(scribus.getColorNames())
        src = it["file"]
        if not it.get("native"):
            # Measure the native import, then re-import a copy with the root width/height
            # scaled. (scaleGroup/sizeObject don't reliably scale compound paths' contents.)
            scribus.placeVectorFile(src, x, y)
            probe = [o for o in scribus.getAllObjects() if o not in before]
            gw = max(scribus.getPosition(o)[0] + scribus.getSize(o)[0] for o in probe) - \
                min(scribus.getPosition(o)[0] for o in probe)
            for o in probe:
                scribus.deleteObject(o)
            for cname in set(scribus.getColorNames()) - colors_before:
                try:
                    scribus.deleteColor(cname, "Black")
                except Exception:
                    pass
            f = w / gw
            svg = open(src, encoding="utf-8").read()
            head_end = svg.index(">", svg.index("<svg"))
            head = svg[:head_end]

            def scale_attr(m):
                return '%s="%s%s"' % (m.group(1), repr(float(m.group(2)) * f), m.group(3))
            head = re.sub(r'\b(width|height)="([\d.]+)([a-z%]*)"', scale_attr, head, count=2)
            src = out + "/.plate/scaled_" + name + ".svg"
            open(src, "w", encoding="utf-8").write(head + svg[head_end:])
        scribus.placeVectorFile(src, x, y)
        new = [o for o in scribus.getAllObjects() if o not in before]
        if not new:
            raise RuntimeError("vector import produced no objects: " + it["file"])
        # Ungroup to leaves: objects inside a group cannot be addressed by name, and
        # replaceColor() does not reach them. Recolour each leaf, then regroup.
        for _ in range(20):
            groups = [o for o in new if scribus.getObjectType(o) == "Group"]
            if not groups:
                break
            for o in groups:
                scribus.unGroupObjects(o)
            new = [o for o in scribus.getAllObjects() if o not in before]
        cmap = it.get("colors", {})
        unmapped = set()

        def remap(cname):
            if cname in (None, "", "None") or "FromSVG" not in cname and cname in colors_before:
                return cname
            hexv = "#" + cname.split("#")[-1].lower() if "#" in cname else cname
            if hexv in cmap:
                return cmap[hexv]
            # Scribus truncates SVG colour components on import (#07a3aa -> #06a3aa): match within 2.
            try:
                rgb = [int(hexv[i:i + 2], 16) for i in (1, 3, 5)]
                for k, v in cmap.items():
                    krgb = [int(k[i:i + 2], 16) for i in (1, 3, 5)]
                    if max(abs(a - b) for a, b in zip(rgb, krgb)) <= 2:
                        return v
            except ValueError:
                pass
            unmapped.add(hexv)
            return cname

        for o in new:
            f = scribus.getFillColor(o)
            nf = remap(f)
            if nf != f:
                scribus.setFillColor(nf, o)
            lc = scribus.getLineColor(o)
            nl = remap(lc)
            if nl != lc:
                scribus.setLineColor(nl, o)
        for hexv in sorted(unmapped):
            diag("E-VECTOR-COLOR", "error", "Vector colour %s has no swatch mapping." % hexv, item=name,
                 hint='Add colors: {"%s": <Swatch>} to the element.' % hexv)
        # Remove only the imported colours that are no longer used (unmapped ones stay visible
        # so the proof shows them, and E-VECTOR-COLOR blocks the job).
        for cname in set(scribus.getColorNames()) - colors_before:
            hexv = "#" + cname.split("#")[-1].lower() if "#" in cname else cname
            if hexv not in unmapped:
                try:
                    scribus.deleteColor(cname, "Black")
                except Exception:
                    pass
        g = scribus.groupObjects(new) if len(new) > 1 else new[0]
        scribus.moveObjectAbs(x, y, g)
        scribus.setItemName(name, g)
    else:
        raise RuntimeError("unknown item type " + t)
    # Scribus defaults to text-wrap-around-frame; overlapping frames would silently
    # reflow (and de-centre) nearby text. plate positions everything explicitly.
    scribus.setTextFlowMode(name, 0)
    return name


def patch_sla(path):
    """Turn on colour management + document bleeds (not exposed to the Scripter)."""
    x = open(path, encoding="utf-8").read()
    b = spec["bleed_mm"] * MM_TO_PT
    x = re.sub(r'HCMS="\d"', 'HCMS="1"', x, count=1)
    x = re.sub(r'DPuse="\d"', 'DPuse="1"', x, count=1)
    for k in ("BleedTop", "BleedLeft", "BleedRight", "BleedBottom"):
        x = re.sub(k + r'="[^"]*"', '%s="%s"' % (k, b), x, count=1)
    prof = spec["output"]["profile"]
    x = re.sub(r'DPPr="[^"]*"', 'DPPr="%s"' % prof, x, count=1)
    x = re.sub(r'DPInCMYK="[^"]*"', 'DPInCMYK="%s"' % prof, x, count=1)
    open(path, "w", encoding="utf-8").write(x)


def export(path, layers_on, pdfx, marks):
    for layer in spec["layers"]:
        scribus.setLayerPrintable(layer, layer in layers_on)
    pdf = scribus.PDFfile()
    pdf.file = path
    pdf.outdst = 1
    pdf.fontEmbedding = 0
    pdf.useDocBleeds = False
    b = spec["bleed_mm"]
    pdf.bleedt = pdf.bleedb = pdf.bleedl = pdf.bleedr = b
    pdf.cropMarks = marks
    pdf.bleedMarks = False
    pdf.registrationMarks = False
    pdf.colorMarks = False
    pdf.markOffset = b if marks else 0.0
    pdf.markLength = 5.0
    pdf.compress = True
    pdf.downsample = 0
    pdf.useLayers = False  # hidden OCGs are unsafe: some RIPs print them; omit instead
    if pdfx:
        pdf.version = 10  # PDF/X-4
        pdf.info = spec["title"]
        pdf.printprofc = spec["output"]["profile"]
        pdf.intents = 1
        pdf.intenti = 0
    else:
        pdf.version = 15
    pdf.save()


try:
    fonts = set(scribus.getFontNames())
    report["fonts_available"] = sorted(fonts)
    if spec.get("list_fonts_only"):
        report["ok"] = True
        raise SystemExit

    W, H = spec["page_mm"]
    scribus.newDocument((W, H), (0, 0, 0, 0), scribus.PORTRAIT, 1,
                        scribus.UNIT_MILLIMETERS, scribus.PAGE_1, 0, 1)
    scribus.setInfo(spec.get("author", ""), spec["title"], spec.get("description", ""))

    for sw in spec["swatches"]:
        c, m, y, k = [float(v) for v in sw["cmyk"]]
        scribus.defineColorCMYKFloat(sw["name"], c, m, y, k)
        if sw.get("spot"):
            scribus.setSpotColor(sw["name"], True)

    for st in spec["styles"]:
        if st["font"] not in fonts:
            diag("E-FONT-MISSING", "error",
                 "Font '%s' (style %s) is not installed; Scribus would substitute it." % (st["font"], st["name"]),
                 hint="Run `plate fonts <query>` for exact names, or install the font file.")
            st = dict(st, font="Arial Regular" if "Arial Regular" in fonts else sorted(fonts)[0])
        kw = dict(name="c_" + st["name"], font=st["font"], fontsize=float(st["size_pt"]),
                  fillcolor=color_name(st.get("color", "Black")))
        if st.get("tracking"):
            kw["tracking"] = float(st["tracking"])
        scribus.createCharStyle(**kw)
        scribus.createParagraphStyle(
            name="p_" + st["name"],
            linespacingmode=0,
            linespacing=float(st["leading_pt"]),
            alignment={"left": 0, "center": 1, "right": 2, "justify": 3}[st.get("align", "left")],
            gapbefore=float(st.get("space_before_pt", 0)),
            gapafter=float(st.get("space_after_pt", 0)),
            firstindent=0.0,
            charstyle="c_" + st["name"],
        )

    # Layers, bottom to top. Scribus starts with one layer named "Background".
    existing = scribus.getLayers()
    for i, layer in enumerate(spec["layers"]):
        if i == 0 and existing:
            if existing[0] != layer:
                scribus.setActiveLayer(existing[0])
                # renameLayer not available everywhere; create and fall back
                scribus.createLayer(layer)
        elif layer not in scribus.getLayers():
            scribus.createLayer(layer)

    for it in spec["items"]:
        scribus.setActiveLayer(it["layer"])
        try:
            make_item(it, fonts)
        except Exception as ex:
            diag("E-BUILD", "error", "Could not build item: %s" % ex, item=it["id"],
                 trace=traceback.format_exc())

    for layer in spec["layers"]:
        scribus.setLayerPrintable(layer, layer not in spec["nonprinting_layers"])

    sla = out + "/" + spec["job"] + ".sla"
    scribus.saveDocAs(sla)
    scribus.closeDoc()
    patch_sla(sla)
    scribus.openDoc(sla)

    # Measure after reopen (text is laid out with final settings).
    for it in spec["items"]:
        n = it["id"]
        if not scribus.objectExists(n):
            continue
        x, y = scribus.getPosition(n)
        w, h = scribus.getSize(n)
        rec = {"id": n, "type": it["type"], "layer": it["layer"],
               "frame": [round(x, 3), round(y, 3), round(w, 3), round(h, 3)]}
        if it["type"] == "text":
            scribus.layoutText(n)
            rec["overflow"] = bool(scribus.textOverflows(n))
            try:
                rec["lines"] = scribus.getTextLines(n)
            except Exception:
                pass
            if rec["overflow"]:
                diag("E-TEXT-OVERFLOW", "error", "Text does not fit its frame.", item=n,
                     hint="Increase h/w, reduce size/leading, or cut copy.")
        report["items"].append(rec)

    L = spec["layers"]
    art = [l for l in L if l not in spec["nonprinting_layers"] and l != "Dieline"]
    export(out + "/" + spec["job"] + ".pdf",
           [l for l in L if l not in spec["nonprinting_layers"]], True, spec["output"]["crop_marks"])
    export(out + "/.plate/proof.pdf", L, False, True)
    export(out + "/.plate/art.pdf", art, False, False)
    export(out + "/.plate/content.pdf", [l for l in art if l != "Background"], False, False)
    scribus.saveDoc()

    # Ink probes: each Content item alone on its own layer -> one PDF each, so the
    # host can rasterise exact per-item ink masks. The document is NOT saved after this.
    import os
    pdir = out + "/.plate/probe"
    os.makedirs(pdir, exist_ok=True)
    for f in os.listdir(pdir):
        os.remove(os.path.join(pdir, f))
    probe_ids = [r["id"] for r in report["items"] if r["layer"] == "Content"]
    for n, pid in enumerate(probe_ids):
        lname = "probe_%03d" % n
        scribus.createLayer(lname)
        scribus.sendToLayer(lname, pid)
    all_layers = scribus.getLayers()
    saved_layers = spec["layers"]
    spec["layers"] = all_layers
    for n, pid in enumerate(probe_ids):
        export(pdir + "/%03d.pdf" % n, ["probe_%03d" % n], False, False)
    spec["layers"] = saved_layers
    report["probes"] = probe_ids
    report["ok"] = True
except SystemExit:
    pass
except Exception:
    report["error"] = traceback.format_exc()
finally:
    json.dump(report, open(out + "/.plate/build.json", "w", encoding="utf-8"), indent=1)
