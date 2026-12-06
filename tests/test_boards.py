"""Board styles (slides, diagrams, listings, math): every board is complete,
readable and has its font; the default board is the IDE theme unchanged."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import boards  # noqa: E402
import canvas  # noqa: E402
import themes  # noqa: E402
import validate_script  # noqa: E402

ALL = boards.available()


def _contrast(a, b):
    def lum(rgb):
        def chan(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

        r, g, b_ = (chan(c) for c in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_

    hi, lo = sorted((lum(themes.hex_to_rgb(a)), lum(themes.hex_to_rgb(b))), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_ten_boards_default_first():
    assert len(ALL) >= 10
    assert ALL[0] == boards.DEFAULT == "theme"


@pytest.mark.parametrize("name", ALL)
def test_board_has_every_key_the_scenes_read(name):
    b = boards.load(name)
    for key in (*canvas.THEME, "surface", "surface_deep", "surface_mid", "surface_line"):
        assert key in b, f"{name}: missing {key}"
    assert b["texture"] in boards.TEXTURES


@pytest.mark.parametrize("name", [n for n in ALL if n != "theme"])
def test_board_is_readable(name):
    b = boards.load(name)
    assert _contrast(b["text"], b["bg"]) >= 4.5
    assert _contrast(b["muted"], b["bg"]) >= 3.0
    for key in ("accent", "green", "yellow", "orange", "red", "purple"):
        assert _contrast(b[key], b["bg"]) >= 3.0, f"{name}: {key} is too faint"


@pytest.mark.parametrize("name", [n for n in ALL if n != "theme"])
def test_board_font_is_bundled(name):
    """A board's font ships in fonts/, so it renders the same on every machine."""
    from PIL import ImageFont

    families = {
        ImageFont.truetype(str(p), 12).getname()[0] for p in boards.FONTS_DIR.glob("*/*.ttf")
    }
    assert boards.load(name)["font"] in families


def test_every_bundled_font_has_its_licence():
    for d in boards.FONTS_DIR.iterdir():
        if d.is_dir():
            assert (d / "OFL.txt").is_file(), f"{d.name} has no OFL.txt"


@pytest.mark.parametrize("name", [n for n in ALL if n != "theme"])
def test_board_texture_draws(name):
    b = boards.load(name)
    img = boards._texture(b, 160, 90)
    assert img.shape == (90, 160, 3)
    assert img.dtype.name == "uint8"


def test_default_board_is_the_ide_theme(monkeypatch):
    b = boards.load("theme")
    for key, value in canvas.THEME.items():
        assert b[key] == value
    assert b["font"] == ""  # the editor's monospace, as before boards existed
    assert b["texture"] == "none"
    assert (b["surface"], b["surface_deep"], b["surface_mid"], b["surface_line"]) == (
        "#1a1a2e",
        "#111122",
        "#222244",
        "#333355",
    )
    monkeypatch.delenv(boards.ENV_VAR, raising=False)
    monkeypatch.delenv("SYNC_VIDEO_SCRIPT", raising=False)
    assert boards.cache_tag() == {}


def test_active_board_order(tmp_path, monkeypatch):
    script = tmp_path / "s.json"
    script.write_text(json.dumps({"board": "blueprint", "steps": []}), encoding="utf-8")
    monkeypatch.delenv(boards.ENV_VAR, raising=False)
    monkeypatch.delenv("SYNC_VIDEO_SCRIPT", raising=False)
    assert boards.active_name() == "theme"
    monkeypatch.setenv("SYNC_VIDEO_SCRIPT", str(script))
    assert boards.active_name() == "blueprint"
    monkeypatch.setenv(boards.ENV_VAR, "Chalkboard")
    assert boards.active_name() == "chalkboard"
    assert boards.cache_tag()["board"] == "chalkboard"


def test_unknown_board_lists_the_real_ones():
    with pytest.raises(ValueError, match="chalkboard"):
        boards.load("chalk")


def test_validator_flags_an_unknown_board():
    def codes(board):
        script = {
            "title": "t",
            "board": board,
            "files": {"main.py": ""},
            "steps": [{"action": "type", "add": "x = 1\n", "say": "We set x to one."}],
        }
        return {i.code for i in validate_script.validate_script(script).issues}

    assert "E-BOARD" in codes("chalk")
    assert "E-BOARD" not in codes("chalkboard")
