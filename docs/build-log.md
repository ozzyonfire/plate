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
