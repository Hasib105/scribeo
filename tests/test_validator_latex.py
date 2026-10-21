"""Guard `E-LATEX-IN-CODE` against the escape-sequence false positive.

Rule R6 keeps LaTeX out of typed code, and the check used to be
`\\[a-zA-Z]{2,}` — a backslash followed by two or more letters. Every ordinary
Python escape that lands in front of a letter matches that: `print("a\\nb")`,
`io.StringIO("x\\nsecond")`, `"col\\tyz"`. Real Bangla course scripts tripped it
on plain `\\n` inside f-strings, so the check now matches an explicit LaTeX
vocabulary instead.

Both directions matter. Under-matching lets LaTeX reach the code editor, where
it renders as literal backslashes; over-matching blocks correct Python and
pushes the author to mangle a working string to appease the validator.

Run directly: `python tests/test_validator_latex.py`.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from validate_script import _LATEX_RE

# Correct Python that must never be flagged. Written as concatenations of a
# real backslash so the intent survives any future reformatting of this file.
B = "\\"
NOT_LATEX = [
    (f'print(f"{{name}}{B}nStatus: {{status}}")', "f-string newline before a letter"),
    (f'io.StringIO("first line{B}nsecond line")', "newline before a letter"),
    (f'print("col1{B}tyz")', "tab before letters"),
    (f'print("done{B}n")', "bare newline escape"),
    (f'path = "C:{B}{B}Users{B}{B}app"', "escaped backslashes in a path"),
    ("cost = 5  # $ per unit", "a lone dollar sign in a comment"),
    ('tpl = "$name owes $amount"', "shell-style placeholders, no math"),
    ('print("$5 and $7")', "two currency amounts in one string"),
]

# LaTeX that must still be caught and pushed into a `math` step.
IS_LATEX = [
    (f"{B}frac{{1}}{{2}}", "frac"),
    (f"{B}sum_{{i=0}}^{{n}}", "sum with a subscript"),
    (f"{B}sigma^2", "sigma"),
    (f"{B}sqrt{{x}}", "sqrt"),
    (f"{B}begin{{matrix}}", "begin"),
    (f"{B}nabla f", "nabla"),
    ("$x^2 + y^2 = z^2$", "inline dollar math"),
]


def test_python_escapes_are_not_latex():
    for src, label in NOT_LATEX:
        m = _LATEX_RE.search(src)
        assert m is None, (
            f"{label}: correct Python flagged as LaTeX (matched {m.group(0)!r} in {src!r})"
        )


def test_real_latex_is_still_caught():
    for src, label in IS_LATEX:
        assert _LATEX_RE.search(src) is not None, f"{label}: LaTeX slipped through ({src!r})"


def test_subscript_boundary_not_word_boundary():
    """`\\b` would fail here: `_` is a word character, `\\sum_` is still LaTeX."""
    assert _LATEX_RE.search(f"{B}sum_{{i}}") is not None


def test_command_prefix_alone_does_not_match():
    """`\\int` is LaTeX; `\\integral` is a longer word that merely starts with it."""
    assert _LATEX_RE.search(f"{B}int_0^1") is not None
    assert _LATEX_RE.search(f'print("{B}integral")') is None


def test_dollar_math_does_not_span_lines():
    two_strings = f'a = "$5"{chr(10)}b = "$7"'
    assert _LATEX_RE.search(two_strings) is None


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  ok   {name}")
            except AssertionError as exc:
                failures += 1
                print(f"  FAIL {name}: {exc}")
    print(f"\n{failures} failure(s).")
    raise SystemExit(1 if failures else 0)
