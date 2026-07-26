import json
import os
import re
import sys

from groq import Groq
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class DiagramNode(BaseModel):
    id: str = ""
    label: str = ""
    x: int = 100
    y: int = 300
    w: int = 140
    h: int = 70
    shape: str = "box"
    color: str = "blue"


class DiagramEdge(BaseModel):
    from_: str = Field(default="", alias="from")
    to: str = ""
    label: str = ""
    style: str = "solid"

    model_config = {"populate_by_name": True}


class Diagram(BaseModel):
    title: str = ""
    mermaid: str = ""  # legacy ignored — Manim icon nodes only
    direction: str = "LR"
    nodes: list[DiagramNode] = Field(default_factory=list)
    edges: list[DiagramEdge] = Field(default_factory=list)


class Math(BaseModel):
    formula: str = ""
    parts: list[str] = Field(default_factory=list)
    caption: str = ""


class Whiteboard(BaseModel):
    lines: list[str] = Field(default_factory=list)


class Step(BaseModel):
    say: str
    action: str = "type"
    file: str = ""
    add: str = ""
    cmd: str = ""
    output: str = ""
    diagram: Diagram | None = None
    math: Math | None = None
    whiteboard: Whiteboard | None = None
    reveal: str = "progressive"


class Script(BaseModel):
    title: str
    files: dict[str, str] = Field(default_factory=dict)
    active_file: str = "main.py"
    steps: list[Step]


# ---------------------------------------------------------------------------
# Topic intent + domain
# ---------------------------------------------------------------------------

_CODE_HINTS = re.compile(
    r"\b(code|coding|implement|implementation|python|javascript|java|typescript|"
    r"program|script|function|class|debug|refactor|api|project|run|terminal|"
    r"vs\s*code|ide)\b",
    re.I,
)
_THEORY_HINTS = re.compile(
    r"\b(theory|concept|intuition|explain|explanation|math|equation|derive|"
    r"derivation|diagram|whiteboard|overview|what\s+is|why|physics|system\s*design)\b",
    re.I,
)


def detect_intent(topic: str) -> str:
    has_code = bool(_CODE_HINTS.search(topic))
    has_theory = bool(_THEORY_HINTS.search(topic))
    if has_theory and not has_code:
        return "theory"
    if has_code and not has_theory:
        return "code"
    if has_theory and has_code:
        return "mixed"
    if re.search(
        r"\b(gradient|neural|regression|loss|backprop|matrix|vector|probability|"
        r"force|velocity|circuit|load\s*balancer|microservice|cache|database)\b",
        topic,
        re.I,
    ):
        return "theory"
    return "code"


def detect_domain(topic: str) -> str:
    """system_design | physics | math | programming | ml | general"""
    t = topic.lower()
    if re.search(r"system\s*design|microservice|load\s*balanc|cdn|kafka|redis|postgres|"
                 r"architecture|distributed|rate\s*limit|message\s*queue|api\s*gateway", t):
        return "system_design"
    if re.search(r"\bphysics|newton|force|velocity|acceleration|momentum?|energy|"
                 r"circuit|ohm|voltage|current|wave|optics|thermodynamics\b", t):
        return "physics"
    if re.search(r"\bmath|calculus|algebra|derivative|integral|matrix|vector|"
                 r"probability|statistics|geometry|trigonometry|linear\s*algebra\b", t):
        return "math"
    if re.search(r"\b(neural|gradient|backprop|regression|ml|machine\s*learning|"
                 r"deep\s*learning|perceptron|transformer)\b", t):
        return "ml"
    if re.search(r"\b(python|javascript|java|code|program|function|class|api)\b", t):
        return "programming"
    return "general"


