# Colour for print

A press prints with four inks (cyan, magenta, yellow, black), so every colour designed on screen (sRGB,
hex) gets converted to CMYK somewhere. plate makes that conversion explicit:

1. `plate match '#30BEBC' 241,100,128` prints, for each colour, the plain profile conversion and the
   **best** printable CMYK (closest in ΔE through the press profile).
2. Use the best value: `Brand Teal: { cmyk: [71, 0, 35, 0], ref: [48, 190, 188] }`.
3. Keep `ref` (the source sRGB). Preflight re-checks every build and warns `W-SWATCH-DRIFT` past
   `tolerance` (default ΔE 3).
4. Saturated magentas, purples, bright greens and oranges are outside CMYK gamut; ΔE 4-6 can be the
   best possible. Record that with `tolerance:` and tell the user it's a physical limit.

Proofs (`proof.png`, `plate render`, `plate compare`) are **soft proofs**: Ghostscript renders through the
press ICC, like Acrobat/Affinity's proof view. Never judge colour from `pdftoppm` or a plain PDF viewer
without colour management.

Very pale tints (under ~5% per ink) are made of tiny dots that can print unevenly. Fine for proofs,
but ask the printer. Small text should be 100K `Black`, not rich black. Total ink (TAC) is checked
against the printer's limit (`E-TAC`).

To use a different press condition, set `output.profile` (the name Scribus knows) and point
`PLATE_PROFILE_ICC` at the matching .icc so proofs and `plate match` use it too.
