"""The page to share a trip, as a link (share.py) or a file: the PDF's own parts (pdf.py's `story`), one by one, as HTML.
What's written is text that flows, and what's drawn there is drawn here by the same code, over an SVG that answers as the
PDF's canvas. So the two can't say or look different: a part of a kind that isn't known here is an error, not a gap.

It's whole in one file, without scripts or anything from elsewhere: its font has only the letters it uses. Its measures
are the PDF's points (--u is one), so it's the same page at any width; on a phone, what would be too small is drawn again,
narrower."""

import base64
import io
import math
from functools import lru_cache
from html import escape
from typing import Any

from fontTools import subset
from fontTools.ttLib import TTCollection
from reportlab.lib.colors import toColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.platypus import Flowable, KeepTogether, Paragraph, Spacer

from . import pdf, pdf_map
from .online import OnlineError
from .words import Words

WEIGHTS = {pdf.REGULAR: 400, pdf.SEMI: 600, pdf.BOLD: 700}

_CSS = """
:root { --u: min(calc((100vw - 48px) / %(wide)s), 1.55px); color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; background: #fff; font-family: Inter, sans-serif; font-kerning: none; font-variant-ligatures: none; -webkit-text-size-adjust: 100%%; text-size-adjust: 100%%; }
main { width: calc(%(wide)s * var(--u)); margin: 0 auto; padding: calc(28 * var(--u)) 0; }
h2, p { margin: 0; overflow-wrap: anywhere; } a { color: inherit; }
svg { display: block; overflow: visible; } svg text { white-space: pre; }
.narrow { display: none; }
.keep { break-inside: avoid; }
.barred { padding-left: calc(%(bar)s * var(--u)); background: linear-gradient(var(--day), var(--day)) 0 0 / calc(%(line)s * var(--u)) 100%% no-repeat; print-color-adjust: exact; -webkit-print-color-adjust: exact; }
.legs { display: flex; flex-wrap: wrap; } .legs > div { width: calc(%(leg)s * var(--u)); padding: calc(%(line)s * var(--u)) calc(6 * var(--u)) 0 0; }
.aside { display: grid; grid-template-columns: calc(%(aside)s * var(--u)) 1fr; align-items: center; padding: calc(3.7 * var(--u)) 0; }
.card { display: flex; flex-wrap: wrap; align-items: center; gap: calc(6 * var(--u)) 0; padding: calc(7.5 * var(--u)) calc(11 * var(--u)); border: 1px solid %(rule)s; border-left: calc(%(line)s * var(--u)) solid; }
.card > div:first-child { flex: 1 1 calc(300 * var(--u)); } .card > div:last-child:not(:first-child) { flex: 0 0 calc(116 * var(--u)); }
.facts > div { display: grid; grid-template-columns: calc(%(label)s * var(--u)) 1fr; padding: calc(6 * var(--u)) 0; } .facts > div + div { border-top: 1px solid %(rule)s; }
.ticks { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; }
@media (max-width: 640px) {
  :root { --u: calc((100vw - 32px) / %(narrow)s); }
  main { width: calc(%(narrow)s * var(--u)); }
  .wide { display: none; } .narrow { display: block; }
  .legs > div { width: 50%%; } .card > div { flex-basis: 100%% !important; }
  .aside { grid-template-columns: calc(%(aside_narrow)s * var(--u)) 1fr; } .aside > div:first-child svg { width: calc(%(thumb_narrow)s * var(--u)) !important; height: auto !important; }
  .facts > div { display: block; } .ticks { display: block; }
}
@page { size: A4; margin: 16mm; }
@media print { :root { --u: 1pt; } main { width: auto; padding: 0; } .wide { display: block; } .narrow { display: none; } }
""" % {
    "wide": round(pdf.WIDTH, 2), "narrow": round(pdf.NARROW, 2), "bar": round(5 * mm, 2), "line": round(mm, 2),
    "leg": round(46 * mm, 2), "aside": round(pdf.THUMB[0] + 4 * mm, 2), "label": round(42 * mm, 2),
    "aside_narrow": round(25 * mm, 2), "thumb_narrow": round(22 * mm, 2), "rule": f"#{pdf.LINE.hexval()[2:]}",
}  # fmt: skip