DOMAIN_GUIDES = {
    "system_design": """DOMAIN = SYSTEM DESIGN:
- Diagrams MUST use Manim icon nodes (NOT Mermaid, NOT Excalidraw boxes).
- Shapes: phone, load_balancer, server, servers, database, redis, dns, table, cloud, globe, router, api, shield, lock, firewall, docker, kubernetes, pipeline, monitor, cpu, memory, disk, browser, smartphone, tablet.
- Colors: cyan, pink, orange, teal, yellow, red (neon on black).
- Always set x,y,w,h for layout. Labels under icons in ALL CAPS when shown.
- Use diverse shapes: phone → LB → servers → database → redis.
- Use whiteboard for tradeoffs. Avoid fake code unless implementing.""",
    "physics": """DOMAIN = PHYSICS:
- Start with whiteboard (intuition).
- Use Manim diagram with arrow, triangle, circle, cylinder, process, decision for forces/processes.
- Use math for key laws. Whiteboard for multi-step derivations.""",
    "math": """DOMAIN = MATHEMATICS:
- Heavy use of math + whiteboard (derivations).
- Whiteboard for intuition; Manim diagram with hexagon, pentagon, star, sigma, pi, delta for concept maps.
- formula must be valid matplotlib mathtext.""",
    "ml": """DOMAIN = ML / DEEP LEARNING:
- Manim diagram (brain, neural_network, robot, gpu, chip, arrow, process icons) → math → whiteboard.
- Use neural_network shape for architecture diagrams.
- Math for loss / update rules.""",
    "programming": """DOMAIN = PROGRAMMING:
- IDE actions (create/type/run) are primary.
- Optional Manim diagram for call flow: use function, class_box, package, file, folder, binary_tree, linked_list, stack, queue.
- Never put LaTeX into typed code.""",
    "general": """DOMAIN = GENERAL TUTORIAL:
- Mix Manim diagram, math, whiteboard as needed.
- Architecture/flow = Manim icon nodes only.
- Pick shapes from the full list: programming, data structure, UML, networking, security, DevOps, AI, OS, web, documentation shapes.""",
}


topic = " ".join(sys.argv[1:]) or "URL shortener system design: architecture and request flow"
intent = detect_intent(topic)
domain = detect_domain(topic)
domain_guide = DOMAIN_GUIDES.get(domain, DOMAIN_GUIDES["general"])

if intent == "theory":
    structure = """STRUCTURE (THEORY / EXPLAIN — NO CODE unless essential):
1. whiteboard — intuition / summary
2. diagram — Manim neon icon architecture / flow (REQUIRED for system design)
3. math — key equation(s) when relevant
4. whiteboard — derivation when relevant
Do NOT use type/open/create/run. files may be {}.
Actions only: diagram | math | whiteboard."""
elif intent == "mixed":
    structure = """STRUCTURE (EXPLAIN + CODE):
1. Manim diagram + math/whiteboard as needed
2. Then create/type/run to implement"""
else:
    structure = """STRUCTURE (CODE PRIMARY):
1. Optional Manim diagram for structure
2. create/type/run for implementation
3. At least one run with output when applicable"""

