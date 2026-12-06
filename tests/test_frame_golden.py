"""Pixel-equality gate for the IDE frame renderer.

Any change meant to make rendering *faster* must not change a single pixel.
This records a SHA-256 per frame for a spread of representative states and
fails if one moves.

    uv run tests/test_frame_golden.py            # verify (exit 1 on drift)
    uv run tests/test_frame_golden.py --record   # re-baseline (deliberate only)
    uv run pytest tests/test_frame_golden.py

Re-baselining is a visual-change decision: only pass --record when the pixels
were *meant* to change, and say so in the commit.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("SYNC_VIDEO_GPU", "0")

import numpy as np

import sync_video_gen as s

GOLDEN = Path(__file__).with_name("golden_frames.json")

_CODE = "\n".join(f"def step_{i}(x):\n    return x * {i} + {i}\n" for i in range(6))
_TYPE = (
    "total = sum(step_i(9) for step_i in (step_0, step_1))\n"
    "print(total)\n"
    "table = {n: step_1(len(n)) for n in ('alpha', 'beta')}\n"
    "print(table)\n"
)
_LONG = "\n".join(f"row_{i} = step_{i % 6}({i}) * {i}" for i in range(40))


def _done(k, output="42"):
    """k completed cells, each with its own Out[]."""
    return [
        {
            "code": f"r_{i} = step_{i}(10)\nprint(r_{i})",
            "output": output,
            "n": i + 1,
            "active": False,
        }
        for i in range(k)
    ]


def states():
    """(name, frame_from_state kwargs) — deterministic, no network, no TTS."""
    out = []

    # Typing progression at several cell depths: the hot path during a type step.
    for depth in (0, 2, 5):
        for chars in (0, 1, 17, 60, len(_TYPE)):
            out.append(
                (
                    f"type_d{depth}_c{chars}",
                    dict(
                        title="Golden",
                        files={"main.py": _CODE + _TYPE[:chars]},
                        active_file="main.py",
                        terminal_lines=[],
                        cursor="_" if chars < len(_TYPE) else "",
                        cells=s._notebook_view(
                            _done(depth), _TYPE[:chars], cursor="_" if chars < len(_TYPE) else ""
                        ),
                        ide="jupyter",
                    ),
                )
            )

    # Cursor blink phases must differ from each other.
    for cur in ("_", " ", ""):
        out.append(
            (
                f"cursor_{cur.strip() or 'blank' if cur else 'none'}",
                dict(
                    title="Golden",
                    files={"main.py": _CODE},
                    active_file="main.py",
                    terminal_lines=[],
                    cursor=cur,
                    cells=s._notebook_view(_done(2), "x = step_0(3)", cursor=cur),
                    ide="jupyter",
                ),
            )
        )

    # Deep scroll + font-size reflow: many/long cells change layout globally.
    out.append(
        (
            "scroll_deep",
            dict(
                title="Golden",
                files={"main.py": _CODE},
                active_file="main.py",
                terminal_lines=[],
                cursor="_",
                cells=s._notebook_view(_done(12), "y = 1", cursor="_"),
                ide="jupyter",
            ),
        )
    )
    out.append(
        (
            "font_reflow_long",
            dict(
                title="Golden",
                files={"main.py": _LONG},
                active_file="main.py",
                terminal_lines=[],
                cursor="_",
                cells=s._notebook_view(_done(2), _LONG, cursor="_"),
                ide="jupyter",
            ),
        )
    )

    # Multi-line and empty output; clipped partially-scrolled cells.
    out.append(
        (
            "multiline_output",
            dict(
                title="Golden",
                files={"main.py": _CODE},
                active_file="main.py",
                terminal_lines=[],
                cursor="",
                cells=s._notebook_view(_done(3, output="line one\nline two\nline three"), "z = 0"),
                ide="jupyter",
            ),
        )
    )
    out.append(
        (
            "empty_output",
            dict(
                title="Golden",
                files={"main.py": _CODE},
                active_file="main.py",
                terminal_lines=[],
                cursor="",
                cells=s._notebook_view(_done(2, output=""), ""),
                ide="jupyter",
            ),
        )
    )

    # No cells at all (legacy path builds them from `files`).
    out.append(
        (
            "legacy_no_cells",
            dict(
                title="Golden",
                files={"main.py": _CODE},
                active_file="main.py",
                terminal_lines=["$ python main.py", "42"],
                cursor="_",
                ide="jupyter",
            ),
        )
    )

    # The classic VS Code layout, incl. focus dimming and the run button.
    for name, extra in (
        ("plain", {}),
        ("focus", {"focus": [3, 9]}),
        ("run_pressed", {"run_pressed": True}),
    ):
        out.append(
            (
                f"vscode_{name}",
                dict(
                    title="Golden",
                    files={"main.py": _CODE, "util.py": "VALUE = 7\n"},
                    active_file="main.py",
                    terminal_lines=["$ python main.py", "42", "done"],
                    cursor="_",
                    ide="vscode",
                    **extra,
                ),
            )
        )

    return out


def frame_hashes():
    hashes = {}
    for name, kw in states():
        arr = s.frame_from_state(**kw)
        arr = np.ascontiguousarray(arr)
        h = hashlib.sha256(arr.tobytes()).hexdigest()
        hashes[name] = f"{arr.shape[1]}x{arr.shape[0]}:{h}"
    return hashes


def test_frames_are_pixel_identical():
    assert GOLDEN.exists(), (
        f"{GOLDEN.name} missing — run: uv run tests/test_frame_golden.py --record"
    )
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))["frames"]
    actual = frame_hashes()

    assert set(actual) == set(expected), (
        f"state set changed: only-now={sorted(set(actual) - set(expected))} "
        f"only-golden={sorted(set(expected) - set(actual))}"
    )

    drifted = [n for n in sorted(actual) if actual[n] != expected[n]]
    assert not drifted, (
        f"{len(drifted)}/{len(actual)} frames changed pixels: {drifted}\n"
        "A speed optimization must not alter output. If the change was "
        "intentional, re-baseline with --record and say so in the commit.\n"
        # The baseline is platform-specific (CI records it on Windows), so a
        # deliberate change made elsewhere is re-baselined from these lines.
        "New hashes on this platform:\n" + "\n".join(f'    "{n}": "{actual[n]}",' for n in drifted)
    )


def main(argv):
    record = "--record" in argv
    hashes = frame_hashes()
    if record:
        GOLDEN.write_text(
            json.dumps(
                {
                    "note": "SHA-256 per rendered frame. Speed work must not change these.",
                    "fps_independent": True,
                    "frames": hashes,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"recorded {len(hashes)} frame hashes -> {GOLDEN}")
        return 0
    try:
        test_frames_are_pixel_identical()
    except AssertionError as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 1
    print(f"OK: {len(hashes)} frames pixel-identical to golden.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
