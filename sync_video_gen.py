import asyncio
import json
import os
import textwrap
from functools import lru_cache

import edge_tts
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from moviepy import (
    VideoClip,
    AudioFileClip,
    concatenate_videoclips,
    concatenate_audioclips,
)


WIDTH, HEIGHT = 1280, 720
FPS = 15
DEFAULT_VOICE = "en-US-AndrewNeural"

SIDEBAR_W = 220
HEADER_H = 48
TAB_H = 36
TERMINAL_H = 180
EDITOR_TOP = HEADER_H + TAB_H
EDITOR_BOTTOM = HEIGHT - TERMINAL_H


def load_font(size):
    candidates = [
        "C:/Windows/Fonts/consola.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def wrap_code(code, width=72):
    code = code.expandtabs(4)
    lines = []
    for raw_line in code.splitlines():
        if raw_line.strip() == "":
            lines.append("")
            continue
        wrapped = textwrap.wrap(raw_line, width=width, drop_whitespace=False)
        lines.extend(wrapped if wrapped else [""])
    return lines


def normalize_script(data):
    """Accept new multi-file scripts and legacy single-file scripts."""
    if "files" not in data or not data["files"]:
        file_name = data.get("file") or data.get("active_file") or "main.py"
        data["files"] = {file_name: data.get("initial_code", "")}
        data["active_file"] = file_name
    if data.get("active_file") not in data["files"]:
        data["active_file"] = next(iter(data["files"]))
    for step in data.get("steps", []):
        step.setdefault("action", "type")
        step.setdefault("file", "")
        step.setdefault("add", "")
        step.setdefault("cmd", "")
        step.setdefault("output", "")
        if step["action"] in ("type", "create") and step["add"] and not step["add"].endswith("\n"):
            step["add"] += "\n"
        if step["action"] in ("type", "open", "create") and not step["file"]:
            step["file"] = data["active_file"]
    return data


def render_ide_image(title, files, active_file, terminal_lines, cursor=""):
    bg = (17, 17, 26)
    panel = (30, 30, 46)
    sidebar = (24, 24, 38)
    text_color = (217, 224, 238)
    muted = (108, 112, 134)
    accent = (137, 180, 250)
    green = (166, 218, 149)
    term_bg = (12, 12, 20)
    active_row = (40, 48, 72)

    img = Image.new("RGB", (WIDTH, HEIGHT), bg)
    draw = ImageDraw.Draw(img)

    title_font = load_font(22)
    code_font = load_font(20)
    small_font = load_font(16)

    # Header
    draw.rectangle([(0, 0), (WIDTH, HEADER_H)], fill=panel)
    draw.text((16, 12), "● ● ●", fill=accent, font=title_font)
    draw.text((90, 12), title, fill=muted, font=title_font)

    # Sidebar / file tree
    draw.rectangle([(0, HEADER_H), (SIDEBAR_W, HEIGHT)], fill=sidebar)
    draw.text((16, HEADER_H + 14), "EXPLORER", fill=muted, font=small_font)
    y = HEADER_H + 44
    for name in files:
        if name == active_file:
            draw.rectangle([(8, y - 4), (SIDEBAR_W - 8, y + 24)], fill=active_row)
            color = accent
        else:
            color = text_color
        draw.text((20, y), name, fill=color, font=small_font)
        y += 30

    # Tab bar
    draw.rectangle([(SIDEBAR_W, HEADER_H), (WIDTH, EDITOR_TOP)], fill=panel)
    draw.rectangle(
        [(SIDEBAR_W + 8, HEADER_H + 4), (SIDEBAR_W + 8 + max(120, len(active_file) * 11), EDITOR_TOP - 2)],
        fill=active_row,
    )
    draw.text((SIDEBAR_W + 20, HEADER_H + 8), active_file, fill=text_color, font=small_font)

    # Editor body
    code = files.get(active_file, "") + cursor
    wrapped = wrap_code(code) or [""]
    max_lines = max(1, (EDITOR_BOTTOM - EDITOR_TOP - 20) // 28)
    visible = wrapped[-max_lines:]
    start_no = max(1, len(wrapped) - len(visible) + 1)

    y = EDITOR_TOP + 12
    for i, line in enumerate(visible):
        draw.text((SIDEBAR_W + 16, y), f"{start_no + i:02d}", fill=muted, font=code_font)
        draw.text((SIDEBAR_W + 60, y), line if line else " ", fill=text_color, font=code_font)
        y += 28

    # Terminal
    draw.rectangle([(SIDEBAR_W, EDITOR_BOTTOM), (WIDTH, HEIGHT)], fill=term_bg)
    draw.rectangle([(SIDEBAR_W, EDITOR_BOTTOM), (WIDTH, EDITOR_BOTTOM + 28)], fill=panel)
    draw.text((SIDEBAR_W + 16, EDITOR_BOTTOM + 5), "TERMINAL", fill=muted, font=small_font)

    term_y = EDITOR_BOTTOM + 36
    for line in terminal_lines[-5:]:
        color = green if line.startswith("$") else text_color
        draw.text((SIDEBAR_W + 16, term_y), line, fill=color, font=code_font)
        term_y += 26

    return img


@lru_cache(maxsize=512)
def render_ide_cached(title, files_key, active_file, terminal_key, cursor):
    files = dict(json.loads(files_key))
    terminal_lines = json.loads(terminal_key)
    return np.array(render_ide_image(title, files, active_file, terminal_lines, cursor))


def frame_from_state(title, files, active_file, terminal_lines, cursor=""):
    files_key = json.dumps(files, sort_keys=True, ensure_ascii=False)
    terminal_key = json.dumps(terminal_lines, ensure_ascii=False)
    return render_ide_cached(title, files_key, active_file, terminal_key, cursor)


async def generate_voice(text, voice, out_path):
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(out_path)


def make_type_clip(title, files, active_file, terminal_lines, add_code, audio_clip):
    duration = audio_clip.duration or 0.5
    base = files[active_file]
    new_len = len(add_code)

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        if new_len == 0:
            chars = 0
        elif progress < 0.92:
            chars = int((progress / 0.92) * new_len)
        else:
            chars = new_len

        partial = add_code[:chars]
        cursor = "_" if int(t * 2) % 2 == 0 and chars < new_len else ""
        snap = dict(files)
        snap[active_file] = base + partial
        return frame_from_state(title, snap, active_file, terminal_lines, cursor)

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_hold_clip(title, files, active_file, terminal_lines, audio_clip):
    duration = audio_clip.duration or 0.5
    frame = frame_from_state(title, files, active_file, terminal_lines)

    def make_frame(_t):
        return frame

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_run_clip(title, files, active_file, terminal_before, cmd, output, audio_clip):
    """Animate `$ cmd` typing, then reveal output lines."""
    duration = audio_clip.duration or 0.5
    cmd_text = f"$ {cmd}" if cmd else "$"
    out_lines = [ln for ln in (output or "").splitlines() if ln is not None]
    # Keep empty output as a blank line so the terminal still "updates"
    if output == "" and cmd:
        out_lines = []

    type_end = 0.45  # first 45% types the command
    reveal_end = 0.85  # next portion reveals output

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        lines = list(terminal_before)

        if progress < type_end:
            frac = progress / type_end
            chars = int(frac * len(cmd_text))
            partial = cmd_text[:chars]
            if int(t * 2) % 2 == 0 and chars < len(cmd_text):
                partial += "_"
            lines = lines + [partial]
        else:
            lines = lines + [cmd_text]
            if out_lines and progress < reveal_end:
                frac = (progress - type_end) / (reveal_end - type_end)
                n = max(1, int(frac * len(out_lines)))
                lines = lines + out_lines[:n]
            elif out_lines:
                lines = lines + out_lines

        return frame_from_state(title, files, active_file, lines)

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def main():
    os.makedirs("assets", exist_ok=True)

    with open("script_sync.json", "r", encoding="utf-8") as f:
        data = normalize_script(json.load(f))

    title = data.get("title", "AI Tutorial")
    files = dict(data["files"])
    active_file = data["active_file"]
    terminal_lines = []
    voice = data.get("voice", DEFAULT_VOICE)
    steps = data.get("steps", [])
    if not steps:
        raise SystemExit("script_sync.json has no steps.")

    video_clips = []
    audio_clips = []

    for i, step in enumerate(steps):
        print(f"Processing step {i + 1}/{len(steps)} [{step.get('action', 'type')}]")
        audio_path = f"assets/step_{i:03d}.mp3"
        say = step.get("say", "").strip() or " "
        action = step.get("action", "type")
        target = step.get("file") or active_file
        add_code = step.get("add", "")
        cmd = step.get("cmd", "").strip()
        output = step.get("output", "")

        asyncio.run(generate_voice(say, voice, audio_path))
        audio = AudioFileClip(audio_path)
        audio_clips.append(audio)

        if action == "open":
            if target not in files:
                files[target] = ""
            active_file = target
            video_clips.append(make_hold_clip(title, files, active_file, terminal_lines, audio))

        elif action == "create":
            if target not in files:
                files[target] = ""
            active_file = target
            if add_code:
                video_clips.append(
                    make_type_clip(title, files, active_file, terminal_lines, add_code, audio)
                )
                files[active_file] += add_code
            else:
                video_clips.append(make_hold_clip(title, files, active_file, terminal_lines, audio))

        elif action == "run":
            video_clips.append(
                make_run_clip(title, files, active_file, terminal_lines, cmd, output, audio)
            )
            if cmd:
                terminal_lines.append(f"$ {cmd}")
            for line in (output or "").splitlines():
                terminal_lines.append(line)
            # Keep terminal from growing forever on screen
            terminal_lines[:] = terminal_lines[-8:]

        else:  # type (default)
            if target not in files:
                files[target] = ""
            active_file = target
            video_clips.append(
                make_type_clip(title, files, active_file, terminal_lines, add_code, audio)
            )
            files[active_file] += add_code

    final_video = concatenate_videoclips(video_clips, method="compose")
    final_video = final_video.with_audio(concatenate_audioclips(audio_clips))
    final_video.write_videofile(
        "output_sync.mp4",
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        temp_audiofile="temp-audio.m4a",
        remove_temp=True,
    )
    print("Done! output_sync.mp4 created.")


if __name__ == "__main__":
    main()
