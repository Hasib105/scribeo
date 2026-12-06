# Boards

A board is the look of the explanation shots: slides, diagrams,
whiteboard/listing reveals and math. It is separate from the [IDE
theme](../themes/README.md), so you can type code in `dracula` and explain it on
a `chalkboard`.

| Board | Look | Font |
| --- | --- | --- |
| `theme` (default) | follows the IDE theme, a flat background | the editor's monospace |
| `chalkboard` | green slate with chalk dust and eraser marks | Kalam |
| `whiteboard` | white board with a soft sheen, marker colours | Patrick Hand |
| `blueprint` | blue drafting sheet with a grid | Architects Daughter |
| `neon` | near-black with a faint cyan grid and glows | Share Tech Mono |
| `notebook` | cream ruled paper with a red margin | Kalam |
| `terminal` | retro green phosphor with scanlines | VT323 |
| `classic` | dark math-lecture look with blue and yellow | Inter |
| `minimal` | clean light page, one indigo accent | Inter |
| `gradient` | indigo-to-purple gradient | Inter |

There is a preview of each board in [`docs/boards/`](../../../docs/boards).

## Use a board

```json
{ "title": "HTTP", "theme": "dracula", "board": "chalkboard", "steps": [ ... ] }
```

```bash
uv run scribeo render my-course --board blueprint   # override for one run
uv run scribeo boards                      # list them
```

`SCRIBEO_BOARD=<name>` does the same as `--board`. Without a board, the
explanation shots follow the IDE theme exactly as they did before boards
existed.

## Add a board

Copy a board, change it, then check it:

```bash
cp src/scribeo/boards/chalkboard.json src/scribeo/boards/my-board.json
uv run tools/board_gallery.py my-board     # -> docs/boards/my-board.jpg
uv run pytest tests/test_boards.py
```

```jsonc
{
  "label": "Chalkboard",
  "kind": "dark",          // "dark" or "light"
  "texture": "chalk",      // none | chalk | whiteboard | grid | ruled | neon | scanlines | gradient
  "font": "Kalam",         // a family from fonts/ (see fonts/README.md)
  "colors": {              // all #rrggbb
    "bg": "#2b3b34",       // background (and the base the texture is drawn on)
    "text": "#f2f0e6",     // body text and icons
    "muted": "#a9b5ad",
    "accent": "#f4e285",   // titles and highlights
    "green": "...", "yellow": "...", "orange": "...", "red": "...", "purple": "..."
    // optional texture colours: "grid" (grid, ruled, neon), "margin" (ruled),
    // "glow" (neon), "bg2" (gradient end)
  }
}
```

The fills inside diagram icons (`surface`, `surface_deep`, `surface_mid`,
`surface_line`) are mixed from `bg` and `text`. You can set any of them in
`colors` to override.

The tests check that text and every palette colour are readable on the
background, and that the font is bundled. Clips are cached separately for
each board.
