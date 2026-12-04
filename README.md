# plate

**Print design as code, for agents and people.** Describe a label, box or card in yaml. `plate` compiles
it through [Scribus](https://www.scribus.net/) into a real **PDF/X-4 press file** (CMYK and spot colours,
bleed, crop marks, embedded fonts, a dieline plate), then preflights it with stable error codes an
agent can read and fix, and renders a colour-accurate soft proof to look at.

![A label built from the demo workspace](docs/images/fern-tin-127-proof.png)

```yaml
# jobs/FERN-TIN-127/job.yaml: the whole job
brand: fernleaf                 # swatches, type styles, logos
template: circle-lid-127        # layout with {{slots}}
content:
  title: Washi Tape Tin
  subtitle: 5 rolls
  features: [Acid-free rice paper, Tears cleanly by hand, Reusable keepsake tin]
  cta: { headline: Join the club!, qr: "https://fernleaf.example/club", … }
patch:
  logo: { w: 28, y: 9 }         # nudge one template element for this job
```

```sh
$ plate verify jobs/FERN-TIN-127
{ "ok": true, "diagnostics": [ { "code": "I-CODE-OK", "message": "QR scans as https://fernleaf.example/club." } ] }
```

## Why

GUI design files can't be diffed or reviewed. They drift from what the printer needs, and an AI agent
can't reliably edit them. plate takes the approach code already uses:

- **One source of truth.** The yaml holds every position (mm), colour (CMYK) and string. Outputs are rebuilt each run.
- **A real print engine.** Not an SVG mock-up: PDF/X-4 with an output intent, plus an editable `.sla` for a designer.
- **Machine-readable feedback.** `E-SAFE-ZONE`, `E-COLLISION`, `E-TEXT-OVERFLOW`, `E-TAC`,
  `E-CODE-UNREADABLE` (every barcode/QR is test-scanned from the press PDF), `W-SLIVER` (gaps and
  seams where shapes almost meet)… each with the item and a hint.
- **Look, don't trust.** Soft proofs render through the press ICC, so what you see is what will print.
- **Inheritance.** Printer → brand kit → template → job. Brand colours live in one place; jobs are mostly content.

It started as the tool behind one real packaging job. [docs/build-log.md](docs/build-log.md) is the
story of turning it into this package.

## Install

**The engine** (needs Scribus 1.6, Ghostscript, poppler, qpdf and zbar; `plate doctor` checks all of them):

```sh
uv tool install git+https://github.com/ozzyonfire/plate     # or pipx install git+…
brew install --cask scribus && brew install ghostscript poppler qpdf zbar   # macOS
plate doctor
```

**The agent skill/plugin**, which teaches an agent the edit → verify → look loop and the rules of print:

- **Claude Code:** `/plugin install plate --marketplace ozzyonfire/plate`
  (or `/plugin marketplace add ozzyonfire/plate`, then `/plugin install plate@plate`)
- **Agent Plugins clients** (Codex, Cursor, Copilot, VS Code…): install this repo as a plugin. The
  root `plugin.json` follows [Agent Plugins 1.0](https://agent-plugins.org/specification).
- **Anything that reads [Agent Skills](https://agentskills.io):** copy `skills/plate/` into your skills folder
  (`.agents/skills/`, `.claude/skills/`, `~/.codex/skills/`…).

## Quick start

```sh
plate init my-print                     # plate.yaml, brands/, printers/, templates/, jobs/
cd my-print
# add brands/<you>/brand.yaml (see examples/workspace/brands/fernleaf)
plate new jobs/MY-LABEL --brand <you> --template circle-lid-127
plate verify jobs/MY-LABEL && open jobs/MY-LABEL/out/proof.png
```

Or build the demo: `plate verify examples/workspace/jobs/FERN-TIN-127`.

A second example, [examples/poster](examples/poster), rebuilds an A2 poster from an AI-generated image
and uses a reference score to decide when it's close enough:

![Poster build (left) vs its AI-generated reference (right)](docs/images/poster-a2-vs-reference.png)

## Commands

| | |
|---|---|
| `plate verify <job>` | build + preflight; exit 1 on errors |
| `plate build <job>` | build only |
| `plate render <job> --zoom x,y,w,h` | zoomed soft proof (`--layer proof\|art\|content\|press`) |
| `plate tree <job>` / `plate measure <job> a b` | frames, ink boxes, gaps and alignment in mm |
| `plate compare <job> [ref.png] [--zoom x,y,w,h]` | side by side with a reference image and a match score; `--zoom` scores one area per colour |
| `plate look <job> [--zoom "x,y,w,h;…"]` | the whole page plus zoomed tiles of every warning and reference region, in one image |
| `plate look <job> --tiles` | coverage scan: the whole page as overlapping 100 mm tiles on contact sheets, with a coverage record |
| `plate trace <job> --box x,y,w,h` | reference image → per-colour outlines with corner coordinates (measure, don't eyeball) |
| `plate preview <asset.svg> --job <job>` | one SVG in ~1 s, over the reference, with area and outline scores |
| `plate match '#30BEBC' …` | closest printable CMYK for screen colours, with ΔE |
| `plate fonts [query]` | exact font names Scribus can use |
| `plate init` / `new` / `compose` / `snapshot` | workspaces, scaffolding, merged view, history |
| `plate doctor` | dependency check |

Reference: [yaml](skills/plate/references/yaml.md) ·
[diagnostics](skills/plate/references/diagnostics.md) ·
[colour](skills/plate/references/color.md) ·
[workspaces & brand kits](skills/plate/references/workspace.md) ·
[architecture](docs/architecture.md)

## Status

Version 0.1. Print only: packaging, labels, stickers, cards, flyers. Tested on macOS with Scribus 1.6.7.
Linux should work (Scribus finds itself via `scribus` on PATH) but is untested. Screen formats (social
posts) are a possible later addition.

Demo brand "Fernleaf Paper Co." is fictional. Its fonts are Montserrat (SIL OFL, licence included).

MIT licence.
