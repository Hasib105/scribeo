"""serve / request / stop, against a real (stdlib) HTTP server.

1. **A server's lifecycle is the lesson's.** `serve` waits for the ready line
   and finds the URL in it (so port 0 works); `request` reaches it; editing
   code restarts it; `stop` and close() both end it — nothing outlives a run.
2. **Wrong order is refused, not guessed.** No request without a server, no
   second server, no server without a workspace — at run time and in the
   validator.
3. **The terminal shows what a viewer would type.** A request is drawn as the
   equivalent curl command; the port comes from the serve command.

The server is `http.server` from the standard library, so this runs offline.
Run directly: `python tests/test_server.py`.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import code_runner as cr
import script_model as sm
import stacks
import validate_script as vs
from workspace import Workspace

APP = """import json
from http.server import BaseHTTPRequestHandler, HTTPServer

GREETING = "hello"


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/missing":
            self._send(404, {"error": "missing"})
        else:
            self._send(200, {"greeting": GREETING, "path": self.path})

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        self._send(201, {"got": json.loads(self.rfile.read(size))})

    def log_message(self, *args):
        pass


server = HTTPServer(("127.0.0.1", 0), Handler)
print(f"serving on http://127.0.0.1:{server.server_address[1]}", flush=True)
try:
    server.serve_forever()
except KeyboardInterrupt:
    print("bye", flush=True)
