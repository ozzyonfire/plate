# Architecture (for maintainers)

- `cli.py` (host Python) parses the yaml and resolves layout to absolute mm. It crops and masks
  images at native resolution (with no upsampling), writes `.plate/resolved.json`, and runs Scribus once.
- `scribus_builder.py` runs inside Scribus. It builds the document and auto-fits text heights with a binary
  search plus 1 mm of slack, because a frame that only just fits makes Scribus collapse word spaces and lose
  alignment on the last line. It then saves the .sla and patches it to turn on colour management and
  document bleeds, since the Scripter API can't set either. It reopens the file and exports
  press/proof/art/content PDFs. Finally it exports one probe PDF per Content item, each item alone on its
  own layer, so the host can rasterise exact per-item ink masks in a single Ghostscript pass.
- Barcodes and QR codes come from `codes.py` as SVGs: bars and modules are rects, and the digits are Arial
  glyph outlines from fontTools, all sitting on a white backing rect. They're imported at 1:1 and
  recoloured to 100K. Scribus imports SVG colours as RGB `FromSVG#…`, and objects inside a group can't be
  addressed by name, so the builder ungroups to leaf objects, recolours each one, then regroups.
  `tests/codes/` is a regression fixture.
- Vectors: a .ai or .pdf artboard is converted with `pdftocairo -svg`. To scale it, the builder imports once
  to measure, then re-imports a copy with the root SVG `width`/`height` scaled. `scaleGroup`/`sizeObject`
  don't scale compound-path contents, so the wordmark came out clipped. Scribus *truncates* imported colour
  components (`#07a3aa` becomes `#06a3aa`), so colour mapping matches within ±2 per channel.
- PDF layers are off (`useLayers=False`), so non-printing layers are left out. Hidden OCGs are unsafe because
  some RIPs print them anyway, and merging with qpdf would lose their on/off state.
- `workspace.py` composes printer → brand → template → job before `resolve()` sees the job, so the
  engine itself only ever handles one flat job dict. `plate compose` prints that dict.
- `scaffold.py` holds the workspace commands (`init`, `new`, `snapshot`, `doctor`); starter printers and
  templates ship in `src/plate/starter/`.
