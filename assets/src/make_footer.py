#!/usr/bin/env python3
"""Builds footer-dark.svg / footer-light.svg: the same tree, fully grown and
static, with a one-line tagline. Reuses the banner's layout/palette."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from svgtext import Font, GlyphSheet
import make_banner as mb

W, H = 1200, 150
SCALE = 0.42
OX, OY = 384, -4


def sx(pt):
    x, y = pt
    return (x * SCALE + OX, y * SCALE + OY)


def build(p, mode):
    gs = GlyphSheet()
    fonts = {k: Font(v, f"f{mode}-{k}") for k, v in mb.FONT_FILES.items()}

    parts = [
        f'<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'role="img" aria-labelledby="ft">'
        f'<title id="ft">Think Tree AI — topic, clarify, level, course modules, drill-down</title>'
    ]
    parts.append("<defs>")
    parts.append(
        f'<linearGradient id="f{mode}-bgv" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{p["bg1"]}"/><stop offset="1" stop-color="{p["bg0"]}"/></linearGradient>'
    )
    parts.append("</defs>")
    parts.append(f'<rect width="{W}" height="{H}" rx="14" fill="url(#f{mode}-bgv)"/>')
    parts.append(f'<rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="14" fill="none" stroke="{p["line"]}"/>')

    def seg(a, b, bow, color, width):
        d, _ = mb.branch_path(sx(a), sx(b), bow=bow)
        parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width*SCALE*1.8:.2f}" stroke-linecap="round"/>')

    for a, b in mb.TRUNK_EDGES:
        seg(a, b, 0.16, p["trunk"], 3.4)
    for a, b in mb.MODULE_EDGES:
        seg(a, b, 0.2, p["module"], 2.2)
    seg(*mb.DRILL_EDGE, 0.28, p["drill"], 1.8)
    seg(*mb.DEEPER_EDGE, 0.1, p["drill"], 1.4)

    for pt, r, color in (
        (mb.ROOT, 6.5, p["trunk"]),
        (mb.CLARIFY, 5, p["trunk"]),
        (mb.LEVEL, 5, p["trunk"]),
        (mb.COURSE, 5.5, p["trunk"]),
        *[(m, 4, p["module"]) for m in mb.MODULES.values()],
        (mb.DRILL, 4.5, p["drill"]),
        (mb.DEEPER, 3.5, p["drill"]),
    ):
        x, y = sx(pt)
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{p["node_fill"]}" stroke="{color}" stroke-width="1.3"/>')

    tagline_g, _ = gs.text(
        fonts["display_500"],
        "One topic in — a leveled course grown, branch by branch",
        15,
        W / 2,
        H - 18,
        anchor="middle",
        attrs=f'fill="{p["sub"]}"',
    )
    parts.append(tagline_g)
    parts.insert(1, f"<defs>{gs.defs_xml()}</defs>")
    parts.append("</svg>")
    return "".join(parts)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(out, exist_ok=True)
    for mode, p in (("dark", mb.DARK), ("light", mb.LIGHT)):
        svg = build(p, mode)
        with open(os.path.join(out, f"footer-{mode}.svg"), "w") as f:
            f.write(svg)
        print(f"wrote footer-{mode}.svg ({len(svg)} bytes)")
