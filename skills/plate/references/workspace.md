# Workspaces, brand kits and templates

```
plate.yaml                       # defaults: { printer: iso-coated-v2, brand: acme }
brands/<brand>/brand.yaml
brands/<brand>/logos/            # vector originals (.ai/.pdf/.svg)
brands/<brand>/fonts/            # static TTF/OTF (Scribus can't use variable fonts)
printers/<printer>.yaml          # bleed, safe, output: { profile, tac, min_text_pt, ... }
templates/<template>.yaml        # trim + elements with {{slots}}, documented under slots:
jobs/<JOB>/job.yaml, assets/, notes.md, history/, out/ (ignored)
```

`plate init` creates this with a starter printer and template. `plate new jobs/X --brand b --template t`
scaffolds a job with every slot listed.

## brand.yaml

```yaml
name: Acme Paper Co.
author: Acme Paper Co.            # PDF author
swatches:                         # CMYK with ref = source sRGB (see color.md)
  Forest: { cmyk: [80, 20, 90, 30], ref: [34, 102, 60] }
swatch_aliases:                   # roles that shared templates use
  Primary: Forest
  Accent1: ...                    # Accent1-4, Muted, Paper, Tint
styles:                           # standard names: title, subtitle, tagline, bullet, body, url,
  title: { font: ..., size: 23 }  # small, cta, prize, cta_sub, fine (+ any of your own)
logos:
  primary: { src: brand:logos/logo.ai, page: 1, colors: { "#226644": Forest } }
rules:                            # free text for the agent: house rules plate doesn't enforce
  - Never invent a UPC; company prefix is 0123456.
```

### Building a brand kit from existing work

1. Get the brand's previous print files (PDF/Affinity/Illustrator export) and vector logos. Ask; don't
   trace or invent.
2. Read fonts, sizes, colours and layout conventions from them (`pdffonts`, render pages, read colours).
3. `plate match` every brand colour; record CMYK + `ref` + `tolerance` where needed.
4. Note house rules (footer order, required legal lines, margins) under `rules:`.
5. Prove it: rebuild one known design from the kit and compare (`plate compare`).

Brand kits usually contain licensed fonts and client logos. Keep them in a private repo.

## Templates

A template is a normal job body (trim, elements, maybe styles) whose strings contain `{{slots}}`.
Document every slot under `slots:`. A string that is exactly one slot is replaced by the raw value, so
`colors: "{{partner.colors}}"` can take a map. Mark elements `optional: true` when they should
disappear if their slot is empty. Use swatch roles and standard style names so any brand can use it.

To make a template from a finished job: copy its elements, replace copy with slots, replace brand swatch
names with roles, then rebuild the original job from the template and confirm the press PDF is
pixel-identical (render both with Ghostscript at 300 dpi and diff).
