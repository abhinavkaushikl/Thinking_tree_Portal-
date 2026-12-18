#!/usr/bin/env python3
"""Builds banner-dark.svg / banner-light.svg for the Think Tree AI README.

Depicts the real LangGraph flow as what the product actually shows the user:
a tree growing from a topic, through clarification and level assessment, into
a leveled course whose modules you can drill into for more depth. Palette is
the app's own (frontend/styles/tokens.css): a near-black "void" with muted
teal / violet / rose accents — no neon, no AI-gradient, per that file's own
comment.

Edit NODES / EDGES below and run `python3 make_banner.py` (optionally with an
output dir argument) to regenerate.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from svgtext import Font, GlyphSheet

W, H = 1200, 320

FS = os.environ.get(
    "FONTSOURCE_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "node_modules", "@fontsource"),
)

FONT_FILES = {
    "display_700": f"{FS}/bricolage-grotesque/files/bricolage-grotesque-latin-700-normal.woff2",
    "display_500": f"{FS}/bricolage-grotesque/files/bricolage-grotesque-latin-500-normal.woff2",
    "display_400": f"{FS}/bricolage-grotesque/files/bricolage-grotesque-latin-400-normal.woff2",
    "mono_500": f"{FS}/jetbrains-mono/files/jetbrains-mono-latin-500-normal.woff2",
    "mono_400": f"{FS}/jetbrains-mono/files/jetbrains-mono-latin-400-normal.woff2",
}

# ---- the tree -----------------------------------------------------------
ROOT = (150, 273)
CLARIFY = (298, 223)
LEVEL = (438, 174)
COURSE = (576, 128)
MODULES = {
    "m1": (718, 74),
    "m2": (806, 96),
    "m3": (858, 142),
    "m4": (812, 192),
}
DRILL_FROM = "m3"
DRILL = (990, 112)
DEEPER = (1068, 82)

TRUNK_EDGES = [(ROOT, CLARIFY), (CLARIFY, LEVEL), (LEVEL, COURSE)]
MODULE_EDGES = [(COURSE, p) for p in MODULES.values()]
DRILL_EDGE = (MODULES[DRILL_FROM], DRILL)
DEEPER_EDGE = (DRILL, DEEPER)

DARK = dict(
    bg0="#010208", bg1="#04060f", bg2="#060a17",
    grid="rgba(157,172,199,0.05)",
    title="#eef2fb", sub="#9dacc7", muted="#7a89a6",
    trunk="#6fe3d6", trunk_dim="rgba(111,227,214,0.28)",
    module="#7b6bc4", module_dim="rgba(123,107,196,0.30)",
    drill="#c98bb0", drill_dim="rgba(201,139,176,0.32)",
    node_fill="#0b0f1a", node_stroke="rgba(213,224,242,0.28)",
    ice="#9dc4e8",
    star="#d5e0f2", star_dim="#9dacc7", star_ghost="#4a556b",
    line="rgba(157,172,199,0.16)",
)
LIGHT = dict(
    bg0="#f6f4ee", bg1="#eeeadf", bg2="#e7e1d2",
    grid="rgba(41,37,31,0.05)",
    title="#201d17", sub="#5b5548", muted="#7a7363",
    trunk="#1f8f80", trunk_dim="rgba(31,143,128,0.22)",
    module="#5d4fae", module_dim="rgba(93,79,174,0.22)",
    drill="#a84f82", drill_dim="rgba(168,79,130,0.24)",
    node_fill="#ffffff", node_stroke="rgba(41,37,31,0.2)",
    ice="#3d6f99",
    star="#8f8a7a", star_dim="#b4ad9b", star_ghost="#cfc8b4",
    line="rgba(41,37,31,0.14)",
)

T = 9.5
T_TRUNK = 3.2       # root -> course fully grown
T_MODULES = 5.2      # all module branches grown
T_DRILL = 6.6        # the drill twig grown
T_HOLD = 8.3
T_FADE = 8.9


def pct(t):
    return f"{(t / T) * 100:.2f}%"


def _num(v):
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def branch_path(p0, p1, bow=0.22, flip=1):
    x0, y0 = p0
    x1, y1 = p1
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy) or 1
    nx, ny = -dy / length, dx / length
    cx = mx + nx * length * bow * flip
    cy = my + ny * length * bow * flip
    return f"M {_num(x0)} {_num(y0)} Q {_num(cx)} {_num(cy)} {_num(x1)} {_num(y1)}", (cx, cy)


def build(p, mode):
    gs = GlyphSheet()
    fonts = {k: Font(v, f"{mode}-{k}") for k, v in FONT_FILES.items()}
    kf_blocks = []

    parts = [
        f'<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'role="img" aria-labelledby="t d">'
        f'<title id="t">Think Tree AI</title>'
        f'<desc id="d">A topic enters as a seed; the tree grows through clarifying questions and a level check '
        f"into a leveled course of modules, and any module can be drilled into for a deeper branch.</desc>"
    ]

    # ---------------- defs ----------------
    parts.append("<defs>")
    parts.append(
        f'<linearGradient id="{mode}-bgv" x1="0" y1="0" x2="0.15" y2="1">'
        f'<stop offset="0" stop-color="{p["bg1"]}"/><stop offset="1" stop-color="{p["bg0"]}"/></linearGradient>'
    )
    parts.append(
        f'<radialGradient id="{mode}-haze" cx="48%" cy="55%" r="55%">'
        f'<stop offset="0" stop-color="{p["bg2"]}" stop-opacity="0.9"/>'
        f'<stop offset="1" stop-color="{p["bg2"]}" stop-opacity="0"/></radialGradient>'
    )
    for key in ("trunk", "module", "drill"):
        parts.append(
            f'<radialGradient id="{mode}-glow-{key}" cx="50%" cy="50%" r="50%">'
            f'<stop offset="0" stop-color="{p[key]}" stop-opacity="0.65"/>'
            f'<stop offset="1" stop-color="{p[key]}" stop-opacity="0"/></radialGradient>'
        )
    parts.append("</defs>")

    # ---------------- background ----------------
    parts.append(f'<rect width="{W}" height="{H}" fill="url(#{mode}-bgv)"/>')
    parts.append(f'<rect width="{W}" height="{H}" fill="url(#{mode}-haze)"/>')
    dots = []
    for gx in range(26, W, 36):
        for gy in range(26, H - 8, 36):
            dots.append(f'<circle cx="{gx}" cy="{gy}" r="1" fill="{p["grid"]}"/>')
    parts.append(f'<g>{"".join(dots)}</g>')
    import random

    random.seed(11)
    stars = []
    for _ in range(90):
        sx, sy = random.uniform(0, W), random.uniform(0, H)
        if sx < 640 and sy < 96:
            continue
        r = random.choice([0.5, 0.8, 0.8, 1.2])
        col = random.choice([p["star"], p["star_dim"], p["star_ghost"]])
        o = random.uniform(0.3, 0.9)
        stars.append(f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="{r}" fill="{col}" opacity="{o:.2f}"/>')
    parts.append(f'<g>{"".join(stars)}</g>')
    parts.append(f'<rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="14" fill="none" stroke="{p["line"]}"/>')

    # ---------------- title ----------------
    title_g, _ = gs.text(fonts["display_700"], "Think Tree AI", 30, 44, 48, attrs=f'fill="{p["title"]}"')
    parts.append(title_g)
    sub_g, _ = gs.text(
        fonts["display_400"],
        "Ask a topic, grow a leveled course, and drill into any branch for more",
        14.5,
        44,
        73,
        attrs=f'fill="{p["sub"]}"',
    )
    parts.append(sub_g)

    # ---------------- base (unlit) branches ----------------
    all_edges = []
    base_segs = []
    for a, b in TRUNK_EDGES:
        d, _ = branch_path(a, b, bow=0.16)
        base_segs.append((d, 3.4))
    for a, b in MODULE_EDGES:
        d, _ = branch_path(a, b, bow=0.2)
        base_segs.append((d, 2.2))
    d, _ = branch_path(*DRILL_EDGE, bow=0.28)
    base_segs.append((d, 1.6))
    d, _ = branch_path(*DEEPER_EDGE, bow=0.1)
    base_segs.append((d, 1.2))
    for d, w in base_segs:
        parts.append(f'<path d="{d}" fill="none" stroke="{p["line"]}" stroke-width="{w}" stroke-linecap="round"/>')

    # ---------------- animated "grown" overlays ----------------
    def grow(d, key, start, end, color, width):
        name = f"grow-{mode}-{key}"
        s0, s1, s2, s3 = pct(start), pct(end), pct(T_HOLD), pct(T_FADE)
        kf_blocks.append(
            f"@keyframes {name} {{"
            f"0%,{s0} {{ opacity: 0; stroke-dashoffset: 100; }}"
            f"{s1} {{ opacity: 1; stroke-dashoffset: 0; }}"
            f"{s2} {{ opacity: 1; stroke-dashoffset: 0; }}"
            f"{s3},100% {{ opacity: 0; stroke-dashoffset: 0; }}"
            f"}}"
        )
        return (
            f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" '
            f'pathLength="100" stroke-dasharray="100" style="animation: {name} {T}s linear infinite;"/>'
        )

    n = len(TRUNK_EDGES)
    for i, (a, b) in enumerate(TRUNK_EDGES):
        d, _ = branch_path(a, b, bow=0.16)
        t0 = T_TRUNK * i / n
        t1 = T_TRUNK * (i + 1) / n
        parts.append(grow(d, f"trunk{i}", t0, t1, p["trunk"], 3.4))

    nm = len(MODULES)
    for i, (a, b) in enumerate(MODULE_EDGES):
        d, _ = branch_path(a, b, bow=0.2)
        t0 = T_TRUNK + (T_MODULES - T_TRUNK) * i / nm
        t1 = T_TRUNK + (T_MODULES - T_TRUNK) * (i + 1) / nm
        parts.append(grow(d, f"mod{i}", t0, t1, p["module"], 2.2))

    d, _ = branch_path(*DRILL_EDGE, bow=0.28)
    parts.append(grow(d, "drill", T_MODULES + 0.2, T_DRILL, p["drill"], 1.8))
    d, _ = branch_path(*DEEPER_EDGE, bow=0.1)
    parts.append(grow(d, "deeper", T_DRILL, T_DRILL + 0.35, p["drill"], 1.4))

    # ---------------- generic flash helper (nodes) ----------------
    flash_n = [0]

    def flash_style(t_on, quick=False):
        flash_n[0] += 1
        name = f"flash-{mode}-{flash_n[0]}"
        s0 = pct(t_on)
        if quick:
            s1 = pct(min(t_on + 0.4, T_HOLD))
            kf_blocks.append(f"@keyframes {name} {{0%,{s0} {{ opacity: 0; }} {s1} {{ opacity: 1; }} 100% {{ opacity: 0; }} }}")
        else:
            s1, s2, s3 = pct(min(t_on + 0.3, T_HOLD)), pct(T_HOLD), pct(T_FADE)
            kf_blocks.append(
                f"@keyframes {name} {{0%,{s0} {{ opacity: 0; }} {s1} {{ opacity: 1; }} {s2} {{ opacity: 1; }} {s3},100% {{ opacity: 0; }} }}"
            )
        return f"animation: {name} {T}s linear infinite;"

    # ---------------- nodes ----------------
    def node(pt, label, color, t_on, r=8, mono=True, llm=True):
        x, y = pt
        g = [f'<circle cx="{x}" cy="{y}" r="{r+9}" fill="url(#{mode}-glow-{"trunk" if color==p["trunk"] else ("module" if color==p["module"] else "drill")})" style="{flash_style(t_on, quick=True)}"/>']
        g.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{p["node_fill"]}" stroke="{p["node_stroke"]}" stroke-width="1.3"/>')
        g.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="none" stroke="{color}" stroke-width="1.6" style="{flash_style(t_on)}"/>')
        if llm:
            g.append(f'<circle cx="{x}" cy="{y}" r="2.6" fill="{color}" style="{flash_style(t_on)}"/>')
        return "".join(g), label

    node_specs = [
        (ROOT, "topic", p["trunk"], 0.0, 9, False),
        (CLARIFY, "clarify", p["trunk"], T_TRUNK / 3, 7.5, True),
        (LEVEL, "level", p["trunk"], T_TRUNK * 2 / 3, 7.5, True),
        (COURSE, "course", p["trunk"], T_TRUNK, 8, True),
    ]
    for i, (key, pt) in enumerate(MODULES.items()):
        t0 = T_TRUNK + (T_MODULES - T_TRUNK) * (i + 1) / nm
        node_specs.append((pt, None, p["module"], t0, 6, True))
    node_specs.append((DRILL, "drill-down", p["drill"], T_DRILL, 6.5, True))
    node_specs.append((DEEPER, "deeper", p["drill"], T_DRILL + 0.35, 5, False))

    label_specs = []
    for pt, label, color, t_on, r, llm in node_specs:
        g, lab = node(pt, label, color, t_on, r=r, llm=llm)
        parts.append(g)
        if lab:
            label_specs.append((pt, lab, color))

    for pt, lab, color in label_specs:
        x, y = pt
        # place labels above-left for left-side nodes, below-right past course
        if pt in (ROOT, CLARIFY, LEVEL, COURSE):
            lab_g, _ = gs.text(fonts["mono_500"], lab, 11, x, y - 16, anchor="middle", attrs=f'fill="{p["sub"]}"')
        else:
            lab_g, _ = gs.text(fonts["mono_500"], lab, 11, x + 12, y + 4, anchor="start", attrs=f'fill="{p["drill"] if color==p["drill"] else p["sub"]}"')
        parts.append(lab_g)

    # module count caption
    mod_g, _ = gs.text(
        fonts["display_400"], "modules", 11, COURSE[0] + 70, COURSE[1] - 34, attrs=f'fill="{p["muted"]}"'
    )
    parts.append(mod_g)

    # ---------------- legend ----------------
    lx, ly = 44, H - 26
    for name, color in (("trunk", p["trunk"]), ("modules", p["module"]), ("drill-down", p["drill"])):
        parts.append(f'<circle cx="{lx}" cy="{ly-4}" r="4" fill="{color}"/>')
        lab, w = gs.text(fonts["display_400"], name, 11.5, lx + 12, ly, attrs=f'fill="{p["muted"]}"')
        parts.append(lab)
        lx += 12 + w + 26
    lvl_g, lvl_w = gs.text(
        fonts["display_400"], "levels: beginner · intermediate · pro", 11.5, lx + 8, ly, attrs=f'fill="{p["muted"]}"'
    )
    parts.append(lvl_g)
    right_lab = "LangGraph  ·  Groq  ·  Redis cache"
    rg, _ = gs.text(fonts["mono_400"], right_lab, 11.5, W - 40, ly, anchor="end", attrs=f'fill="{p["muted"]}"')
    parts.append(rg)

    # ---------------- assemble ----------------
    defs_xml = f"<defs>{gs.defs_xml()}</defs>"
    parts.insert(1, defs_xml)
    style = (
        "<style>"
        + "".join(kf_blocks)
        + "@media (prefers-reduced-motion: reduce){[style*='animation']{animation:none !important;opacity:1 !important;}}"
        + "</style>"
    )
    parts.insert(2, style)
    parts.append("</svg>")
    return "".join(parts)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(out, exist_ok=True)
    for mode, p in (("dark", DARK), ("light", LIGHT)):
        svg = build(p, mode)
        with open(os.path.join(out, f"banner-{mode}.svg"), "w") as f:
            f.write(svg)
        print(f"wrote banner-{mode}.svg ({len(svg)} bytes)")