def make(story: list[Flowable], title: str, t: Words) -> str:
    """The whole page, of the PDF's `story`."""
    page = _Page()
    body = page.all(story)
    faces = "".join(
        f'@font-face{{font-family:Inter;font-weight:{weight};src:url(data:font/woff;base64,{_font(n, letters)}) format("woff")}}'
        for n, weight in enumerate(WEIGHTS.values())
        if (letters := "".join(sorted(page.letters[weight])))
    )
    styles = "".join(f".t-{name}{{{css}}}" for name, css in page.styles.items())
    return (
        f'<!doctype html>\n<html lang="{t.lang}">\n<head>\n<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">\n'
        f"<title>{escape(pdf.plain(title))}</title>\n<style>{faces}{_CSS}{styles}</style>\n</head>\n<body>\n"
        f"<main>\n{body}\n</main>\n</body>\n</html>\n"
    )


@lru_cache(maxsize=30)
def _font(number: int, letters: str) -> str:
    """One of Inter's weights with only those letters."""
    font = TTCollection(str(pdf.FONTS / "Inter.ttc")).fonts[number]
    options = subset.Options(layout_features=[], hinting=False, notdef_outline=True)
    cut = subset.Subsetter(options)
    cut.populate(text=letters)
    cut.subset(font)
    font.flavor = "woff"
    out = io.BytesIO()
    font.save(out)
    return base64.b64encode(out.getvalue()).decode()


def _u(points: float) -> str:
    return f"calc({points:.2f} * var(--u))"


def _hex(color: Any) -> str:
    return f"#{toColor(color).hexval()[2:]}"


def _starts_list(part: Any) -> bool:
    return isinstance(part, KeepTogether) and any(isinstance(p, pdf._Row) and p.kind == "ticks" for p in part._content)


class _Page:
    """Each kind of part as HTML, with the styles and letters they use."""

    def __init__(self) -> None:
        self.styles: dict[str, str] = {}
        self.letters: dict[int, set[str]] = {w: set() for w in WEIGHTS.values()}
        self.clips = 0

    def all(self, parts: Any) -> str:
        parts = parts if isinstance(parts, (list, tuple)) else [parts]
        # A list's title is kept with its first row on paper; here the row goes with the rest.
        parts = [p for part in parts for p in (part._content if _starts_list(part) else [part])]
        parts = [part for part in parts if not (isinstance(part, Spacer) and not part.height)]
        out, ticks = [], []
        for part in [*parts, None]:
            # The rows of a list are one grid here.
            if isinstance(part, pdf._Row) and part.kind == "ticks":
                ticks.append(part._cellvalues[0])
                continue
            if ticks:
                # Down each column, as it's read, so it's in order on a phone too.
                inside = "".join(self.one(row[n]) for n in range(len(ticks[0])) for row in ticks if row[n])
                rows = f"grid-template-rows:repeat({len(ticks)},auto)"
                out.append(f'<div class="ticks" style="{rows}">{inside}</div>')
                ticks = []
            if part:
                out.append(self.one(part))
        return "\n".join(out)

    def one(self, part: Any) -> str:
        match part:
            case str():
                return escape(part)
            case Paragraph():
                return self.paragraph(part)
            case KeepTogether():
                return f'<div class="keep">{self.all(part._content)}</div>'
            case Spacer():
                return f'<div style="height:{_u(part.height)}"></div>' if part.height else ""
            case pdf._Barred():
                pad = _u(1.5 * mm if isinstance(part.inside, Paragraph) else 0)
                style = f"--day:{_hex(part.color)};padding-block:{pad}"
                return f'<div class="barred" style="{style}">{self.one(part.inside)}</div>'
            case pdf._Row():
                return self.row(part)
            case pdf._Drawing():
                return self.drawing(part, part.narrow())
            case pdf_map.Maps():
                try:
                    narrow = part.narrow(pdf.NARROW)
                except OnlineError:
                    narrow = None
                return self.drawing(part, narrow)
        raise TypeError(f"the page can't draw a {type(part).__name__}: teach it here (webpage.py)")

    def paragraph(self, part: Paragraph) -> str:
        name, base = part.style.name, part.style
        self.styles[name] = self.style(base)
        out = ""
        for piece in part.frags:
            weight, color = WEIGHTS[piece.fontName], _hex(piece.textColor)
            self.letters[weight] |= set(piece.text)
            text, css = escape(piece.text), ""
            css += f"font-weight:{weight};" if piece.fontName != base.fontName else ""
            css += f"color:{color};" if color != _hex(base.textColor) else ""
            text = f'<span style="{css}">{text}</span>' if css else text
            if piece.link:
                text = f'<a href="{escape(piece.link[0][1])}" target="_blank" rel="noopener">{text}</a>'
            out += text
        tag = "h2" if name == pdf.H2.name else "p"
        return f'<{tag} class="t-{name}">{out}</{tag}>'

    def style(self, style: ParagraphStyle) -> str:
        size, lead = _u(style.fontSize), _u(style.leading)
        return f"font:{WEIGHTS[style.fontName]} {size}/{lead} Inter,sans-serif;color:{_hex(style.textColor)}"

    def row(self, part: pdf._Row) -> str:
        rows = part._cellvalues
        if part.kind == "facts":
            inside = "".join(f"<div><div>{self.all(a)}</div><div>{self.all(b)}</div></div>" for a, b in rows)
        else:
            cells = [cell for cell in rows[0] if cell]
            inside = "".join(f"<div>{self.all(cell)}</div>" for cell in cells)
        color = f' style="border-left-color:{_hex(part.color)}"' if part.kind == "card" else ""
        return f'<div class="{part.kind}"{color}>{inside}</div>'

    def drawing(self, part: Any, narrow: Any) -> str:
        if narrow is None:
            return self.svg(part, "")
        return self.svg(part, "wide") + self.svg(narrow, "narrow")

    def svg(self, part: Any, kind: str) -> str:
        if not part.height:
            return ""
        canvas = _Svg(self)
        part.canv = canvas
        part.draw()
        del part.canv
        wide, high = part.width, part.height
        size = f'viewBox="0 0 {wide:.2f} {high:.2f}" style="width:{_u(wide)};height:{_u(high)}"'
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg"{kind and f' class="{kind}"'} {size}>'
            f'<g transform="matrix(1 0 0 -1 0 {high:.2f})">{canvas.done()}</g></svg>'
        )


