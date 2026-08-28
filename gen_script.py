"""Generate a tutorial script_sync.json from a topic string via Groq.

Refactored to be importable (the old version fired a Groq API call at module
import time, so nothing could import or test it) and to actually enforce
validation — the old version parsed the LLM output into Pydantic models,
caught the exception, and just printed a warning while writing the file
regardless (`except Exception as exc: print(f"schema warning (continuing)")`).
That is exactly how the reported quality problems shipped silently. Now:
generate -> validate -> one Groq repair round-trip on errors -> validate
again -> refuse to write if it's still broken (unless --force).

CLI:
    python gen_script.py "python lambda functions with explanation"
    python gen_script.py "hash tables" --project cs-fundamentals --force

Output always lands in projects/<slug>/scripts/ (see paths.py) — never the
repo root.
"""

import argparse
import json
import os
import re

from pathlib import Path

import catalog
import languages
import paths
import script_model as sm
import validate_script as vs

# ---------------------------------------------------------------------------
# Topic intent + domain
# ---------------------------------------------------------------------------

#: Every language the pipeline can actually run, plus the spellings people use
#: for them. Built from the registry so a new `Language(...)` entry makes
#: "write me a zig tutorial" read as a code topic without editing this file.
_LANG_NAMES = re.compile(
    r"\b(" + "|".join(
        sorted(
            set(languages.executable_names())
            | {"c\\+\\+", "cpp", "golang", "js", "ts", "node", "c#", "csharp",
               "kotlin", "scala", "dart", "sql", "shell", "bash"},
            key=len, reverse=True,
        )
    ) + r")\b",
    re.I,
)

