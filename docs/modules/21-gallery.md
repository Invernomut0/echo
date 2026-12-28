# Module 21: Gallery

**Source:** `src/echo/gallery/`, `src/echo/api/routers/gallery.py`, `frontend/src/components/GalleryPanel.tsx`

ECHO draws: self-portraits, images of ideas, free paintings. Every artwork is kept in the page
**Galleria** with the title ECHO gives it, its explanation in the first person, the theme it was
asked for, its mood and drives while drawing, and the model that drew it.

## No image model

ECHO draws with the chat model it already uses, by writing the picture in SVG: shapes, gradients,
filters such as `feTurbulence` and `feGaussianBlur` for texture, transparencies for glazes.
Nothing else has to be installed. LM Studio generates text only, so SVG is the way ECHO paints
there; a larger or more capable chat model draws richer pictures.

## Three ways to start an artwork

| From | How |
|---|---|
| Studio | the form at the top of **Galleria**: Autoritratto, Idea (needs a theme) or Dipinto, with an optional theme |
| Chat | ECHO calls `echo__gallery_draw` when asked to draw, paint or picture something; `echo__gallery_list` lists its latest works |
| Schedule | an **Attività pianificata** of type `artwork`, config `{"kind": "self_portrait", "theme": ""}` |
| Its own choice | at a beat of the [inner heartbeat](23-autonomy.md) ECHO may call `echo__gallery_studio` (`kind`, `theme`): the studio draws in the background, origin `heartbeat` |

The studio gives the model ECHO's `echo.md`, its strongest beliefs, its mood and the titles of its
last works (so it does not repeat itself), and asks for `TITOLO`, `SPIEGAZIONE` and one `<svg>`.
An unusable drawing is asked again once. One artwork is drawn at a time, in the background.

## Safety

A drawing comes from a model that also reads web pages written by others, so it is treated as
untrusted:

- `gallery/svg.py` keeps only drawing elements and attributes: no `script`, `foreignObject`,
  `image`, event handlers, links outside the document, `@import` or external `url()`; a `DOCTYPE`
  or entity declaration is refused; 300 kB at most.
- The page shows drawings only inside `<img>` from a `data:` URL, where an SVG can neither run
  scripts nor load anything.

## API

| Method | Path | |
|---|---|---|
| GET | `/api/gallery?limit=60&kind=` | artworks, newest first, with `running` and `error` of the studio |
| POST | `/api/gallery/create` | `{"kind": "self_portrait" \| "idea" \| "painting", "theme": ""}`, 202, 409 while drawing |
| DELETE | `/api/gallery/{id}` | remove an artwork |

Artworks are stored in the `artworks` table of the SQLite database.
