# validate_script.py codes

Run: `.venv/Scripts/python.exe validate_script.py <path> [--execute] [--json] [--warnings-as-errors]`

Exit 0 = no errors (warnings may still be present). Exit 1 = has errors.

## Errors — must fix

| code | meaning | fix |
|---|---|---|
| `E-SCHEMA` | The JSON doesn't match the step model at all (bad types, etc). | Check the field types against `step-schema.md`. |
| `E-ACTION` | Unknown `action` string. | Use one of the actions in `step-schema.md`. |
| `E-SIMULATE` | Couldn't replay the file/terminal state (usually a malformed `files`). | Check `files`/`active_file` are consistent. |
| `E-SHAPE` | A diagram node uses a shape name that doesn't exist. | Pick a real name from `shapes.md`; the error includes nearest-match suggestions. |
| `E-SHAPE-DEAD` | A shape name that used to be documented but has no renderer (`heptagon`, `decagon`, `heart`, `donut`). | Use the suggested substitute (the error names it). |
| `E-DIAGRAM-EMPTY` | `diagram` action with no `nodes`. | Add at least one node. |
| `E-NODE-ID` | A node is missing `id`, has a duplicate `id`, or an edge references an id that doesn't exist. | Give every node a unique `id`; check edge `from`/`to`. |
| `E-PAYLOAD-MISSING` | The view payload (`math`/`whiteboard`/`slide`) is empty or missing its required field. | Fill in `formula`/`lines`/`bullets` etc. |
| `E-NO-PAYLOAD` | `type`/`create` step with empty `add`. | Add code, or change the action. |
| `E-LATEX-IN-CODE` | Typed code looks like it contains LaTeX (`\frac`, `$...$`, etc). | Move math into a `math` step (rule R6). |
| `E-FILE-UNKNOWN` | `open` references a file that was never created. | Use `create` first, or fix the filename. |
| `E-CMD-FILE` | A `run` step's `cmd` references a `.py` file that isn't a known file yet. | Fix the filename, or move the `run` step later. |
| `E-OUTPUT-UNGROUNDED` | The scripted `output` mentions a word that doesn't appear anywhere in the code typed so far — **this is complaint #1: fabricated terminal output.** If the identifier IS typed later, the message says which step. | Move the `run` step after that step, or fix the output to match what's actually on screen. |
| `E-OUTPUT-EXCEEDS-PRINTS` | `output` has more lines than the code has `print()` calls, with no loop/comprehension that could produce more. | The output is too long for what the code does — shorten it or add the missing loop. |
| `E-SAY-WRONG-STEP` | Narration mentions an identifier that isn't typed until a *later* step — **complaint #2: narrating the wrong thing.** | Rewrite `say` to describe what's actually on screen in this step. |
| `E-OUTPUT-MISMATCH` | (`--execute` only) The real executed output differs from the scripted `output`. | Copy the real output shown in the error into the JSON, then re-check `say` still matches (rule R2). |

## Warnings — fix or justify

| code | meaning |
|---|---|
| `W-ACTION-UNHANDLED` | Action is schema-valid but the current renderer build doesn't have a clip factory for it yet. Should not occur on this pipeline version — if you see it, the renderer regressed. |
| `W-SAY-CODE-MISMATCH` | This step's `add` introduces new identifiers that `say` never mentions (in any underscore/camelCase-split form). Weaker version of `E-SAY-WRONG-STEP` — fix by naming what you're typing. |
| `W-SAY-LENGTH` | Narration is under ~4 words (clip will feel rushed) or over ~70 (dead air after typing finishes). |
| `W-CODE-WIDTH` | A source line is over 72 chars — it will wrap, and the gutter numbering desyncs from what's visually a "line." |
| `W-OUTPUT-NO-PRINT` | A `run` step has a `cmd` but empty `output` — confirm that's intentional (e.g. a script with no stdout). |
| `W-OUTPUT-NUMBER-UNGROUNDED` | `output` has a number not present in the code, and the code has no arithmetic that could produce it. Weak heuristic — only fires when the code truly can't compute anything. |
| `W-EXEC-REFUSED` | (`--execute` only) The safety gate in `code_runner.py` refused to run this step's code (e.g. it imports `subprocess`). Scripted `output` is used instead — write it carefully, since it won't be double-checked. |