prompt = f"""Write a clear educational tutorial as micro-steps for topic: {topic}

Detected intent: {intent}
Detected domain: {domain}

{domain_guide}

{structure}

Return ONLY a JSON object:
{{
  "title": "string",
  "files": {{"main.py": ""}},
  "active_file": "main.py",
  "steps": [
    {{
      "action": "type"|"open"|"create"|"run"|"diagram"|"math"|"whiteboard",
      "say": "natural English narration, 5–15 seconds. No markdown.",
      "reveal": "progressive"|"all",
      "file": "main.py",
      "add": "code lines ending in \\n",
      "cmd": "",
      "output": "",
      "diagram": {{
        "title": "STATELESS",
        "nodes": [
          {{"id": "phone", "shape": "phone", "color": "pink", "x": 80, "y": 140, "w": 220, "h": 440}},
          {{"id": "lb", "label": "LOAD BALANCER", "shape": "load_balancer", "color": "cyan", "x": 420, "y": 260, "w": 280, "h": 200}},
          {{"id": "db", "label": "DATABASE", "shape": "database", "color": "orange", "x": 800, "y": 280, "w": 180, "h": 160}}
        ],
        "edges": [],
        "annotations": []
      }},
      "math": {{"formula":"LaTeX mathtext", "parts":[], "caption":""}},
      "whiteboard": {{"lines":["...", "..."]}}
    }}
  ]
}}

ACTION RULES:
- "diagram" → Manim neon icons ONLY. Fill nodes[] + edges[] (+ annotations[]).
  NEVER use mermaid, Excalidraw, or plain text-only boxes for system design.
  Available shapes — Manim creates these automatically:
  ICON SHAPES (neon system-design icons):
    phone/mobile        — smartphone with social feed
    load_balancer/lb    — diamond + branch squares
    server/app          — single rack unit with LEDs
    servers/server_farm — multiple server stacks
    database/db         — cylinder glyph
    redis/cache         — isometric cube with shapes
    dns/book            — open-book DNS glyph
    table/schema        — DB schema card with fields
  GENERIC SHAPES (Manim built-in geometry):
    box/rectangle       — rounded rectangle (default)
    circle              — circle
    diamond             — rotated square
    hexagon             — 6-sided polygon
    triangle            — 3-sided polygon
    star                — 5-pointed star
    pentagon            — 5-sided polygon
    octagon             — 8-sided polygon
    capsule/stadium     — rounded-end rectangle
    parallelogram       — slanted rectangle
    trapezoid           — tapered rectangle
    cross               — plus sign
    ring/donut          — circle with hole
    cylinder            — 3D cylinder
    arrow/arrow_right   — horizontal arrow
    arrow_up/arrow_down — vertical arrows
    process             — wide rounded box
    decision            — diamond (flowchart)
    data                — parallelogram (flowchart)
    terminator          — capsule (start/end)
    cloud               — cloud shape
    blob                — organic random shape
    wave                — sine wave line
  PROGRAMMING SHAPES:
    terminal            — dark rounded rect with title bar
    code_brackets       — curly braces
    function            — rounded function box
    class_box           — UML-style class with divider
    package             — package with tab
    gear                — gear/cog icon
  DATA STRUCTURE SHAPES:
    binary_tree         — tree with 3 levels of nodes
    linked_list         — connected boxes with arrows
    stack               — stacked horizontal boxes
    queue               — horizontal FIFO boxes with arrows
    hash_table          — key-value row pairs
    graph_network       — random network graph
  UML SHAPES:
    uml_class           — 3-section class box
    use_case            — oval use case
    component           — component with ports
    sequence            — lifeline boxes with vertical lines
  NETWORKING SHAPES:
    globe               — world with meridian/equator
    router              — device with antenna + arrows
    api                 — rounded box with GET/POST/PUT/DEL
    network_nodes       — 5-node connected network
    cloud_server        — cloud outline
    cdn                 — 3-node triangle network
  SECURITY SHAPES:
    shield              — shield polygon
    lock                — padlock with shackle + keyhole
    key                 — key with head + teeth
    firewall            — brick wall pattern
    fingerprint         — concentric arc fingerprint
    eye                 — eye with iris + pupil
  DEVOPS/CLOUD SHAPES:
    docker              — whale container with boxes
    kubernetes          — ship wheel with spokes
    pipeline            — connected stage boxes
    git_branch          — branching commit lines
    rocket              — rocket with fins + flame
    monitor             — screen with stand
  AI/ML SHAPES:
    brain               — brain with wrinkles
    neural_network      — 4-layer connected nodes
    robot               — robot head with antenna
    gpu                 — GPU card with pins
    chip                — IC chip with pins
    atom                — nucleus with orbital rings
  OS/HARDWARE SHAPES:
    cpu                 — processor with pins
    memory              — RAM stick with chips
    disk                — HDD platter with tracks
    process             — rounded process box
    thread              — horizontal thread lines
    file                — file with folded corner
    folder              — folder with tab
  WEB/MOBILE SHAPES:
    browser             — browser with tabs + URL bar
    smartphone          — phone with home button
    tablet              — tablet with screen
    wifi                — wifi arcs + dot
    bluetooth           — bluetooth rune
  DOCUMENTATION SHAPES:
    book                — open book with pages
    clipboard           — clipboard with lines
    puzzle              — jigsaw piece
    wrench              — wrench tool
    lightbulb           — lightbulb idea icon
    flag                — flag on pole
  MATH/SCIENCE SHAPES:
    sigma/π/infinity/Δ/Θ — Greek math symbols
  MISC SHAPES:
    flag_checkered      — racing flag
    target              — bullseye target
    compass             — compass with needle
    map                 — folded map
    clock               — clock face with hands
  Colors: cyan|pink|orange|teal|yellow|red|white|gray.
  Always set x,y,w,h. VARY shapes across diagrams — pick different shapes for each node.

  SHAPE SELECTION RULES — USE THE RIGHT SHAPE FOR THE CONCEPT:
  - Linked list → use "linked_list" (NOT box/circle/triangle)
  - Binary tree → use "binary_tree"
  - Stack → use "stack"
  - Queue → use "queue"
  - Hash table → use "hash_table"
  - Graph/network → use "graph_network" or "network_nodes"
  - Neural network → use "neural_network"
  - UML class → use "class_box" or "uml_class"
  - Flowchart decision → use "decision"
  - Flowchart process → use "process"
  - Flowchart start/end → use "terminator"
  - API endpoint → use "api"
  - Server → use "server" or "servers"
  - Database → use "database"
  - Cache/Redis → use "redis"
  - Load balancer → use "load_balancer"
  - Docker container → use "docker"
  - Kubernetes → use "kubernetes"
  - Security → use "shield", "lock", "firewall"
  - Brain/AI → use "brain", "neural_network", "robot"
  - CPU/processor → use "cpu", "chip"
  - Memory/RAM → use "memory"
  - Hard disk → use "disk"
  - File → use "file"
  - Folder → use "folder"
  - Web browser → use "browser"
  - Mobile → use "smartphone" or "tablet"
  - WiFi → use "wifi"
  - Pipeline/CI/CD → use "pipeline"
  - Git branching → use "git_branch"
  - Deployment → use "rocket"
  - Monitoring → use "monitor"
  - Documentation → use "book", "clipboard"
  - Ideas → use "lightbulb"
  - Puzzle/concepts → use "puzzle"
  - Tools → use "wrench"
  - Target/goal → use "target"
  - Clock/time → use "clock"
  - Math symbols → use "sigma", "pi", "infinity", "delta", "theta"

  NEVER use random shapes (box/circle/triangle) when a specialized shape exists.
  Each diagram should use 2-4 DIFFERENT specialized shapes for visual variety.
- "math" → one equation. formula = matplotlib mathtext WITHOUT $...$.
- "whiteboard" → ALWAYS {{"lines":[...]}} object. Each line mathtext or plain.
- "type"/"run"/"open"/"create" → real code only, never LaTeX.

QUALITY:
- Narration teaches; do not just read bullets.
- For system design: use diverse Manim icons (phone → LB → servers → DB → redis).
- For physics/math: use hexagon, triangle, arrow, cylinder for forces/processes.
- Each diagram should use 2-4 DIFFERENT shapes for visual variety.
- NEVER put LaTeX into type/add.
"""

