"""Screenshots of a lesson's running frontend, for `browser` steps.

A `browser` step opens a page on the workspace's dev server, does what the
step says (click, type, press a key, wait for text) and takes a screenshot
after each action. The renderer turns those stills into the video: a browser
window, a cursor that travels to what was clicked, typing that appears letter
by letter. Nothing is screen-recorded, so quality is a lossless 2x capture and
the browser is only alive for the seconds it takes.

## Light on a small PC

* Uses a Chrome / Chromium / Edge that is already installed (see
  `find_executable`); Playwright is only the driver, no browser download.
* One headless browser per workspace, started at the first `browser` step and
  closed with the workspace, so it never overlaps the video encode.
* Low-memory flags, one page, a fixed 1280x720 viewport.
* The renderer caches every step's shots by everything that could change them,
  so a re-render opens no browser at all.

Needs the optional extra: `uv sync --extra browser`.
"""

from __future__ import annotations

import glob
import math
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

VIEWPORT = (1280, 720)
SCALE = 2  # device pixels per CSS pixel: text stays crisp after scaling
#: at most this many screenshots for one `type` action
TYPE_FRAMES = 8
#: an `"animate": true` step captures this many extra frames after an action
ANIMATE_FRAMES = 5
ANIMATE_INTERVAL_MS = 100

_LAUNCH_ARGS = [
    "--disable-gpu",
    "--disable-dev-shm-usage",
    "--no-first-run",
    "--disable-extensions",
    "--mute-audio",
]
_NAMES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "microsoft-edge",
    "microsoft-edge-stable",
    "msedge",
    "chrome",
)
_GLOBS = (
    "~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome",
    "~/.cache/ms-playwright/chromium_headless_shell-*/chrome-linux*/headless_shell",
    "~/.playwriter/browsers/*/chrome-linux64/chrome",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "~/AppData/Local/ms-playwright/chromium-*/chrome-win/chrome.exe",
)
_ACTIONS = ("click", "type", "press", "wait")


class BrowserError(RuntimeError):
    pass


@dataclass(frozen=True)
class Shot:
    path: str
    #: "load" | "click" | "type" | "press" | "wait" | "frame"
    action: str
    #: where the action happened, in CSS pixels of the viewport
    cursor: tuple[float, float] | None = None


def find_executable() -> str | None:
    """An installed Chromium-family browser: $SYNC_VIDEO_BROWSER, then PATH,
    then the usual install locations on Linux, macOS and Windows."""
    explicit = os.environ.get("SYNC_VIDEO_BROWSER")
    if explicit and os.path.isfile(explicit):
        return explicit
    for name in _NAMES:
        found = shutil.which(name)
        if found:
            return found
    for pattern in _GLOBS:
        hits = sorted(glob.glob(os.path.expanduser(pattern)), reverse=True)  # newest version first
        if hits:
            return hits[0]
    return None


def available() -> tuple[bool, str]:
    """(usable, reason when not)."""
    try:
        import playwright  # noqa: F401  # pyright: ignore[reportMissingImports]
    except ImportError:
        return False, "the browser extra is not installed (uv sync --extra browser)"
    if find_executable() is None:
        return False, "no Chrome, Chromium or Edge found (or set SYNC_VIDEO_BROWSER)"
    return True, ""


def validate_actions(actions) -> str | None:
    """Why a step's `do` list is malformed, or None."""
    if actions is None:
        return None
    if not isinstance(actions, list):
        return '"do" must be a list of actions'
    for n, act in enumerate(actions):
        if not isinstance(act, dict) or len(act) != 1 or next(iter(act)) not in _ACTIONS:
            return (
                f'action {n} must be one of {{"click": sel}}, {{"type": [sel, text]}}, '
                f'{{"press": key}}, {{"wait": sel}}'
            )
        kind, value = next(iter(act.items()))
        if kind == "type" and not (
            isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) for v in value)
        ):
            return f'action {n}: "type" takes [selector, text]'
        if kind != "type" and not isinstance(value, str):
            return f'action {n}: "{kind}" takes a string'
    return None


class Browser:
    """One headless browser, started on first use."""

    def __init__(self):
        self._pw = None
        self._browser = None
        self._page = None

    def _ensure(self):
        if self._page is not None:
            return self._page
        from playwright.sync_api import sync_playwright  # pyright: ignore[reportMissingImports]

        exe = find_executable()
        if exe is None:
            raise BrowserError("no Chrome, Chromium or Edge found")
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            executable_path=exe, headless=True, args=_LAUNCH_ARGS
        )
        self._page = self._browser.new_page(
            viewport={"width": VIEWPORT[0], "height": VIEWPORT[1]},
            device_scale_factor=SCALE,
            color_scheme="light",
        )
        return self._page

    def close(self) -> None:
        try:
            if self._browser is not None:
                self._browser.close()
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self._pw = self._browser = self._page = None

    def shoot(
        self, url: str, actions: list | None, out_dir: Path, *, animate: bool = False
    ) -> tuple[list[Shot], str]:
        """Load `url`, run `actions`, screenshot after each. Returns the shots
        and the page's visible text at the end."""
        page = self._ensure()
        out_dir.mkdir(parents=True, exist_ok=True)
        shots: list[Shot] = []

        def snap(action: str, cursor=None) -> None:
            path = out_dir / f"shot_{len(shots):03d}.png"
            # A still shows a settled UI; an animate step wants the motion.
            page.screenshot(
                path=str(path), animations="allow" if animate else "disabled", caret="initial"
            )
            shots.append(Shot(str(path), action, cursor))

        def settle() -> None:
            try:
                page.wait_for_load_state("networkidle", timeout=3000)
            except Exception:
                pass
            page.wait_for_timeout(120)

        def center(selector: str):
            loc = page.locator(selector).first
            loc.wait_for(timeout=5000)
            box = loc.bounding_box()
            if box is None:
                raise BrowserError(f"{selector!r} is not visible")
            return loc, (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

        try:
            page.goto(url, wait_until="networkidle", timeout=20000)
            settle()
            snap("load")
            for act in actions or []:
                kind, value = next(iter(act.items()))
                if kind == "click":
                    loc, at = center(value)
                    loc.click()
                    settle()
                    snap("click", at)
                elif kind == "type":
                    selector, text = value
                    loc, at = center(selector)
                    loc.click()
                    step = max(1, math.ceil(len(text) / TYPE_FRAMES))
                    for i in range(0, len(text), step):
                        loc.press_sequentially(text[i : i + step])
                        snap("type", at)
                    settle()
                elif kind == "press":
                    page.keyboard.press(value)
                    settle()
                    snap("press", shots[-1].cursor if shots else None)
                else:  # wait
                    page.locator(value).first.wait_for(timeout=5000)
                    snap("wait", shots[-1].cursor if shots else None)
                if animate and kind in ("click", "press"):
                    for _ in range(ANIMATE_FRAMES):
                        page.wait_for_timeout(ANIMATE_INTERVAL_MS)
                        snap("frame", shots[-1].cursor)
            text = page.inner_text("body")
        except BrowserError:
            raise
        except Exception as exc:  # Playwright's timeouts and selector errors
            raise BrowserError(str(exc).splitlines()[0]) from exc
        return shots, text
