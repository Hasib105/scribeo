"""A dev server running in the background of a workspace.

`serve` starts one (`uvicorn main:app`, `python manage.py runserver`,
`node server.js`), waits until it says it is up, and keeps it running while
later `request` steps talk to it; `stop` ends it, and closing the workspace
ends it no matter what. One server at a time — a lesson's terminal has one.

"Up" is decided from the server's own output: the stack's `ready` regex, a
step's own `ready`, or — what nearly every dev server prints — its local URL.
That URL is also where requests go, so a lesson never has to guess the port.
No sockets are probed and nothing listens beyond what the lesson starts.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
import time
import weakref
from pathlib import Path

#: What nearly every dev server prints once it accepts connections.
DEFAULT_READY = r"(https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\])(?::\d+)?)"


class Server:
    def __init__(self, argv: list[str], cwd: Path, env: dict, ready: str = ""):
        self.argv, self.cwd, self.env = argv, cwd, env
        self.ready_re = re.compile(ready or DEFAULT_READY)
        self.base_url = ""
        self._lines: list[str] = []
        self._taken = 0
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self.proc: subprocess.Popen | None = None

    # -- lifecycle ----------------------------------------------------------------

    def start(self) -> None:
        """Start (or, after stop(), restart) the server process."""
        self._ready.clear()
        self.base_url = ""
        self.proc = subprocess.Popen(
            self.argv,
            cwd=self.cwd,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            start_new_session=os.name != "nt",
        )
        threading.Thread(target=self._pump, daemon=True).start()
        # A server must never outlive the render that started it.
        weakref.finalize(self, _kill_quietly, self.proc)

    def _pump(self) -> None:
        proc = self.proc
        assert proc is not None and proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\n")
            with self._lock:
                self._lines.append(line)
            # A restart's old pump may still be draining: only the current
            # process can declare the server ready.
            if proc is self.proc and not self._ready.is_set():
                m = self.ready_re.search(line)
                if m:
                    url = m.group(1) if m.groups() else m.group(0)
                    self.base_url = _local(url)
                    self._ready.set()

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def wait_ready(self, timeout: float) -> bool:
        """True once the ready line was seen; False if the process died or
        the timeout passed first."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._ready.wait(0.05):
                return True
            if not self.alive:
                time.sleep(0.1)  # let the pump drain the last lines
                return self._ready.is_set()
        return False

    def take_output(self, settle: float = 0.4) -> str:
        """Everything printed since the last call, after `settle` seconds of
        quiet (servers print a line or two right after the ready one)."""
        last = -1
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            with self._lock:
                n = len(self._lines)
            if n == last:
                break
            last = n
            time.sleep(settle)
        with self._lock:
            out = self._lines[self._taken :]
            self._taken = len(self._lines)
        return "\n".join(out) + ("\n" if out else "")

    def stop(self, grace: float = 3.0) -> str:
        """Interrupt (Ctrl+C, so the server prints its own shutdown), kill if
        it lingers, and return what it printed since the last take."""
        if self.proc is None:
            return ""
        if self.alive:
            try:
                if os.name == "nt":
                    self.proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
                else:
                    os.killpg(self.proc.pid, signal.SIGINT)
                self.proc.wait(grace)
            except (OSError, subprocess.TimeoutExpired):
                _kill(self.proc)
        time.sleep(0.1)
        return self.take_output(settle=0.1)


def _local(url: str) -> str:
    """A URL the client can reach: 0.0.0.0 / [::] mean "every interface"."""
    url = url.rstrip("/.,)")
    return url.replace("0.0.0.0", "127.0.0.1").replace("[::]", "127.0.0.1")


def _kill_quietly(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        _kill(proc)


def _kill(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False
            )
        else:
            os.killpg(proc.pid, 9)
    except (OSError, ProcessLookupError):
        proc.kill()
