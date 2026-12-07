# Build log: turning plate into a plugin

Running notes while extracting `plate` from a client packaging repo into a reusable package +
agent skill + plugin. Raw material for a blog post; written as we go, dead ends included.

## 2026-12-04 — starting point

- plate lived inside a private client repo (`tools/plate/`): three Python files
  (~1,500 lines), run as a `uv` inline script. One real job built with it: a 127 mm circular lid label,
  ten versions, one meeting's worth of changes, a partner logo and a scannable QR.
- What made it work, and what we want to keep: one yaml as the source of truth, a real print engine
  (Scribus → PDF/X-4), preflight with stable error codes an agent can act on, and soft proofs the
  agent actually looks at after every change.
- What did not generalise: every job file repeated the brand's swatches and type styles (~60% of the
  POP job yaml was house style); history snapshots were manual copies; the agent's rules lived in a
  repo-specific CLAUDE.md and in the agent's private memory.

## Decision: three layers, not one skill

Asked "should this be a skill?" — answer: the skill is only the method. Split into:

1. **Engine** — an installable CLI (`pip`/`uv tool install`). Deterministic, no brand knowledge.
2. **Workspace** — brands, printers, templates, jobs. Jobs *inherit*.
3. **Skill** — the working loop and rules for the agent, in the open Agent Skills format (`SKILL.md`).

Why not MCP: every harness can already run a CLI, and the first attempt at this project (driving
Scribus over an MCP server, one call at a time) failed precisely because state didn't survive between
calls. One CLI call = one complete, reproducible build.

## Decision: ship one folder, two manifests

Checked the plugin landscape (Dec 2026):

- **Agent Skills** (`SKILL.md`) is the portable unit — read by Claude Code, Codex, Cursor, Copilot,
  Gemini CLI and more.
- **Plugins** are where harnesses still differ. The vendor-neutral *Agent Plugins 1.0* spec
  (Aug 2026) wants `plugin.json` at the root (+ `$schema`); Claude Code wants
  `.claude-plugin/plugin.json`. They don't collide, and both point at the same `skills/` folder.
- Agent Plugins only standardises skills + MCP; commands and hooks are Claude-Code-only. So the skill
  must stand on its own, with nothing important hidden in slash commands.

Result: `plugin.json` + `.claude-plugin/plugin.json` + `skills/plate/` in the same repo. If the
formats converge, delete a file.

## Extracting the engine (same day)

- Moved the three files into `src/plate/` with a `pyproject.toml` and a `plate` console script.
  Changes needed to stop being a script inside one repo: relative imports; a cache dir in
  `~/.cache/plate` instead of next to the code; find Scribus via `SCRIBUS_BIN`, the macOS app path, or
  `scribus` on PATH; find the press ICC via `PLATE_PROFILE_ICC` or the Scribus install.
- Added `plate doctor`, which checks every external dependency (Scribus, Ghostscript, poppler, qpdf,
  zbar, the ICC) and prints the install command for anything missing. That's the first thing a new
  agent should run.
- Gotcha: on my machine `gs` and `ls` are shell aliases (git status / eza), so ad-hoc shell commands
  broke while plate itself (which calls binaries via `subprocess`) didn't. Agents inherit your shell
  profile. Worth a line in the skill: call binaries by full path when a command behaves strangely.

## Inheritance: brand → printer → template → job

The biggest change. A workspace is any folder with a `plate.yaml`; jobs pick `brand:`, `printer:` and
`template:` by name and the composition is a plain merge (later wins, dicts merge, lists replace).
Templates expose `{{slots}}` filled from a job's `content:`, and jobs can `patch`, `remove` or `add`
template elements by id instead of copying them.

To make one template serve many brands, templates use **swatch roles** (`Primary`, `Accent1`…`Accent4`,
`Muted`, `Paper`, `Tint`) and **standard style names** (`title`, `subtitle`, `tagline`, `bullet`, `body`,
`url`, `small`, `cta`, `prize`, `cta_sub`, `fine`); each brand maps roles to its own swatches with
`swatch_aliases`, and logos are referenced by name (`logo: primary`) from the brand's `logos:` table.

`plate compose <job>` prints the fully merged job, so you (or the agent) can always see what will
actually be built. No hidden magic.

**The regression test that mattered:** re-expressed the real POP label as
`printer: iso-coated-v2` + `brand: too` + `template: circle-lid-127` + 40 lines of content, rebuilt it
with the packaged engine, and rasterised both press PDFs at 300 dpi in CMYK:

    pixels differing: 0 of 3097600   max diff 0

The job file went from ~130 lines to ~40; the house style now lives once in `brands/too/brand.yaml`.

## The skill

