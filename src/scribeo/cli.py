"""The `scribeo` command.

    scribeo new my-course                       scaffold projects/my-course/
    scribeo validate projects/my-course/scripts/01.json --fill-outputs
    scribeo render my-course                    render every script in a project
    scribeo render my-course/01_hello           render one script
    scribeo list | themes | boards              what exists
    scribeo gen "Python decorators" --project my-course

`scribeo <command> --help` shows a command's own options.
"""

from __future__ import annotations

import sys

#: command -> (module, one-line help). Imported lazily: `scribeo validate` should
#: not pay for Manim and moviepy, which only rendering needs.
COMMANDS = {
    "render": ("scribeo.render", "render a project, or one script, to MP4"),
    "validate": ("scribeo.validate_script", "check a script; --fill-outputs writes real outputs"),
    "gen": ("scribeo.gen_script", "draft a script for a topic with an LLM"),
}

#: Shortcuts that are `render` flags underneath.
ALIASES = {
    "new": ["--new"],
    "list": ["--list"],
    "themes": ["--themes"],
    "boards": ["--boards"],
}


def _usage() -> str:
    width = max(map(len, [*COMMANDS, *ALIASES]))
    rows = [f"  {name:<{width}}  {text}" for name, (_, text) in COMMANDS.items()]
    rows += [
        f"  {'new':<{width}}  scaffold a project: scribeo new <slug>",
        f"  {'list':<{width}}  projects and what is rendered",
        f"  {'themes':<{width}}  the editor colour themes",
        f"  {'boards':<{width}}  the slide and diagram board styles",
    ]
    return (__doc__ or "").strip() + "\n\ncommands:\n" + "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(_usage())
        return 0
    if args[0] in ("-V", "--version"):
        from scribeo import __version__

        print(__version__)
        return 0
    command, rest = args[0], args[1:]
    if command in ALIASES:
        command, rest = "render", [*ALIASES[command], *rest]
    if command not in COMMANDS:
        print(f"scribeo: unknown command {command!r}\n\n{_usage()}", file=sys.stderr)
        return 2
    import importlib

    module = importlib.import_module(COMMANDS[command][0])
    return int(module.main(rest) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
