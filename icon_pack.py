"""Resolving a diagram glyph by NAME instead of by hand-drawn implementation.

`manim_engine` draws ~100 shapes as hand-written Manim geometry. That is the
right answer for the shapes a tutorial reaches for constantly — they are
on-brand, deterministic and need no network. It is the wrong answer for the long
tail: covering chemistry, biology, electronics and astronomy that way is a few
hundred more shapes at ~25 lines each, forever, and the catalog is the only
thing standing between an author and a shape that silently renders as a box.

So the long tail is resolved here, from Iconify — 237 icon sets, ~338,000
glyphs, one API, no key. A name is looked up in three layers, the same shape as
`icons/README.md` describes for the IDE's file-type icons:

  1. `icons/diagram/` — a vendored offline baseline, so a render never depends
     on the network for the glyphs tutorials actually use.
  2. `.cache/visuals/icons/` — anything fetched by an earlier render.
  3. The Iconify API — the SVG for an explicit `set:name`, or a *concept search*
     when the author names an idea rather than an icon.

That search is what makes this dynamic. An author writes `icon:beaker` and does
not have to know that mdi calls it `beaker-outline`; the resolver asks. Search
results are cached alongside the glyphs, so a repeated concept costs nothing.

`SYNC_VIDEO_ICON_FETCH=0` pins everything to layers 1 and 2 — no network, and a
name that isn't already on disk resolves to None rather than stalling a render.
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

from paths import DIAGRAM_ICONS_DIR, VISUALS_CACHE_DIR

#: Bumped when resolution changes in a way that alters the SVG a name maps to.
#: Stamped into the Manim cache key by `visuals`, because otherwise changing the
#: default set would keep serving clips drawn with the old glyph.
PACK_VERSION = 1

#: One set is the default so a diagram doesn't end up assembled from scraps:
#: Iconify spans 237 sets at wildly different stroke weights, and mixing them
#: freely looks like a mistake. Material Design Icons is a single-weight
#: outline family of ~7,400 glyphs, which reads like the hand-drawn shapes.
DEFAULT_SET = os.environ.get("SYNC_VIDEO_ICON_SET") or "mdi"

#: Consulted, in order, when a concept search has to pick among sets. Every one
#: of these is a coherent outline family; the search falls back to whatever
#: Iconify ranks first only if none of them match.
PREFERRED_SETS = ("mdi", "tabler", "ph", "material-symbols", "carbon",
                  "healthicons", "game-icons", "lucide")

API = "https://api.iconify.design"
#: A bare urlopen gets HTTP 403 from the API — it requires a User-Agent.
_UA = {"User-Agent": "code-tutorial-video-gen/1.0 (+manim diagram icons)"}
_TIMEOUT = 15

_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SET_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def fetch_enabled() -> bool:
    """Whether layer 3 may be used. Mirrors the IDE icon pipeline's switch."""
    return os.environ.get("SYNC_VIDEO_ICON_FETCH") != "0"


def _cache_dir() -> Path:
    d = VISUALS_CACHE_DIR / "icons"
    d.mkdir(parents=True, exist_ok=True)
    return d


def split_name(query: str) -> tuple[str, str]:
    """`"mdi:flask-outline"` -> `("mdi", "flask-outline")`; bare -> `("", name)`.

    An empty set means "not pinned to one" — the caller may try the default set
    and then a concept search.
    """
    raw = str(query or "").strip().lower().replace("_", "-").replace(" ", "-")
    if ":" in raw:
        prefix, _, rest = raw.partition(":")
        if _SET_RE.match(prefix) and _NAME_RE.match(rest):
            return prefix, rest
    return "", raw


def _filename(icon_set: str, name: str) -> str:
    return f"{icon_set}__{name}.svg"


def _local(icon_set: str, name: str) -> Path | None:
    """Layers 1 and 2: vendored, then previously fetched."""
    fn = _filename(icon_set, name)
    for base in (DIAGRAM_ICONS_DIR, _cache_dir()):
        p = base / fn
        if p.is_file() and p.stat().st_size > 0:
            return p
    return None


def _get(url: str) -> bytes | None:
    try:
        req = urllib.request.Request(url, headers=_UA)
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as r:  # https, fixed host
            if r.status != 200:
                return None
            return r.read()
    except Exception:
        # A cold or blocked network must never fail a render — the caller falls
        # back to a drawn shape.
        return None


def _looks_like_svg(body: bytes) -> bool:
    head = body[:400].lstrip().lower()
    return head.startswith(b"<svg") or b"<svg" in head