_CODE_HINTS = re.compile(
    r"\b(code|coding|implement|implementation|"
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
    # Naming a language is a code hint on its own: "explain go channels" is a
    # mixed topic, not a theory-only one.
    has_code = bool(_CODE_HINTS.search(topic) or _LANG_NAMES.search(topic))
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
    """system_design | physics | math | programming | ml | cs_theory | general"""
    t = topic.lower()
    if re.search(r"system\s*design|microservice|load\s*balanc|cdn|kafka|redis|postgres|"
                 r"architecture|distributed|rate\s*limit|message\s*queue|api\s*gateway", t):
        return "system_design"
    if re.search(r"\bphysics|newton|force|velocity|acceleration|momentum?|energy|"
                 r"circuit|ohm|voltage|current|wave|optics|thermodynamics\b", t):
        return "physics"
    if re.search(r"\b(data\s*structure|algorithm|binary\s*tree|linked\s*list|hash\s*table|"
                 r"graph|automat|grammar|complexity|big\s*o|recursion|sort|search)\b", t):
        return "cs_theory"
    if re.search(r"\bmath|calculus|algebra|derivative|integral|matrix|vector|"
                 r"probability|statistics|geometry|trigonometry|linear\s*algebra\b", t):
        return "math"
    if re.search(r"\b(neural|gradient|backprop|regression|ml|machine\s*learning|"
                 r"deep\s*learning|perceptron|transformer)\b", t):
        return "ml"
    if re.search(r"\b(code|program|function|class|api)\b", t) or _LANG_NAMES.search(t):
        return "programming"
    return "general"


# catalog.py topic tags to pull the shape reference from for each domain.
_DOMAIN_TOPICS = {
    "system_design": ("system_design",),
    "physics": ("math",),
    "cs_theory": ("cs_datastructures", "cs_algorithms"),
    "math": ("math",),
    "ml": ("ml",),
    "programming": ("python",),
    "general": (),
}

DOMAIN_GUIDES = {
    "system_design": """DOMAIN = SYSTEM DESIGN:
- Diagrams MUST use Manim icon nodes (NOT Mermaid, NOT Excalidraw boxes).
- Always set x,y,w,h for layout. Labels under icons in ALL CAPS when shown.
- Use diverse shapes: phone -> LB -> servers -> database -> redis.
- Use whiteboard for tradeoffs. Avoid fake code unless implementing.""",
    "physics": """DOMAIN = PHYSICS:
- Start with whiteboard (intuition).
- Use Manim diagram with arrow, triangle, circle, cylinder, process, decision for forces/processes.
- Use math for key laws. Whiteboard for multi-step derivations.""",
    "cs_theory": """DOMAIN = COMPUTER SCIENCE THEORY (data structures / algorithms):
- slide (problem) -> diagram (the structure) -> whiteboard (the invariant/complexity)
  -> type+run (a short executable Python model of the concept, so the video shows
  something REAL, not just narration) -> diagram (state after an operation) -> slide (takeaways).
- Prefer the data_structure / cs_algorithms shapes: binary_tree, linked_list, stack,
  queue, hash_table, graph_network.""",
    "math": """DOMAIN = MATHEMATICS:
- Heavy use of math + whiteboard (derivations).
- Whiteboard for intuition; Manim diagram with hexagon, pentagon, star, sigma, pi, delta for concept maps.
- formula must be valid matplotlib mathtext.""",
    "ml": """DOMAIN = ML / DEEP LEARNING:
- Manim diagram (brain, neural_network, robot, gpu, chip, arrow, process icons) -> math -> whiteboard.
- Use neural_network shape for architecture diagrams.
- Math for loss / update rules.""",
    "programming": """DOMAIN = PYTHON PROGRAMMING (top priority track):
- IDE actions (create/type/run) are primary. Small `add` chunks (1-6 lines).
- Narration for a `type` step MUST name the identifiers that step introduces —
  don't narrate a different function/variable than what's being typed.
- A `run` step's `output` MUST be exactly what the code typed SO FAR prints —
  never describe output for a function that hasn't been typed yet.
- Optional Manim diagram for call flow: function, class_box, package, file, folder,
  binary_tree, linked_list, stack, queue.
- Never put LaTeX into typed code.""",
    "general": """DOMAIN = GENERAL TUTORIAL:
- Mix Manim diagram, math, whiteboard as needed.
- Architecture/flow = Manim icon nodes only.""",
}


def build_prompt(topic: str, intent: str, domain: str) -> str:
    domain_guide = DOMAIN_GUIDES.get(domain, DOMAIN_GUIDES["general"])
    shape_reference = catalog.catalog_prompt_block(topics=_DOMAIN_TOPICS.get(domain, ()))

    if intent == "theory":
        structure = """STRUCTURE (THEORY / EXPLAIN -- NO CODE unless essential):
1. slide -- title + 3-4 bullets introducing the idea
2. diagram -- Manim neon icon architecture / flow (REQUIRED for system design)
3. whiteboard -- intuition / a short derivation
4. math -- key equation(s) when relevant
5. slide -- takeaways
Do NOT use type/open/create/run. files may be {}.
Actions only: slide | diagram | math | whiteboard | listing."""
    elif intent == "mixed":
        structure = """STRUCTURE (EXPLAIN + CODE):
1. slide + Manim diagram + whiteboard as needed
2. Then create/type/run to implement, one small step at a time"""
    else:
        structure = """STRUCTURE (CODE PRIMARY -- top priority track):
1. slide -- what this concept is and why it matters (no syntax yet)
2. create/type -- a MINIMAL snippet (1-6 lines), narration names the new identifiers
3. run -- with REAL output for exactly the code typed so far
4. whiteboard -- the rule generalized in 1-3 short lines
5. Repeat for the next concept in a new file
6. slide -- takeaways"""

    return f"""Write a clear educational tutorial as micro-steps for topic: {topic}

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
      "action": "type"|"open"|"create"|"run"|"diagram"|"math"|"whiteboard"|"slide"|"listing",
      "say": "natural English narration, 5-15 seconds. No markdown.",
      "reveal": "progressive"|"all",
      "file": "main.py",
      "add": "code lines ending in \\n",
      "cmd": "",
      "output": "",
      "diagram": {{"title": "STATELESS", "nodes": [...], "edges": [...], "annotations": []}},
      "math": {{"formula":"matplotlib mathtext", "parts":[], "caption":""}},
      "whiteboard": {{"lines":["...", "..."]}},
      "slide": {{"title":"...", "bullets":["...", "..."], "highlight":""}}
    }}
  ]
}}

{shape_reference}

ACTION RULES:
- "diagram" -> nodes[] using ONLY shape names from the reference above. Never invent a name.
  Always set x,y,w,h. VARY shapes across diagrams -- 2-4 different shapes per diagram.
- "math" -> one equation. formula = matplotlib mathtext WITHOUT $...$.
- "whiteboard" -> ALWAYS {{"lines":[...]}}. Each line mathtext or plain -- do not mix a math
  symbol into an otherwise-English sentence, it renders wrong; keep math-only lines separate.
- "slide" -> {{"title","bullets":[3-4 short strings],"highlight":""}}. No syntax on a slide.
- "type"/"run"/"open"/"create" -> real code only, never LaTeX.
- "run".output MUST be exactly what the code TYPED SO FAR would really print. Never
  describe output for a function/variable that a LATER step introduces.

LANGUAGE:
- Default to Python. If the topic names another language, use it: give every file
  that language's extension ("main.go", "app.js", "Main.java") and set
  "active_file" to match. There is no language field -- the extension IS the
  declaration.
- "run".cmd must be the idiomatic launcher for one existing file:
  python main.py | go run main.go | node app.js | java Main.java | ruby app.rb |
  php index.php | perl x.pl | bash demo.sh | Rscript a.R | lua a.lua |
  elixir a.exs | julia a.jl | swift a.swift | zig run a.zig | runghc a.hs |
  tsx a.ts. For c/cpp/rust, use two steps: "gcc main.c -o app" then "./app".
- No shell operators in cmd -- no pipes, redirects, &&, or $(...). One file per cmd.
- Tab-indented languages (Go) use real \\t in "add".

QUALITY:
- Narration teaches; do not just read bullets. Narrate what's on screen THIS step.
- Each diagram should use 2-4 DIFFERENT shapes for visual variety.
- NEVER put LaTeX into type/add.
"""


def call_groq(client, prompt: str, *, repair_context: str | None = None) -> dict:
    system = (
        "You output only valid JSON. No markdown, no prose. "
        "Diagrams must use only shape names from the provided reference. "
        "Never emit mermaid or Excalidraw. "
        "Respect intent: theory-only topics must not include code actions."
    )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    if repair_context:
        messages.append({
            "role": "user",
            "content": (
                "Your previous JSON failed validation with these errors:\n\n"
                f"{repair_context}\n\n"
                "Return a corrected JSON object fixing every error above. "
                "Same format as before, ONLY the JSON object."
            ),
        })
    resp = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        temperature=0.35,
        response_format={"type": "json_object"},
        messages=messages,
    )
    return json.loads(resp.choices[0].message.content)


