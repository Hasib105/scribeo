import json
import os
import sys

from groq import Groq
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()  # reads GROQ_API_KEY from a local .env (gitignored, never committed)


class Step(BaseModel):
    say: str
    action: str = "type"  # type | open | create | run
    file: str = ""
    add: str = ""
    cmd: str = ""
    output: str = ""


class Script(BaseModel):
    title: str
    files: dict[str, str] = Field(default_factory=dict)
    active_file: str = "main.py"
    steps: list[Step]


topic = " ".join(sys.argv[1:]) or "Python basics: hello world, variable, print"

prompt = f"""Write a coding tutorial as micro-steps for topic: {topic}

Return ONLY a JSON object with this exact shape:
{{
  "title": "string",
  "files": {{"main.py": ""}},
  "active_file": "main.py",
  "steps": [
    {{
      "action": "type",
      "file": "main.py",
      "say": "English explanation of the code below",
      "add": "one or two lines of code\\n",
      "cmd": "",
      "output": ""
    }}
  ]
}}

Actions:
- "type": type `add` into `file` (1-2 short lines of VALID code, MUST end with \\n).
- "open": switch focus to an existing `file` (add/cmd/output empty).
- "create": create a new empty `file` and focus it; optionally type `add` right after.
- "run": show terminal: type `cmd`, then reveal `output` (scripted stdout/stderr, not live).

Rules:
- `say` = natural English, ~5-12 seconds spoken. No markdown.
- Start with `files` containing every file you will use (empty strings OK).
- Use multiple files when the topic is a small project (e.g. app + helper + config).
- For single-concept topics, one file is fine.
- Code accumulates per file across `type`/`create` steps (don't repeat earlier lines).
- Include at least one "run" step near the end when the code produces visible output.
- Last step may be a closing `say` with action "type" and empty add.
- Pick sensible `title`, file names, and `active_file`."""

client = Groq(api_key=os.environ["GROQ_API_KEY"])
resp = client.chat.completions.create(
    model="llama-3.3-70b-versatile",
    temperature=0.4,
    response_format={"type": "json_object"},
    messages=[
        {"role": "system", "content": "You output only valid JSON. No markdown, no prose."},
        {"role": "user", "content": prompt},
    ],
)

data = json.loads(resp.choices[0].message.content)

# Normalize legacy single-file scripts if the model slips
if "files" not in data or not data["files"]:
    file_name = data.get("file") or data.get("active_file") or "main.py"
    data["files"] = {file_name: data.get("initial_code", "")}
    data["active_file"] = file_name

if "active_file" not in data or data["active_file"] not in data["files"]:
    data["active_file"] = next(iter(data["files"]))

for s in data.get("steps", []):
    s.setdefault("action", "type")
    s.setdefault("file", "")
    s.setdefault("add", "")
    s.setdefault("cmd", "")
    s.setdefault("output", "")
    if s["action"] in ("type", "create") and s["add"] and not s["add"].endswith("\n"):
        s["add"] += "\n"
    if s["action"] in ("type", "open", "create") and not s["file"]:
        s["file"] = data["active_file"]

Script(**data)  # validate shape; raises if the model returned something wrong

data["voice"] = "en-US-AndrewNeural"

with open("script_sync.json", "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

print(
    f"script_sync.json created: {data['title']} "
    f"({len(data['steps'])} steps, {len(data['files'])} files)"
)