`skills/plate/SKILL.md` is about 100 lines: setup (`plate doctor`), the loop (edit → verify → fix `E-*`
→ **look at the proof** → snapshot), how to use a workspace, hard rules (CMYK only, never invent printed
facts like UPCs/URLs/legal copy, real assets only, never draw dielines), how to work with people
(meeting notes before changes, list every placeholder in approval rounds, explain colour once), and
gotchas. Details live in `references/` (yaml, diagnostics → fixes, colour, workspaces & brand kits),
loaded only when needed.

Most of the skill came from *corrections during the real job*, not from planning: "text 3 mm from the
cut looks too close", "the previews' colours are wrong", "don't change the design while it's only a
proposal", "white logos look blank, say so". The skill is a distillation of a working relationship.

## Demo brand, and the template proving itself

Public repo = no client assets. Made a fictional brand, **Fernleaf Paper Co.**: colours picked in hex
and matched with `plate match` (all ΔE ≤ 0.4), a leaf + wordmark logo generated as pure vector SVG
(text converted to outlines with fontTools, so it needs no font to render), Montserrat under the OFL.

Then built a washi-tape tin lid from the *same* `circle-lid-127` template as the client job. First
verify:

    E-COLLISION  Ink of 'title' overlaps 'logo' around (60.1, 21.3)mm.

The Fernleaf logo is taller than the original brand's, so at the template's 40 mm width it ran into
the title. A two-line `patch: { logo: { w: 28, y: 9 } }` in the job fixed it, with the template unchanged.
That's the whole pitch in one diagnostic: the agent didn't need to *see* the overlap to know about it,
and the fix was a reviewable diff.

## Packaging details

- `pyproject.toml` (hatchling), console script `plate`; installs with
  `uv tool install git+https://github.com/ozzyonfire/plate`.
- Two manifests side by side, plus `.claude-plugin/marketplace.json` so the repo is its own Claude Code
  marketplace. `claude plugin validate .` passed (only an optional icon warning left).
- 7 composition tests run without Scribus (pytest); the barcode/QR fixture still builds and scans.
- Scrubbed the repo of client data before going public. The old test fixture had the client's real
  UPC and URL in it, which was easy to miss.

## Stress test: a Bauhaus poster from an AI-generated image

The challenge: here's a poster image (AI-generated, 1055 × 1491 px), now make a print PDF of it.
Dense Bauhaus layout: half discs, quarter circles, arches, a geometric portrait, eleven icons, five
lines of display type.

**Rule one held:** the image is reference only. It was never placed in the PDF. Everything was rebuilt
as vector: live text, plate shapes, hand-drawn SVG icons in the palette. `plate compare` puts the build
next to the reference for checking.

**What it exposed in the engine:** plate could only draw rectangles, ellipses, lines and text. A Bauhaus
poster is mostly arcs and wedges. So plate got a new element, `type: path`: SVG path data in page
millimetres with a swatch fill and/or stroke. Internally each path becomes a tiny SVG whose bounds match
the shape, imported 1:1 with colours mapped to CMYK swatches, so preflight still measures each shape's
own ink. Optional `x`/`y`/`scale` let you keep path data in any unit. Here the paths stay in the
reference's pixel coordinates with `scale: 0.398104` (mm per px), so the yaml numbers match what you
measure on the image.

A bug from that conversion is worth telling: my first attempt converted pixels to mm by multiplying every
number in the path data, which also multiplied the SVG arc *flags* (`1` → `0.4`). plate rejected the
path with E-SPEC. `scale:` was the right fix anyway.

**The loop, honestly:**

1. *Measure.* Gridded the reference, sampled the palette, `plate match`ed it. The red is out of CMYK
   gamut (best ΔE 6.9), so it got a recorded `tolerance`, the same physical limit as a brand magenta.
   A2 was the obvious size: the image is exactly √2, the A-series ratio.
2. *First build:* the composition was right immediately, but preflight caught 6 safe-zone and 6
   collision problems. The title ran off the page ("OZZYONFI…") and three lines wrapped. I had guessed
   type sizes by eye.
3. *Stop guessing:* computed each font size from the font's own advance widths so every line matches
   its measured width on the reference (fontTools on the system Futura/Avenir Next): title 142pt,
   tag 57pt, lede 63pt, motto 54pt, band 71pt. The title needed 160pt with −80 tracking to match both
   width *and* cap height (the reference's letterforms are narrower than Futura Bold).
4. *A bug no check could catch:* to let the portrait bleed off the left edge without tripping
   E-SAFE-ZONE, I moved it to the Background layer, and it disappeared **behind the red disc**.
   Layer order outranks element order. Preflight was green and the proof was wrong. Lesson for the
   skill: anything that should stack with bleeding art goes on the same layer, in order. And always
   look at the proof.
5. *Compare:* side by side with the reference, then two visual fixes no rule would flag (rounder back of
   the head, a cream outline separating the gamepad from the black block behind it).

Result: a press-ready A2 PDF/X-4 with 0 errors and 0 warnings, editable as 55 lines of yaml + 11 small SVGs.
Five builds from start to green.

What I'd add next because of this: a `plate measure`-style tool that samples the *reference* (colours,
text widths → font sizes) so step 1 and 3 aren't ad-hoc scripts; and a warning when a Background item
is painted over Content-intended art, since "it vanished" is a real failure that preflight can't see yet.

