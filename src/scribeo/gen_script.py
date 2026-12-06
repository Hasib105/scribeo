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
    scribeo gen "python lambda functions with explanation"
    scribeo gen "hash tables" --project cs-fundamentals --force

Output always lands in projects/<slug>/scripts/ (see paths.py) — never the
repo root.
"""

import argparse
import copy
import json
import os
import re
import time
from pathlib import Path

from scribeo import catalog, languages, paths, stacks
from scribeo import script_model as sm
from scribeo import validate_script as vs

# ---------------------------------------------------------------------------
# Topic intent + domain
# ---------------------------------------------------------------------------

#: Every language the pipeline can actually run, plus the spellings people use
#: for them. Built from the registry so a new `Language(...)` entry makes
#: "write me a zig tutorial" read as a code topic without editing this file.
_LANG_NAMES = re.compile(
    r"\b("
    + "|".join(
        sorted(
            set(languages.executable_names())
            | {
                "c\\+\\+",
                "cpp",
                "golang",
                "js",
                "ts",
                "node",
                "c#",
                "csharp",
                "kotlin",
                "scala",
                "dart",
                "sql",
                "shell",
                "bash",
            },
            key=len,
            reverse=True,
        )
    )
    + r")\b",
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


#: Actions that render through Manim rather than the IDE. Kept as one name so
#: the gate below and the stripper in postprocess cannot drift apart.
VIEW_ACTIONS = ("slide", "diagram", "whiteboard", "math", "listing")


def allows_views(intent: str, *, explain: bool = False) -> bool:
    """Whether this script may use Manim view steps at all.

    Long videos are IDE-only by default. A diagram or a slide is an
    *explanation* of the topic, and explanations are opt-in: either the topic
    itself asks for one (`_THEORY_HINTS` — "explain", "why", "diagram",
    "intuition", "what is") or the caller passes --explain. A bare
    "python decorators" gets typing and real terminal output, nothing else.

    Without this the code track still spent five of its ten beats on slides
    and whiteboards, because the structure block prescribed them.
    """
    return explain or intent in ("theory", "mixed")


def detect_domain(topic: str) -> str:
    """One of the keys of DOMAIN_GUIDES.

    The natural sciences are named separately from `physics` because they need
    different VISUALS, not just different words: chemistry and biology are icon
    subjects, electronics is a component subject, statistics is a plot subject.
    Falling through to `general` handed them the unfiltered CS shape list and no
    hint that the `icon:`/`plot` escape hatches existed at all.
    """
    t = topic.lower()
    if re.search(
        r"system\s*design|microservice|load\s*balanc|cdn|kafka|redis|postgres|"
        r"architecture|distributed|rate\s*limit|message\s*queue|api\s*gateway",
        t,
    ):
        return "system_design"
    # Trailing `\w*`, not a closing `\b`: a subject is named in the plural at
    # least as often as the singular, and `\b(resistor)\b` misses "resistors"
    # while `\b(molecul)\b` misses both "molecules" and "molecular".
    if re.search(
        r"\b(chemistry|chemical\w*|molecul\w*|reaction\w*|acid\w*|"
        r"titration\w*|periodic\s*table|stoichiometry|catalyst\w*|"
        r"solvent\w*|isotope\w*|covalent|ionic\s*bond)\b",
        t,
    ):
        return "chemistry"
    if re.search(
        r"\b(biolog\w*|cell\w*|dna|rna|gene\w*|protein\w*|enzyme\w*|"
        r"neuron\w*|mitochondri\w*|photosynthesis|evolution|virus\w*|"
        r"bacteri\w*|immun\w*|metabolis\w*|organism\w*|replicat\w*)\b",
        t,
    ):
        return "biology"
    if re.search(
        r"\b(circuit\w*|resistor\w*|capacitor\w*|inductor\w*|"
        r"transistor\w*|diode\w*|ohm\w*|voltage\w*|kirchhoff|"
        r"breadboard\w*|electronic\w*)\b",
        t,
    ):
        return "electronics"
    if re.search(
        r"\b(astronom\w*|astrophysic\w*|planet\w*|orbit\w*|galax\w*|"
        r"stellar|star\w*|telescope\w*|cosmolog\w*|black\s*hole\w*|"
        r"solar\s*system|nebula\w*)\b",
        t,
    ):
        return "astronomy"
    if re.search(
        r"\bphysics|newton|force|velocity|acceleration|momentum?|energy|"
        r"wave|optics|thermodynamics|relativity|quantum\b",
        t,
    ):
        return "physics"
    if re.search(
        r"\b(data\s*structure|algorithm|binary\s*tree|linked\s*list|hash\s*table|"
        r"graph|automat|grammar|complexity|big\s*o|recursion|sort|search)\b",
        t,
    ):
        return "cs_theory"
    if re.search(
        r"\bmath|calculus|algebra|derivative|integral|matrix|vector|"
        r"probability|statistic|distribution|variance|geometry|"
        r"trigonometry|linear\s*algebra\b",
        t,
    ):
        return "math"
    if re.search(
        r"\b(neural|gradient|backprop|regression|ml|machine\s*learning|"
        r"deep\s*learning|perceptron|transformer)\b",
        t,
    ):
        return "ml"
    if re.search(r"\b(code|program|function|class|api)\b", t) or _LANG_NAMES.search(t):
        return "programming"
    return "general"


# catalog.py topic tags to pull the shape reference from for each domain.
_DOMAIN_TOPICS = {
    "system_design": ("system_design",),
    "physics": ("physics", "math"),
    "chemistry": ("chemistry",),
    "biology": ("biology",),
    "electronics": ("electronics", "physics"),
    "astronomy": ("astronomy", "physics"),
    "cs_theory": ("cs_datastructures", "cs_algorithms"),
    "math": ("math",),
    "ml": ("ml",),
    "programming": ("python",),
    "general": (),
}

DOMAIN_GUIDES = {
    "system_design": """DOMAIN = SYSTEM DESIGN:
