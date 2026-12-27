"""Gallery: drawings are cleaned before they are kept, answers are read, artworks are stored."""

from __future__ import annotations

import json

import pytest

from echo.gallery import store
from echo.gallery.studio import parse_artwork
from echo.gallery.svg import InvalidDrawing, sanitize_svg

CIRCLE = '<svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4" fill="url(#g)"/></svg>'


def test_a_plain_drawing_survives_and_gets_its_namespace():
    out = sanitize_svg(CIRCLE)
    assert out.startswith("<svg") and 'xmlns="http://www.w3.org/2000/svg"' in out
    assert "<circle" in out and 'fill="url(#g)"' in out


def test_the_drawing_is_found_inside_prose_and_code_fences():
    assert "<circle" in sanitize_svg(f"Ecco:\n```svg\n{CIRCLE}\n```\nFine.")


@pytest.mark.parametrize("bad", [
    '<script>alert(1)</script>',
    '<foreignObject><div>x</div></foreignObject>',
    '<image href="https://evil.example/x.png"/>',
])
def test_elements_that_are_not_drawing_are_dropped(bad):
    out = sanitize_svg(f'<svg viewBox="0 0 10 10"><rect width="5" height="5"/>{bad}</svg>')
    assert "script" not in out and "foreignObject" not in out and "evil" not in out
    assert "<rect" in out


def test_handlers_and_outside_links_are_dropped():
    out = sanitize_svg(
        '<svg viewBox="0 0 10 10" onload="x()"><a/><use href="https://e.example/a.svg#b"/>'
        '<rect fill="url(https://e.example/p)" onclick="y()" width="2" height="2"/>'
        '<use href="#inside"/><style>@import url(https://e.example/c.css); rect{fill:red}</style></svg>'
    )
    assert "onload" not in out and "onclick" not in out and "e.example" not in out
    assert 'href="#inside"' in out and "fill:red" in out


@pytest.mark.parametrize("bad", [
    "nessun disegno qui",
    '<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg viewBox="0 0 1 1"><rect/></svg>',
    '<svg viewBox="0 0 1 1"><rect></svg>',
    '<svg viewBox="0 0 1 1"></svg>',
])
def test_unusable_drawings_are_refused(bad):
    with pytest.raises(InvalidDrawing):
        sanitize_svg(bad)


def test_a_missing_viewbox_comes_from_the_size():
    assert 'viewBox="0 0 400 300"' in sanitize_svg('<svg width="400" height="300"><rect width="1" height="1"/></svg>')


def test_the_answer_gives_title_explanation_and_drawing():
    title, explanation, svg = parse_artwork(
        f"TITOLO: **Eco nel buio**\nSPIEGAZIONE:\nUna voce che torna.\nDue frasi.\n```svg\n{CIRCLE}\n```"
    )
    assert title == "Eco nel buio"
    assert explanation == "Una voce che torna.\nDue frasi."
    assert "<circle" in svg


def test_an_explanation_after_the_drawing_is_found_too():
    _, explanation, _ = parse_artwork(f"TITOLO: Onde\n{CIRCLE}\nLe onde sono i miei ricordi.")
    assert explanation == "Le onde sono i miei ricordi."


def test_an_answer_without_title_is_refused():
    with pytest.raises(InvalidDrawing):
        parse_artwork(CIRCLE)


async def test_artworks_are_kept_newest_first_and_can_be_removed(db):
    first = await store.add(title="Uno", explanation="a", kind="idea", svg=CIRCLE)
    second = await store.add(title="  ", explanation="b", kind="non esiste", svg=CIRCLE)
    rows, total = await store.recent()
    assert total == 2 and [r.id for r in rows] == [second.id, first.id]
    assert second.title == "Senza titolo" and second.kind == "painting"
    assert (await store.recent(kind="idea"))[1] == 1
    assert await store.remove(first.id) and not await store.remove(first.id)


async def test_the_chat_tool_keeps_a_clean_drawing_and_explains_a_broken_one(db, monkeypatch):
    from echo.gallery import tools

    ok = json.loads(await tools._draw({"title": "Io", "explanation": "x", "kind": "self_portrait", "svg": CIRCLE}))
    assert ok["ok"] and ok["title"] == "Io"
    bad = json.loads(await tools._draw({"title": "Io", "explanation": "x", "svg": "<svg>"}))
    assert not bad["ok"] and "SVG" in bad["error"]
    listed = json.loads(await tools._list({}))
    assert listed["total"] == 1 and listed["artworks"][0]["kind"] == "self_portrait"