class _Path:
    """What the PDF's canvas gives to draw a shape."""

    def __init__(self) -> None:
        self.d: list[str] = []

    def _add(self, letter: str, *numbers: float) -> None:
        self.d.append(letter + " ".join(f"{n:.2f}" for n in numbers))

    def moveTo(self, x: float, y: float) -> None:  # noqa: N802 - reportlab's, as the rest.
        self._add("M", x, y)

    def lineTo(self, x: float, y: float) -> None:  # noqa: N802
        self._add("L", x, y)

    def curveTo(self, *points: float) -> None:  # noqa: N802
        self._add("C", *points)

    def close(self) -> None:
        self.d.append("Z")

    def arc(self, x1: float, y1: float, x2: float, y2: float, start: float, extent: float) -> None:
        across, up = (x2 - x1) / 2, (y2 - y1) / 2
        ends = [math.radians(a) for a in (start, start + extent)]
        (ax, ay), (bx, by) = [(x1 + across * (1 + math.cos(a)), y1 + up * (1 + math.sin(a))) for a in ends]
        self._add("M", ax, ay)
        self.d.append(f"A{across:.2f} {up:.2f} 0 {int(abs(extent) > 180)} {int(extent > 0)} {bx:.2f} {by:.2f}")

    def roundRect(self, x: float, y: float, wide: float, high: float, r: float) -> None:  # noqa: N802
        self._add("M", x + r, y)
        for cx, cy, ex, ey in ((x + wide, y, 0, r), (x + wide, y + high, -r, 0), (x, y + high, 0, -r), (x, y, r, 0)):
            before = (cx - (r if ex == 0 and ey > 0 else 0) + (r if ex == 0 and ey < 0 else 0),
                      cy - (r if ex < 0 else 0) + (r if ex > 0 else 0))  # fmt: skip
            self._add("L", *before)
            self._add("Q", cx, cy, cx + ex, cy + ey)
        self.close()


