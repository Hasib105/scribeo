# Synced code-tutorial video generator

English voice (TTS) + VS Code-style typing animation, synced. Voice first →
duration → code types (or terminal runs) within that duration.

Supports **single-file** and **multi-file project** tutorials with a file tree,
editor tabs, and a scripted terminal panel.

See `.claude/skills/tutorial-video/SKILL.md` for the full authoring guide
(step schema, Python/CS tutorial templates, validation rules).

## View modes

| Action | What you see | Renderer |
|--------|----------------|----------|
| `diagram` | Neon icon architecture diagrams (phone, LB, servers, DB, …) | Manim |
| `slide` | Title + bullets + optional highlight footer | Manim |
| `whiteboard` / `listing` | Numbered or bulleted progressive reveal (derivations, code listings) | Manim |
| `math` | Equation via matplotlib mathtext, wrapped in Manim | Manim |
| `type` / `open` / `create` / `run` | VS Code-style IDE, syntax-highlighted, real code execution on `run` | PIL |

All non-IDE views render through Manim — one visual language for every
explanation shot. No Excalidraw, no Mermaid, no PIL sketch boards.

```bash
pip install manim matplotlib
copy examples\neon_stateless.json script_sync.json
python sync_video_gen.py
```

```json
{
  "action": "diagram",
  "diagram": {
    "title": "STATELESS",
    "nodes": [
      {"id": "phone", "shape": "phone", "color": "pink", "x": 80, "y": 140, "w": 220, "h": 440},
      {"id": "lb", "label": "LOAD BALANCER", "shape": "load_balancer", "color": "cyan", "x": 420, "y": 260, "w": 280, "h": 200},
      {"id": "srv", "shape": "servers", "color": "cyan", "x": 820, "y": 200, "w": 320, "h": 220}
    ],
    "edges": [],
    "annotations": []
  }
}
```

Full shape catalog (120 names, verified against the renderer by
`tests/test_catalog_sync.py`): `catalog.py`, or the generated
`.claude/skills/tutorial-video/references/shapes.md`. Never invent a shape
name — an unrecognized one silently renders a plain box.

Domains auto-detected by `gen_script.py`: `system_design`, `physics`,
`cs_theory`, `math`, `ml`, `programming`.

## Install
```bash
pip install groq pydantic python-dotenv edge-tts moviepy pillow numpy imageio-ffmpeg matplotlib manim pygments
```
+ ffmpeg on the system (`winget install Gyan.FFmpeg` / `brew install ffmpeg`)

## Script format (IDE)

```json
{
  "title": "Tiny Python Project",
  "files": { "main.py": "", "greet.py": "" },
  "active_file": "greet.py",
  "voice": "en-US-AndrewNeural",
  "steps": [
    { "action": "type", "file": "greet.py", "say": "...", "add": "def hello(name):\\n", "cmd": "", "output": "" },
    { "action": "open", "file": "main.py", "say": "Switch to main...", "add": "", "cmd": "", "output": "" },
    { "action": "run", "file": "main.py", "say": "Run it...", "add": "", "cmd": "python main.py", "output": "Hello, Ada!" }
  ]
}
```

Legacy single-file scripts (`file` + `initial_code` + `add`-only steps) still work.

## Validate before building

```bash
python validate_script.py script_sync.json --execute
```

Hard-fails on fabricated terminal output, narration/code mismatches, unknown
shape names, and (with `--execute`) scripted output that disagrees with what
the code actually prints. See
`.claude/skills/tutorial-video/references/validator-codes.md` for every
code. `gen_script.py` runs this automatically and does one Groq repair
round-trip on errors before writing the file.

## Notes
- `.env` is gitignored — never commit API keys.
- **`run` steps execute for real by default** (`code_runner.py`): the
  terminal shows the actual stdout/traceback of the accumulated file, not
  just the scripted `output`. A static AST safety gate refuses anything that
  imports `subprocess`/`socket`/etc. or writes files, falling back to the
  scripted `output` in that case. Set `SYNC_VIDEO_EXECUTE=0` to disable
  execution entirely.
- Each typed `add` gets a trailing newline so accumulated code stays on separate lines.
- Math uses **matplotlib mathtext** (no LaTeX install needed/used anywhere in
  this pipeline) rendered into a Manim `ImageMobject`. Formulas must not be
  dumped into `type`/`add` — use a `math` step.
- Manim clips are cached under `assets/manim/`, keyed by content + duration +
  a renderer version (bumped whenever a change would alter already-rendered
  pixels, so stale caches can't silently linger).
- Manim rendering is deliberately **serial**, not thread-pooled — its
  `tempconfig` mutates process-global state, and running two scenes
  concurrently in threads was verified to corrupt one of them.
- Voice is prefetched concurrently (async TTS); Manim views are then warmed
  serially using the exact per-step audio durations, so a rebuild with
  unchanged steps is a fast cache hit for every view, not a re-render.
- Each step's voice is attached to that step's video clip so canvas and audio stay in sync.
- The IDE editor is syntax-highlighted (pygments) and, on a `run` step,
  focuses/dims to the lines added since the last run on that file instead of
  always showing the file's tail.
