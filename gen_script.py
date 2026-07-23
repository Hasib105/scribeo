import json
import os
import sys

from groq import Groq
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()  # reads GROQ_API_KEY from a local .env (gitignored, never committed)


# ---------------------------------------------------------------------------
# Pydantic models — extended for multi-scene support
# ---------------------------------------------------------------------------

class DrawShape(BaseModel):
    type: str = "path"  # path | rect | circle | arrow | node
    points: list[list[float]] = Field(default_factory=list)
    x: float = 0
    y: float = 0
    w: float = 100
    h: float = 60
    cx: float = 0
    cy: float = 0
    r: float = 40
    start: list[float] = Field(default_factory=list)
    end: list[float] = Field(default_factory=list)
    text: str = ""
    shape: str = "rect"  # rect | circle | diamond
    color: str = "#89b4fa"
    fill: str = "#1e1e2e"
    width: int = 3
    font_size: int = 20
    head_size: int = 12


class Annotation(BaseModel):
    type: str = "text"  # text | glow
    x: float = 0
    y: float = 0
    cx: float = 0
    cy: float = 0
    text: str = ""
    color: str = "#f5c211"
    font_size: int = 24
    radius: int = 60
    alpha: int = 40


class Step(BaseModel):
    say: str
    action: str = "type"
    scene: str = ""
    file: str = ""
    add: str = ""
    cmd: str = ""
    output: str = ""
    # Theory / draw actions
    draw: dict = Field(default_factory=dict)
    annotations: list[Annotation] = Field(default_factory=list)
    target: dict = Field(default_factory=dict)
    cursor: str = "arrow"
    # Math actions
    latex: str = ""
    highlight_terms: list[str] = Field(default_factory=list)
    x: float = 0
    y: float = 0
    font_size: int = 36
    # Highlight action
    highlight: dict = Field(default_factory=dict)
    # Transitions
    fade_in: bool = False
    fade_duration: float = 0.3


class Scene(BaseModel):
    type: str = "code"  # code | theory | math | split
    bg: str = "#11111a"
    split_ratio: float = 0.5
    files: dict[str, str] = Field(default_factory=dict)
    active_file: str = "main.py"


class Script(BaseModel):
    title: str
    files: dict[str, str] = Field(default_factory=dict)
    active_file: str = "main.py"
    voice: str = "en-US-AndrewNeural"
    scenes: dict[str, Scene] = Field(default_factory=dict)
    initial_scene: str = ""
    steps: list[Step]


# ---------------------------------------------------------------------------
# LLM prompt — generates multi-scene scripts
# ---------------------------------------------------------------------------

topic = " ".join(sys.argv[1:]) or "Python basics: hello world, variable, print"