- Diagrams MUST use Manim icon nodes (NOT Mermaid, NOT Excalidraw boxes).
- Set diagram.layout ("flow" for a request path, "hub" for a broker and its
  clients, "layers" for a stack). Never set x/y/w/h.
- Use diverse shapes: phone -> LB -> servers -> database -> redis.
- Use whiteboard for tradeoffs. Avoid fake code unless implementing.""",
    "physics": """DOMAIN = PHYSICS:
- Start with whiteboard (intuition).
- Use Manim diagram with arrow, triangle, circle, cylinder, process, decision for forces/processes.
- icon:magnet, icon:thermometer, icon:speedometer, icon:scale-balance and
  icon:lightbulb cover apparatus the shape list has no drawn shape for.
- Use "plot" for anything with axes: a decay curve, a v-t graph, an
  interference pattern. math for the laws, whiteboard for derivations.""",
    "chemistry": """DOMAIN = CHEMISTRY:
- The shape list has NO chemistry shapes; that is what icon: is for.
  icon:beaker, icon:flask, icon:test-tube, icon:molecule, icon:atom,
  icon:thermometer, icon:pill.
- Use "plot" for a titration curve, a reaction rate, a solubility curve or an
  energy profile. No icon set contains those — they are charts.
- layout "flow" for a procedure, "cycle" for a catalytic cycle, "compare" for
  reactants against products.""",
    "biology": """DOMAIN = BIOLOGY:
- The shape list has NO biology shapes; that is what icon: is for.
  icon:dna, icon:virus, icon:bacteria, icon:cell, icon:leaf, icon:heart-pulse,
  icon:microscope.
- Use "plot" for a growth curve, an enzyme rate curve or a population model.
- layout "cycle" for a metabolic or life cycle, "tree" for taxonomy or a
  phylogeny, "flow" for a pathway.""",
    "electronics": """DOMAIN = ELECTRONICS:
- icon:resistor, icon:battery, icon:lightning-bolt, icon:lightbulb for parts;
  "plot" for a waveform, an I-V curve or a frequency response.
- The renderer draws components as glyphs, NOT a wired schematic. Keep a circuit
  to a handful of parts joined by labelled edges and put the arithmetic in a
  math step; do not try to describe a full schematic in one diagram.""",
    "astronomy": """DOMAIN = ASTRONOMY:
- icon:telescope, icon:earth, icon:weather-sunny for bodies and instruments.
- layout "hub" for a system with one central mass, "cycle" for an orbit or a
  stellar life cycle, "timeline" for cosmological epochs.
