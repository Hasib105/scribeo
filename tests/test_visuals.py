"""Provider-backed shapes: fetched icon glyphs and generated plots.

Every test here runs OFFLINE. `SYNC_VIDEO_ICON_FETCH=0` pins the resolver to
its vendored and cached layers, which is also the contract that matters most: a
machine with no network must still render, just without the long tail.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import catalog
import diagram_layout as dl
import icon_pack
import plots
import visuals


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """No test may reach the network. A provider that tries is a bug."""
    monkeypatch.setenv("SYNC_VIDEO_ICON_FETCH", "0")


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(("shape", "expect"), [
    ("icon:beaker", ("icon", "beaker")),
    ("icon:mdi:flask-outline", ("icon", "mdi:flask-outline")),
    ("plot", ("plot", "")),
    ("box", ("", "box")),
    ("", ("", "")),
    ("icon:", ("", "icon:")),
])
def test_split_recognises_providers(shape, expect):
    assert visuals.split(shape) == expect


def test_catalog_and_visuals_agree_on_what_is_a_provider():
    """Two modules decide this — the validator asks catalog, the renderer asks
    visuals. If they disagree, a shape validates and then renders as a box."""
    for shape in ("icon:beaker", "plot", "box", "circle", "icon:", "plotx"):
        assert catalog.is_provider_shape(shape) == visuals.is_provider_shape(shape), shape


def test_version_key_moves_when_the_default_icon_set_does(monkeypatch):
    """It is folded into the Manim cache key. If it didn't move, changing the
    set would keep serving every clip drawn with the old glyph."""
    before = visuals.version_key()
    monkeypatch.setattr(icon_pack, "DEFAULT_SET", "tabler")
    assert visuals.version_key() != before


# ---------------------------------------------------------------------------
# Sizing
# ---------------------------------------------------------------------------

def test_a_provider_shape_is_sized_by_what_it_draws_not_its_caption():
    tiny = dl.auto_size(dl.wrap_label("X"), "icon:beaker")
    wordy = dl.auto_size(dl.wrap_label("A Very Long Caption Indeed"), "icon:beaker")
    assert tiny == wordy == (dl.ICON_W, dl.ICON_H)


def test_a_plot_gets_a_panel_sized_box_not_a_glyph_sized_one():
    plot = dl.auto_size([], "plot")
    assert plot == (dl.PLOT_W, dl.PLOT_H)
    assert plot[0] > dl.ICON_W and plot[1] > dl.ICON_H


def test_an_icon_name_keeps_its_hyphens():
    """`flask-outline` is a real Iconify name; `flask_outline` is not. The
    primitive shapes fold hyphens to underscores, so this had to be excluded."""
    assert dl.normalize_shape("icon:flask-outline") == "icon:flask-outline"
    assert dl.normalize_shape("use-case") == "use_case"


def test_a_lone_node_is_allowed_to_fill_the_frame():
    """A single plot node IS the diagram — the usual upscale cap would leave it
    marooned in the middle of an empty frame."""
    one = dl.layout_nodes([{"id": "a", "shape": "plot", "label": ""}], [], "auto")
    region = dl.content_region()
    assert one[0]["w"] > dl.PLOT_W * 1.5
    assert one[0]["w"] <= region.w + 1 and one[0]["h"] <= region.h + 1


# ---------------------------------------------------------------------------
# Icons, offline
# ---------------------------------------------------------------------------

def test_the_vendored_baseline_resolves_with_no_network():
    names = icon_pack.vendored_names()
    assert names, "icons/diagram/ is empty — offline renders have no glyphs"
    for full in names[:6]:
        assert icon_pack.resolve(full) is not None, full


def test_a_bare_concept_resolves_to_the_vendored_outline_variant():
    """`icon:beaker` must find `mdi__beaker-outline.svg`. Asking for the solid
    `beaker` first dropped filled blobs into a line-art frame."""
    p = icon_pack.resolve("beaker")
    assert p is not None and "beaker" in p.name


def test_an_unresolvable_name_returns_none_rather_than_raising():
    assert icon_pack.resolve("definitely-not-a-real-glyph-name-xyzzy") is None
    assert icon_pack.resolve("") is None
    assert icon_pack.resolve("../../etc/passwd") is None


def test_offline_never_reaches_the_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("resolver hit the network with fetching disabled")
    monkeypatch.setattr(icon_pack, "_get", boom)
    assert icon_pack.resolve("beaker") is not None      # vendored
    assert icon_pack.resolve("no-such-glyph-xyzzy") is None


def test_split_name_rejects_a_path_masquerading_as_a_name():
    assert icon_pack.split_name("../../secret")[1] == "../../secret"
    assert icon_pack.resolve("../../secret") is None


# ---------------------------------------------------------------------------
# Plots
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("expr", [
    '__import__("os").system("x")',
    "open('f').read()",
    "x.__class__.__mro__",
    "[1, 2, 3]",
    "(lambda: 1)()",
    "x if x else x",
    "{1: 2}",
])
def test_the_expression_whitelist_refuses_everything_off_it(expr):
    """A script's `expr` is text a language model produced, so this is a
    whitelist over the AST rather than `eval` with `__builtins__` stripped —
    that would be a blacklist."""
    with pytest.raises(plots.ExprError):
        plots.eval_expr(expr, [1.0])


@pytest.mark.parametrize("expr", [
    "sin(x)/x", "7 + 5*tanh((x - 25)/2.2)", "exp(-x**2)", "1/x**4",
    "log(x + 1)", "pi*x", "erf(x)", "max(x, 0)",
])
def test_the_expressions_a_stem_plot_actually_needs_are_allowed(expr):
    out = plots.eval_expr(expr, [0.5, 1.0, 2.0])
    assert len(out) == 3


def test_a_bad_spec_returns_none_instead_of_killing_the_render():
    assert plots.render_plot({}) is None
    assert plots.render_plot({"kind": "function", "expr": "nope("}) is None
    assert plots.render_plot("not a dict") is None  # type: ignore[arg-type]


def test_the_same_spec_hits_the_cache_and_a_different_one_does_not():
    a = {"kind": "function", "expr": "sin(x)", "domain": [0, 6]}
    b = {"kind": "function", "expr": "cos(x)", "domain": [0, 6]}
    assert plots.cache_key(a) == plots.cache_key(dict(a))
    assert plots.cache_key(a) != plots.cache_key(b)


def test_a_plot_renders_a_real_file():
    out = plots.render_plot({"kind": "function", "expr": "7 + 5*tanh((x-25)/2.2)",
                             "domain": [0, 50], "xlabel": "mL", "ylabel": "pH"})
    assert out is not None and out.is_file() and out.stat().st_size > 1000