client = Groq(api_key=os.environ["GROQ_API_KEY"])
resp = client.chat.completions.create(
    model="llama-3.3-70b-versatile",
    temperature=0.35,
    response_format={"type": "json_object"},
    messages=[
        {
            "role": "system",
            "content": (
                "You output only valid JSON. No markdown, no prose. "
                "Diagrams must use Manim icon shapes (phone, load_balancer, server, database, redis, dns). "
                "Never emit mermaid or Excalidraw. "
                "Respect intent: theory-only topics must not include code actions."
            ),
        },
        {"role": "user", "content": prompt},
    ],
)

data = json.loads(resp.choices[0].message.content)

if "files" not in data or data["files"] is None:
    data["files"] = {}
if not data["files"] and intent != "theory":
    file_name = data.get("file") or data.get("active_file") or "main.py"
    data["files"] = {file_name: data.get("initial_code", "")}
    data["active_file"] = file_name

if data.get("active_file") and data["files"] and data["active_file"] not in data["files"]:
    data["active_file"] = next(iter(data["files"]))
elif not data.get("active_file"):
    data["active_file"] = next(iter(data["files"]), "")

VIEW_ACTIONS = {"diagram", "math", "whiteboard"}
CODE_ACTIONS = {"type", "open", "create", "run"}