- Use "plot" for a light curve, a spectrum or a Hubble diagram.""",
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
- Leave every `run` step's `output` as "" — the real output is filled in by
  executing the code, so never write or guess it.
- Optional Manim diagram for call flow: function, class_box, package, file, folder,
  binary_tree, linked_list, stack, queue.
- Never put LaTeX into typed code.""",
    "general": """DOMAIN = GENERAL TUTORIAL:
- Mix Manim diagram, math, whiteboard as needed.
- Architecture/flow = Manim icon nodes only.""",
}


#: The half of ACTION RULES that only makes sense once views are on. Held out
#: of the IDE-only prompt: rules for building a diagram read as permission
#: to build one.
VIEW_ACTION_RULES = """
- "diagram" -> FIRST decide what kind of picture the idea needs, then set
  "layout" to it (see DIAGRAM LAYOUTS below) and describe the content:
  nodes[] with id/shape/label, edges[] with from/to/label. Never emit x, y, w or
  h -- the renderer places and sizes everything. Use a shape name from the
  reference above, or an icon:<concept> / plot escape hatch (see BEYOND THE
  SHAPE LIST). Never invent a bare shape name.
  Pick the layout from the IDEA, not from habit: a pipeline is "flow", a
  hierarchy is "tree", a loop is "cycle", two options are "compare" (with
  node.side), a stack of levels is "layers". Reaching for the same layout in
  every diagram is the single thing that makes a course look repetitive.
  VARY shapes too -- 2-4 different shapes per diagram.
  Edges may set "style": "dashed" for an implied or optional relationship, and
  "from" == "to" draws a self-loop (a retry, a recursive call).
- "math" -> one equation. formula = matplotlib mathtext WITHOUT $...$.
- "whiteboard" -> ALWAYS {{"lines":[...]}}. Each line mathtext or plain -- do not mix a math
  symbol into an otherwise-English sentence, it renders wrong; keep math-only lines separate.
- "slide" -> {{"title","bullets":[3-4 short strings],"highlight":""}}. No syntax on a slide."""


def stack_prompt_block(stack: stacks.Stack | None) -> str:
    """Only the chosen stack's facts go into the prompt — never the catalog."""
    if stack is None:
        return ""
    pkgs = ", ".join(stack.resolved_packages()) or "none (standard library only)"
    lines = [
        f"STACK = {stack.name} ({stack.language}): {stack.description}",
        f"- Installed packages: {pkgs}. Use nothing else.",
        "- run.cmd may be any CLI these packages install (e.g. a framework's own",
        "  command), a test runner (pytest, npm test, go test, cargo test), or the",
        "  language launcher. All run steps share one working directory, so later",
        "  steps see files and data earlier commands created.",
        "- Files a command generates appear in the explorer by themselves; never",
        "  retype them. `type`/`create` on one appends below what it already holds.",
    ]
    if stack.ready or stack.packages:
        lines += [
            '- Web lessons may use a dev server: {"action": "serve", "cmd": "..."}, then',
            '  {"action": "request", "method": "GET", "url": "/path", "body": {...}}',
            "  steps (shown as curl, output filled from the real response), then",
            '  {"action": "stop"}. Editing code between requests restarts the server.',
        ]
    if stack.notes:
        lines.append("- " + " ".join(stack.notes.split()))
    return "\n".join(lines)


