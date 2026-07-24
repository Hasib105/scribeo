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

class Slide(BaseModel):
    title: str = ""
    bullets: list[str] = Field(default_factory=list)
    highlight: str = ""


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
    mermaid: str = ""  # preferred — Mermaid flowchart / sequence / etc.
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
    slide: Slide | None = None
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
- Prefer action "diagram" with a Mermaid `mermaid` string (NOT hand-placed nodes).
- Use flowchart LR/TD for architecture, sequenceDiagram for request flows.
- Example mermaid:
  flowchart LR
    Client --> LB[Load Balancer]
    LB --> API[API Gateway]
    API --> Svc[Service]
    Svc --> DB[(Database)]
    Svc --> Cache[(Redis)]
- Use slide for tradeoffs (scalability, consistency), whiteboard sparingly.
- Avoid fake code unless the topic asks to implement.""",
    "physics": """DOMAIN = PHYSICS:
- Start with slide (intuition + real-world picture).
- Use diagram with Mermaid for process/force flow OR state changes.
- Use math for key laws (F=ma, V=IR, etc.) with valid mathtext LaTeX.
- Use whiteboard for multi-step problem solving / derivations.
- Keep diagrams conceptual and labeled clearly.""",
    "math": """DOMAIN = MATHEMATICS:
- Heavy use of math + whiteboard (derivations).
- slide for intuition; diagram (Mermaid) only for concept maps / proof structure.
- formula must be valid matplotlib mathtext (\\\\frac, \\\\sum, \\\\partial, \\\\hat).
- parts optional; if present must rebuild formula exactly.""",
    "ml": """DOMAIN = ML / DEEP LEARNING:
- slide → Mermaid diagram (architecture) → math → whiteboard → optional code.
- Mermaid for model pipelines / data flow.
- Math for loss / update rules.""",
    "programming": """DOMAIN = PROGRAMMING:
- IDE actions (create/type/run) are primary.
- Optional intro slide + Mermaid diagram for call flow / modules.
- Never put LaTeX into typed code.""",
    "general": """DOMAIN = GENERAL TUTORIAL:
- Mix slide, Mermaid diagram, math, whiteboard as needed.
- Prefer Mermaid for any architecture/flow visualization.""",
}


topic = " ".join(sys.argv[1:]) or "URL shortener system design: architecture and request flow"
intent = detect_intent(topic)
domain = detect_domain(topic)
domain_guide = DOMAIN_GUIDES.get(domain, DOMAIN_GUIDES["general"])

if intent == "theory":
    structure = """STRUCTURE (THEORY / EXPLAIN — NO CODE unless essential):
1. slide — intuition
2. diagram — Mermaid architecture / flow (REQUIRED for system design & processes)
3. math — key equation(s) when relevant
4. whiteboard — derivation / worked example when relevant
5. closing slide
Do NOT use type/open/create/run. files may be {}.
Actions only: slide | diagram | math | whiteboard."""
elif intent == "mixed":
    structure = """STRUCTURE (EXPLAIN + CODE):
1. slide + Mermaid diagram + math/whiteboard as needed
2. Then create/type/run to implement
3. Closing slide optional"""
else:
    structure = """STRUCTURE (CODE PRIMARY):
1. Optional short slide + Mermaid diagram for structure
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
      "action": "type"|"open"|"create"|"run"|"slide"|"diagram"|"math"|"whiteboard",
      "say": "natural English narration, 5–15 seconds. No markdown.",
      "reveal": "progressive"|"all",
      "file": "main.py",
      "add": "code lines ending in \\n",
      "cmd": "",
      "output": "",
      "slide": {{"title":"", "bullets":[], "highlight":""}},
      "diagram": {{
        "title": "Architecture",
        "mermaid": "flowchart LR\\n  A[Client] --> B[API]\\n  B --> C[(DB)]",
        "direction": "LR",
        "nodes": [],
        "edges": []
      }},
      "math": {{"formula":"LaTeX mathtext", "parts":[], "caption":""}},
      "whiteboard": {{"lines":["...", "..."]}}
    }}
  ]
}}

ACTION RULES:
- "slide" → concepts / intuition. highlight = formula (unicode or mathtext).
- "diagram" → PREFER filling `diagram.mermaid` with valid Mermaid (flowchart, sequenceDiagram, stateDiagram-v2, classDiagram, mindmap).
  Do NOT wrap mermaid in markdown fences.
  Keep node labels short. Dark theme will be applied by the renderer.
  You MAY leave nodes/edges empty when mermaid is set.
  Legacy nodes/edges still allowed as fallback only.
- "math" → one equation. formula = matplotlib mathtext WITHOUT $...$.
  parts OPTIONAL; must rebuild formula or leave [].
- "whiteboard" → ALWAYS {{"lines":[...]}} object, never a bare array. Each line mathtext or plain.
- "type"/"run"/"open"/"create" → real code only, never LaTeX.

QUALITY:
- Narration teaches; do not just read bullets.
- For system design: at least one sequenceDiagram OR flowchart showing the request path.
- For physics/math: at least one math or whiteboard step with correct notation.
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
                "For diagrams prefer Mermaid source in diagram.mermaid. "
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

VIEW_ACTIONS = {"slide", "diagram", "math", "whiteboard"}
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

    slide = step.get("slide")
    if isinstance(slide, str):
        step["slide"] = {"title": slide, "bullets": [], "highlight": ""}
    elif isinstance(slide, list):
        step["slide"] = {"title": "Concept", "bullets": [str(x) for x in slide], "highlight": ""}

    diagram = step.get("diagram")
    if isinstance(diagram, str):
        step["diagram"] = {"mermaid": diagram, "title": "Architecture"}
    elif isinstance(diagram, list):
        step["diagram"] = {"nodes": diagram, "edges": []}
    elif isinstance(diagram, dict):
        # Strip markdown fences from mermaid if present
        mmd = diagram.get("mermaid") or ""
        if mmd.strip().startswith("```"):
            lines = mmd.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            diagram["mermaid"] = "\n".join(lines).strip()


for s in data.get("steps", []):
    s.setdefault("action", "type")
    s.setdefault("file", "")
    s.setdefault("add", "")
    s.setdefault("cmd", "")
    s.setdefault("output", "")
    s.setdefault("reveal", "progressive")
    _coerce_view_fields(s)

    if intent == "theory" and s["action"] in CODE_ACTIONS:
        s["action"] = "slide"
        s["slide"] = s.get("slide") or {
            "title": data.get("title", "Concept"),
            "bullets": [s.get("say", "")[:120]] if s.get("say") else [],
            "highlight": "",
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
has_mmd = any(
    isinstance(s.get("diagram"), dict) and s["diagram"].get("mermaid")
    for s in data.get("steps", [])
)
print(
    f"script_sync.json created: {data['title']} "
    f"({len(data['steps'])} steps, intent={intent}, domain={domain}, "
    f"mermaid={has_mmd}, actions={actions})"
)