def _coerce_view_fields(step: dict) -> None:
    wb = step.get("whiteboard")
    if isinstance(wb, list):
        step["whiteboard"] = {"lines": [str(x) for x in wb]}
    elif isinstance(wb, str):
        step["whiteboard"] = {"lines": [wb]}
    elif wb is None and step.get("action") == "whiteboard":
        step["whiteboard"] = {"lines": []}

    math = step.get("math")
    if isinstance(math, str):
        step["math"] = {"formula": math, "parts": [], "caption": ""}
    elif isinstance(math, list):
        step["math"] = {
            "formula": " ".join(str(x) for x in math),
            "parts": [str(x) for x in math],
            "caption": "",
        }
    if isinstance(step.get("math"), dict):
        m = step["math"]
        formula = m.get("formula") or ""
        parts = m.get("parts") or []
        if parts:
            def _norm(s: str) -> str:
                s = (s or "").replace(" ", "").replace("{", "").replace("}", "")
                while "\\\\" in s:
                    s = s.replace("\\\\", "\\")
                return s
            joined = _norm("".join(str(p) for p in parts))
            joined_sp = _norm(" ".join(str(p) for p in parts))
            target = _norm(formula)
            if joined != target and joined_sp != target:
                m["parts"] = []

    diagram = step.get("diagram")
    if isinstance(diagram, str):
        step["diagram"] = {"title": "Architecture", "nodes": [], "edges": []}
    elif isinstance(diagram, list):
        step["diagram"] = {"nodes": diagram, "edges": []}
    elif isinstance(diagram, dict):
        diagram.pop("mermaid", None)
        diagram.pop("source", None)


for s in data.get("steps", []):
    s.setdefault("action", "type")
    s.setdefault("file", "")
    s.setdefault("add", "")
    s.setdefault("cmd", "")
    s.setdefault("output", "")
    s.setdefault("reveal", "progressive")
    _coerce_view_fields(s)

    if intent == "theory" and s["action"] in CODE_ACTIONS:
        s["action"] = "whiteboard"
        s["whiteboard"] = s.get("whiteboard") or {
            "lines": [s.get("say", "")[:120]] if s.get("say") else [],
        }
        s["add"] = ""
        s["cmd"] = ""
        s["output"] = ""

    add = s.get("add") or ""
    if s["action"] in ("type", "create") and re.search(r"\\[a-zA-Z]+|\\frac|\\sum|\\sigma", add):
        s["action"] = "math"
        s["math"] = {
            "formula": add.strip().strip("`").strip("$"),
            "parts": [],
            "caption": "",
        }
        s["add"] = ""

    if s["action"] in ("type", "create") and s["add"] and not s["add"].endswith("\n"):
        s["add"] += "\n"
    if s["action"] in ("type", "open", "create") and not s["file"] and data.get("active_file"):
        s["file"] = data["active_file"]

try:
    Script(**data)
except Exception as exc:
    print(f"schema warning (continuing): {exc}")

data["voice"] = "en-US-AndrewNeural"
data["intent"] = intent
data["domain"] = domain

with open("script_sync.json", "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

actions = [s.get("action", "?") for s in data.get("steps", [])]
has_manim_diag = any(
    isinstance(s.get("diagram"), dict) and s["diagram"].get("nodes")
    for s in data.get("steps", [])
    if s.get("action") == "diagram"
)
print(
    f"script_sync.json created: {data['title']} "
    f"({len(data['steps'])} steps, intent={intent}, domain={domain}, "
    f"manim_diagrams={has_manim_diag}, actions={actions})"
)
