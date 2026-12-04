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