def postprocess(data: dict, intent: str) -> dict:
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

    for s in data.get("steps", []):
        s.setdefault("action", "type")
        s.setdefault("file", "")
        s.setdefault("add", "")
        s.setdefault("cmd", "")
        s.setdefault("output", "")
        s.setdefault("reveal", "progressive")
        sm.coerce_view_fields(s)

        if intent == "theory" and s["action"] in sm.CODE_ACTIONS:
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
            s["math"] = {"formula": add.strip().strip("`").strip("$"), "parts": [], "caption": ""}
            s["add"] = ""

        if s["action"] in ("type", "create") and s["add"] and not s["add"].endswith("\n"):
            s["add"] += "\n"
        if s["action"] in ("type", "open", "create") and not s["file"] and data.get("active_file"):
            s["file"] = data["active_file"]

    return data


def generate(topic: str, *, voice: str = "en-US-AndrewNeural") -> tuple[dict, vs.Report]:
    """Generate + validate + one repair round-trip. Returns (data, final_report)."""
    from groq import Groq  # deferred: gen_script.py stays importable without the groq package

    intent = detect_intent(topic)
    domain = detect_domain(topic)
    prompt = build_prompt(topic, intent, domain)

    client = Groq(api_key=os.environ["GROQ_API_KEY"])
    raw = call_groq(client, prompt)
    data = postprocess(raw, intent)
    data["voice"] = voice
    data["intent"] = intent
    data["domain"] = domain

    report = vs.validate_script(data)
    if report.errors:
        print(f"generation had {len(report.errors)} error(s); asking Groq for one repair pass...")
        raw2 = call_groq(client, prompt, repair_context=report.format())
        data2 = postprocess(raw2, intent)
        data2["voice"] = voice
        data2["intent"] = intent
        data2["domain"] = domain
        report2 = vs.validate_script(data2)
        if len(report2.errors) < len(report.errors):
            data, report = data2, report2

    return data, report


def main(argv=None) -> int:
    from dotenv import load_dotenv
    load_dotenv()

    parser = argparse.ArgumentParser(description="Generate a tutorial script from a topic.")
    parser.add_argument("topic", nargs="*", help="Tutorial topic, e.g. 'python lambda functions'")
    parser.add_argument("--project", "-p", default=paths.DEFAULT_PROJECT,
                        help="project slug to write into (default: %(default)s)")
    parser.add_argument("--out", default=None,
                        help="explicit output path; normally omit and let --project decide")
    parser.add_argument("--force", action="store_true", help="write even if validation still has errors")
    args = parser.parse_args(argv)

    topic = " ".join(args.topic) or "URL shortener system design: architecture and request flow"

    # Scripts always land in projects/<slug>/scripts/ — never the repo root.
    if args.out:
        out_path = Path(args.out)
    else:
        proj = paths.project(args.project).ensure()
        out_path = proj.script(paths.slugify(topic)[:60])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    args.out = str(out_path)

    data, report = generate(topic)

    print(report.format())
    if report.errors and not args.force:
        print(f"\nRefusing to write {args.out} — fix the errors above, or pass --force.")
        return 1

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    actions = [s.get("action", "?") for s in data.get("steps", [])]
    print(
        f"\n{args.out} created: {data['title']} "
        f"({len(data['steps'])} steps, intent={data['intent']}, domain={data['domain']}, "
        f"actions={actions})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