prompt = f"""Write a coding tutorial as micro-steps for topic: {topic}

Return ONLY a JSON object with this exact shape:
{{
  "title": "string",
  "files": {{"main.py": ""}},
  "active_file": "main.py",
  "voice": "en-US-AndrewNeural",
  "scenes": {{
    "code": {{"type": "code"}},
    "theory": {{"type": "theory", "bg": "#11111a"}},
    "math": {{"type": "math", "bg": "#11111a"}}
  }},
  "initial_scene": "code",
  "steps": [
    {{
      "scene": "code",
      "action": "type",
      "file": "main.py",
      "say": "English explanation of the code below",
      "add": "one or two lines of code\\n",
      "cmd": "",
      "output": ""
    }}
  ]
}}

SCENE TYPES:
- "code": IDE view with editor, file tree, terminal. Default.
- "theory": Whiteboard/canvas for diagrams, shapes, arrows. No code chrome.
- "math": Equation rendering with optional pointer. No code chrome.
- "split": Left = theory canvas, right = code editor (50/50 split).

CODE ACTIONS (scene: "code"):
- "type": type `add` into `file` (1-2 short lines of VALID code, MUST end with \\n).
- "open": switch focus to an existing `file` (add/cmd/output empty).
- "create": create a new empty `file` and focus it; optionally type `add` right after.
- "run": show terminal: type `cmd`, then reveal `output` (scripted stdout/stderr).

THEORY ACTIONS (scene: "theory" or "split"):
- "draw": add shapes to the canvas. Include `draw` object:
  {{
    "shapes": [
      {{"type": "path", "points": [[x1,y1],[x2,y2],...], "color": "#4ade80", "width": 3}},
      {{"type": "rect", "x": 100, "y": 200, "w": 150, "h": 60, "color": "#89b4fa"}},
      {{"type": "circle", "cx": 300, "cy": 200, "r": 40, "color": "#f5c211"}},
      {{"type": "arrow", "start": [100,100], "end": [300,200], "color": "#94a3b8"}},
      {{"type": "node", "x": 400, "y": 200, "text": "Label", "shape": "rect", "color": "#89b4fa"}}
    ]
  }}
- "annotate": add text labels to the canvas. Include `annotations` array:
  [{{"type": "text", "x": 400, "y": 100, "text": "J(θ)", "color": "#f5c211", "font_size": 28}}]
- "point": move a pointer/cursor to a position. Include `target`: {{"x": 300, "y": 200}}.
  Set `cursor` to "arrow" | "dot" | "ring".
- "highlight": draw a glow around a region. Include `highlight`: {{"x": 100, "y": 100, "w": 150, "h": 60, "color": "#f5c211"}}.

MATH ACTIONS (scene: "math"):
- "write_math": render a LaTeX equation. Include `latex` string (e.g. "\\theta := \\theta - \\alpha \\nabla J(\\theta)").
  Optionally include `highlight_terms` array of LaTeX substrings to emphasize.

TRANSITIONS:
- Set `fade_in: true` on a step to fade it in from black.

RULES:
- `say` = natural English, ~5-12 seconds spoken. No markdown.
- Each step MUST have a `scene` field matching one of your scene keys.
- Start with `files` containing every file you will use (empty strings OK).
- For coding topics: use "code" scenes primarily, optionally add "theory" intro.
- For math/ML topics: mix "theory", "math", "split", and "code" scenes.
- Code accumulates per file across steps (don't repeat earlier lines).
- Include at least one "run" step when code produces visible output.
- Last step may be a closing `say` with empty add.
- Pick sensible `title`, file names, and `active_file`.
- Canvas coordinates: x in [50, 1230], y in [80, 680] for full-width scenes.
- For split scenes: canvas is left 50% (x in [50, 590]), code is right 50%."""

client = Groq(api_key=os.environ["GROQ_API_KEY"])
resp = client.chat.completions.create(
    model="llama-3.3-70b-versatile",
    temperature=0.4,
    response_format={"type": "json_object"},
    messages=[
        {"role": "system", "content": "You output only valid JSON. No markdown, no prose."},
        {"role": "user", "content": prompt},
    ],
)

data = json.loads(resp.choices[0].message.content)

# Normalize legacy single-file scripts if the model slips
if "files" not in data or not data["files"]:
    file_name = data.get("file") or data.get("active_file") or "main.py"
    data["files"] = {file_name: data.get("initial_code", "")}
    data["active_file"] = file_name

if "active_file" not in data or data["active_file"] not in data["files"]:
    data["active_file"] = next(iter(data["files"]))

# Ensure scenes dict exists
if "scenes" not in data or not data["scenes"]:
    data["scenes"] = {"code": {"type": "code"}}
    data["initial_scene"] = "code"

if "initial_scene" not in data:
    data["initial_scene"] = next(iter(data["scenes"]))

for s in data.get("steps", []):
    s.setdefault("action", "type")
    s.setdefault("scene", data["initial_scene"])
    s.setdefault("file", "")
    s.setdefault("add", "")
    s.setdefault("cmd", "")
    s.setdefault("output", "")
    if s["action"] in ("type", "create") and s["add"] and not s["add"].endswith("\n"):
        s["add"] += "\n"
    if s["action"] in ("type", "open", "create") and not s["file"]:
        s["file"] = data["active_file"]

data["voice"] = data.get("voice", "en-US-AndrewNeural")

with open("script_sync.json", "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

scene_names = list(data["scenes"].keys())
print(
    f"script_sync.json created: {data['title']} "
    f"({len(data['steps'])} steps, {len(data['files'])} files, "
    f"scenes: {', '.join(scene_names)})"
)