"""


def _ws():
    """A workspace whose 'stack' only exempts http from the safety gate."""
    stack = stacks.Stack(name="test-http", language="python", allow=("http",))
    env = stacks.StackEnv(stack=stack, version="", root=Path(tempfile.mkdtemp()))
    return Workspace(snapshot_dir=tempfile.mkdtemp(), stack_env=env)


CFG = cr.RunnerConfig(use_cache=False, serve_timeout_s=15)
SERVE = {"action": "serve", "cmd": "python app.py"}


def test_serve_request_stop_round_trip():
    ws = _ws()
    files = {"app.py": APP}
    try:
        up = cr.run_step(SERVE, files, CFG, workspace=ws)
        assert up.exit_code == 0 and "serving on http://127.0.0.1:" in up.stdout, up
        assert (
            ws.serving
            and ws.server is not None
            and ws.server.base_url.startswith("http://127.0.0.1:")
        )

        got = cr.run_step({"action": "request", "url": "/items?id=1"}, files, CFG, workspace=ws)
        assert got.stdout == '{"greeting": "hello", "path": "/items?id=1"}\n'

        posted = cr.run_step(
            {
                "action": "request",
                "method": "POST",
                "url": "/items",
                "body": {"name": "pen"},
                "status": True,
            },
            files,
            CFG,
            workspace=ws,
        )
        assert posted.stdout == 'HTTP/1.1 201 Created\n{"got": {"name": "pen"}}\n'

        missing = cr.run_step(
            {"action": "request", "url": "/missing", "status": True}, files, CFG, workspace=ws
        )
        assert missing.stdout.startswith("HTTP/1.1 404")  # an HTTP error is output, not a crash

        proc = ws.server.proc
        down = cr.run_step({"action": "stop"}, files, CFG, workspace=ws)
        if os.name != "nt":
            # Ctrl+C reaches the server as KeyboardInterrupt, so it says goodbye.
            # Windows has no equivalent for a plain Python process (CTRL_BREAK
            # terminates it outright), so there the stop is only checked below.
            assert "bye" in down.stdout
        assert not ws.serving and proc is not None and proc.poll() is not None
    finally:
        ws.close()


def test_editing_code_restarts_the_server():
    ws = _ws()
    try:
        cr.run_step(SERVE, {"app.py": APP}, CFG, workspace=ws)
        edited = {"app.py": APP.replace('GREETING = "hello"', 'GREETING = "hi"')}
        got = cr.run_step({"action": "request", "url": "/"}, edited, CFG, workspace=ws)
        assert '"greeting": "hi"' in got.stdout
    finally:
        ws.close()


def test_close_kills_a_server_nobody_stopped():
    ws = _ws()
    cr.run_step(SERVE, {"app.py": APP}, CFG, workspace=ws)
    proc = ws.server.proc if ws.server else None
    ws.close()
    assert proc is not None and proc.poll() is not None


def test_wrong_order_is_refused():
    ws = _ws()
    files = {"app.py": APP}
    try:
        assert (
            cr.run_step({"action": "request", "url": "/"}, files, CFG, workspace=ws).source
            == "refused"
        )
        assert cr.run_step({"action": "stop"}, files, CFG, workspace=ws).source == "refused"
        cr.run_step(SERVE, files, CFG, workspace=ws)
        assert cr.run_step(SERVE, files, CFG, workspace=ws).source == "refused"
    finally:
        ws.close()
    assert cr.run_step(SERVE, files, CFG, workspace=None).source == "refused"


def test_a_server_that_never_gets_ready_is_reported():
    ws = _ws()
    try:
        files = {"app.py": "print('starting but never ready', flush=True)\n"}
        r = cr.run_step(
            SERVE, files, cr.RunnerConfig(use_cache=False, serve_timeout_s=2), workspace=ws
        )
        assert r.exit_code != 0 and not ws.serving
    finally:
        ws.close()


def test_runs_are_not_cached_while_a_server_is_live():
    ws = _ws()
    cache = tempfile.mkdtemp()
    cfg = cr.RunnerConfig(cache_dir=cache, serve_timeout_s=15)
    files = {"app.py": APP, "hello.py": "print('hi')\n"}
    try:
        cr.run_step(SERVE, files, cfg, workspace=ws)
        first = cr.execute(files, "python hello.py", cfg, workspace=ws)
        assert first.source == "executed" and not list(Path(cache).glob("ws-*.json"))
    finally:
        ws.close()


def test_curl_display_and_port_from_the_serve_command():
    assert sm.serve_port("uvicorn main:app --port 8001") == "8001"
    assert sm.serve_port("python manage.py runserver 0.0.0.0:9000") == "9000"
    assert sm.serve_port("python manage.py runserver") == "8000"
    post = {"action": "request", "method": "POST", "url": "/items", "body": {"name": "pen"}}
    assert sm.terminal_command(post, "8001") == (
        "curl -s -X POST -H 'Content-Type: application/json' -d '{\"name\":\"pen\"}' "
        "http://localhost:8001/items"
    )
    assert (
        sm.terminal_command({"action": "request", "url": "/a", "status": True}, "")
        == "curl -s -i http://localhost/a"
    )
    assert sm.terminal_command({"action": "stop"}) == "^C"


def _codes(data):
    return {i.code for i in vs.validate_script(data).issues}


def test_validator_catches_server_steps_out_of_order():
    base = {"title": "t", "files": {"app.py": APP}, "workspace": True}
    assert "E-NO-SERVER" in _codes(
        dict(base, steps=[{"action": "request", "url": "/", "say": "x"}])
    )
    assert "E-SERVER-RUNNING" in _codes(
        dict(
            base,
            steps=[
                {"action": "serve", "cmd": "python app.py", "say": "x"},
                {"action": "serve", "cmd": "python app.py", "say": "x"},
            ],
        )
    )
    no_ws = {
        "title": "t",
        "files": {"app.py": APP},
        "steps": [{"action": "serve", "cmd": "python app.py", "say": "x"}],
    }
    assert "E-SERVE-WORKSPACE" in _codes(no_ws)
    assert "E-REQUEST-URL" in _codes(
        dict(
            base,
            steps=[
                {"action": "serve", "cmd": "python app.py", "say": "x"},
                {"action": "request", "url": "https://example.com/", "say": "x"},
            ],
        )
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


def test_terminal_shows_only_when_needed():
    steps = [
        {"action": "create", "file": "main.py"},
        {"action": "serve", "cmd": "uvicorn main:app --port 8001"},
        {"action": "request", "url": "/"},
        {"action": "open", "file": "main.py"},
        {"action": "type", "file": "main.py"},
        {"action": "run", "cmd": "pytest -q"},
        {"action": "type", "file": "main.py", "terminal": True},
        {"action": "stop"},
    ]
    plan = sm.terminal_plan({"workspace": True, "steps": steps})
    assert plan is not None
    # serve and stop show the terminal: the server's log and ^C are the point.
    assert [shown for shown, _ in plan] == [False, True, True, True, False, True, True, True]
    assert plan[1][1] == "running · localhost:8001" and plan[-1][1] == ""
    # The VS Code layout is "auto" with or without a workspace; the notebook
    # layout and an explicit "show" keep the classic always-on panel.
    plain = sm.terminal_plan({"steps": steps})
    assert plain is not None and [shown for shown, _ in plain] == [shown for shown, _ in plan]
    assert sm.terminal_plan({"ide": "vscode", "steps": steps}) == plain
    assert sm.terminal_plan({"ide": "jupyter", "steps": steps}) is None
    assert sm.terminal_plan({"workspace": True, "terminal": "show", "steps": steps}) is None
