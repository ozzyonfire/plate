# Diagnostics and fixes

`plate verify` prints `{ok, summary, diagnostics[]}` and writes `out/report.json`. Every diagnostic has
`code`, `severity`, `message`, and usually `item` and `hint`. Exit code 1 = at least one error.

| code | meaning | usual fix |
|---|---|---|
| E-SPEC | yaml/composition error (unknown style, missing file, bad length, missing slot) | read the message; `plate compose` to see the merged job |
| E-BUILD | Scribus refused an item | message says why; often a bad font or file |
| E-FONT-MISSING | font not available, Scribus would substitute | `plate fonts <query>` for exact names; add static TTF/OTF to the brand's `fonts/` |
| E-FONT-NOT-EMBEDDED | a font missing from the press PDF | same as above |
| E-TEXT-OVERFLOW | text doesn't fit a fixed `h` | remove `h` (auto), widen `w`, shorten copy |
| E-TEXT-TOO-SMALL | style below `min_text_pt` | raise the size; don't lower the printer minimum |
| E-SAFE-ZONE | ink past the safe zone (depth + location given) | move/shrink the item inward |
| E-COLLISION | text ink within `min_clearance` of other ink | move apart; `plate measure a b`; `allow_overlap` only if intended |
| E-BLEED-MISSING | ink touching the trim doesn't continue into bleed | extend the item past the trim by the bleed |
| E-TAC | total ink over the limit | lighten rich colours / large dark areas |
| E-NOT-PDFX / E-TRIMBOX | press file malformed | report it: engine bug |
| E-SWATCH-NOT-CMYK / E-UNKNOWN-SWATCH | colour definition problem | define CMYK; check spelling / `swatch_aliases` |
| E-PLACEHOLDER | stand-in still present | needs a real asset or value from the user |
| E-CODE-UNREADABLE / E-CODE-MISMATCH | barcode/QR didn't scan from the press PDF, or decoded wrong | clear area around it, more contrast, bigger size, white backing |
| E-VECTOR-COLOR | a vector colour has no swatch mapping | add it to the element's `colors:` map |
| E-BARCODE-TOO-SMALL | UPC under 80% magnification | 80-200% only (GS1) |
| E-IMAGE-LOW-PPI | effective ppi below half of `min_ppi` | ask for a larger original; never upscale |
| W-IMAGE-LOW-PPI | below `min_ppi` | ok for proofs, not press |
| W-SWATCH-DRIFT | printed colour ΔE > tolerance from `ref` | `plate match` for a better CMYK, or accept with `tolerance` |
| W-QR-MODULE-SMALL | QR module under 0.33 mm | bigger `size` or shorter URL |
| W-SHALLOW-TRIM-CROSSING | an edge meets the trim at a shallow angle | make it cross more steeply or keep ≥ 2 mm away |
| W-VECTOR-HAS-RASTER | the artboard has embedded images | ask for a fully vector version if it's a logo |
| W-RICH-BLACK-TEXT | small text in rich black | use `Black` (100K) |
| W-HAIRLINE | stroke under 0.25 pt | thicken |
| I-CODE-OK | barcode/QR scanned correctly (value shown) | quote it to the user |
| W-REFERENCE-MATCH-LOW | build is below `reference.min_match` overall or `min_region` in its weakest grid cell | open `out/compare-heat.png` (magenta = different), fix the weakest cells first; see "When to stop" in SKILL.md |
| W-SLIVER | a thin visible sliver (< `output.min_feature`, 0.6 mm; ≥ 3 mm long): background through a gap, a seam, or a double edge. Gives the colour, what's either side, and a box in mm | share construction points between the shapes, or extend the shape behind under the one in front; `plate look` zooms into each; `thin_ok: true` if the thin art is intended |
| W-REFERENCE-REGION-LOW | a `reference.regions` area is below its area (`min`) or outline (`min_edges`) target; names the worst colour, where it's extra/missing (trim mm) | open `out/overlay-<region>.png` (magenta = the reference's edges); iterate the asset with `plate preview` |
| I-REFERENCE-REGION | region meets both targets | |
| I-REFERENCE-MATCH | both reference targets met |
| W-SVG-OUTSIDE-VIEWBOX | an SVG draws outside its viewBox; Scribus places SVG by what is drawn, so the art lands scaled and shifted | widen the viewBox (and `w`) or trim the drawing |
| W-REFERENCE-OBJECT-LOW | an object with `importance`/`ref_box` misses its reference targets (area, outlines) | open the overlay it names; redraw from `plate trace` corners, iterate with `plate preview` |
| I-REFERENCE-OBJECT | that object meets both targets | nothing |
| W-REFERENCE-TYPE | a text element's ink differs from the reference: width or height by > 8%, stroke weight by > 15%, or position by > 2 mm | lighter or narrower: the wrong face or weight (change the brand style); height alone: size; offset: x/y |
| I-REFERENCE-TYPE | the text's ink matches | nothing |
| W-REFERENCE-CELL-LOW | a `cell_mm` square of the page whose outlines disagree with the reference (text frames and accepted objects left out): often something that is not an element yet | open the overlay it names in out/cells/; trace the area and add or fix the shape |
| I-ACCEPTED | a warning the job's `accepted:` list covers, with its reason | nothing; re-read the reason if the design changed | look at the proof anyway: the score can't judge likeness or taste |
| I-IMAGE-CROPPED / I-RGB-IMAGE | information | — |

Checks are measured on rendered ink, per item, not on bounding boxes. Trust them over eyeballing for
distances; trust your eyes over them for balance.