### Second pass: when should an agent stop?

The user's verdict on the first poster: "pretty good… this needs another pass before it is
acceptable." Fair, and it raised the real design question: **the agent had no definition of done
beyond "preflight is green".** Preflight says the file will *print*; nothing said whether it looks like
what was asked for. So I stopped when it felt finished, which is not a rule.

**What changed in plate:** a job can now declare its reference image:

```yaml
reference: { src: assets/reference.png, min_match: 0.85, min_region: 0.75 }
```

`plate verify` then scores the soft proof against it: both images are shrunk and blurred (so paper
grain and anti-aliasing don't count), compared in CIELAB, and a pixel "matches" if the reference has a
colour within ΔE 12 *somewhere within 3 mm*. That slack matters: without it, a shape 2 mm off was
punished along every edge and the first poster scored a misleading 66%. With it, 88%.

Two numbers, because one lies. The overall score was already 88% while the face, the worst part, was
invisible in the average. So the page is cut into a 6 × 8 grid and the **weakest cell** must also pass
(75%). verify reports `W-REFERENCE-MATCH-LOW` naming the worst cells in millimetres, and writes a
heatmap (`out/compare-heat.png`, magenta = different) that the agent reads instead of guessing.

**The stopping rule** (now in SKILL.md): stop when there are no errors, both reference targets pass,
and the agent has looked at the proof. Stop *early* and ask when two rounds in a row raise the weakest
cell by less than 2 points, or a fix just moves the problem elsewhere. Never lower a threshold to pass.
And the score means "close enough to judge", not "approved": it measures colour and position, not
likeness.

**How the second pass went (weakest cell / overall):**

| round | change | weakest | overall |
|---|---|---|---|
| 0 | first poster, scored | 56% (people icon) | 88% |
| 1 | redrew portrait shoulders + people icon | 45% (A4) ↓ | 89% |
| 2 | hair, neck, mouth | 59% | 90% |
| 3 | closed gaps, longer yellow strip | 63% | 90% |
| 4 | **sampled the reference's colours along rows** instead of eyeballing; rebuilt shoulders | 71% | 92% |
| 5 | cloud arch height, black block width | 74% | 92% |
| 6 | made the red disc a true circle | 72% ↓ | 90% ↓ (regression, reverted) |
| 7 | kept the ellipse, painted the neck cream instead | **75%** ✓ | **92%** ✓ |

Round 1 is the argument for the per-region score: the overall number went *up* while the portrait got
visibly worse, and only the weakest-cell number caught it. Round 6 is the plateau rule in action: a fix
moved the worst region from the shoulder to the top of the head, so I reverted it and found a fix
that didn't trade one region for another. The biggest jump (round 4) came from replacing judgement with
measurement: printing the reference's colour classes along a few pixel rows beside the build's showed
exactly which shape was in the wrong place.

**Token cost** (from Claude Code's transcript, Opus 5.5):

| | model calls | output tokens | input tokens processed | of which cache reads | wall time |
|---|---|---|---|---|---|
| first poster | 25 | 46k | 7.0M | 6.7M (95%) | 16 min |
| second pass (incl. building the scorer) | 29 | 40k | 7.7M | 7.6M (98%) | 11 min |

Almost all of it is the conversation being re-read on every call (cached context), not new work: each
round is a build plus one or two image reads on top of a long context. Two practical consequences:
images and long JSON outputs are the expensive things to put in context, so the scorer prints one line
and the heatmap is read only when needed; and a fresh session (or a subagent) per design pass would be
far cheaper than one long conversation, which argues for the job folder holding all the state.

### Third look: why is the person so hard? (discovery)

The user, after the second pass: "you really need to work on the person, the details are all wrong."
The score said 75% in the weakest cell, a pass. The face was still wrong. Before touching it, we asked
*why* this is hard, and whether it's the plugin, the workflow or Scribus.

**It isn't Scribus.** SVG paths import fine; Scribus will draw any geometry it's handed. The problems
are in how the agent draws and how plate checks:

1. **Drawing blind.** The portrait was ~15 overlapping polygons written as raw SVG coordinates, each
   point estimated from a downscaled image, then a full ~1 minute build to see the result. That works for
   bars, type and simple icons. A face is unforgiving: a few mm off in the nose, glasses or beard line
   reads as "wrong person". The best jump in the second pass came from *measuring* (printing the
   reference's colour classes along pixel rows), not from looking harder. Agents are much better with
   numbers than with eyeballing pictures.
2. **The score can't see a face.** It shrinks the page to ~300 px, blurs it, grades a 6 × 8 grid with
   3 mm slack. Glasses, ear, mouth and beard edge are a few blurry pixels at that scale. The metric was
   honest about the page and blind to the part that matters most.
3. **A slow, coarse loop.** Every tweak to one icon rebuilds the whole poster through Scribus.
4. **Missing drawing primitives, in plate not Scribus:** no boolean path operations (a designer builds
   "head minus glasses", the agent had to compute every intersection by hand), no clipping, no quick
   way to look at a single asset.

**What to build:**

| tool | fixes |
|---|---|
| `plate trace ref.png --region … --palette …` | per-colour outlines with exact corner coordinates: measure, don't estimate |
| `plate compare --zoom … --overlay` | the reference's edges drawn over the build at full resolution |
| `reference.regions` (e.g. face at 90%) | small areas scored at high resolution, reported per colour as shape overlap and offset in mm |
| `plate preview asset.svg` | one asset rendered in under a second |
| boolean ops on `path` | build shapes the way a designer does |

**Open policy question:** is tracing the AI reference allowed? The rule "AI images are reference only,
never placed" exists because AI artwork can be low quality, unprintable or of unclear ownership. Two
readings: (a) *measure only*: the trace supplies coordinates and corners, the agent still authors every
shape; (b) *traced geometry allowed*: outlines are simplified, recoloured to CMYK swatches and cleaned
up. For a design that is the user's own idea from their own prompt, (b) seems reasonable, but it's the
user's call and must be written into the skill either way. Default until decided: (a).

### Third pass: measure, don't eyeball (what actually fixed the face)

Built the tools from the discovery list, then redrew the person with them.

- **`plate trace`** turns a region of the reference into per-colour outlines with corner coordinates
  (pixels classified to the nearest palette colour in CIELAB, smoothed, contours simplified with
  OpenCV). The whole portrait came back as 21 clean regions. The hair, beard and glasses are *one*
  black shape, which is how the illustration is actually built.
- **`plate preview asset.svg`** renders one SVG in about a second (PIL, no Scribus), composites it on
  the reference and draws the **reference's edges in magenta on top**. That single picture showed every
  problem at once: face too narrow, glasses a small rounded square instead of a thick frame with a brow
  bar, ear too far left, beard the wrong shape. Six rounds of build-and-squint had never shown that.
- **`reference.regions`** scores small areas (here the face) at ~4 px/mm, per colour, and reports
  where shapes are extra or missing in mm.

The portrait was rewritten from the traced corners in painting order: one black silhouette, then four
cream pieces cut the forehead, cheek, lens and mouth out of it, then a circle for the ear. The glasses,
beard line and ear edge are simply the black left between the cream pieces, as in the reference.
Policy used: *measure only*. The shapes are authored (true circle, chosen corners, painting order),
but they follow the traced corners closely. Honestly, the line between "measured" and "traced" is thin,
and it's still the user's call which rule plate should state.

**The metric was blind, and we proved it.** Scoring the old face in the full build gave **93%, a
pass**, for a face the user had rightly called wrong. Area agreement is dominated by big flat masses
(hair, skin). What people see is *outlines*. So regions now also report an outline score: an F-score of
colour boundaries, i.e. how many of the reference's edges the build reproduces within 1 mm, and vice
versa.

| portrait | area | outlines |
|---|---|---|
| v1 (first poster) | 74% | 23% |
| v2 (second pass) | 86% | 38% |
| v3 (traced corners) | 99% | 94% |

(preview scores, within the portrait asset.) In the real build the face region is 97% area and
86% outlines, against targets of 90% and 80%.

**A bug worth a paragraph.** While testing the outline score, black came back as "0% overlap". The
culprit: Pillow stores CIELAB a*/b* as *signed* bytes. `getpixel()` returns them offset by 128, but numpy
sees the raw two's-complement values. The image scorer decoded numpy's values as offset-128, so any
colour near a* = 0 or b* = 0 (black, greys, near-neutrals) was scrambled: black looked like a vivid
blue-green. `plate match` and the swatch drift check read colours with `getpixel` and were always
correct, so the client's printed colours were never affected. **The page scores in the second-pass
table above were computed with the bug**, so treat them as rough. Re-scored, the poster is 94% overall.
I first misdiagnosed it as "LittleCMS breaks near black" and nearly shipped a hack. Printing the same
pixel through both read paths settled it in one command. There's now a regression test.

**One more lesson on numbers vs pictures.** The scorer said the ear was off, and my first move
(lower, smaller) made it worse. The numbers said *where*, not *how*. One zoomed overlay showed the ear
was simply a bigger circle (r 38, not 32) that merges into the neck. Use both: numbers to find the
problem, the overlay to understand it.

**Token cost of this pass** (Opus 5.5): the diagnosis discussion was 1 call (120k processed, 2.6k
output). Building trace/preview/regions, finding the Lab bug and redrawing the portrait took 43 calls,
51k output tokens and 7.0M processed (98% cache reads), over 12 minutes. About the same as each earlier
pass, but this one fixed the face and left three reusable tools behind.

### Fourth pass: clean joins, and looking at two levels

The user: "definitely an improvement. I still see some gaps… bauhaus has distinct clean lines and
shapes… your version has gaps where the lines are continuous during transitions to other shapes and
colours. Maybe we need to do previews at different levels."

They were right, and the full-page proof couldn't show it. Zoomed in, the portrait had red slivers along
the neck diagonals, a cream hairline between the yellow and the blue, and a thin double edge down the
nose. **Cause:** each shape was traced on its own, so where the reference has *one* line (the diagonal
through hair, jaw and lapel; the nose profile) the build had two or three nearly matching edges, and
the red disc behind showed through the gaps. On flat-colour art a 0.4 mm near miss reads as a mistake.
On press it gets worse, because the four printing plates never line up perfectly.

**What changed in plate:**

- **`W-SLIVER` in every `verify`.** The artwork is rasterised to exact CMYK with no anti-aliasing, so
  every pixel *is* a swatch. Any colour region that vanishes under a 0.6 mm morphological opening and
  is ≥ 3 mm long is a sliver. The warning names the colour, what's on either side and where. It found
  13 on the poster, including ones nobody had noticed (a 0.6 mm blue edge where an arch stopped short
  of a black rule, a gamepad floating 0.6 mm above its baseline).
- **`plate look`**, the two-level view the user suggested: the whole page next to automatic zoom tiles
  on every warning and reference region (plus any `--zoom`). It's one image, so one read sees both the
  composition and the millimetre defects.
- **The fix is construction, not nudging**, now in the skill: shapes that meet share *exact*
  coordinates (named in a comment: shoulder point P, nose line…), and the shape behind extends under the
  one in front ("overlap, don't butt", which is also basic trapping). One rewrite with eight named
  construction points cleared all 13 slivers without changing the face score.

**False-alarm test.** Run on the demo label and the real TOO lid, the new check flagged 7 and 18
"slivers", every one inside a QR code or a logo. QR modules are *meant* to be ~0.7 mm, and logos are
finished artwork that isn't ours to redraw. Codes, brand logos and placed .ai/.pdf/.eps files are now
excluded (plus `thin_ok: true` for intentional hairlines like the poster's blueprint grid). Both labels
went back to exactly their previous results. Without real jobs to run against, this check would have
shipped noisy.

**Not built yet:** edges that should line up *across a gap* (two shapes on the same invisible line)
can't be caught by a sliver check. That needs vector geometry: collect every straight edge and flag
pairs that are nearly, but not exactly, collinear. That's the natural next "construction" check, maybe
with named points in the yaml itself (`points: { P: [85, 616] }`, `d: "M $P L …"`).

**Tokens:** 20 calls, 33k output, 4.5M processed (98% cache reads), 8 minutes.

### Fifth pass: a tile scan, done by a subagent

The user asked whether we sweep the page in square tiles. We didn't: we looked at the whole page and at
zooms that some check pointed to, which only finds the defect types a check already knows about.

**`plate look --tiles`** cuts the trim into overlapping squares at a fixed detail level (100 mm tiles at
0.2 mm/px, 10 % overlap: 35 tiles on the A2 poster), skips flat-colour tiles, packs six per contact sheet
with grid labels, mm ranges and 10 mm ticks, and writes `coverage.json`. It takes about a second.

**The experiment:** the scan was handed to a subagent in a fresh context (Claude Code's read-only
Explore agent), so the six images never entered the main conversation. The user's worry was that a
subagent might change other parts of the document. So instead of trusting the instruction, we
fingerprinted the repo before and after (git status plus a hash of every file). Result: unchanged. The
subagent made exactly six Read calls and nothing else. As a control, I read one sheet myself and wrote
my notes down before the subagent reported.

**What it found** (17 findings, every one checked at high zoom before fixing):

| | |
|---|---|
| real, fixed | 14: a yellow strip down the page edge, rules running past or stopping short of the lines they meet, a 1.4 mm step between blocks, two red elements not sharing a bottom edge, title letters touching ("OZZY"), a compass arc poking through its legs, a near-tangent rule, the server icon's seams, a tight 0.7 mm gutter, and the cloud off-centre in its arch |
| real, and my own regression | the "overlap, don't butt" fix from the last pass poked 1.6 mm out below the portrait; at 1.6 mm wide it was too big for the sliver check |
| **real, and an engine bug** | "the node isn't centred on its trace". Measuring showed every *stroked* `path` was shifted up-left by exactly 2 × stroke width: Scribus places imported SVG by its drawn geometry and ignores the padded viewBox. Fixed with an invisible frame rect (the same trick the SVG assets already used). No review of the code had caught it. |
| wrong | 1 (text "not centred" in its box: it is) |
| faithful to the reference | the off-centre cloud: the AI reference has it 5 mm off. We centred it anyway (clean geometry wins) and widened the arch's gutter so the reference score still passes |
| missed by the subagent | 2 that my control read caught (a yellow strip under the robot box, a cream line under the red bar) |

I also wrongly dismissed one subagent finding (the server corner) on first look. The sliver check found
it again at a wider threshold. Three independent views (agent, checks, me) each caught things the others
didn't.

**Tuning the sliver check with real data.** Running it at 0.6 / 1.0 / 1.5 / 2.0 mm on the poster gave
7 / 11 / 27 / 47 findings. At 1.0 it caught two confirmed defects the default missed. From 1.5 up it
flagged deliberate design (2 mm rules, outlines). So `min_feature` scales with viewing distance: 0.6 mm
for labels, 1.0 mm for this poster.

**Accepted findings.** One remaining sliver was a sharp point under the nose that is in the reference.
Rather than lowering a threshold, a job can now list `accepted:` findings with a code, a box and a
*required* reason. They become `I-ACCEPTED` and stay in the report. `E-*` errors can't be accepted.

**Cost:**

| | calls | output | processed | time |
|---|---|---|---|---|
| subagent scan (6 sheets) | 2 | 29k | 96k | 5 min |
| main session: build the scan, verify 17 findings, fix everything | 33 | 46k | 9.6M | 16 min |

The subagent's whole scan processed about 1 % of what the main session did, because it started with an
empty context. That's the strongest argument so far for splitting work this way: hand an image-heavy
read to a fresh, read-only agent, then *verify* what it returns in the main session.

### Insight: the yaml is where the understanding gets written down

Looking at a paired tile of the controller and the mug (build | AI reference | reference outlines over
the build: `docs/images/paired-tile-controller-mug.png`), the user asked whether this means the agent
has to understand the poster semantically to know which parts to compare. My first answer was "no,
the yaml already has the structure: every element has a name and a frame, so per-object checks come
for free".

The user's reply was sharper: *an agent wrote that yaml, so at some point it understood it was drawing a
coffee mug.* Exactly. The understanding happens **once, when the job is authored**, and the yaml is
where it gets written down. After that, every build can be re-checked against the same named things,
cheaply and repeatably, without anyone or anything having to understand the image again. It's the
same pattern as code and tests: understanding happens while writing, and tests record it so every
later change is checked against it.

That points to letting the author record a little more of what it knew at that moment:

```yaml
- id: cup
  type: vector
  src: assets/cup.svg
  ref_box: [312, 368, 100, 100]   # where this object is in the reference
  importance: high                # how much it matters to the design
```

`ref_box` removes the weakness of comparing an object's *own* box with the reference (a drifted
object would be compared with the wrong patch). `importance` lets checks rank the face and the mug above
a background wedge. Neither needs a vision model at check time.

Three layers of looking, each covering what the others miss:

| layer | driven by | catches |
|---|---|---|
| whole page | nothing | balance, composition |
| objects | the recorded understanding: ids, frames, `ref_box`, `importance` | wrong shapes (face, controller, mug) |
| grid tiles | coverage | defects between objects, engine bugs, things nobody named |

Per-object outline scores on the poster at this point: the portrait 80%, and every icon 6-70% (cloud 6%,
robot 26%, server 34%, controller 45%, mug 54%). Area scores were 69-96%, which is why nothing had
flagged them: right colours in roughly the right places, wrong shapes.

**And the comments pay off too.** (The user's point.) A yaml comment is the author's *why*, and the
recurring question in every review pass is "deliberate or accidental?":

- `# hairline grid is the design` (+ `thin_ok`) meant the grid's 0.28 mm lines never became a finding.
- The construction-points header in `portrait.svg` (P = (85, 616) shared by five shapes) tells any later
  editor which coordinates must move together.
- `# starts under vrule_right: overlap, don't butt` explains an overlap a future "tidy-up" would undo,
  bringing the gap back.
- The tile-scan subagent's only hedge, "the cup handle sits apart, *may be intended*", is exactly a
  place where intent was never written down. A one-line comment would have settled it.

Rule of thumb: what a **tool** must act on becomes a field (`thin_ok`, `accepted:` + reason, `ref_box`,
`importance`); what a **reviewer** (agent or person) needs to judge goes in a comment. And reviewers
should get the yaml, comments included, alongside the images.

### Sixth pass: score every object, redraw the worst

The user pointed at the controller and the mug: "the details are all wrong". No check had caught it,
because nothing compared *icons* with the reference. The page score uses 70 mm cells that mix several
objects, the only declared region was the face, and the tile-scan subagent never saw the reference.

**Per-object scores in `verify`.** An element with `importance: high | normal | low` (the recorded
understanding from the insight above) is compared with the reference in its own box, on area and
outlines. The page is rendered once and every object is cropped from it. Result before redrawing:

| | robot | server | compass | controller | mug |
|---|---|---|---|---|---|
| outlines, pass 5 (by eye) | 16% | 37% | 51% | 34% | 44% |
| outlines, pass 6 (traced) | 89% | 95% | 87% | 96% | 87% |

(Preview scores, from `docs/images/icons-before-after.png`. The full-build numbers in `verify` are
within a few points.)

Each icon took one trace, one redraw from the traced corners, and one or two one-second previews. The
same method that fixed the face, applied to the rest. What the overlays showed was wrong: the robot's
head was 20 % too narrow; the server was three slabs fused together, not three units each with a
slanted side panel; the compass had an arc between its legs that the reference doesn't have; the
controller was a squared-off pill, not a bell with flared grips; the mug was a squat half-disc with a
detached C for a handle.

**Replacing parts breaks joins.** Seven new slivers appeared when the redrawn icons met the existing
grid. The reference's pixel coordinates are close to, but not exactly on, the poster's construction lines
(the row's baseline at 449.86 mm, the black blocks' edges). Each was fixed by snapping the icon to the
neighbour's coordinate, or by overlapping under it. That's what the sliver check is for: local redraws
are safe because it checks every join again.

**Another Scribus placement bug, now a check.** One sliver was a 1 mm black line under the whole robot.
Cause: I had drawn the head 2 px wider than the SVG's viewBox. Scribus places SVG by what is drawn, not
by the viewBox (the same root cause as the stroked-path bug in pass 5), so the robot was scaled down
1.4 % and shifted. `W-SVG-OUTSIDE-VIEWBOX` now flags it. Run on the whole poster, it also found that
`people.svg` overflowed its viewBox by 1.5 px, as had the pass-5 compass (3 px) and controller (1 px),
which helps explain why they never lined up.

**The redraw also exposed an old fudge.** With the server moved to where the reference has it, the blue
quarter-disc showed its radius was 26 px too big. It had been hidden under the old server. The reference
leaves a clear cream gap there.

Left for later (all still warn): the people group 44 %, the wrench and screwdriver around 55 %, the monitor
69 %, the portrait 84 % (target 85 %), and the cloud 6 % (moved on purpose: centred in its arch).

**Cost:** 34 calls, 41k output, 6.6M processed (main session, no subagent).

### Seventh pass: the rest of the objects, and two departures on purpose

The user, looking at the redrawn icons: *"I actually like your interpretation of the screwdriver better
than the reference."* That's the most useful sentence of the whole experiment. The reference is a guide,
not the spec; the person is the spec. The decision now lives in the job, next to the other deliberate
departure (the centred cloud):

```yaml
accepted:
  - { code: W-REFERENCE-OBJECT-LOW, item: screwdriver, reason: "the client prefers our screwdriver to the reference's (pass 6 review)" }
  - { code: W-REFERENCE-OBJECT-LOW, item: cloud, reason: "centred in its arch on purpose (pass 5); the reference has it 5 mm off-centre" }
```

The score is still reported and the reason travels with it, so a future pass, or another agent,
knows not to "fix" either.

Then the same trace-and-redraw method on everything else that warned:

| object | outlines before | after | what was wrong |
|---|---|---|---|
| wrench | 27% | 100% | a round head; the reference has an open jaw with a U-slot and a handle 40 % wider |
| monitor | 67% | 100% | bezel line too thin and too far in, glyphs too big and too heavy |
| people | 44% | 87% | bodies too small and set too high, the yellow/blue split in the wrong place, the third figure behind instead of in front, a cream outline twice as thick as the reference's, and the red and black arches behind them the wrong shapes (both turned out to be ellipses, not circles; the red one lopsided) |
| portrait | 83% | 88% | nothing new: see below |

**Two measuring lessons.**

1. *Preview alone misled on a group.* The people SVG previewed at 53 % because the red arch behind it
   is a separate element and isn't in the preview. The full build is the only fair judge when an
   object's look depends on its neighbours.
2. *Know what the score is counting before you chase it.* The portrait sat at 83 % for two passes. A
   per-colour breakdown showed the reference has a 4 mm paper border down its left edge (the AI image's
   margin), while our art runs into the bleed: 241 mm of "wrong outline" that no redraw could fix. I
   first tried moving the red disc 7 mm (a parameter search suggested it). The score didn't move, so I
   reverted it. The honest fix was `ref_box` on the portrait, so the comparison skips the border, with a
   comment saying why. It's a fine line: moving the measuring box until a test passes is the classic
   way to lie to yourself. What makes it legitimate is that the excluded strip isn't artwork in the
   reference, and the comment says so.

**A bug that had been there all along.** After cleaning `out/`, verify crashed: the sliver check and
the object scores read `tree.json` (the build's geometry) *before* this build wrote it. So on every
earlier run they had used the **previous** build's positions. That's why a moved icon's first
verify could score it in its old place. Now the geometry is written first.

**Seams again.** Every redraw left new hairlines where it met its neighbours (a red edge beside the
third figure's body, a half-covered outline). The sliver check caught each one, and each fix was a
coordinate snap or a deliberate overlap, with a comment.

**Result:** `verify` has 0 warnings and 14 info. Every scored object passes or carries a stated reason.
Page match is 96 %, the face 97 % / 85 %.

**Cost:** 33 calls, 32k output, 5.4M processed (main session).

**Totals for the poster stress test**, from the first build to here: seven passes. The tools grew out of
what each pass couldn't see: reference scores, regions, trace and preview, the sliver check, `look`,
tile scans with a subagent, per-object scores, accepted findings, and two Scribus placement traps
turned into a fix and a check.

### Eighth pass: checks for what nobody marked

After pass 7 every scored object passed, and the poster still wasn't right. The user: *"what is left to
do to catch the other issues? It's still not perfect."*

The honest answer: the remaining mistakes were all in places no check looked. Per-object scores
covered the 11 objects I had given an `importance`. Text, background shapes, and anything never built
at all were left to the page score, whose 70 mm cells average small mistakes away. Scoring the page by
hand in 30 mm cells on outlines found five clear misses in a minute: the title's typeface, a yellow
wedge that had never been drawn, and three background shapes in the wrong size or place.

So two checks went into `verify`:

1. **Every element is scored by default** when there's a reference (`importance: low` opts out;
   page-sized backgrounds are left to the page score). **Text is scored on its ink**: the width and
   height of the inked text, its mean stroke thickness (2 × area / perimeter, which doesn't depend on
   size), and its position, all compared with the same box of the reference. Letterforms in an
   AI-generated reference are never a real typeface, so text skips the outline target and the type
   check judges it instead.
2. **A 30 mm outline grid.** Every cell of the page is scored on outlines. Text frames, accepted objects
   and the reference's own paper border (`margin`) are left out, and the worst cells are listed, each
   with the elements in it and where colour is missing or extra. This is the only layer that can find
   a shape that isn't an element yet.

The first run: 32 warnings. Four were the tool being wrong, and fixing those was most of the work:

- Cream text on a red bar: the 3 mm padding round a text frame caught the cream page beside the bar,
  so the tag "grew" 63 %. Fix: colour regions touching the box border are background, if they're
  solid or a thin strip along the edge.
- The first version of that fix also threw away the title's "E", which touches the vertical rules in
  the reference. Ragged paper at the band's top edge then broke it a second way. Three rules later it
  holds; each failure is a test case now.
- Cells inside the title flagged letterforms (already judged by the type check), and cells round the
  cloud flagged a departure the user had accepted. Both are now masked out of the grid.

**The title.** The type check said: same width, **26 % shorter, 22 % lighter strokes**. That's the
signature of a condensed face, not a wrong size. The user agreed to switch the display style from Futura
Bold to Futura Condensed ExtraBold. That's a brand change, so I asked first. Three builds tuned size,
tracking and position to: width 99 %, height 98 %, weight 101 %, offset 0.0 mm.

**The shapes.** Every fix was `plate trace` on the flagged area, then a least-squares fit to the traced
points instead of eyeballed radii:

| element | what the checks said | what it was |
|---|---|---|
| top-left corner | cell: yellow missing | the red disc is an ellipse 24 mm wider and 12 mm further left than first measured (18 points, residual ≤ 4 px), and the yellow strip's top follows the disc's own arc. That *is* the wedge |
| yellow half-disc | cell: extra yellow | circle r 200 px centred at x 576, not r 215 at 590 |
| yellow quarter-disc | outlines 55 % | ellipse 194 × 172 px, not a 200 px circle |
| cup panel / red post | red post area 53 % | the black panel starts 14 mm further right; only a cap bar crosses the post |
| tag bar | cell: red missing | runs to the edge like the blue strip; 1.6 mm taller |
| red L | outlines 27 % | inner corner radius 95 px, not 50 |
| arch | outlines 56 % | circle r 108 centred 19 px right of ours; its right side runs under the rule |
| red strip, node, cord, low rule, tag and band text | small misses | traced positions and sizes |

Each redraw left a seam, as always, and the sliver check found all three.

![pass 7, pass 8 and the reference, in the areas the new checks flagged](images/pass8-before-after.png)

**Result:** 13 warnings left, from 32. Page match 98 % (was 96 %). All five text elements match the
reference's type. What remains I've left unaccepted for the user to judge:

- the red disc edge off by 1–2 mm in places (the reference's disc isn't a true ellipse)
- details inside the portrait
- the wire under the arch
- the reference's bottom-left border
- six objects a few points under 70 % outlines

**What this pass shows.** Per-object scoring only covers the objects someone thought to name, so it
misses what nobody marked. The grid needs no names, so it catches the unmarked. The type check turns
"looks a bit light" into a number you can act on, and the number shows when a choice belongs to the
person, as the typeface did.

**Cost:** 65 calls, 67k output, 8.2M processed (main session).
