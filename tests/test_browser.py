"""`browser` steps: real screenshots of a real page, drawn as a browser window.

1. **Actions really happen.** Clicks and typing change the page, a screenshot
   follows each, and the page text afterwards is the step's output.
2. **Shots are cached.** The same step on the same code opens no browser the
   second time.
3. **The view moves.** A cursor travels to what was clicked; frames are the
   canvas size.
4. **Bad input is caught early**, by the runner and by the validator.

Needs Playwright and an installed Chromium-family browser; skips without them.
Run directly: `python tests/test_browser.py`.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import browser
import browser_view
import code_runner as cr
import stacks
import validate_script as vs
from canvas import HEIGHT, WIDTH
from workspace import Workspace

PAGE = """<!doctype html><html><body style="font-family:sans-serif">
<h1 id="title">Count: 0</h1>
<button id="add" onclick="n++;document.getElementById('title').textContent='Count: '+n">Add</button>
<input id="name" oninput="hello.textContent='Hi '+this.value">
<p id="hello">Hi</p>
<script>let n = 0</script></body></html>
"""
SERVER = """from http.server import HTTPServer, SimpleHTTPRequestHandler


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


server = HTTPServer(("127.0.0.1", 0), Quiet)
print(f"serving on http://127.0.0.1:{server.server_address[1]}", flush=True)
server.serve_forever()
"""
FILES = {"index.html": PAGE, "serve.py": SERVER}

pytestmark = pytest.mark.skipif(
    not browser.available()[0], reason=browser.available()[1] or "no browser"
)


def _ws():
    stack = stacks.Stack(name="test-web", language="python", allow=("http",))
    env = stacks.StackEnv(stack=stack, version="", root=Path(tempfile.mkdtemp()))
    return Workspace(snapshot_dir=tempfile.mkdtemp(), stack_env=env)


def _cfg(cache=None):
    return cr.RunnerConfig(
        cache_dir=cache or tempfile.mkdtemp(), use_cache=cache is not None, serve_timeout_s=15
    )


def test_clicks_and_typing_change_the_page(monkeypatch):
    monkeypatch.setattr(cr, "BROWSER_CACHE_DIR", Path(tempfile.mkdtemp()))
    ws = _ws()
    try:
        cr.run_step({"action": "serve", "cmd": "python serve.py"}, FILES, _cfg(), workspace=ws)
        step = {
            "action": "browser",
            "url": "/index.html",
            "do": [{"click": "#add"}, {"click": "#add"}, {"type": ["#name", "Ana"]}],
        }
        r = cr.run_step(step, FILES, _cfg(), workspace=ws)
        assert r.exit_code == 0, r.stderr
        assert "Count: 2" in r.stdout and "Hi Ana" in r.stdout
        kinds = [s["action"] for s in r.shots]
        assert kinds[:3] == ["load", "click", "click"] and "type" in kinds
        assert all(Path(s["path"]).is_file() for s in r.shots)
        from PIL import Image

        with Image.open(r.shots[0]["path"]) as im:  # captured at 2x
            assert im.size == (
                browser.VIEWPORT[0] * browser.SCALE,
                browser.VIEWPORT[1] * browser.SCALE,
            )
    finally:
        ws.close()


def test_same_step_is_served_from_cache(monkeypatch):
    monkeypatch.setattr(cr, "BROWSER_CACHE_DIR", Path(tempfile.mkdtemp()))
    cache = tempfile.mkdtemp()
    step = {"action": "browser", "url": "/index.html", "do": [{"click": "#add"}]}
    results = []
    for _ in range(2):
        ws = _ws()
        try:
            cr.run_step(
                {"action": "serve", "cmd": "python serve.py"}, FILES, _cfg(cache), workspace=ws
            )
            results.append(cr.run_step(step, FILES, _cfg(cache), workspace=ws))
            started = ws.browser is not None
        finally:
            ws.close()
    assert results[0].source == "executed" and results[1].source == "cached"
    assert not started  # the second run never launched a browser
    assert results[0].stdout == results[1].stdout


def test_view_moves_a_cursor_to_the_click(monkeypatch):
    monkeypatch.setattr(cr, "BROWSER_CACHE_DIR", Path(tempfile.mkdtemp()))
    ws = _ws()
    try:
        cr.run_step({"action": "serve", "cmd": "python serve.py"}, FILES, _cfg(), workspace=ws)
        r = cr.run_step(
            {"action": "browser", "url": "/index.html", "do": [{"click": "#add"}]},
            FILES,
            _cfg(),
            workspace=ws,
        )
    finally:
        ws.close()
    make_frame = browser_view.build(list(r.shots), "localhost/index.html", 4.0)
    frames = [make_frame(t) for t in np.linspace(0, 3.99, 40)]
    assert frames[0].shape == (HEIGHT, WIDTH, 3)
    # Some frame shows the cursor travelling, and the clip ends on the result.
    distinct = {f.tobytes() for f in frames}
    assert len(distinct) > 3
    assert not np.array_equal(frames[0], frames[-1])


def test_bad_actions_are_refused():
    assert browser.validate_actions([{"click": "#a"}, {"type": ["#b", "x"]}]) is None
    assert browser.validate_actions([{"hover": "#a"}]) is not None
    assert browser.validate_actions([{"type": "#b"}]) is not None
    ws = _ws()
    try:
        r = cr.run_step({"action": "browser", "url": "/"}, FILES, _cfg(), workspace=ws)
        assert r.source == "refused"  # no server yet
    finally:
        ws.close()
    data = {
        "title": "t",
        "files": FILES,
        "workspace": True,
        "steps": [
            {"action": "serve", "cmd": "python serve.py", "say": "x"},
            {"action": "browser", "url": "/", "do": [{"hover": "#a"}], "say": "x"},
        ],
    }
    assert "E-BROWSER-ACTION" in {i.code for i in vs.validate_script(data).issues}


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