class _Svg:
    """As much of the PDF's canvas as its drawings use, over an SVG. Its `y` goes up, as there."""

    def __init__(self, page: _Page) -> None:
        self.page = page
        self.out: list[str] = []
        self.now: dict[str, Any] = {"fill": "#000000", "stroke": "#000000", "alpha": 1, "width": 1, "dash": "",
                                    "font": pdf.REGULAR, "size": 8, "open": 0}  # fmt: skip
        self.before: list[dict[str, Any]] = []

    def done(self) -> str:
        return "".join(self.out) + "</g>" * self.now["open"]

    def saveState(self) -> None:  # noqa: N802
        self.before.append(self.now)
        self.now = self.now | {"open": 0}

    def restoreState(self) -> None:  # noqa: N802
        self.out.append("</g>" * self.now["open"])
        self.now = self.before.pop()

    def _group(self, what: str) -> None:
        self.out.append(f"<g {what}>")
        self.now["open"] += 1

    def translate(self, x: float, y: float) -> None:
        self._group(f'transform="translate({x:.2f} {y:.2f})"')

    def scale(self, x: float, y: float) -> None:
        self._group(f'transform="scale({x:.4f} {y:.4f})"')

    def rotate(self, degrees: float) -> None:
        self._group(f'transform="rotate({degrees:.2f})"')

    def setFillColor(self, color: Any) -> None:  # noqa: N802
        self.now["fill"] = _hex(color)

    def setStrokeColor(self, color: Any, alpha: float | None = None) -> None:  # noqa: N802
        self.now["stroke"] = _hex(color)
        if alpha is not None:
            self.now["alpha"] = alpha

    def setStrokeAlpha(self, alpha: float) -> None:  # noqa: N802
        self.now["alpha"] = alpha

    def setLineWidth(self, width: float) -> None:  # noqa: N802
        self.now["width"] = width

    def setDash(self, *dash: float) -> None:  # noqa: N802
        self.now["dash"] = " ".join(map(str, dash))

    def setFont(self, font: str, size: float) -> None:  # noqa: N802
        self.now |= {"font": font, "size": size}

    def stringWidth(self, text: str, font: str, size: float) -> float:  # noqa: N802
        return pdfmetrics.stringWidth(text, font, size)

    def _look(self, stroke: int, fill: int) -> str:
        now = self.now
        out = f'fill="{now["fill"] if fill else "none"}"'
        if stroke:
            out += f' stroke="{now["stroke"]}" stroke-width="{now["width"]:.2f}"'
            out += f' stroke-opacity="{now["alpha"]}"' if now["alpha"] != 1 else ""
            out += f' stroke-dasharray="{now["dash"]}"' if now["dash"] else ""
        return out

    def line(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.out.append(f'<path d="M{x1:.2f} {y1:.2f}L{x2:.2f} {y2:.2f}" {self._look(1, 0)}/>')

    def lines(self, all: list[tuple[float, float, float, float]]) -> None:
        for each in all:
            self.line(*each)

    def rect(self, x: float, y: float, wide: float, high: float, stroke: int = 1, fill: int = 0) -> None:
        self.roundRect(x, y, wide, high, 0, stroke, fill)

    def roundRect(  # noqa: N802
        self, x: float, y: float, wide: float, high: float, r: float, stroke: int = 1, fill: int = 0
    ) -> None:
        at = f'x="{x:.2f}" y="{y:.2f}" width="{wide:.2f}" height="{high:.2f}"' + (f' rx="{r}"' if r else "")
        self.out.append(f"<rect {at} {self._look(stroke, fill)}/>")

    def circle(self, x: float, y: float, r: float, stroke: int = 1, fill: int = 0) -> None:
        self.out.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r:.2f}" {self._look(stroke, fill)}/>')

    def beginPath(self) -> _Path:  # noqa: N802
        return _Path()

    def drawPath(self, path: _Path, stroke: int = 1, fill: int = 0) -> None:  # noqa: N802
        self.out.append(f'<path d="{"".join(path.d)}" {self._look(stroke, fill)}/>')

    def clipPath(self, path: _Path, stroke: int = 1, fill: int = 0) -> None:  # noqa: N802
        self.page.clips += 1
        name = f"c{self.page.clips}"
        self.out.append(f'<clipPath id="{name}"><path d="{"".join(path.d)}"/></clipPath>')
        self._group(f'clip-path="url(#{name})"')

    def drawImage(self, image: Any, x: float, y: float, wide: float, high: float) -> None:  # noqa: N802
        data = base64.b64encode(image.fp.getvalue()).decode()
        self.out.append(
            f'<image transform="matrix(1 0 0 -1 {x:.2f} {y + high:.2f})" width="{wide:.2f}" height="{high:.2f}" '
            f'preserveAspectRatio="none" href="data:image/jpeg;base64,{data}"/>'
        )

    def drawString(self, x: float, y: float, text: str, end: bool = False) -> None:  # noqa: N802
        if not text:
            return
        now, weight = self.now, WEIGHTS[self.now["font"]]
        self.page.letters[weight] |= set(text)
        self.out.append(
            f'<text transform="matrix(1 0 0 -1 {x:.2f} {y:.2f})" font-size="{now["size"]:.2f}" font-weight="{weight}" '
            f'fill="{now["fill"]}"{' text-anchor="end"' if end else ""}>{escape(text)}</text>'
        )

    def drawRightString(self, x: float, y: float, text: str) -> None:  # noqa: N802
        self.drawString(x, y, text, end=True)
