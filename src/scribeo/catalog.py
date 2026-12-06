"""Single source of truth for every Manim shape this pipeline can actually render.

Why this file exists: the old prompt in gen_script.py and the old BUILTIN_SHAPES
constant in manim_engine.py both claimed shapes that don't exist (heptagon, decagon,
heart, donut all silently fall back to a plain box) and hid shapes that DO exist
(circle, diamond, cloud, xbar, network, code). An LLM generating a script JSON, or
a person authoring one by hand, was working from fiction. This registry is checked
against the real dispatch code by tests/test_catalog_sync.py, so it cannot drift
back into fiction without a test failure.

Consumed by:
  - validate_script.py   (E-SHAPE / E-SHAPE-DEAD)
  - gen_script.py         (replaces ~160 lines of hand-written shape prose)
  - .claude/skills/tutorial-video/references/shapes.md (generated, see catalog_markdown())
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass


@dataclass(frozen=True)
class ShapeSpec:
    name: str
    aliases: tuple[str, ...] = ()
    category: str = "geometry"
    use_for: str = ""
    topics: tuple[str, ...] = ()
    supports: tuple[str, ...] = ()  # extra node fields this shape actually reads


# Fictional shapes that used to be advertised (old BUILTIN_SHAPES) but have no
# builder — a node with one of these silently renders as a plain box today.
# Mapping to the nearest real substitute.
DEAD_SHAPES: dict[str, str] = {
    "heptagon": "octagon",
    "decagon": "octagon",
    "heart": "blob",
    "donut": "ring",
}

_PY = ("python",)
_DS = ("cs_datastructures",)
_ALGO = ("cs_algorithms",)
_OS = ("cs_os",)
_NET = ("cs_networks",)
_SYS = ("system_design",)
_ML = ("ml",)
_MATH = ("math",)
_SEC = ("security",)
#: Natural-science tags. Deliberately sparse: the drawn shapes that genuinely
#: serve these subjects are tagged here, and everything else comes from the
#: `icon:`/`plot` providers rather than from pretending this table covers them.
_CHEM = ("chemistry",)
_BIO = ("biology",)
_ELEC = ("electronics",)
_ASTRO = ("astronomy",)
_PHYS = ("physics",)

SHAPES: tuple[ShapeSpec, ...] = (
    # ---- Icon shapes (manim_icons.build_icon — neon system-design glyphs) ----
    ShapeSpec(
        "phone",
        ("mobile", "client_phone"),
        "icon",
        "A smartphone with a mock social feed — the client / end user.",
        _SYS,
        supports=("with_feed",),
    ),
    ShapeSpec(
        "load_balancer",
        ("lb", "balancer"),
        "icon",
        "Diamond + branching arms — traffic being distributed across servers.",
        _SYS,
    ),
    ShapeSpec(
        "server",
        ("app", "app_server"),
        "icon",
        "A single rack unit with LEDs — one application server.",
        _SYS,
        supports=("units",),
    ),
    ShapeSpec(
        "servers",
        ("server_farm", "server_group"),
        "icon",
        "Several stacked server icons — a server pool / horizontal scaling.",
        _SYS,
        supports=("count",),
    ),
    ShapeSpec(
        "database",
        ("db", "postgres", "sql"),
        "icon",
        "Cylinder glyph — a relational database.",
        _SYS,
    ),
    ShapeSpec(
        "redis", ("cache", "cube"), "icon", "Isometric cube — an in-memory cache / Redis.", _SYS
    ),
    ShapeSpec(
        "dns",
        ("book",),
        "icon",
        "Open-book glyph — DNS resolution. NOTE: 'book' is an alias of this "
        "icon (not a literal drawn book) because the icon dispatch runs first.",
        (*_SYS, "docs"),
    ),
    ShapeSpec(
        "table",
        ("schema", "card"),
        "icon",
        "A DB schema card with a header and field rows. Set title/label for "
        "the header; fields is a list of row strings (pipe '|' for columns).",
        _SYS + _DS,
        supports=("fields", "card_width", "title", "label"),
    ),
    # ---- Basic geometry ----
    ShapeSpec(
        "circle",
        category="geometry",
        use_for="A plain circle outline — also a particle, a body, a cell.",
        topics=_MATH + _ALGO + _CHEM + _BIO + _ASTRO,
    ),
    ShapeSpec(
        "diamond",
        category="geometry",
        use_for="A rotated square — generic decision/branch marker.",
        topics=_ALGO,
    ),
    ShapeSpec(
        "cloud",
        category="geometry",
        use_for="A cloud made of overlapping circles — 'the internet' or external service.",
        topics=_SYS + _NET,
    ),
    ShapeSpec(
        "hexagon",
        category="geometry",
        use_for="6-sided polygon — generic concept node.",
        topics=_MATH,
    ),
    ShapeSpec(
        "triangle",
        category="geometry",
        use_for="3-sided polygon — generic concept node, a ramp, a prism.",
        topics=_MATH + _PHYS,
    ),
    ShapeSpec(
        "star",
        category="geometry",
        use_for="5-pointed star — highlight / featured item.",
        topics=(),
    ),
    ShapeSpec(
        "pentagon",
        category="geometry",
        use_for="5-sided polygon — generic concept node.",
        topics=_MATH,
    ),
    ShapeSpec(
        "octagon",
        category="geometry",
        use_for="8-sided polygon — also the stand-in for heptagon/decagon.",
        topics=_MATH,
    ),
    ShapeSpec(
        "cylinder",
        category="geometry",
        use_for="3D cylinder — physical storage, a tank, a gas column.",
        topics=_MATH + _PHYS + _CHEM,
    ),
    ShapeSpec(
        "arrow",
        ("arrow_right",),
        "geometry",
        "Horizontal arrow — flow, direction, a force vector.",
        _ALGO + _SYS + _PHYS,
    ),
    ShapeSpec(
        "arrow_up",
        category="geometry",
        use_for="Vertical arrow pointing up — lift, normal force.",
        topics=_ALGO + _PHYS,
    ),
    ShapeSpec(
        "arrow_down",
        category="geometry",
        use_for="Vertical arrow pointing down — weight, gravity.",
        topics=_ALGO + _PHYS,
    ),
    ShapeSpec(
        "capsule", ("stadium",), "geometry", "Rounded-end rectangle — pill-shaped label.", ()
    ),
    ShapeSpec(
        "parallelogram",
        category="geometry",
        use_for="Slanted rectangle — flowchart input/output (legacy; prefer 'data').",
        topics=_ALGO,
    ),
    ShapeSpec(
        "trapezoid",
        category="geometry",
        use_for="Tapered rectangle — generic concept node.",
        topics=(),
    ),
    ShapeSpec("cross", category="geometry", use_for="Plus sign.", topics=()),
    ShapeSpec(
        "ring",
        category="geometry",
        use_for="Circle with a hole — a ring/loop/donut shape (also covers 'donut').",
        topics=_DS,
    ),
    ShapeSpec(
        "blob",
        category="geometry",
        use_for="Organic random shape (also the stand-in for 'heart').",
        topics=(),
    ),
    ShapeSpec(
        "wave",
        category="geometry",
        use_for="Sine wave line — a signal, an oscillation, a waveform.",
        topics=_PHYS + _ELEC,
    ),
    ShapeSpec(
        "xbar",
        category="geometry",
        use_for="A crossed-out bar — 'this path is blocked / removed / not allowed'.",
        topics=_ALGO + _SYS,
    ),
    ShapeSpec(
        "network",
        category="geometry",
        use_for="A dense random 3x4 dot mesh — 'a lot of interconnected things', generic network texture.",
        topics=_NET + _DS,
    ),
    # ---- Flowchart ----
    ShapeSpec(
        "process",
        category="flowchart",
        use_for="Wide rounded box — a processing step in a flowchart.",
        topics=_ALGO + _PY,
    ),
    ShapeSpec(
        "decision",
        category="flowchart",
        use_for="Diamond — a yes/no branch in a flowchart.",
        topics=_ALGO + _PY,
    ),
    ShapeSpec(
        "data",
        category="flowchart",
        use_for="Parallelogram — flowchart input/output.",
        topics=_ALGO,
    ),
    ShapeSpec(
        "terminator",
        category="flowchart",
        use_for="Capsule — flowchart start/end node.",
        topics=_ALGO,
    ),
    # ---- Programming ----
    ShapeSpec(
        "terminal",
        category="programming",
        use_for="Dark rounded rect with a title bar — a terminal window.",
        topics=_PY,
    ),
    ShapeSpec(
        "code_brackets",
        category="programming",
        use_for="Curly braces — 'this is a code block' marker.",
        topics=_PY,
    ),
    ShapeSpec("function", category="programming", use_for="Rounded function box.", topics=_PY),
    ShapeSpec(
        "class_box",
        category="programming",
        use_for="Two-pane class box (name header + body). Set label for the "
        "class name; optional fields/methods lists (or multi-line label).",
        topics=_PY,
        supports=("label", "fields", "methods", "title"),
    ),
    ShapeSpec(
        "package",
        category="programming",
        use_for="A package/module icon (box with a tab).",
        topics=_PY,
    ),
    ShapeSpec(
        "gear",
        category="programming",
        use_for="Gear/cog — configuration or a running process.",
        topics=_PY + _OS,
    ),
    ShapeSpec(
        "code",
        category="programming",
        use_for="Not a shape — set node.code to render a monospace code block inside ANY node "
        "(e.g. box, function, terminal). This is the only way to put multi-line code in a diagram.",
        topics=_PY,
        supports=("code", "label"),
    ),
    # ---- Data structures ----
    ShapeSpec(
        "binary_tree",
        category="data_structure",
        use_for="A 3-level binary tree of dots and edges.",
        topics=_DS,
    ),
    ShapeSpec(
        "linked_list",
        category="data_structure",
        use_for="Boxes joined by arrows — a singly linked list.",
        topics=_DS + _PY,
    ),
    ShapeSpec(
        "stack",
        category="data_structure",
        use_for="Stacked horizontal boxes — a LIFO stack.",
        topics=_DS + _PY,
    ),
    ShapeSpec(
        "queue",
        category="data_structure",
        use_for="Horizontal boxes with arrows — a FIFO queue.",
        topics=_DS + _PY,
    ),
    ShapeSpec(
        "hash_table",
        category="data_structure",
        use_for="Key/value row pairs — a hash table / dict.",
        topics=_DS + _PY,
    ),
    ShapeSpec(
        "graph_network",
        category="data_structure",
        use_for="A random node graph — a general graph structure.",
        topics=_DS + _ALGO,
    ),
    # ---- UML ----
    ShapeSpec(
        "uml_class",
        category="uml",
        use_for="3-section class box (name/attributes/methods). Set label, "
        "fields (or attributes), and methods — each section renders its own text.",
        topics=_PY,
        supports=("label", "fields", "attributes", "methods", "title"),
    ),
    ShapeSpec("use_case", category="uml", use_for="Oval — a UML use case.", topics=()),
    ShapeSpec(
        "component", category="uml", use_for="Component box with two connector tabs.", topics=_SYS
    ),
    ShapeSpec(
        "sequence",
        category="uml",
        use_for="Lifeline boxes with vertical lines — a sequence diagram actor.",
        topics=_SYS,
    ),
    # ---- Networking ----
    ShapeSpec(
        "globe",
        category="network",
        use_for="World with meridian/equator lines — the internet at large.",
        topics=_NET,
    ),
    ShapeSpec(
        "router",
        category="network",
        use_for="Device with arrows below — a network router.",
        topics=_NET,
    ),
    ShapeSpec(
        "api",
        category="network",
        use_for="Box with GET/POST/PUT/DEL chips — an API endpoint.",
        topics=_NET + _PY + _SYS,
    ),
    ShapeSpec(
        "network_nodes",
        category="network",
        use_for="A 5-node connected network — a small peer graph.",
        topics=_NET + _DS,
    ),
    ShapeSpec(
        "cloud_server",
        category="network",
        use_for="Cloud outline — a managed / cloud-hosted service.",
        topics=_SYS,
    ),
    ShapeSpec(
        "cdn",
        category="network",
        use_for="3-node triangle network — a CDN edge network.",
        topics=_SYS + _NET,
    ),
    # ---- Security ----
    ShapeSpec(
        "shield",
        category="security",
        use_for="Shield polygon — protection / auth boundary.",
        topics=_SEC + _SYS,
    ),
    ShapeSpec(
        "lock",
        category="security",
        use_for="Padlock with shackle + keyhole — encryption / access control.",
        topics=_SEC,
    ),
    ShapeSpec(
        "key", category="security", use_for="Key with teeth — an API key / credential.", topics=_SEC
    ),
    ShapeSpec(
        "firewall",
        category="security",
        use_for="Brick wall pattern — a firewall.",
        topics=_SEC + _SYS + _NET,
    ),
    ShapeSpec(
        "fingerprint",
        category="security",
        use_for="Concentric arcs — identity / authentication.",
        topics=_SEC,
    ),
    ShapeSpec(
        "eye",
        category="security",
        use_for="Eye with iris — monitoring / visibility / surveillance.",
        topics=_SEC,
    ),
    # ---- DevOps / Cloud ----
    ShapeSpec(
        "docker",
        category="devops",
        use_for="Container icon — a Docker container.",
        topics=_SYS + _OS,
    ),
    ShapeSpec(
        "kubernetes",
        category="devops",
        use_for="Hub-and-spoke wheel — Kubernetes orchestration.",
        topics=_SYS,
    ),
    ShapeSpec(
        "pipeline",
        category="devops",
        use_for="Connected stage boxes — a CI/CD pipeline.",
        topics=_SYS,
    ),
    ShapeSpec(
        "git_branch",
        category="devops",
        use_for="Branching commit lines — version control branching.",
        topics=_PY,
    ),
    ShapeSpec(
        "rocket",
        category="devops",
        use_for="Rocket with flame — a deployment / launch.",
        topics=_SYS,
    ),
    ShapeSpec(
        "monitor",
        category="devops",
        use_for="Screen on a stand — observability / a dashboard.",
        topics=_SYS,
    ),
    # ---- AI / ML ----
    ShapeSpec(
        "brain",
        category="ai",
        use_for="Brain with wrinkles — the model / 'AI' concept.",
        topics=_ML,
    ),
    ShapeSpec(
        "neural_network",
        category="ai",
        use_for="Multi-layer connected node diagram — a neural net architecture.",
        topics=_ML,
    ),
    ShapeSpec(
        "robot", category="ai", use_for="Robot head with antenna — an autonomous agent.", topics=_ML
    ),
    ShapeSpec(
        "gpu",
        category="ai",
        use_for="GPU card with pins — hardware acceleration / training compute.",
        topics=_ML + _OS,
    ),
    ShapeSpec(
        "chip",
        category="ai",
        use_for="IC chip with pins — a generic accelerator/ASIC.",
        topics=_ML + _OS,
    ),
    ShapeSpec(
        "atom",
        category="ai",
        use_for="Nucleus with orbital rings — atomic/particle structure.",
        topics=(*_MATH, "physics"),
    ),
    # ---- OS / Hardware ----
    ShapeSpec("cpu", category="hardware", use_for="Processor with pins — the CPU.", topics=_OS),
    ShapeSpec(
        "memory", category="hardware", use_for="RAM stick with chips — main memory.", topics=_OS
    ),
    ShapeSpec(
        "disk", category="hardware", use_for="Platter with tracks — persistent storage.", topics=_OS
    ),
    ShapeSpec(
        "thread",
        category="hardware",
        use_for="Parallel lines of dots — concurrent threads.",
        topics=_OS + _PY,
    ),
    ShapeSpec(
        "file", category="hardware", use_for="A file with a folded corner.", topics=_OS + _PY
    ),
    ShapeSpec("folder", category="hardware", use_for="A folder with a tab.", topics=_OS + _PY),
    # ---- Web / Mobile ----
    ShapeSpec(
        "browser",
        category="web",
        use_for="Browser chrome with a URL bar and tab dots.",
        topics=_SYS + _PY,
    ),
    ShapeSpec(
        "smartphone",
        category="web",
        use_for="Phone with a home button — a mobile client.",
        topics=_SYS,
    ),
    ShapeSpec(
        "tablet", category="web", use_for="Tablet with a screen — a mobile client.", topics=_SYS
    ),
    ShapeSpec("wifi", category="web", use_for="WiFi arcs — a wireless connection.", topics=_NET),
    ShapeSpec("bluetooth", category="web", use_for="Bluetooth rune glyph.", topics=_NET),
    # ---- Documentation ----
    ShapeSpec(
        "clipboard",
        category="docs",
        use_for="Clipboard with lines — notes / a checklist.",
        topics=(),
    ),
    ShapeSpec(
        "puzzle",
        category="docs",
        use_for="A jigsaw piece — a missing/composable concept.",
        topics=_ALGO,
    ),
    ShapeSpec("wrench", category="docs", use_for="A wrench — tooling / configuration.", topics=_PY),
    ShapeSpec(
        "lightbulb", category="docs", use_for="A lightbulb — an idea / insight callout.", topics=()
    ),
    ShapeSpec("flag", category="docs", use_for="A flag on a pole — a milestone marker.", topics=()),
    # ---- Math / Science ----
    ShapeSpec(
        "sigma", category="math", use_for="The Greek letter Sigma (Σ) — summation.", topics=_MATH
    ),
    ShapeSpec("pi", category="math", use_for="The Greek letter Pi (π).", topics=_MATH),
    ShapeSpec("infinity", category="math", use_for="The infinity symbol (∞).", topics=_MATH),
    ShapeSpec(
        "delta",
        category="math",
        use_for="The Greek letter Delta (Δ) — change/difference.",
        topics=_MATH,
    ),
    ShapeSpec(
        "theta",
        category="math",
        use_for="The Greek letter Theta (Θ) — angle / asymptotic bound.",
        topics=_MATH + _ALGO,
    ),
    # ---- Misc ----
    ShapeSpec(
        "flag_checkered",
        category="misc",
        use_for="Checkered racing flag — 'finish line' / completion.",
        topics=(),
    ),
    ShapeSpec("target", category="misc", use_for="Bullseye — a goal.", topics=()),
    ShapeSpec(
        "compass",
        category="misc",
        use_for="Compass with a needle — direction/navigation.",
        topics=(),
    ),
    ShapeSpec("map", category="misc", use_for="A folded map.", topics=()),
    ShapeSpec(
        "clock",
        category="misc",
        use_for="A clock face — time / latency / scheduling.",
        topics=_OS + _SYS,
    ),
    # ---- Fallback ----
    ShapeSpec(
        "box",
        ("rectangle",),
        "geometry",
        "Plain rounded rectangle — the default when nothing else fits.",
        (),
    ),
)

ALIAS_TO_CANONICAL: dict[str, str] = {}
for _spec in SHAPES:
    ALIAS_TO_CANONICAL[_spec.name] = _spec.name
    for _alias in _spec.aliases:
        ALIAS_TO_CANONICAL[_alias] = _spec.name

_BY_NAME: dict[str, ShapeSpec] = {s.name: s for s in SHAPES}


def resolve_shape(name: str) -> str | None:
    """Canonical shape name for any alias, or None if unknown."""
    if not name:
        return None
    return ALIAS_TO_CANONICAL.get(str(name).lower().replace("-", "_"))


def spec_for(name: str) -> ShapeSpec | None:
    canonical = resolve_shape(name)
    return _BY_NAME.get(canonical) if canonical else None


def all_names() -> frozenset[str]:
    return frozenset(ALIAS_TO_CANONICAL)


def suggest(name: str, n: int = 3) -> list[str]:
    """Nearest known shape names, for actionable 'did you mean' error messages."""
    return difflib.get_close_matches(str(name or "").lower(), all_names(), n=n, cutoff=0.4)


def shapes_for_topics(topics) -> list[ShapeSpec]:
    wanted = set(topics or ())
    if not wanted:
        return list(SHAPES)
    return [s for s in SHAPES if wanted & set(s.topics)]


@dataclass(frozen=True)
class LayoutSpec:
    """One diagram archetype: what kind of picture it is, and when to reach for it."""

    name: str
    use_for: str


#: The arrangements `diagram_layout` can build. This is the vocabulary that
#: replaced hand-computed x/y coordinates in a script: an author says what the
#: picture IS and the renderer places it. Kept here beside the shapes because
#: both are things a prompt has to enumerate accurately or the LLM invents.
LAYOUTS: tuple[LayoutSpec, ...] = (
    LayoutSpec(
        "auto",
        "Default. Ranks nodes by following the edges — sources "
        "first, then each hop downstream. Right for most diagrams.",
    ),
    LayoutSpec("flow", "Left-to-right pipeline: request path, ETL stages, a compiler's phases."),
    LayoutSpec(
        "layers", "Stacked bands, top to bottom: network layers, a tech stack, memory hierarchy."
    ),
    LayoutSpec(
        "tree",
        "Hierarchy branching downward: class inheritance, a binary tree, a directory, recursion.",
    ),
    LayoutSpec(
        "cycle",
        "A ring: an event loop, a state machine, a feedback "
        "loop, the CPU fetch-decode-execute cycle.",
    ),
    LayoutSpec(
        "hub",
        "First node centered, the rest around it: a scheduler and "
        "its workers, a broker and its clients.",
    ),
    LayoutSpec(
        "grid",
        "Even rows and columns for peers with no flow between "
        "them: a cache's slots, a matrix, a comparison of many.",
    ),
    LayoutSpec(
        "compare",
        "Two columns, side by side. Set node.side to 'left' or "
        "'right' — before vs after, list vs tuple.",
    ),
    LayoutSpec(
        "timeline", "One row read left to right as elapsed time: a sequence of events, a schedule."
    ),
)

LAYOUT_NAMES: tuple[str, ...] = tuple(spec.name for spec in LAYOUTS)


def layout_prompt_block() -> str:
    """The layout vocabulary, for an LLM prompt."""
    lines = [
        "DIAGRAM LAYOUTS — set diagram.layout to one of these and DO NOT emit "
        "x/y/w/h. The renderer places every node, sizes it to its label, routes "
        "the arrows around obstacles and keeps the title clear.",
    ]
    lines.extend(f"  {spec.name} — {spec.use_for}" for spec in LAYOUTS)
    return "\n".join(lines)


#: Shape namespaces resolved by a provider instead of by this table. The table
#: can never be finished — covering chemistry, biology, electronics and
#: astronomy by hand is a few hundred more drawn shapes — so a namespace lets an
#: author name something the table has never heard of. See `visuals.py`.
PROVIDER_PREFIXES: tuple[str, ...] = ("icon", "mol")
#: Namespaces that are a bare word rather than a `prefix:value`, because their
#: argument is a dict that cannot fit in a shape string.
PROVIDER_WORDS: tuple[str, ...] = ("plot", "circuit")


def is_provider_shape(shape) -> bool:
    """Whether `shape` names a provider rather than a drawn primitive."""
    raw = str(shape or "").strip().lower()
    if raw in PROVIDER_WORDS:
        return True
    return any(raw.startswith(p + ":") and len(raw) > len(p) + 1 for p in PROVIDER_PREFIXES)


def provider_prompt_block() -> str:
    """The escape hatches, for an LLM prompt.

    Deliberately short. The point of this module is that a prompt must never
    advertise something that does not exist, and there are ~338,000 icon names
    — so the model is taught the GRAMMAR and composes a value, instead of being
    handed a list it would have to recall.
    """
    return "\n".join(
        [
            "BEYOND THE SHAPE LIST — for anything the names above don't cover:",
            "  icon:<concept>  any of ~338,000 Iconify glyphs, looked up by concept.",
            "                  Write the plain English idea: icon:beaker, icon:dna,",
            "                  icon:resistor, icon:telescope, icon:magnet. Pin an",
            "                  exact glyph as icon:<set>:<name> only if you know it.",
            '  plot            a chart. Put the spec in the node\'s "plot" field:',
            "                  " + _PLOT_HINT,
            '  circuit         a schematic. Spec in the node\'s "circuit" field:',
            '                  {"parts": [{"type":"battery","label":"9V"},',
            '                   {"type":"resistor","label":"1k"}], "loop": true}',
            "                  A SERIES chain only. Parts: " + _CIRCUIT_PART_NAMES,
            "  mol:<SMILES>    a structural formula. mol:c1ccccc1 is benzene,",
            "                  mol:CCO is ethanol. Any molecule, from a string.",
            "Use plot — never an icon — for anything with axes: a distribution, a",
            "titration curve, decay, a growth curve. No icon set contains those.",
            "Use circuit for a wired schematic and mol for a molecule: an icon set",
            "has a resistor GLYPH but no resistor in series with a capacitor.",
        ]
    )


def _circuit_part_names() -> str:
    try:
        from scribeo import domain_visuals

        return ", ".join(sorted(domain_visuals.CIRCUIT_PARTS))
    except Exception:  # the optional `stem` extra isn't installed
        return "(install the 'stem' extra)"


_CIRCUIT_PART_NAMES = _circuit_part_names()

_PLOT_HINT = (
    '{"kind":"function|line|scatter|bar", "expr":"7 + 5*tanh((x-25)/2.2)", '
    '"domain":[0,50], "xlabel":"", "ylabel":"", "grid":true} '
    '(or "x":[...], "y":[...]; "series":[{...}] for several lines)'
)


def catalog_prompt_block(topics=(), max_chars: int = 6000) -> str:
    """Compact shape reference for an LLM prompt, optionally filtered by topic."""
    lines = ["MANIM SHAPES — use the exact `name` below in node.shape. Never invent a name."]
    relevant = shapes_for_topics(topics) if topics else list(SHAPES)
    relevant_names = {s.name for s in relevant}
    by_cat: dict[str, list[ShapeSpec]] = {}
    for s in SHAPES:
        by_cat.setdefault(s.category, []).append(s)
    for cat, specs in by_cat.items():
        lines.append(f"\n[{cat}]")
        for s in specs:
            marker = "" if (not topics or s.name in relevant_names) else None
            if marker is None:
                lines.append(f"  {s.name}" + (f" ({', '.join(s.aliases)})" if s.aliases else ""))
            else:
                alias_txt = f" (aliases: {', '.join(s.aliases)})" if s.aliases else ""
                lines.append(f"  {s.name}{alias_txt} — {s.use_for}")
    out = "\n".join(lines)
    if len(out) > max_chars:
        out = out[:max_chars] + "\n… (truncated)"
    return out


def catalog_markdown() -> str:
    """Full human-readable reference — used to generate the skill's shapes.md."""
    lines = [
        "<!-- GENERATED by catalog.py:catalog_markdown() — do not hand-edit. -->",
        "# Manim shape catalog",
        "",
        "Every shape name below is real and checked against the renderer by "
        "`tests/test_catalog_sync.py`. Use the exact `name`; aliases also work "
        "but the canonical name is preferred in new scripts.",
        "",
    ]
    by_cat: dict[str, list[ShapeSpec]] = {}
    for s in SHAPES:
        by_cat.setdefault(s.category, []).append(s)
    for cat in sorted(by_cat):
        lines.append(f"## {cat}")
        lines.append("")
        lines.append("| name | aliases | use for | topics |")
        lines.append("|---|---|---|---|")
        for s in by_cat[cat]:
            aliases = ", ".join(s.aliases) or "—"
            topics = ", ".join(s.topics) or "—"
            lines.append(f"| `{s.name}` | {aliases} | {s.use_for} | {topics} |")
        lines.append("")
    lines.append("## Dead / fictional shape names — do not use")
    lines.append("")
    lines.append(
        "These were documented once but have no renderer. A node using one "
        "of these silently draws a plain box with no error. Use the substitute."
    )
    lines.append("")
    lines.append("| dead name | use instead |")
    lines.append("|---|---|")
    for dead, sub in DEAD_SHAPES.items():
        lines.append(f"| `{dead}` | `{sub}` |")
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys

    if "--markdown" in sys.argv:
        print(catalog_markdown())
    else:
        print(catalog_prompt_block())
