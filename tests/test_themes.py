"""Colour themes: every file is complete and readable, the default theme is
the original palette, and a script's "theme" field reaches the renderer."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scribeo import (
    themes,
    validate_script,
)

ROOT = Path(__file__).resolve().parent.parent


def _luminance(rgb):
    def chan(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (chan(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


ALL = themes.available()


def test_at_least_ten_themes_default_first():
    assert len(ALL) >= 10
    assert ALL[0] == themes.DEFAULT == "scribeo"


@pytest.mark.parametrize("name", ALL)
def test_theme_is_complete(name):
    th = themes.load(name)
    assert th.kind in ("dark", "light")
    for key in themes.UI_KEYS:
        assert key in th.ui
    for key in themes.COLOR_KEYS:
        assert key in th.colors
    for key in themes.SYNTAX_KEYS:
        assert key in th.syntax
    # derived shades are always filled in
    for key in ("tree_fg", "cell_fill", "badge_fill", "on_accent", "browser_pill"):
        assert key in th.ui


@pytest.mark.parametrize("name", ALL)
def test_theme_is_readable(name):
    """Video compression eats faint colours: body text needs 4.5:1 against its
    background, every syntax colour and the muted UI text 3:1."""
    th = themes.load(name)
    bg = th.ui["bg"]
    assert _contrast(th.ui["text"], bg) >= 4.5
    assert _contrast(th.ui["text"], th.ui["term_bg"]) >= 4.5
    assert _contrast(th.ui["muted"], bg) >= 3.0
    for key, colour in th.syntax.items():
        assert _contrast(colour, bg) >= 3.0, f"{name}: syntax.{key} is too faint"


@pytest.mark.parametrize("name", ALL)
def test_theme_file_is_plain_hex(name):
    raw = json.loads((themes.THEMES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    for block in ("ui", "colors", "syntax"):
        for key, value in raw[block].items():
            themes.hex_to_rgb(value)  # raises on anything but #rrggbb
            assert value == value.lower(), f"{name}: {block}.{key} should be lower-case"


def test_default_theme_is_the_original_palette():
    """Every colour the engine drew before themes existed, unchanged."""
    th = themes.load("scribeo")
    assert th.ui["bg"] == (28, 32, 33)
    assert th.ui["panel"] == (36, 40, 39)
    assert th.ui["sidebar"] == (24, 28, 27)
    assert th.ui["text"] == (218, 215, 197)
    assert th.ui["muted"] == (132, 130, 120)
    assert th.ui["accent"] == (214, 153, 107)
    assert th.ui["term_bg"] == (20, 24, 23)
    assert th.ui["active_row"] == (42, 48, 46)
    assert th.ui["tree_fg"] == (186, 183, 168)
    assert th.ui["indent_guide"] == (48, 54, 52)
    assert th.ui["cell_border"] == (58, 64, 62)
    assert th.ui["cell_fill"] == (34, 38, 37)
    assert th.ui["out_fill"] == (30, 34, 33)
    assert th.ui["out_border"] == (48, 52, 50)
    assert th.ui["badge_fill"] == (30, 46, 36)
    assert th.ui["on_accent"] == (10, 10, 18)
    assert th.ui["browser_shadow"] == (16, 18, 19)
    assert th.ui["browser_pill"] == (24, 27, 28)
    assert th.ui["browser_accent"] == (86, 156, 214)
    assert th.colors == {
        "green": (167, 192, 128),
        "yellow": (216, 187, 119),
        "orange": (230, 155, 120),
        "red": (234, 105, 98),
        "purple": (184, 144, 160),
    }
    assert th.syntax["keyword"] == th.colors["orange"]
    assert th.syntax["number"] == th.colors["purple"]
    assert th.syntax["function"] == th.ui["text"]


def test_unknown_theme_lists_the_real_ones():
    with pytest.raises(ValueError, match="dracula"):
        themes.load("no-such-theme")


def test_active_theme_order(tmp_path, monkeypatch):
    script = tmp_path / "s.json"
    script.write_text(json.dumps({"theme": "nord", "steps": []}), encoding="utf-8")
    monkeypatch.delenv(themes.ENV_VAR, raising=False)
    monkeypatch.delenv("SYNC_VIDEO_SCRIPT", raising=False)
    assert themes.active_name() == "scribeo"
    monkeypatch.setenv("SYNC_VIDEO_SCRIPT", str(script))
    assert themes.active_name() == "nord"
    monkeypatch.setenv(themes.ENV_VAR, "Dracula")
    assert themes.active_name() == "dracula"


def test_cache_tag_is_empty_for_the_default(monkeypatch):
    monkeypatch.delenv("SYNC_VIDEO_SCRIPT", raising=False)
    monkeypatch.delenv(themes.ENV_VAR, raising=False)
    assert themes.cache_tag() == {}
    monkeypatch.setenv(themes.ENV_VAR, "nord")
    assert themes.cache_tag() == {"theme": "nord"}


def test_validator_flags_an_unknown_theme():
    def codes(theme):
        script = {
            "title": "t",
            "theme": theme,
            "files": {"main.py": ""},
            "steps": [{"action": "type", "add": "x = 1\n", "say": "We set x to one."}],
        }
        return {i.code for i in validate_script.validate_script(script).issues}

    assert "E-SCHEMA" not in codes("dracla")
    assert "E-THEME" in codes("dracla")
    assert "E-THEME" not in codes("dracula")


def test_renderer_process_uses_the_theme():
    """canvas.py resolves the theme at import, so check it in a fresh process."""
    env = {**os.environ, themes.ENV_VAR: "github-light"}
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "from scribeo import canvas; print(canvas.BG, canvas.ACTIVE_THEME.name)",
        ],
        env=env,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out == "(255, 255, 255) github-light"