def build_prompt(
    topic: str,
    intent: str,
    domain: str,
    *,
    explain: bool = False,
    stack: stacks.Stack | None = None,
) -> str:
    views = allows_views(intent, explain=explain)
    domain_guide = DOMAIN_GUIDES.get(domain, DOMAIN_GUIDES["general"])
    # The shape catalog, layout table and provider guide only describe how to
    # build a Manim view. On the IDE-only track they are worse than unused
    # tokens: a 120-shape menu in the prompt is itself an invitation to draw a
    # diagram nobody asked for. The domain guide goes too, for the same reason
    # — every entry in it is visual advice.
    if views:
        shape_reference = catalog.catalog_prompt_block(topics=_DOMAIN_TOPICS.get(domain, ()))
        layout_reference = catalog.layout_prompt_block()
        provider_reference = catalog.provider_prompt_block()
        view_action_rules = VIEW_ACTION_RULES
    else:
        domain_guide = f"""DOMAIN = {domain.upper().replace("_", " ")}, taught IDE-only:
- create/type/run are the only actions. Real code, real output.
- Narration carries the explanation; there is no slide to lean on."""
        shape_reference = layout_reference = provider_reference = ""
        view_action_rules = ""

    if intent == "theory":
        structure = """STRUCTURE (THEORY / EXPLAIN -- NO CODE unless essential):
1. slide -- human intro hook: visible bullets match the scenario, never "welcome" text
2. slide -- roadmap with honest coverage and boundaries; narration names the visible items
3. diagram -- mental model / architecture / flow (REQUIRED for system design)
4. whiteboard -- intuition, invariant, or short derivation
5. math -- key equation(s) when relevant
6. slide -- takeaways and what comes next if this is part of a broad topic
Do NOT use type/open/create/run. files may be {}.
Actions only: slide | diagram | math | whiteboard | listing."""
    elif intent == "mixed":
        structure = """STRUCTURE (EXPLAIN + CODE):
1. slide -- human intro hook using a real scenario, not a definition; visible bullets match the scenario
2. slide -- roadmap: visible bullets match what will be covered and what is left for another part
3. diagram/whiteboard -- mental model before syntax
4. create/type -- naive or first-pass code from the real scenario
5. run -- real output, including the bug/limitation if there is one
6. whiteboard -- explain why that result happened
7. create/type -- improved code
8. run -- real output proving the fix
9. slide/whiteboard -- rule of thumb and real-world uses"""
    elif views:
        structure = """STRUCTURE (CODE PRIMARY + EXPLANATION -- explanation was asked for):
1. slide -- human intro hook: real problem -> pain -> promise, under 30 seconds; visible bullets match the audio
2. slide -- roadmap with honest topic coverage; narration names the visible roadmap items
3. whiteboard/diagram -- mental model before syntax
4. create/type -- naive or first-pass code from the scenario
5. run -- REAL output for exactly the code typed so far
6. whiteboard -- why the result happened
7. create/type -- improved code or next concept, one small step at a time
8. run -- REAL output proving the point
9. Repeat for each major concept using fresh files when terminal output would get noisy
10. slide -- takeaways, common mistakes, and next part if the topic is broad"""
    else:
        structure = """STRUCTURE (CODE ONLY -- IDE, no Manim views):
1. create/type -- open on the real scenario in code, not on a title card. The
   first thing on screen is a file being written.
2. run -- REAL output for exactly the code typed so far, including the bug or
   limitation if there is one
3. create/type -- the next small step, one concept at a time
4. run -- REAL output proving the point
5. Repeat for each major concept, using fresh files when terminal output would
   get noisy
6. Finish on a `run` whose output IS the takeaway -- say the rule of thumb over
   it in narration

Actions ONLY: create | type | open | run.
Do NOT emit slide, diagram, whiteboard, math or listing -- not for the intro,
not for a roadmap, not for a recap. Everything taught here is taught by writing
code and running it, with the teaching in the narration. The scenario, the
mental model and the takeaways all go in `say` over an IDE frame."""

    return f"""Write a deep, human-teacher educational tutorial as micro-steps for topic: {topic}

Detected intent: {intent}
Detected domain: {domain}

{domain_guide}

{stack_prompt_block(stack)}

DEPTH AND SCOPE:
- First classify the topic as narrow, medium, or broad.
- Narrow topics can be one focused 5-8 minute lesson.
- Medium topics need a complete 10-18 minute lesson or clear multi-part split.
- Broad topics like OOP, Python basics, DSA, system design, or machine learning
  MUST NOT be compressed into a shallow 6 minute video. Either create a
  roadmap-style Part 1 script with honest boundaries, or split into multiple
  scripts if the caller requested a series.
- If the topic is OOP, do not stop at class Dog. Include the real map:
  dictionary/function pain point, classes, instances, self, __init__, methods,
  class vs instance state, encapsulation, inheritance vs composition,
  polymorphism, dunder methods, and a real refactor. If that cannot fit, make
  this script Part 1 and say what later parts cover.
- If the topic is Python lists, cover real usage, order, indexing, slicing,
  mutation, loops, comprehensions, copying vs aliasing, nested lists, common
  bugs, and when not to use a list. If that cannot fit, make this script Part 1.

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
      "diagram": {{"layout": "flow", "title": "STATELESS", "nodes": [...], "edges": [...], "annotations": []}},
      "math": {{"formula":"matplotlib mathtext", "parts":[], "caption":""}},
      "whiteboard": {{"lines":["...", "..."]}},
      "slide": {{"title":"...", "bullets":["...", "..."], "highlight":""}}
    }}
  ]
}}

{shape_reference}

{layout_reference}

{provider_reference}

ACTION RULES:{view_action_rules}
- "type"/"run"/"open"/"create" -> real code only, never LaTeX.
- "run".output: always "". It is filled by really running the code typed so far;
  a guessed output is thrown away. Narrate what the run will show instead.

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
- Narration teaches like a human; do not just read bullets. Narrate what's on screen THIS step.
- Manim views are OPT-IN. Unless the STRUCTURE block above lists slide /
  diagram / whiteboard / math / listing, use only create/type/open/run, and do
  not emit a view step for any reason — an intro, a roadmap and a recap are all
  narration over an IDE frame. Steps that break this are dropped before the
  script is written, which loses their narration too.
- Never start with: "Welcome", "Welcome back", "Today we will learn",
  "In this masterclass", "I am your instructor", or "Let's dive in".
- Start with a concrete scenario: cart, invoice, user, timeout, cache, request,
  payment, ticket queue, bank account, or another realistic anchor.
- Use plain teacher language: "notice", "watch", "this is the bug",
  "here is the fix", "what should this print?"
- Avoid AI filler: "production-grade", "robust", "scalable",
  "architectural pitfalls", "mastering these nuances",
  "modern software engineering", "foundational best practice".
- Every major concept needs: scenario -> naive code or mental model -> result
  -> explanation -> fix or rule of thumb.
- Slide narration MUST match the slide title, bullets, and highlight. Do not
  narrate an intro story while showing roadmap bullets, or narrate roadmap
  bullets while showing a problem story.
- Do not create many unrelated cells in one growing file. Use fresh files for
  independent subtopics so terminal output stays clean.
- Do not emit an "ide" field. The renderer defaults to the VS Code layout;
  notebook cells are Python-only and opt-in.
- Keep "add" to 2-5 lines (6 maximum) and give each one enough "say" to cover
  the typing. The renderer paces keys to the narration at a readable speed, so
  a long block under a short line will run past the audio.
- Each diagram should use 2-4 DIFFERENT shapes for visual variety.
- NEVER put LaTeX into type/add.
"""


