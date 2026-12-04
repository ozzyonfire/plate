# Example: a poster rebuilt from an AI-generated image

A stress test for plate: an A2 Bauhaus-style poster rebuilt as print-ready vector artwork from an
AI-generated image. The image (`jobs/POSTER-A2/assets/reference.png`) is **reference only**: verify
scores the build against it (`reference:` in `job.yaml`) but it never appears in the PDF.

- Shapes are `rect`, `ellipse` and `path` elements; path data stays in the reference image's pixel
  units with `scale:` converting to mm.
- The icons and portrait are small hand-written SVGs in `assets/`, recoloured to CMYK swatches on import.
- `history/` holds both passes (v1, then v2 after the reference score was added). The story is in
  [docs/build-log.md](../../docs/build-log.md).

```sh
plate verify examples/poster/jobs/POSTER-A2     # → I-REFERENCE-MATCH 92% overall, weakest region 75%
```

Fonts: Futura and Avenir Next, which ship with macOS. On other systems, substitute them in
`brands/ozzyonfire/brand.yaml` (`plate fonts <query>`); the reference score will drop a little.
