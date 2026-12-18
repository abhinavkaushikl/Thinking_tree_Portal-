"""Text-to-outline helper: shapes text with HarfBuzz (kerning, ligatures) and emits
each glyph once in <defs>, placed with <use>, so the SVG renders identically everywhere."""
import io
import uharfbuzz as hb
from fontTools.ttLib import TTFont
from fontTools.pens.svgPathPen import SVGPathPen


def _num(v):
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


class Font:
    def __init__(self, path, key):
        self.key = key
        tt = TTFont(path)
        tt.flavor = None
        buf = io.BytesIO()
        tt.save(buf)
        self.tt = TTFont(io.BytesIO(buf.getvalue()))
        self.hbfont = hb.Font(hb.Face(buf.getvalue()))
        self.upem = self.tt["head"].unitsPerEm
        self.gs = self.tt.getGlyphSet()
        self.order = self.tt.getGlyphOrder()

    def shape(self, text):
        b = hb.Buffer()
        b.add_str(text)
        b.guess_segment_properties()
        hb.shape(self.hbfont, b, {"kern": True, "liga": True})
        return b.glyph_infos, b.glyph_positions

    def width(self, text, size, tracking=0.0):
        _, pos = self.shape(text)
        return (sum(p.x_advance for p in pos) + tracking * self.upem * (len(pos) - 1)) * size / self.upem


class GlyphSheet:
    """Collects glyph outlines used by the document."""

    def __init__(self):
        self.defs = {}

    def glyph_id(self, font, gname):
        gid = f"{font.key}-{gname}".replace(".", "_")
        if gid not in self.defs:
            pen = SVGPathPen(font.gs, ntos=lambda v: str(int(round(v))))
            font.gs[gname].draw(pen)
            self.defs[gid] = pen.getCommands()
        return gid

    def text(self, font, s, size, x, y, anchor="start", tracking=0.0, attrs=""):
        """Return a <g> with <use> elements for each glyph, and the run width."""
        infos, poss = font.shape(s)
        scale = size / font.upem
        w = font.width(s, size, tracking)
        x0 = x - w / 2 if anchor == "middle" else (x - w if anchor == "end" else x)
        parts, cursor = [], 0.0
        for info, pos in zip(infos, poss):
            gname = font.order[info.codepoint]
            gid = self.glyph_id(font, gname)
            if self.defs[gid]:  # skip empty glyphs (spaces)
                gx = x0 + (cursor + pos.x_offset) * scale
                gy = y - pos.y_offset * scale
                sc = f"{scale:.6g}"
                parts.append(f'<use href="#{gid}" xlink:href="#{gid}" transform="matrix({sc} 0 0 -{sc} {_num(gx)} {_num(gy)})"/>')
            cursor += pos.x_advance + tracking * font.upem
        return f"<g{(' ' + attrs) if attrs else ''}>{''.join(parts)}</g>", w

    def defs_xml(self):
        return "".join(f'<path id="{k}" d="{v}"/>' for k, v in self.defs.items() if v)
