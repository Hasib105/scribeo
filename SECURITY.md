# Security policy

Scribeo runs code from tutorial scripts, so the safety gate around execution
matters. If you find a way around it, or any other security problem, please
report it privately.

## Reporting a vulnerability

Use [GitHub's private vulnerability reporting](https://github.com/Hasib105/scribeo/security/advisories/new).
Please do not open a public issue. Include what you did, what happened, and the
smallest script that shows it. You will get a reply within a week.

## What is in scope

- Ways for a script to run commands, write files outside its work directory, or
  reach the network when it should not (the gates in `src/scribeo/code_runner.py` and
  `src/scribeo/languages.py`, the container sandbox, Terraform's refused blocks).
- Ways for a script or a theme/board file to make Scribeo read or leak files or
  secrets such as `.env`.

## Running untrusted scripts

The gates make mistakes unlikely, not impossible. Python is checked on its
syntax tree; other languages by patterns, which is weaker by design. For
scripts from people you do not trust, set `SCRIBEO_CONTAINERS=always` (code
runs in an official image with no network, capped memory and only the work
directory mounted), or `SYNC_VIDEO_EXECUTE=0` to run nothing at all.
