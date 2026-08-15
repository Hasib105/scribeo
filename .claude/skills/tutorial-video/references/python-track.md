# Track A worked example — Python tutorial with explanation

This project's own `script_sync.json` (lambda functions) is a real,
currently-shipping example. Validating it (`validate_script.py
script_sync.json`) is clean of errors but shows exactly the kind of
warning to watch for:

```
[WARNING] step 2 say — W-SAY-CODE-MISMATCH
  this step introduces ['add_one'] but narration doesn't mention any of them.
```

**Before** (step 2 as originally written):

```json
{
  "action": "type",
  "say": "Lambda keyword starts the function. X is the input. Colon separates input from output. X plus one is returned. Add underscore one stores it.",
  "file": "01_basic.py",
  "add": "add_one = lambda x: x + 1\nprint(add_one(5))\n"
}
```

The narration describes the *syntax* of a lambda in general, and only
obliquely says "add underscore one" near the end — a listener has to work to
connect that to the `add_one` on screen. The validator's heuristic checks
whether the identifier appears in an underscore-split or camelCase-split
form anywhere in `say`; "add underscore one" narrowly avoids being a false
positive here only because it happens to spell out the underscore.

**Better** — name the identifier plainly and early:

```json
{
  "action": "type",
  "say": "We define add_one: it takes x and returns x plus one. Then we call add_one with 5.",
  "file": "01_basic.py",
  "add": "add_one = lambda x: x + 1\nprint(add_one(5))\n"
}
```

## Full six-beat pattern (one concept)

```json
[
  {"action": "slide", "say": "What is a lambda function? A tiny function written in one line without a name.",
   "slide": {"title": "What is a Lambda Function?",
             "bullets": ["A small anonymous function", "Syntax: lambda arguments: expression",
                         "Only one expression allowed", "Perfect for short, one-time operations"]}},
  {"action": "open", "say": "Let's open our first file.", "file": "01_basic.py"},
  {"action": "type", "say": "We define add_one: it takes x and returns x plus one.",
   "file": "01_basic.py", "add": "add_one = lambda x: x + 1\nprint(add_one(5))\n"},
  {"action": "run", "say": "Running it prints six — five plus one.",
   "file": "01_basic.py", "cmd": "python 01_basic.py", "output": "6"},
  {"action": "whiteboard", "say": "The pattern generalizes: lambda arguments colon expression.",
   "whiteboard": {"lines": ["lambda x: x + 1", "name = lambda args: expr"]}}
]
```

Real execution means the `output: "6"` above is checked against actually
running `01_basic.py` — if you get the arithmetic wrong, `validate_script.py
--execute` catches it before the video ever renders.

## What NOT to do (from the same script, an anti-pattern to avoid repeating)

The script opens and closes with `slide` steps carrying real title/bullets
content — that's correct. Before this pipeline's Manim-view unification,
`slide` had no renderer and those two steps rendered as several seconds of
blank editor with no error. If you ever see `W-ACTION-UNHANDLED` on a
`slide`/`listing` step, the renderer has regressed — that is not something
you can fix by editing the script.
