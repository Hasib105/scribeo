"""`normalize.for_compare` hides run-to-run noise and nothing else.

The validator compares a script's written output with a fresh run through
this function, so a rule that is too greedy would let a wrong transcript pass.
Each rule is checked both ways: the noise it must hide, and the real content
it must leave alone. Run directly: `python tests/test_normalize.py`.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from normalize import for_compare, strip_ansi


def same(a, b):
    return for_compare(a) == for_compare(b)


def test_hides_timings():
    assert same("2 passed in 0.03s", "2 passed in 1.71s")
    assert same("ok  pkg  0.002s", "ok  pkg  0.410s")
    assert same("ready in 312 ms", "ready in 98 ms")
    assert same("duration_ms 47.96", "duration_ms 3.1")


def test_keeps_whole_seconds_and_counts():
    assert not same("slept 2s", "slept 3s")
    assert not same("2 passed in 0.03s", "3 passed in 0.03s")
    assert not same("1 failed", "1 passed")


def test_hides_addresses_ports_and_dates():
    assert same("<Foo object at 0x7f3a2c1b9d50>", "<Foo object at 0x7f00aa001122>")
    assert same("http://127.0.0.1:8000/", "http://127.0.0.1:51234/")
    assert same("at 2026-10-11 05:12:33", "at 2025-01-02T10:00:00Z")
    assert not same("0x10", "0x20")  # short hex is data, not an address


def test_hides_pytest_header_versions():
    a = "platform linux -- Python 3.13.1, pytest-8.3.4, pluggy-1.5.0\nrootdir: \n1 passed"
    b = "platform win32 -- Python 3.12.0, pytest-8.0.0, pluggy-1.4.0\nrootdir: C:\\x\n1 passed"
    assert same(a, b)


def test_ansi_progress_bars_and_whitespace():
    assert strip_ansi("\x1b[32mPASSED\x1b[0m") == "PASSED"
    assert same("\x1b[1m1 passed\x1b[0m", "1 passed")
    assert same("50%\r100%\ndone", "100%\ndone")
    assert same("a  \nb\n\n", "a\nb")


def test_idempotent():
    text = "1 passed in 0.03s at 0x7f3a2c1b9d50 on localhost:8000"
    assert for_compare(for_compare(text)) == for_compare(text)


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


def test_framework_noise_is_hidden():
    assert same(
        "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOjF9.aa_1",
        "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOjJ9.bb-2",
    )
    assert same(
        "id 3f2b1c9e-1a2b-4c3d-8e9f-0123456789ab", "id 00000000-1111-2222-3333-444444444444"
    )
    assert same("Started server process [41234]", "Started server process [7]")
    assert same("November 17, 2026 - 12:04:31", "May 2, 2027 - 09:00:00")
    assert same("12:04:31.218 GET / 200", "08:00:01.002 GET / 200")
    assert not same("GET / 200", "GET / 404")
    assert not same("total 42", "total 43")
