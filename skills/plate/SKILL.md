---
name: plate
description: Design and produce print-ready artwork (packaging, labels, stickers, cards, flyers, signage) as code with the plate CLI. A yaml file compiles through Scribus to a PDF/X-4 press file with CMYK, bleed, crop marks and a dieline, then preflight returns stable error codes. Use when asked to design, lay out, edit, proof or export anything that will be printed; when working in a folder with a plate.yaml or job.yaml; or when matching brand colours to CMYK, making a QR code or barcode for print, or preparing files for a printer or manufacturer.
---

# plate: print design as code

You design by editing **one yaml file per job** and compiling it. Never draw in a GUI, never hand-edit
outputs, and never judge a change without looking at the proof.

## Setup (once per machine)

```sh
uv tool install git+https://github.com/ozzyonfire/plate   # or: pipx install git+https://github.com/ozzyonfire/plate
plate doctor                  # checks Scribus 1.6, Ghostscript, poppler, qpdf, zbar, ICC; prints fixes
```

If `doctor` reports something missing, tell the user the exact install command it prints. Don't work
around a missing engine.

## The loop (every change)

1. Edit `job.yaml` (or the brand/template it inherits from, if the change belongs there).
2. `plate verify <job-dir>`. It builds and preflights, prints JSON and exits 1 on any `E-*` error.
3. Fix every `E-*`. Each diagnostic names the `item` and usually has a `hint`.
   See [references/diagnostics.md](references/diagnostics.md).
4. **Look at two levels.** `plate look <job>` writes `out/look.png`: the whole page (balance,
   crowding, rhythm) next to zoomed tiles of every warning and reference region (edges, joins,
   slivers). Add your own zooms with `--zoom "x,y,w,h;..."`. A full-page image hides millimetre defects
   and a zoom hides composition, so read both. Checks can't judge balance or awkward line breaks. You can.
5. **At milestones** (before a snapshot or a handover), run a coverage scan: `plate look <job> --tiles`
   cuts the whole page into overlapping 100 mm tiles at 0.2 mm/px, packed six to a contact sheet, and
   writes `out/tiles/coverage.json`. Checks only find defect types someone thought of; the scan finds
   the rest. Report the cells you checked, not "looks fine".
   If you can run a subagent, give it the scan: it reads the sheets in a fresh context and returns
   only findings (cell, mm position, what), which keeps image-heavy reading out of the main
   conversation. Make it read-only, and verify that by fingerprinting the job before and after.
   **Verify every finding** at high zoom (`plate look --zoom`) or by measuring before fixing it. In
   testing, 14 of 17 findings were real, one was wrong, and one was faithful to the reference.
6. Repeat until only `E-PLACEHOLDER` remains (real assets needed) or nothing does.
7. At a milestone, `plate snapshot <job> "<what changed>"` (or commit with git).

## Rebuilding from a reference image: measure, don't eyeball

You are far more accurate with numbers than with judging pictures. When matching a reference:

1. `plate trace <job> --box x,y,w,h` turns a region of the reference into per-colour outlines with
   corner coordinates (`out/trace.json`, `out/trace.svg`). Read the corners from it. Don't estimate
   them from a downscaled image.
2. Author the shapes yourself from those corners: polygons, true circles and arcs, in painting order
   (e.g. a dark silhouette first, light pieces cut out of it). Don't paste the traced polygons in
   wholesale: the reference stays reference.
3. Iterate on an SVG asset with `plate preview <asset.svg> --job <job>`. It takes about 1 s, with no
   Scribus run. It draws the reference's edges over the asset in magenta and reports area, outlines and,
   per colour, where shapes are extra or missing. Rebuild the job only when the asset is right.
4. `plate compare <job> --zoom x,y,w,h` scores one area of the real build the same way.

## Clean joins (flat-colour art)

Where shapes meet, a gap shows the background through it, and printing plates never line up perfectly,
so near misses become visible lines on press. `verify` reports these as `W-SLIVER` (thinner than
`output.min_feature`, 0.6 mm, and at least 3 mm long). Fix them by construction, not by nudging:

- **Shared construction points.** Shapes that meet use the *same* coordinates. Name the key points
  in a comment at the top of the asset (shoulder point, nose line) and reuse them exactly.
- **Overlap, don't butt.** The shape behind extends under the one in front (2-4 px or ~1 mm), so the
  visible edge is the front shape's edge and nothing can open up between them.
- Edges that read as one line (a diagonal through hair, jaw and lapel) must be one line: put the
  points on it exactly, don't eyeball two edges that are "nearly" collinear.
- Intentionally thin art (hairline grids, fine rules): `thin_ok: true` on the element. Codes, brand
  logos and placed .ai/.pdf/.eps artwork are never sliver-checked.
- Watch curves that *almost* touch a straight edge (a circle on a baseline, an arc near a corner):
  they leave thin wedges. Make the contact clear, either overlapping by ~0.5 mm or a deliberate gap.
- Scale `output.min_feature` with viewing distance: 0.6 mm for labels, ~1 mm for posters.
- A finding that is truly intended (a sharp point in the reference) goes in `accepted:` with a reason.
  Never accept to make a warning go away; fix it if you can.

## When to stop

Stop when **all** of these hold, then show the user and let them decide on taste:

- No `E-*` diagnostics (only `E-PLACEHOLDER` if real assets are still owed), and no `W-SLIVER`.
- If the job rebuilds something from a reference image, `reference:` is set in the job and verify reports
  `I-REFERENCE-MATCH` (defaults: 85% of the page matches, and no 1/48 grid cell below 75%). Fix the
  weakest cells first: the overall number hides local failures like a face.
