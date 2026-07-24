# Synced code-tutorial video generator

English voice (TTS) + VS Code-style typing animation, synced. Voice first →
duration → code types (or terminal runs) within that duration.

Supports **single-file** and **multi-file project** tutorials with a file tree,
editor tabs, and a scripted terminal panel.

## View modes

| Action | What you see |
|--------|----------------|
| `slide` | Title + bullets + optional formula highlight |
| `diagram` | **Manim** neon icon diagrams (phone, LB, servers, DB, …) |
| `math` | LaTeX equation via matplotlib mathtext |
| `whiteboard` | Step-by-step derivation (math lines) |
| `type` / `open` / `create` / `run` | VS Code-style IDE |

### Theory diagrams = Manim only

No Excalidraw, no Mermaid, no PIL sketch boards. Architecture / flow diagrams
are animated with **Manim** using neon icons on black (like system-design tutorial frames).

```bash
pip install manim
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

Shapes: `phone`, `load_balancer`, `server`, `servers`, `database`, `redis`, `dns`, `table`  
(+ `box` / `circle` / `diamond` if needed). Colors: `cyan`, `pink`, `orange`, `teal`, `yellow`, `red`.

Domains auto-detected: `system_design`, `physics`, `math`, `ml`, `programming`.

## Install
```bash
pip install groq pydantic python-dotenv edge-tts moviepy pillow numpy imageio-ffmpeg matplotlib manim
```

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

## Notes
- `.env` is gitignored — never commit API keys.
- Terminal `output` is **scripted** (from the JSON), not live execution — videos stay reproducible.
- Each typed `add` gets a trailing newline so accumulated code stays on separate lines.
- Math uses **matplotlib mathtext** — install `matplotlib`. Formulas must not be dumped into `type`/`add`.
- Manim clips are cached under `assets/manim/`.
- Voice + diagrams are prefetched concurrently; clip assembly stays sequential so IDE state stays correct.
- Each step's voice is attached to that step's video clip so canvas and audio stay in sync.
- + ffmpeg on the system (`winget install Gyan.FFmpeg` / `brew install ffmpeg`)
