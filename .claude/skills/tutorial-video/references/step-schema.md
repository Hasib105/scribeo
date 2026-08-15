# Step schema

Top level:

```json
{
  "title": "string",
  "files": {"main.py": ""},
  "active_file": "main.py",
  "voice": "en-US-AndrewNeural",
  "steps": [ /* Step objects */ ]
}
```

Every step has `say` (narration, sets the clip's duration — aim for 5-15
seconds / roughly 15-40 words) and `action`.

## Code actions (PIL VS Code IDE, real execution)

| action | required fields | notes |
|---|---|---|
| `open` | `file` | Switch the active tab; no code change. |
| `create` | `file`, `add` | New file, then types `add` into it. |
| `type` | `add` (targets `active_file` unless `file` set) | Appends `add` to the file with a typing animation. 1-6 lines, ≤72 chars/line. |
| `run` | `cmd`, `output` | `cmd` must be `python <file>` for a file that exists by this point. `output` is the scripted fallback; real execution (on by default) overrides it with the true stdout/traceback unless refused. Optional `"focus": [start, end]` (1-based source lines) to point the editor at specific lines — defaults to "lines added since the last run on this file." |

Renderer limits: editor shows ~15 rows; terminal shows 5 rows (wrapped,
truncated with a "… N more line(s) …" marker, never silently clipped).

## View actions (Manim)

| action | payload key | fields |
|---|---|---|
| `slide` | `slide` | `title`, `bullets` (1-6 items, ≤70 chars each), `highlight` (optional footer) |
| `diagram` | `diagram` | `title`, `nodes` (`id`, `shape`, `color`, `x`, `y`, `w`, `h`, plus shape-specific extras — see shapes.md), `edges` (`from`, `to`, `label`, `color`), `annotations` |
| `math` | `math` | `formula` (matplotlib mathtext, no `$...$`), `parts` (optional progressive reveal chunks), `caption` |
| `whiteboard` | `whiteboard` | `lines` (list of strings; a line that's ENTIRELY a formula renders as math, a line with prose renders as plain text even if it contains a stray math symbol) |
| `listing` | `listing` | `lines` (code lines), `language` |

`whiteboard` and `listing` share the same renderer (numbered vs. bulleted
reveal). Blank strings in `lines`/`bullets` render as vertical spacing, not
a numbered item.

## Colors

`cyan | pink | orange | teal | yellow | red | white | gray | blue | green | purple`
mapped onto the neon-on-black Manim palette.
