# Synced code-tutorial video generator

English voice (TTS) + VS Code-style typing animation, synced. Voice first →
duration → code types (or terminal runs) within that duration.

Supports **single-file** and **multi-file project** tutorials with a file tree,
editor tabs, and a scripted terminal panel.

## View modes

| Action | What you see |
|--------|----------------|
| `slide` | Title + bullets + optional formula highlight |
| `diagram` | **Mermaid** flowchart / sequence / state (draw.io-quality). Falls back to node boxes if Mermaid unavailable |
| `math` | LaTeX equation via matplotlib mathtext |
| `whiteboard` | Step-by-step derivation |
| `type` / `open` / `create` / `run` | VS Code-style IDE |

### Mermaid diagrams (recommended)

Requires **Node.js** (you already need it for `npx`). First render downloads `@mermaid-js/mermaid-cli` automatically.

```bash
# System design example
copy examples\system_design_url_shortener.json script_sync.json
python sync_video_gen.py

# Or generate from a topic (auto-detects domain)
python gen_script.py "URL shortener system design"
python gen_script.py "Newton second law physics intuition and math"
python gen_script.py "Gradient descent math derivation"
python sync_video_gen.py
```

Put Mermaid in the script as:

```json
{
  "action": "diagram",
  "diagram": {
    "title": "Architecture",
    "mermaid": "flowchart LR\n  A[Client] --> B[API]\n  B --> C[(DB)]"
  }
}
```

Domains auto-detected: `system_design`, `physics`, `math`, `ml`, `programming`.

## Install
```bash
pip install groq pydantic python-dotenv edge-tts moviepy pillow numpy imageio-ffmpeg matplotlib
# Node.js required for Mermaid diagrams (npx)
# Optional: Graphviz (dot) for DOT rendering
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
- Mermaid PNGs are cached under `assets/diagrams/`.
- Each step's voice is attached to that step's video clip so canvas and audio stay in sync.
- + ffmpeg on the system (`winget install Gyan.FFmpeg` / `brew install ffmpeg`)
