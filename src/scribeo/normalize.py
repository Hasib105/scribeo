"""Make two runs of the same command comparable.

Real output carries things that change on every run and every machine: how
long a test suite took, where an object landed in memory, which port a server
picked, today's date, the toolchain's version banner. A script's written
`output` is captured once, on the author's machine; the validator re-runs it
later, maybe somewhere else. Comparing them byte-for-byte would fail on noise
that says nothing about whether the lesson is right.

`for_compare` rewrites that noise to placeholders on *both* sides before they
are compared. It is never applied to what the viewer sees — the video always
shows the real output — so a rule can be generous without hiding anything on
screen. Rules only rewrite tokens whose exact value is incidental; a count, a
result, or an error message is left alone.
"""

from __future__ import annotations

import re
from functools import lru_cache

#: ANSI escape sequences: colours (SGR), cursor moves, erase-line.
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")

_RULES: tuple[tuple[re.Pattern, str], ...] = (
    # Durations with a fractional part (`in 0.03s`, `0.002s`, `1.2 sec`), and
    # milliseconds (`ready in 312 ms`). Whole seconds stay: `sleep(2)` -> `2s`
    # is usually the point of the lesson.
    (re.compile(r"\b\d+\.\d+\s?(?:ms|s|sec|secs|seconds)\b"), "<TIME>"),
    (re.compile(r"\b\d+\s?ms\b"), "<TIME>"),
    # Unit-less timing fields (`duration_ms 47.96` from node --test).
    (re.compile(r"\b(duration_ms|time_ms|elapsed_ms)\s+\d+(?:\.\d+)?"), r"\1 <TIME>"),
    # Memory addresses in reprs: `<Foo object at 0x7f3a2c1b9d50>`.
    (re.compile(r"\b0x[0-9a-fA-F]{6,}\b"), "0x<ADDR>"),
    # A local server's port.
    (re.compile(r"\b(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):\d{2,5}\b"), r"\1:<PORT>"),
    # ISO timestamps, with or without time zone.
    (
        re.compile(
            r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
        ),
        "<DATETIME>",
    ),
    # Tokens and ids minted per run: JWTs (any auth framework), UUIDs.
    (re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+"), "<JWT>"),
    (
        re.compile(
            r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
        ),
        "<UUID>",
    ),
    # A server's process id: uvicorn `process [4123]`, `pid 4123`, `PID: 4123`.
    (re.compile(r"\b(process|pid|PID)(\s*[:=]?\s*\[?)\d+"), r"\1\2<PID>"),
    # A wall-clock time in a log line or banner (`12:04:31`, `12:04:31.218`),
    # and Django-style `November 17, 2026 - ` before it.
    (re.compile(r"\b[A-Z][a-z]+ \d{1,2}, \d{4} - (?=\d)"), "<DATE> - "),
    (re.compile(r"\b\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?\b"), "<CLOCK>"),
    # pytest's header: interpreter, pytest and plugin versions differ per machine.
    (re.compile(r"^platform \S+ -- Python .*$", re.MULTILINE), "platform <PLATFORM>"),
    (re.compile(r"^(rootdir|configfile|plugins|cachedir): .*$", re.MULTILINE), r"\1: <...>"),
)


@lru_cache(maxsize=256)
def _compiled(rule: str) -> re.Pattern:
    return re.compile(rule, re.MULTILINE)


def strip_ansi(text: str) -> str:
    return ANSI.sub("", text or "")


def for_compare(text: str, extra: tuple[str, ...] = ()) -> str:
    """`text` with run-to-run noise replaced, ANSI removed, trailing spaces
    and surrounding blank lines dropped. `extra` are a stack's own rules
    (regexes whose matches become `<...>`)."""
    text = strip_ansi(text).replace("\r\n", "\n")
    # A progress bar redraws itself with `\r`; only its final state is output.
    text = "\n".join(line.rsplit("\r", 1)[-1] for line in text.split("\n"))
    for pattern, repl in _RULES:
        text = pattern.sub(repl, text)
    for rule in extra:
        text = _compiled(rule).sub("<...>", text)
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")