def _fetch_svg(icon_set: str, name: str) -> Path | None:
    body = _get(f"{API}/{urllib.parse.quote(icon_set)}/{urllib.parse.quote(name)}.svg")
    if not body or not _looks_like_svg(body):
        return None
    out = _cache_dir() / _filename(icon_set, name)
    out.write_bytes(body)
    return out


_SEARCH_CACHE = "search.json"


def _search_index() -> dict:
    p = _cache_dir() / _SEARCH_CACHE
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _remember(query: str, resolved: str | None) -> None:
    p = _cache_dir() / _SEARCH_CACHE
    index = _search_index()
    index[query] = resolved
    try:
        p.write_text(json.dumps(index, indent=0, sort_keys=True), encoding="utf-8")
    except OSError:
        pass


def search(concept: str) -> str | None:
    """`"beaker"` -> `"mdi:beaker-outline"`, or None. Cached, including misses.

    Caching a miss matters: "titration" and "mitochondria" genuinely have zero
    hits across all 338,000 glyphs, and a course that mentions either would
    otherwise re-ask on every render of every script.
    """
    concept = str(concept or "").strip().lower()
    if not concept:
        return None
    index = _search_index()
    if concept in index:
        return index[concept]
    if not fetch_enabled():
        return None

    body = _get(f"{API}/search?query={urllib.parse.quote(concept)}&limit=32")
    hits: list[str] = []
    if body:
        try:
            hits = list(json.loads(body).get("icons") or [])
        except Exception:
            hits = []
    picked = _pick(hits)
    _remember(concept, picked)
    return picked


def _pick(hits: list[str]) -> str | None:
    """Choose one hit, preferring a coherent outline family over search rank.

    Within a set, an `-outline` variant is preferred: the diagrams are drawn as
    neon strokes on a dark ground, so a solid glyph lands as a filled blob.
    """
    if not hits:
        return None
    for want in PREFERRED_SETS:
        same = [h for h in hits if h.startswith(f"{want}:")]
        if not same:
            continue
        outline = [h for h in same if h.endswith(("-outline", "-outlined"))]
        return (outline or same)[0]
    return hits[0]


def resolve(query: str) -> Path | None:
    """A local SVG path for `query`, or None if nothing resolves.

    `query` is what an author wrote after `icon:` — either `set:name`, or a bare
    name tried against the default set, or a concept to search for.
    """
    icon_set, name = split_name(query)
    if not name or not _NAME_RE.match(name):
        return None

    if icon_set:
        return _local(icon_set, name) or (
            _fetch_svg(icon_set, name) if fetch_enabled() else None)

    # Unpinned. Try the OUTLINE variant first: these diagrams are neon strokes
    # on a dark ground, and mdi ships both `beaker` (solid) and
    # `beaker-outline`. Asking for the solid one by default dropped filled
    # blobs into a line-art frame.
    candidates = [name] if name.endswith(("-outline", "-outlined")) else [
        f"{name}-outline", name]
    for cand in candidates:
        hit = _local(DEFAULT_SET, cand)
        if hit:
            return hit
    cached_choice = _search_index().get(name)
    if cached_choice:
        cs, cn = split_name(cached_choice)
        hit = _local(cs, cn)
        if hit:
            return hit
    if not fetch_enabled():
        return None

    for cand in candidates:
        hit = _fetch_svg(DEFAULT_SET, cand)
        if hit:
            return hit
    found = search(name)
    if not found:
        return None
    fs, fn = split_name(found)
    return _local(fs, fn) or _fetch_svg(fs, fn)


def cached_lookup(concept: str):
    """What the search cache already knows about `concept`, without a request.

    Returns the `set:name` it resolved to, False for a cached miss (a concept
    with no glyph in any of the 237 sets — "titration" and "mitochondria" are
    both real examples), or None for "never asked". Lets the validator flag a
    dead name offline while staying silent about one it simply hasn't seen.
    """
    concept = str(concept or "").strip().lower()
    if not concept:
        return None
    if _local(DEFAULT_SET, concept) or _local(DEFAULT_SET, f"{concept}-outline"):
        return f"{DEFAULT_SET}:{concept}"
    index = _search_index()
    if concept not in index:
        return None
    return index[concept] or False


def vendored_names() -> list[str]:
    """`set:name` for every glyph in the offline baseline."""
    if not DIAGRAM_ICONS_DIR.is_dir():
        return []
    out = []
    for p in sorted(DIAGRAM_ICONS_DIR.glob("*__*.svg")):
        icon_set, _, name = p.stem.partition("__")
        out.append(f"{icon_set}:{name}")
    return out
