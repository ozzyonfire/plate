"""Vector UPC-A / EAN-13 and QR symbols as SVG (mm units), digits as glyph outlines.

The SVGs include a white backing rect covering the whole symbol (quiet zones included),
so the imported group's bounding box is exactly the nominal symbol size.
"""
from __future__ import annotations

from pathlib import Path

L = ["0001101", "0011001", "0010011", "0111101", "0100011",
     "0110001", "0101111", "0111011", "0110111", "0001011"]
R = ["".join("1" if b == "0" else "0" for b in c) for c in L]
G = ["".join(reversed(c)) for c in R]
EAN_PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG",
              "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]

DIGIT_FONT = "/System/Library/Fonts/Supplemental/Arial.ttf"


def check_digit(body: str) -> int:
    """GS1 mod-10 check digit for the digits *before* the check digit."""
    s = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - s % 10) % 10


def validate(value: str, kind: str) -> tuple[str, str | None]:
    n = {"upca": 12, "ean13": 13}[kind]
    v = "".join(c for c in str(value) if c.isdigit())
    if len(v) == n - 1:
        return v + str(check_digit(v)), None
    if len(v) != n:
        return v, f"{kind.upper()} needs {n - 1} or {n} digits, got {len(v)}"
    if int(v[-1]) != check_digit(v[:-1]):
        return v, f"check digit should be {check_digit(v[:-1])}, not {v[-1]}"
    return v, None


def _glyph_paths(text: str, x0: float, baseline: float, size_mm: float, font=DIGIT_FONT,
                 align="left", width=None) -> str:
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.ttLib import TTFont

    f = TTFont(font)
    gs = f.getGlyphSet()
    cmap = f.getBestCmap()
    upm = f["head"].unitsPerEm
    k = size_mm / upm
    adv = sum(gs[cmap[ord(c)]].width for c in text) * k
    if align == "center" and width is not None:
        x0 += (width - adv) / 2
    elif align == "right" and width is not None:
        x0 += width - adv
    out, x = [], x0
    for c in text:
        g = gs[cmap[ord(c)]]
        pen = SVGPathPen(gs)
        g.draw(TransformPen(pen, (k, 0, 0, -k, x, baseline)))
        out.append(f'<path d="{pen.getCommands()}" fill="#000000"/>')
        x += g.width * k
    return "\n".join(out)


def upc_svg(value: str, mag: float = 0.8, bwr_mm: float = 0.0, kind: str = "upca") -> tuple[str, float, float]:
    """Return (svg, width_mm, height_mm). GS1 nominal X = 0.33 mm at 100 %."""
    X = 0.33 * mag
    if kind == "upca":
        bits = "101" + "".join(L[int(d)] for d in value[:6]) + "01010" + \
               "".join(R[int(d)] for d in value[6:]) + "101"
        long = set(range(0, 10)) | set(range(45, 50)) | set(range(85, 95))
        qz_l, qz_r = 9, 9
    else:  # ean13
        par = EAN_PARITY[int(value[0])]
        left = "".join((L if p == "L" else G)[int(d)] for p, d in zip(par, value[1:7]))
        bits = "101" + left + "01010" + "".join(R[int(d)] for d in value[7:]) + "101"
        long = set(range(0, 3)) | set(range(45, 50)) | set(range(92, 95))
        qz_l, qz_r = 11, 7
    W = (qz_l + 95 + qz_r) * X
    bar_h = 69.24 * X           # 22.85 mm at 100 %
    guard_h = bar_h + 5 * X
    H = 78.5 * X                # 25.91 mm at 100 %
    parts = [f'<rect x="0" y="0" width="{W:.4f}" height="{H:.4f}" fill="#ffffff"/>']
    i = 0
    while i < 95:
        if bits[i] == "1":
            j = i
            while j < 95 and bits[j] == "1":
                j += 1
            h = guard_h if i in long else bar_h
            x = (qz_l + i) * X + bwr_mm / 2
            parts.append(f'<rect x="{x:.4f}" y="0" width="{(j - i) * X - bwr_mm:.4f}" height="{h:.4f}" fill="#000000"/>')
            i = j
        else:
            i += 1
    big, small = 2.75 * mag / 0.716 * 0.95, 2.0 * mag / 0.716   # cap height -> em size (Arial digits ~0.716 em)
    base = bar_h + X + big * 0.716
    if kind == "upca":
        parts.append(_glyph_paths(value[0], 0, base, small, align="right", width=(qz_l - 1) * X))
        parts.append(_glyph_paths(value[1:6], (qz_l + 10) * X, base, big, align="center", width=35 * X))
        parts.append(_glyph_paths(value[6:11], (qz_l + 50) * X, base, big, align="center", width=35 * X))
        parts.append(_glyph_paths(value[11], (qz_l + 96) * X, base, small))
    else:
        parts.append(_glyph_paths(value[0], 0, base, big, align="right", width=(qz_l - 1) * X))
        parts.append(_glyph_paths(value[1:7], (qz_l + 3) * X, base, big, align="center", width=42 * X))
        parts.append(_glyph_paths(value[7:], (qz_l + 50) * X, base, big, align="center", width=42 * X))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.4f}mm" height="{H:.4f}mm" '
           f'viewBox="0 0 {W:.4f} {H:.4f}">\n' + "\n".join(parts) + "\n</svg>\n")
    return svg, W, H


def qr_svg(data: str, size_mm: float, ecc: str = "M", quiet: int = 4,
           backing: bool = True) -> tuple[str, float, float, int]:
    import segno

    q = segno.make_qr(data, error=ecc.lower(), boost_error=False)
    mat = [list(r) for r in q.matrix]
    n = len(mat)
    mod = size_mm / (n + 2 * quiet)
    # backing=False: transparent backing (keeps the bbox = nominal size) so the art behind shows
    # through. The quiet zone must then sit on a clean, light, uniform area.
    fill = "#ffffff" if backing else "none"
    parts = [f'<rect x="0" y="0" width="{size_mm:.4f}" height="{size_mm:.4f}" fill="{fill}"/>']
    for r, row in enumerate(mat):
        c = 0
        while c < n:
            if row[c]:
                d = c
                while d < n and row[d]:
                    d += 1
                parts.append(f'<rect x="{(quiet + c) * mod:.4f}" y="{(quiet + r) * mod:.4f}" '
                             f'width="{(d - c) * mod:.4f}" height="{mod:.4f}" fill="#000000"/>')
                c = d
            else:
                c += 1
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size_mm:.4f}mm" height="{size_mm:.4f}mm" '
           f'viewBox="0 0 {size_mm:.4f} {size_mm:.4f}">\n' + "\n".join(parts) + "\n</svg>\n")
    return svg, size_mm, size_mm, n, mod


def write(path: Path, svg: str) -> str:
    path.write_text(svg)
    return str(path)
