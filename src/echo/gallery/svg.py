"""Make a drawing written by the model safe to keep and show.

The page shows drawings inside ``<img>``, where an SVG can neither run scripts nor load
anything; this is the second line. Only drawing elements and attributes survive, links
stay inside the document and nothing is fetched from elsewhere.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
MAX_BYTES = 300_000

_ELEMENTS = frozenset({
    "svg", "g", "defs", "symbol", "use", "title", "desc", "style",
    "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "text", "tspan", "textPath",
    "linearGradient", "radialGradient", "stop", "pattern", "clipPath", "mask", "marker",
    "filter", "feBlend", "feColorMatrix", "feComponentTransfer", "feComposite",
    "feConvolveMatrix", "feDiffuseLighting", "feDisplacementMap", "feDistantLight",
    "feDropShadow", "feFlood", "feFuncA", "feFuncB", "feFuncG", "feFuncR",
    "feGaussianBlur", "feMerge", "feMergeNode", "feMorphology", "feOffset",
    "fePointLight", "feSpecularLighting", "feSpotLight", "feTile", "feTurbulence",
    "animate", "animateTransform", "animateMotion", "set",
})
# Anything that could leave the document: a url() or href not pointing inside it.
_OUTSIDE = re.compile(r"url\(\s*['\"]?\s*(?!#)|javascript:|data:|@import|expression\(", re.I)
_BLOCK = re.compile(r"```(?:svg|xml)?\s*|```", re.I)


class InvalidDrawing(ValueError):
    """The text is not a drawing ECHO can keep."""


def extract_svg(text: str) -> str:
    """The first ``<svg>…</svg>`` in *text*, without code fences around it."""
    text = _BLOCK.sub("", text)
    start = text.find("<svg")
    end = text.rfind("</svg>")
    if start < 0 or end < start:
        raise InvalidDrawing("Nessun <svg> completo nella risposta")
    return text[start:end + len("</svg>")]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _clean(el: ET.Element) -> None:
    for child in list(el):
        if not isinstance(child.tag, str) or _local(child.tag) not in _ELEMENTS:
            el.remove(child)
            continue
        _clean(child)
    for name in list(el.attrib):
        local, value = _local(name), el.attrib[name]
        if local.lower().startswith("on") or (local == "href" and not value.startswith("#")) or _OUTSIDE.search(value):
            del el.attrib[name]
    if _local(el.tag) == "style" and el.text:
        css = re.sub(r"@import[^;]*;?", "", el.text, flags=re.I)
        css = re.sub(r"url\(\s*['\"]?(?!#)[^)]*\)", "none", css, flags=re.I)
        el.text = "" if _OUTSIDE.search(css) else css


def sanitize_svg(text: str) -> str:
    """Return a cleaned standalone SVG, or raise :class:`InvalidDrawing`."""
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.I):
        raise InvalidDrawing("Il disegno dichiara entità o un DOCTYPE")
    svg = extract_svg(text)
    if len(svg.encode()) > MAX_BYTES:
        raise InvalidDrawing(f"Il disegno supera {MAX_BYTES // 1000} kB")
    # Models often forget the namespace; without it the browser shows nothing.
    if "xmlns=" not in svg.split(">", 1)[0]:
        svg = svg.replace("<svg", f'<svg xmlns="{SVG_NS}"', 1)
    if "xlink:" in svg and "xmlns:xlink" not in svg.split(">", 1)[0]:
        svg = svg.replace("<svg", f'<svg xmlns:xlink="{XLINK_NS}"', 1)
    try:
        root = ET.fromstring(svg)  # noqa: S314 — no DTD allowed above, input is bounded
    except ET.ParseError as e:
        raise InvalidDrawing(f"SVG non valido: {e}") from e
    if _local(root.tag) != "svg":
        raise InvalidDrawing("L'elemento principale non è <svg>")
    _clean(root)
    if not len(root):
        raise InvalidDrawing("Il disegno è vuoto")
    if "viewBox" not in root.attrib:
        w, h = root.attrib.get("width", "800"), root.attrib.get("height", "800")
        if w.rstrip("px").replace(".", "", 1).isdigit() and h.rstrip("px").replace(".", "", 1).isdigit():
            root.set("viewBox", f"0 0 {w.rstrip('px')} {h.rstrip('px')}")
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    return ET.tostring(root, encoding="unicode")
