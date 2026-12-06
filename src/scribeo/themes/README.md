# Themes

A theme sets every colour in a video: the IDE, the terminal, syntax colours,
notebook cells, the browser frame, and the Manim slides and diagrams. Each
theme is one JSON file in this folder, and its name is the file name.

| Theme | Kind | Based on |
| --- | --- | --- |
| `scribeo` (default) | dark | Scribeo's original warm charcoal |
| `catppuccin-mocha` | dark | [Catppuccin](https://catppuccin.com) |
| `dracula` | dark | [Dracula](https://draculatheme.com) |
| `github-dark` | dark | [GitHub VS Code theme](https://github.com/primer/github-vscode-theme) |
| `github-light` | light | [GitHub VS Code theme](https://github.com/primer/github-vscode-theme) |
| `gruvbox-dark` | dark | [Gruvbox](https://github.com/morhetz/gruvbox) |
| `monokai` | dark | Monokai |
| `nord` | dark | [Nord](https://www.nordtheme.com) |
| `one-dark` | dark | [One Dark Pro](https://github.com/Binaryify/OneDark-Pro) |
| `tokyo-night` | dark | [Tokyo Night](https://github.com/tokyo-night/tokyo-night-vscode-theme) |

There is a preview of each theme in [`docs/themes/`](../../../docs/themes).

## Use a theme

In a script:

```json
{ "title": "Loops", "theme": "dracula", "steps": [ ... ] }
```

For one run, overriding the script:

```bash
uv run scribeo render my-course --theme tokyo-night
uv run scribeo themes                 # list them
```

`SCRIBEO_THEME=<name>` does the same as `--theme`. With nothing set the video
uses `scribeo`, so scripts written before themes existed still render the same,
down to the pixel.

## Add a theme

1. Copy a theme close to the one you want, for example
   `cp themes/dracula.json themes/my-theme.json`.
2. Change the colours. Every value is `#rrggbb`.
3. Run `uv run tools/theme_gallery.py my-theme` and look at
   `docs/themes/my-theme.png`.
4. Run `uv run pytest tests/test_themes.py`, which checks that the file is
   complete and the text is readable.

### File format

```jsonc
{
  "label": "Dracula",               // shown by scribeo themes
  "kind": "dark",                   // "dark" or "light"
  "source": "https://draculatheme.com",
  "ui": {                           // all required
    "bg": "#282a36",                // editor background, also the slide background
    "panel": "#21222c",             // tab bar and title bar
    "sidebar": "#21222c",           // file explorer
    "text": "#f8f8f2",              // plain text, slide ink
    "muted": "#6272a4",             // labels, line numbers, comments in the UI
    "accent": "#bd93f9",            // active tab, focus, highlights
    "term_bg": "#1e1f29",           // terminal panel
    "active_row": "#44475a"         // selected explorer row
  },
  "colors": {                       // all required: status pills, Run button, diagrams
    "green": "#50fa7b", "yellow": "#f1fa8c", "orange": "#ffb86c",
    "red": "#ff5555", "purple": "#bd93f9"
  },
  "syntax": {                       // all required: one colour per token family
    "keyword": "...", "constant": "...", "self": "...", "function": "...",
    "class": "...", "builtin": "...", "decorator": "...", "exception": "...",
    "string": "...", "number": "...", "comment": "...", "operator": "...",
    "punctuation": "..."
  }
}
```

You can leave these extra `ui` shades out. They are mixed from the colours
above, and you can set any of them to fine-tune a theme:
`tree_fg`, `indent_guide`, `cell_border`, `cell_fill`, `cell_selected`,
`select_fill`, `out_fill`, `out_border`, `badge_fill`, `on_accent` (text drawn
on an accent-coloured button), `browser_shadow`, `browser_pill` and
`browser_accent`.

Rendered Manim clips are cached separately for each theme, so switching themes
never serves you a clip drawn in another theme's colours.