_SYSTEM = (
    "You output only valid JSON. No markdown, no prose. "
    "Diagrams must use only shape names from the provided reference. "
    "Never emit mermaid or Excalidraw. "
    "Respect intent: theory-only topics must not include code actions."
)
_MODEL = "llama-3.3-70b-versatile"


def _complete(client, messages: list[dict], usage: dict) -> dict:
    """One chat completion as JSON, adding its token counts to `usage`."""
    resp = client.chat.completions.create(
        model=_MODEL,
        temperature=0.35,
        response_format={"type": "json_object"},
        messages=messages,
    )
    u = getattr(resp, "usage", None)
    if u is not None:
        usage["calls"] = usage.get("calls", 0) + 1
        usage["prompt"] = usage.get("prompt", 0) + (u.prompt_tokens or 0)
        usage["completion"] = usage.get("completion", 0) + (u.completion_tokens or 0)
    return json.loads(resp.choices[0].message.content)


def call_groq_patch(client, data: dict, report: vs.Report, usage: dict) -> dict[int, dict]:
    """Repair only the steps that failed: send those steps (plus the one before
    each, for context) and their errors, get back replacements for exactly
    those indices. A full-script repair resends the whole prompt and rewrites
    every step — this costs a few hundred tokens instead."""
    steps = data.get("steps") or []
    bad = sorted({e.step for e in report.errors if e.step is not None and 0 <= e.step < len(steps)})
    context = {}
    for i in bad:
        if i > 0 and i - 1 not in bad:
            context[i - 1] = steps[i - 1]
    errors = "\n".join(e.format() for e in report.errors if e.step in bad)
    prompt = (
        f"A tutorial script titled {data.get('title', '')!r} (files: {sorted(data.get('files') or {})}) "
        "has steps that failed validation.\n\n"
        f"ERRORS:\n{errors}\n\n"
        f"CONTEXT STEPS (read-only):\n{json.dumps(context, ensure_ascii=False)}\n\n"
        f"FAILING STEPS:\n{json.dumps({i: steps[i] for i in bad}, ensure_ascii=False)}\n\n"
        'Return ONLY {"steps": {"<index>": <corrected step>, ...}} with one corrected step '
        'for every failing index. Same step schema. Keep "output" as "".'
    )
    raw = _complete(
        client, [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": prompt}], usage
    )
    out = {}
    for key, step in (raw.get("steps") or {}).items():
        try:
            i = int(key)
        except (TypeError, ValueError):
            continue
        if i in bad and isinstance(step, dict):
            out[i] = step
    return out


def call_groq(
    client, prompt: str, *, repair_context: str | None = None, usage: dict | None = None
) -> dict:
    system = _SYSTEM
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    if repair_context:
        messages.append(
            {
                "role": "user",
                "content": (
                    "Your previous JSON failed validation with these errors:\n\n"
                    f"{repair_context}\n\n"
                    "Return a corrected JSON object fixing every error above. "
                    "Same format as before, ONLY the JSON object."
                ),
            }
        )
    return _complete(client, messages, usage if usage is not None else {})


def postprocess(data: dict, intent: str, *, explain: bool = False) -> dict:
    # The prompt asks for IDE-only; this makes it true. A model that slips a
    # roadmap slide in anyway would otherwise put Manim back into a video the
    # caller never asked to explain, and the prompt is advice while this is a
    # gate. Dropped rather than converted: the step's narration describes a
    # slide that will not exist, so it cannot be spoken over an IDE frame.
    if not allows_views(intent, explain=explain):
        steps = data.get("steps") or []
        kept = [s for s in steps if s.get("action") not in VIEW_ACTIONS]
        # All-views means the model ignored the structure block outright.
        # Keeping them lets validation fail loudly and the repair pass retry,
        # which beats writing an empty script.
        if kept:
            if len(kept) < len(steps):
                dropped = [s.get("action") for s in steps if s.get("action") in VIEW_ACTIONS]
                print(
                    f"[gen] dropped {len(dropped)} view step(s) {dropped} — "
                    "views are opt-in; pass --explain to keep them."
                )
            data["steps"] = kept
        elif steps:
            print(
                "[gen] every step was a view step and none were asked for; "
                "leaving them for validation to reject."
            )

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
        if s["action"] in ("type", "create") and re.search(
            r"\\[a-zA-Z]+|\\frac|\\sum|\\sigma", add
        ):
            s["action"] = "math"
            s["math"] = {"formula": add.strip().strip("`").strip("$"), "parts": [], "caption": ""}
            s["add"] = ""

        if s["action"] in ("type", "create") and s["add"] and not s["add"].endswith("\n"):
            s["add"] += "\n"
        if s["action"] in ("type", "open", "create") and not s["file"] and data.get("active_file"):
            s["file"] = data["active_file"]

    return data


def _workspace(stack_name: str, packages: tuple[str, ...] = ()) -> dict | None:
    if not stack_name:
        return None
    ws: dict = {"stack": stack_name}
    if packages:
        ws["packages"] = list(packages)
    return ws


def _finish(
    data: dict,
    intent: str,
    domain: str,
    voice: str,
    stack_name: str,
    packages: tuple[str, ...] = (),
) -> None:
    data["voice"] = voice
    data["intent"] = intent
    data["domain"] = domain
    ws = _workspace(stack_name, packages)
    if ws:
        data["workspace"] = ws


def _fill(data: dict) -> None:
    """Replace the (empty) outputs with what the code really prints."""
    try:
        filled, notes = vs.fill_outputs(data, refill=True)
    except stacks.StackError as exc:
        print(f"[gen] could not run the code to fill outputs: {exc}")
        return
    for note in notes:
        print(f"[gen] {note}")
    print(f"[gen] filled {filled} run output(s) from real execution")


def generate(
    topic: str,
    *,
    voice: str = "kokoro:am_puck",
    explain: bool = False,
    stack_name: str = "",
    packages: tuple[str, ...] = (),
    usage: dict | None = None,
) -> tuple[dict, vs.Report]:
    """Generate, fill outputs by running the code, validate, repair once.

    Token budget, in order of what it saves: outputs are never written by the
    model (they come from execution, so they never fail validation); a repair
    sends only the failing steps; only the chosen stack's notes are in the
    prompt. `usage` collects token counts across calls.
    """
    from groq import Groq  # deferred: gen_script.py stays importable without the groq package

    usage = usage if usage is not None else {}
    ws = _workspace(stack_name, packages)
    chosen = stacks.from_script({"workspace": ws}) if ws else None
    stack = chosen[0] if chosen else None
    intent = detect_intent(topic)
    domain = detect_domain(topic)
    prompt = build_prompt(topic, intent, domain, explain=explain, stack=stack)

    client = Groq(api_key=os.environ["GROQ_API_KEY"])
    data = postprocess(call_groq(client, prompt, usage=usage), intent, explain=explain)
    _finish(data, intent, domain, voice, stack_name, packages)
    _fill(data)
    report = vs.validate_script(data, execute=True)
    if not report.errors:
        return data, report

    if all(e.step is not None for e in report.errors):
        print(
            f"[gen] {len(report.errors)} error(s) in specific steps; asking for just those steps..."
        )
        patched = copy.deepcopy(data)
        for i, step in call_groq_patch(client, data, report, usage).items():
            patched["steps"][i] = step
        patched = postprocess(patched, intent, explain=explain)
    else:
        print(f"[gen] {len(report.errors)} error(s), some script-wide; asking for a full repair...")
        raw = call_groq(client, prompt, repair_context=report.format(), usage=usage)
        patched = postprocess(raw, intent, explain=explain)
    _finish(patched, intent, domain, voice, stack_name, packages)
    _fill(patched)
    report2 = vs.validate_script(patched, execute=True)
    if len(report2.errors) < len(report.errors):
        return patched, report2
    return data, report


def log_usage(usage: dict, topic: str, log_path: Path) -> None:
    """Print the run's token use and append it to the project's tokens.log."""
    if not usage:
        return
    line = (
        f"calls={usage.get('calls', 0)} prompt={usage.get('prompt', 0)} "
        f"completion={usage.get('completion', 0)} "
        f"total={usage.get('prompt', 0) + usage.get('completion', 0)}"
    )
    print(f"[gen] tokens: {line}")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M')}  {line}  {topic}\n")


def main(argv=None) -> int:
    from dotenv import load_dotenv

    load_dotenv()

    parser = argparse.ArgumentParser(
        prog="scribeo gen", description="Generate a tutorial script from a topic."
    )
    parser.add_argument("topic", nargs="*", help="Tutorial topic, e.g. 'python lambda functions'")
    parser.add_argument(
        "--project",
        "-p",
        default=paths.DEFAULT_PROJECT,
        help="project slug to write into (default: %(default)s)",
    )
    parser.add_argument(
        "--out", default=None, help="explicit output path; normally omit and let --project decide"
    )
    parser.add_argument(
        "--force", action="store_true", help="write even if validation still has errors"
    )
    parser.add_argument(
        "--stack",
        default="",
        help="a preset for a shared workspace "
        f"({', '.join(stacks.available())}) or any language name (python, ruby, java, …)",
    )
    parser.add_argument(
        "--packages",
        nargs="*",
        default=[],
        help="extra packages to install for the lesson, e.g. flask sqlalchemy (any framework)",
    )
    parser.add_argument(
        "--explain",
        action="store_true",
        help="allow Manim views (slide/diagram/whiteboard/math/listing). "
        "Off by default: a video is IDE-only unless the topic asks to "
        "explain the subject, or this flag does.",
    )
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

    usage: dict = {}
    data, report = generate(
        topic,
        explain=args.explain,
        stack_name=args.stack,
        packages=tuple(args.packages),
        usage=usage,
    )
    log_usage(usage, topic, out_path.parent.parent / "build" / "tokens.log")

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
