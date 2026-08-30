---
name: tutorial-video
description: >
  Author or fix human-teacher tutorial JSON scripts for code-tutorial-video-gen:
  scoped lessons, a real intro, slide/IDE/diagram only when asked, readable
  typing pace, and real terminal output.
---

# Tutorial Video Script Authoring

`uv run render.py <slug>/<stem>` reads `projects/<slug>/scripts/<stem>.json`
and writes `projects/<slug>/videos/<stem>.mp4`.

Scaffold with `uv run render.py --new <slug>`. Renderable JSON goes in
`scripts/`, everything else (notes, generators, scratch) in `build/`. Never
write a script or video to the repo root.

## Scope

- Narrow topic → one focused 5-8 minute video.
- Medium topic → one 10-18 minute video, or 2-4 parts.
- Broad topic (OOP, DSA, system design) → outline the series first, script one
  part, and say what the other parts cover. Don't pretend 6 minutes covers it.

## Intro — always

Every video opens with a short intro, IDE-only ones included. Keep it under
~30 seconds and never open with "Welcome", "Today we will learn", "In this
masterclass", "I am your instructor", or "Let's dive in".

Pattern: **real situation → the pain → what this lesson will prove.**

With slides allowed, the intro is a `slide` whose bullets match the audio.
IDE-only, it is the first code scene's narration over a tiny matching snippet:

```json
{
  "action": "create",
  "file": "01_intro.py",
  "say": "A cart snapshot should not change after checkout. This shows the bug first, then the fix.",
  "add": "# Cart snapshot bug: reference, not copy\ncart = [\"book\"]\nsnapshot = cart\n"
}
```

## Visual mode — only what was asked for

Use `slide`, `diagram`, `whiteboard`, `math`, and `listing` **only when the
user asks for them**. Default to the IDE alone (`create`, `type`, `open`,
`run`).

When they are asked for:

- `slide` — intro, roadmap, section title, recap, comparison. Narration must
  match the visible title, bullets, and highlight.
- `diagram` — only when a mental model needs structure: relationships, memory
  references, architecture, data movement.
- `whiteboard` / `math` / `listing` — only when explicitly useful or requested.

## Which IDE

- Default is VS Code style. Omit `"ide"`, or set `"ide": "vscode"`.
- `"ide": "jupyter"` is for **Python only**, and only for notebook-style
  lessons or when the user asks. A non-Python script asking for jupyter is
  forced back to vscode by the renderer.

## Pace and audio sync

- `add` chunks stay tiny: 2-5 lines, 6 maximum.
- The renderer types at a human pace (~19-32 chars/sec, bursting along a line
  and pausing at the end of one), leaning toward the narration but never
  crawling to fill it. Long narration over a short block finishes the code and
  holds, which is fine — keep talking about what is on screen.
- Give each `add` enough `say` to cover it, though: a 300-character block under
  a four-word line overruns the audio and holds in silence.
- `SYNC_VIDEO_TYPE_CPS` moves the target (default 22) when a script needs it.
- Narrate the current moment only. Never describe a result before it is on
  screen.
- Separate concepts go in separate files so terminal output stays clean.

## Terminal

- Never invent output. `run.output` must match exactly what the code typed so
  far prints.
- Sets are unordered — print `sorted(my_set)`.

## Validate

```bash
uv run validate_script.py projects/<slug>/scripts/<stem>.json --execute
```

0 errors before a script is done. For each warning, fix it or know why it's fine.

## Skeleton

```json
{
  "title": "Title",
  "files": {"main.py": ""},
  "active_file": "main.py",
  "voice": "kokoro:am_puck",
  "steps": [
    {
      "action": "create",
      "file": "main.py",
      "say": "A short human intro that matches this code scene.",
      "add": "# tiny setup that matches the intro\n"
    },
    {
      "action": "run",
      "file": "main.py",
      "cmd": "python main.py",
      "output": "",
      "say": "Explain only the output now visible."
    }
  ]
}
```
