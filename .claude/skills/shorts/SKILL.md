---
name: shorts
description: Author 9:16 Python Shorts scripts for scribeo using a real-world problem -> solution -> concept structure, British English narration, Kokoro EM_Punk voice, and code shown only inside the IDE editor.
metadata:
  internal: true
---

# Python Shorts Skill

Create Python Shorts using a **real-world problem → solution → concept** approach.

## Content Rules

- Use **British English** spelling and phrasing.
- Voice: **Kokoro EM_Punk** (`kokoro:am_puck`).
- Video format: **9:16 vertical**.
- Show code only inside the **IDE editor** — no slides of code, no plain text.
- Keep examples practical and production-oriented.
- Never start by simply defining the Python topic.

## Structure

1. **Hook**
   - Start with a realistic developer problem.

2. **Problem**
   - Show the common/naive approach.
   - Explain why it can cause trouble.

3. **Solution**
   - Introduce the Python feature that solves the problem.

4. **Code**
   - Show the improved solution inside the Jupyter IDE.

5. **Why it works**
   - Explain exactly how the feature solves the original problem.

6. **Real-world use**
   - Mention 1–3 practical situations where developers would use it.

7. **Takeaway**
   - End with one short memorable point.

## Flow

REAL-WORLD PROBLEM  
→ PROBLEM CODE  
→ WHY IT FAILS  
→ PYTHON SOLUTION  
→ BETTER CODE  
→ HOW IT SOLVES THE PROBLEM  
→ REAL-WORLD USE  
→ TAKEAWAY

## Visual Rules

- **9:16 vertical video**
- Clean, modern developer aesthetic
- Code lives in the default `vscode` IDE layout. On a vertical canvas the
  engine drops the EXPLORER file tree by itself, so a short is tabs +
  breadcrumb + editor + terminal, full width — **do not** author a folder
  structure to show off, and do not set `"ide"`.
- The terminal appears only while a `run` step shows its output (full-height
  code otherwise); when it is up, the editor takes 60% of the pane area and the
  terminal 40%, so a `run`
  step's output is a first-class shot. Keep `output` short enough to read
  on a phone.
- Code must be readable on a mobile screen
- Keep code examples short
- Use visual emphasis only when it helps explain the concept

## Voice Rules

Use **Kokoro EM_Punk** (`kokoro:am_puck`) for narration.

Narration should sound:
- Natural
- Clear
- Concise
- Developer-focused
- British English

Avoid unnecessary filler, long introductions, and generic phrases.

## Golden Rule

**Never teach the topic first.**

Make the viewer experience the problem first, then reveal the Python feature as the solution.

The viewer should think:

> "I've actually faced this problem."

Then:

> "Oh, that's why this Python feature is useful."

## JSON Script Format

```json
{
  "title": "Short Title Here",
  "files": {
    "broken.py": "",
    "fixed.py": ""
  },
  "active_file": "broken.py",
  "voice": "kokoro:am_puck",
  "steps": [
    {
      "action": "create",
      "file": "broken.py",
      "add": "# naive/problematic code",
      "say": "Hook — describe the realistic situation.",
      "cmd": "",
      "output": ""
    },
    {
      "action": "run",
      "file": "broken.py",
      "cmd": "python broken.py",
      "output": "expected output",
      "say": "Explain what went wrong or why this is fragile.",
      "add": ""
    },
    {
      "action": "create",
      "file": "fixed.py",
      "add": "# clean solution code",
      "say": "Introduce the Python feature that solves this.",
      "cmd": "",
      "output": ""
    },
    {
      "action": "run",
      "file": "fixed.py",
      "cmd": "python fixed.py",
      "output": "expected output",
      "say": "Explain why this works and real-world use cases.",
      "add": ""
    }
  ]
}
```

## Step Actions

| Action | Purpose |
|--------|---------|
| `create` | Write a new file or overwrite with code |
| `type` | Append code to existing file |
| `run` | Execute and show output |

## Rendering

Shorts live in the `python-shorts` project — author into
`projects/python-shorts/scripts/XX_topic.json`, never into a new top-level
folder. `scribeo render` derives the video and assets paths from the script path.

```powershell
$env:SYNC_VIDEO_RATIO = '9:16'
uv run scribeo render python-shorts/XX_topic
```

See the "Where files go" section of the `scribeo` skill (skills/scribeo/SKILL.md) for the full
layout.

## Example: Python Enum

**Hook:** "You are building an online shop. Order status is a string."

**Problem:** Developer mistypes `"Shiped"` — no error, silent wrong behaviour.

**Solution:** `Enum` with fixed members.

**Code:**
```python
from enum import Enum

class Status(Enum):
    PENDING = "pending"
    SHIPPED = "shipped"
    DELIVERED = "delivered"

order = Status.SHIPPED
print(order.value)
```

**Why it works:** Fixed values, no typos, autocomplete support.

**Real-world use:** Order status, user roles, payment states, permissions.

**Takeaway:** No silent bugs.