- Any area where details carry the design (faces, hands, logos, lettering) is listed under
  `reference.regions` and reports `I-REFERENCE-REGION`: area **and outlines** (default 90% / 80%).
  Area alone passes a wrong face, because hair and skin are big flat masses; outlines don't.
- You have looked at the proof and can name nothing that is obviously wrong.

Stop **early** and check in when progress stalls: two rounds in a row that raise the weakest region by
less than 2 points, or a fix that just moves the worst region somewhere else. Each round costs a full
build plus image reads, so after ~5 rounds without meeting targets, report the score, show the heatmap
and ask. Don't lower a threshold to pass; say which target you missed and why.

The score measures colour and position, not likeness. Hitting it means "close enough to judge", not
"approved".

Use `plate measure <job> <idA> <idB>` for gaps/alignment and `plate tree <job>` for every frame and ink box.
Report numbers ("gap 2.0 mm", "QR scans as …") rather than impressions.

## Workspaces: start from what exists

Look for a `plate.yaml` above the job. If there is one, jobs inherit:

```
printers/<p>.yaml  ->  brands/<b>/brand.yaml  ->  templates/<t>.yaml  ->  jobs/<JOB>/job.yaml
```

- New job: `plate new jobs/<SKU> --brand <b> --template <t>`, then fill `content:`.
- Change a template element for one job: `patch: { <id>: {...} }`, `remove: [<id>]`, `add: [...]`.
  Don't copy the whole template.
- Brand-wide changes (a colour, a font size) go in the brand kit, not in each job.
- `plate compose <job>` prints exactly what will be built after inheritance. Check it when unsure.
- No workspace yet and the user has more than one job or brand: `plate init`, then build a brand kit.
  See [references/workspace.md](references/workspace.md).

Full yaml reference: [references/yaml.md](references/yaml.md).

## Hard rules

- **CMYK only.** Swatches are `cmyk: [c,m,y,k]` (0-100). When a colour comes from screen design
  (hex/sRGB), run `plate match '#hex'`, use the `best` value, and keep the source as `ref:` so drift is
  checked. Bright magentas, purples and greens can't be printed exactly; record the accepted limit
  with `tolerance:`. See [references/color.md](references/color.md).
- **Never invent facts that will be printed**: UPC/EAN numbers, URLs, prices, legal text, addresses,
  certifications. Use `type: placeholder` (or clearly marked placeholder copy) and list what's needed.
- **Real assets only.** Vector logos (.ai/.pdf/.svg) over raster; photos at 300 ppi at final size.
  AI-generated images are reference only (`plate compare <job> ref.png`) and never placed as artwork.
- **Never draw dielines, safe zones or crop marks.** plate generates them from `trim`.
- **Never hand-edit `out/`.** The yaml is the source; outputs are rebuilt every run.
- Keep text well inside the safe zone visually: on round labels ~7 mm from the cut reads right even
  though the technical minimum is 3 mm.

## Score objects, not just the page

Area agreement hides wrong shapes: icons can be the right colour in the right place and still be
drawn wrong. With a reference, verify scores every element on its own (area and outlines), text on its
ink (width, height, stroke weight, position), and the page in 30 mm cells on outlines. The cells catch
what no element covers: shapes never built, seams between objects. Mark what matters most
`importance: high`, decorations `low`. Fix worst-first: `plate trace` the area, fit circles and ellipses
to the traced points (least squares) rather than eyeballing radii, iterate with `plate preview`, then
rebuild: new shapes meet old neighbours, and the sliver check finds the seams. Keep every drawing inside
its SVG's viewBox (`W-SVG-OUTSIDE-VIEWBOX`). A type warning that says "lighter" or "narrower" at the
right width is a typeface choice: ask before changing a brand style.

## Write down intent

The yaml records what you understood while authoring: every later check and review pass runs against
it. Name elements for what they are (`cup`, not `vec7`). Comment the *why* wherever something could
look like a mistake: deliberate overlaps, intended thin lines, shared construction points, departures
from a reference. Anything a tool must act on becomes a field instead (`thin_ok`, `accepted:` with a
reason). When you hand a review to a subagent, give it the job yaml with its comments, not just images.

## Working with people

- **Meetings and feedback:** write the notes to the job's `notes.md` first and don't change the design
  while decisions are still "proposed". Implement once they're decided, then snapshot.
- **Approval rounds:** placeholders are fine, but list every placeholder in your reply.
- **Explain colour once, plainly**, the first time it comes up: the press has four inks, so every
  screen colour is converted; plate picks the closest printable mix and shows it in a soft proof.
- **Files for printers/manufacturers:** send the press PDF (`out/<JOB>.pdf`, PDF/X-4). For a logo,
  send the original vector file and name the artboard, or extract one page as PDF:
  `qpdf --empty --pages logo.ai 12 -- logo-white.pdf`. White artwork looks blank on white, so say so.

## Gotchas

- **Layer order beats element order.** Everything on `layer: Background` paints under all Content.
  Art that bleeds off the page (and so must skip the safe-zone check) goes on Background *together with*
  whatever it stacks with, in order; otherwise it silently disappears behind other shapes. Preflight
  can't see this. Only the proof shows it.
- **Font sizes from measurements, not guesses.** When matching a reference, compute size from the
  font's advance widths vs the measured text width (fontTools) instead of iterating by eye.
- Shell aliases can shadow tools (`gs` → git). If a command acts strangely, use the full path
  (`command -v gs`, `/opt/homebrew/bin/gs`).
- Previews must be soft proofs (plate's own renders). `pdftoppm` misrepresents CMYK colour badly.
- Scribus can't use variable fonts. Put static instances in the brand's `fonts/` folder and check names
  with `plate fonts <query>`.
- Cloud-synced files (Google Drive, iCloud) may be online-only and unreadable until made available
  offline.
