# Synced code-tutorial video generator

English voice (TTS) + VS Code-style typing animation, synced. Voice first →
duration → code types (or terminal runs) within that duration.

Supports **single-file** and **multi-file project** tutorials with a file tree,
editor tabs, and a scripted terminal panel.

## Install
```bash
pip install groq pydantic python-dotenv edge-tts moviepy pillow numpy imageio-ffmpeg
# + ffmpeg on the system (brew install ffmpeg / apt install ffmpeg / winget install Gyan.FFmpeg)
```

## Setup
```bash
cp .env.example .env
# edit .env and put your GROQ_API_KEY
```

## Use
```bash
# LLM generates a multi-file script (when the topic needs it)
python gen_script.py "Tiny Python project: greet helper + main, then run"
python sync_video_gen.py

# Or start from the hand-written example
copy examples\project_demo.json script_sync.json   # Windows
# cp examples/project_demo.json script_sync.json  # macOS/Linux
python sync_video_gen.py
```

## Script format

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

| Action | What happens on screen |
|--------|-------------------------|
| `type` | Types `add` into `file` (voice-synced) |
| `open` | Focuses an existing file in the tree/tab |
| `create` | Adds a new file, focuses it, optionally types `add` |
| `run` | Types `cmd` in the terminal, then reveals `output` |

Legacy single-file scripts (`file` + `initial_code` + `add`-only steps) still work.

## Notes
- `.env` is gitignored — never commit API keys.
- Terminal `output` is **scripted** (from the JSON), not live execution — videos stay reproducible.
- Each typed `add` gets a trailing newline so accumulated code stays on separate lines.
- Final audio is concatenated from the per-step MP3s and set on the video explicitly.
