# job.yaml reference

Lengths are numbers in mm, or strings like `"9pt"`, `"0.5in"`, `"1cm"`. Type sizes are numbers in points.
The origin is the top-left of the **trim** box. Elements paint in order: later ones sit on top.

```yaml
job: SKU-CODE                    # output file names (defaults to the folder name)
title: ...                       # PDF title (required by PDF/X)
reference:                       # optional; scored by verify, never placed
  src: ref.png
  min_match: 0.85                # whole page; also min_region (weakest grid cell, 0.75),
                                 # tolerance (ΔE, 12), slack_mm (position slack, 3)
  cell_mm: 30                    # outline grid: cells under min_cell_edges (0.5) warn, worst max_cells (12)
  margin: 3                      # the reference's own paper border (mm), left out of the grid
  regions:                       # detail areas scored at ~4 px/mm, per palette colour
    face: { box: [0, 110, 145, 140], min: 0.9, min_edges: 0.8 }   # box in trim mm
  palette: { Red: "#ca1b0b" }    # optional; default = each swatch's ref (or soft-proofed CMYK)
trim: { shape: circle, diameter: 127 }          # or { shape: rect, width: 152.4, height: 152.4, radius: 3 }
bleed: 3
safe: 3
output: { profile: "ISO Coated v2 300% (basICColor)", tac: 300, crop_marks: true,
          min_text_pt: 6, min_ppi: 300, min_clearance: 0.5, min_feature: 0.6 }   # min_feature: W-SLIVER width
swatches:                        # CMYK 0-100 only. RGB swatches are an error.
  Forest: { cmyk: [80, 20, 90, 30] }
  PMS 3125: { cmyk: [80, 0, 20, 0], spot: true }
  Berry: { cmyk: [3, 99, 0, 0], ref: [235, 12, 140], tolerance: 5 }  # ref = source sRGB; warns if ΔE > tolerance (3)
swatch_aliases: { Primary: Forest }               # roles used by shared templates (usually set by the brand)
styles:                          # paragraph + character style in one
  body: { font: Montserrat Regular, size: 7.5, leading: 9, color: Black,
          align: left|center|right|justify, tracking: 0, space_before: 0, space_after: 0 }
elements:
  - { id: t1, type: text, style: body, text: "Para one\nPara two with {bold|inline style}", x: 10, y: 10, w: 50 }
      # h is optional: "auto" (grow to fit) by default. A fixed h can overflow -> E-TEXT-OVERFLOW.
  - { id: i1, type: image, src: assets/x.jpg, x: 10, y: 30, w: 40 }          # no h = natural aspect
  - { id: i2, type: image, src: assets/y.jpg, x: 10, y: 30, w: 40, h: 30,
      fit: cover, focus: [0.5, 0.4], zoom: 1.2, shape: ellipse, stroke: { color: White, width: 2 } }
  - { id: v1, type: vector, src: "assets/logo.ai", page: 4, x: center, y: 9, w: 44,   # .svg, or .ai/.pdf + artboard
      colors: { "#0c9da6": Forest, "#f49127": Primary } }  # every non-black/white colour must map to a swatch
  - { id: v2, logo: primary, x: center, y: 9, w: 44 }     # brand logo by name (src/page/colors from the brand)
  - { id: upc, type: upca, value: "01234567890", magnification: 0.8, x: center, y: 98 }  # 11/12 digits; also ean13
  - { id: qr, type: qr, data: "https://…", size: 15, ecc: M, x: 80, y: 98 }   # backing: false = no white square
  - { id: r1, type: rect, x: 0, y: 0, w: 10, h: 10, fill: Forest, radius: 2, stroke: { color: Black, width: 0.5 } }
  - { id: e1, type: ellipse, cx: 50, cy: 50, size: 20, fill: White }
  - { id: p1, type: path, d: "M 10 40 A 20 20 0 0 1 50 40 Z", fill: Forest }        # any shape: SVG path data in page mm
  - { id: p2, type: path, d: "M 0 0 L 4 0 L 2 4 Z", x: 20, y: 5, scale: 2, fill: Forest,   # translate + scale, e.g. paths
      stroke: { color: Black, width: 1, cap: round, join: round }, fill_rule: evenodd }   # measured in another unit
  - { id: l1, type: line, points: [x1, y1, x2, y2], stroke: { color: Black, width: 0.5 } }
  - { id: c1, type: check, x: 10, y: 50, w: 4, h: 3.4, stroke: { color: Primary, width: 2 } }
  - { id: bg, type: rect, bleed: true, fill: Paper }        # full-bleed background (Background layer)
  - { id: bc, type: placeholder, kind: upca, magnification: 0.8, x: center, y: 100 }  # real GS1 size, flagged
  - { id: ph, type: placeholder, kind: qr, x: 80, y: 98, w: 15, h: 15, label: "QR" }
```

- Positioning: `x`/`y`, `cx`/`cy` (centre), `x: center` / `y: center`, `size` (sets w = h).
- `layer:` Background | Content (default). Full-bleed items go on Background automatically.
- Intentional overlaps: `allow_overlap: [otherId]` on the element.
- Intentionally thin art (hairline grids, fine rules): `thin_ok: true` on the element skips `W-SLIVER`.
- Per-object fidelity (needs `reference:`): verify compares **every** element with the reference in its
  own box (frame + 1.5 mm, text + 3 mm, or `ref_box: [x, y, w, h]` in trim mm when the object sits
  somewhere else in the reference). `importance: high | normal | low` sets the targets (area / outlines):
  high 92% / 85%, normal (the default) 85% / 70%; low is reported in `out/.plate/objects.json` but never
  warns. Page-sized backgrounds are left to the page score. Text is judged on its ink instead of outlines
  (width, height, stroke weight, position: `W-REFERENCE-TYPE`).
- Findings a person looked at and decided are intended, at job level:
  `accepted: [{ code: W-SLIVER, box: [x, y, w, h], reason: "sharp point, as designed" }]` (or `item:`
  instead of `box:`). They become `I-ACCEPTED` with the reason. A reason is required; `E-*` can't be accepted.
- Built-in colours: `Black` (100K), `White`, `None`, `Registration`.
- Inline styles in text: `{stylename|text}`.
- A `src` starting with `brand:` resolves inside the brand kit folder.

## Inheritance keys (in a workspace)

```yaml
brand: acme                # brands/acme/brand.yaml
printer: iso-coated-v2     # printers/iso-coated-v2.yaml (defaults from plate.yaml)
template: circle-lid-127   # templates/circle-lid-127.yaml
content: { title: ..., features: [a, b, c], cta: { qr: "https://…" } }   # fills {{slots}}
patch:   { title: { y: 21 } }          # merge into a template element by id
remove:  [partner_logo]                # drop template elements
add:     [{ id: badge, type: ellipse, ..., after: title }]   # insert (default: on top)
```

Merge order: printer → brand → template → job. Dicts merge, lists replace. A job-level `elements:`
replaces the template's elements entirely. `plate compose <job>` prints the result.
