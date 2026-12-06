"""Language registry — the one place that knows what a source file's extension
implies.

Three consumers, one table:

* **Highlighting** (`sync_video_gen.highlight_source`) — which Pygments lexer
  colours a file. A language absent from the table still highlights correctly:
  Pygments is asked to guess from the filename, so ~500 languages work with no
  entry here. An entry only pins the answer where guessing is ambiguous.
* **Breadcrumb** (`sync_video_gen._scope_chain`) — which keywords open a
  declaration, so the editor breadcrumb can show the enclosing scope.
* **Execution** (`code_runner.execute`) — which toolchain really runs a `run`
  step's file, whether it compiles first, and what the source is not allowed to
  do. This is the only consumer that *requires* an entry. A language with no
  `toolchains` still renders: the run step falls back to the script's written
  `output`.

Adding a language is one `Language(...)` entry. No other module changes.

## Safety, honestly

Python is gated by the AST walk in `code_runner` — it understands the code.
Every other language is gated by regex patterns, which is strictly weaker:
patterns catch the obvious (spawning a process, opening a socket, deleting a
file) and can be defeated by string-building or reflection. The runner is not a
sandbox in any language; the standing assumption is "code I authored for a
tutorial and would have run by hand anyway". A toolchain that runs from its
Docker `image` (see `Toolchain.image`) is better contained — no network, a
memory and process cap, only the work dir mounted — but the gates still run
first, and a container is still not a hardened sandbox.

Compiled languages get no network either way: toolchain env vars are pinned to
offline (`GOPROXY=off`, `GOFLAGS=-mod=mod`) so a stray import fails to resolve
rather than quietly fetching half the internet mid-render.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field
from functools import lru_cache

# ---------------------------------------------------------------------------
# Source gates. `_UNIVERSAL` applies to every pattern-gated language: these
# spellings mean the same dangerous thing almost everywhere they parse at all.
# Per-language `deny` entries add the idioms only that language has.
# ---------------------------------------------------------------------------

_BACKTICK_SHELL = r"`[^`\n]+`"

_UNIVERSAL: tuple[tuple[str, str], ...] = (
    (r"\beval\s*\(", "eval()"),
    (
        r"\b(?:system|popen|_popen|execve|execvp|execl|spawn(?:Sync)?|fork)\s*\(",
        "process execution",
    ),
    (
        r"\bProcessBuilder\b|\bRuntime\s*\.\s*getRuntime\b|\bProcess\s*\.\s*Start\b",
        "process execution",
    ),
    (r"\bShellExecute\w*\s*\(", "process execution"),
)

_C_FAMILY_DENY = (
    (r"#\s*include\s*<\s*(?:sys/socket|netinet/|arpa/|winsock)", "network headers"),
    (r"\b(?:remove|unlink|rmdir)\s*\(", "filesystem deletion"),
    (r"\bfopen\s*\([^)]*\"[wa]", "opening a file for writing"),
)


@dataclass(frozen=True)
class Toolchain:
    """One concrete way to build and/or launch a file of this language.

    `launchers` are the authored `cmd` prefixes an author may write — the
    command the *viewer* sees in the terminal. Execution never runs the authored
    string; it runs `compile`/`run` below, so a stray flag in a script can never
    reach a real argv.

    Templates use `{file}` (target, relative to the work dir), `{stem}`,
    `{exe}` (compiled artifact, `.exe`-suffixed on Windows), `{work}` (the
    throwaway directory), `{toolcache}` (the shared, persistent build cache) and
    `{python}` (this interpreter).
    """

    launchers: tuple[tuple[str, ...], ...]
    probe: tuple[str, ...]
    run: tuple[str, ...]
    compile: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    #: Absolute paths tried before PATH. For when PATH's answer is the wrong
    #: program under the right name — on Windows `bash` is WSL's stub, which
    #: cannot see the work directory at all.
    prefer: tuple[str, ...] = ()
    #: Wall-clock budget when this launcher compiles as part of running
    #: (`go run`, `java` in source mode). None means the caller's run timeout,
    #: which is sized for interpreted code.
    build_timeout_s: float | None = None
    #: A *tool* rather than a file launcher (`pytest`, `npm test`, `python
    #: manage.py`): the authored arguments after the launcher are validated and
    #: forwarded where the template says `{args}`, and no single source file is
    #: required. Its probe must exit 0 — `python -m pytest --version` failing
    #: means pytest is missing, not that it is merely quiet about its version.
    passthrough: bool = False
    #: A file the script must contain for this tool to make sense
    #: (`manage.py`, `package.json`, `Cargo.toml`).
    needs: str = ""
    #: An official Docker image that ships this toolchain. When the program is
    #: not installed but Docker is, `code_runner` runs the step inside this
    #: image instead, so a new language needs no install on the host. Pin a
    #: tag: the image is part of what produced the output.
    image: str = ""
    #: Set by `code_runner` (never in this table) on the copy of a toolchain it
    #: resolved to `image` rather than to a local install.
    container: bool = False

    @property
    def program(self) -> str:
        """The executable whose presence on PATH decides whether this toolchain
        is usable at all."""
        return (self.compile or self.run)[0]


@dataclass(frozen=True)
class Language:
    name: str
    exts: tuple[str, ...]
    lexer: str = ""
    scope_keywords: tuple[str, ...] = ()
    toolchains: tuple[Toolchain, ...] = ()
    #: Project tools run against the whole workspace (test runners, framework
    #: CLIs). Kept apart from `toolchains` so a missing tool never falls back
    #: to a plain file launcher, which would run something else entirely.
    tools: tuple[Toolchain, ...] = ()
    gate: str = "pattern"  # "ast" (Python only) | "pattern"
    deny: tuple[tuple[str, str], ...] = ()

    @property
    def executable(self) -> bool:
        # `tools` count too: a language run only through a project tool
        # (terraform) still executes its files, so its gate must still apply.
        return bool(self.toolchains or self.tools)


_PY_SCOPE = ("class", "def")
_BRACE_SCOPE = (
    "class",
    "struct",
    "interface",
    "enum",
    "trait",
    "impl",
    "namespace",
    "module",
    "package",
    "object",
    "record",
    "func",
    "fn",
    "function",
    "def",
    "sub",
    "type",
    "protocol",
    "extension",
)

_PY_ENV = (
    ("PYTHONIOENCODING", "utf-8"),
    ("PYTHONDONTWRITEBYTECODE", "1"),
    ("PYTHONHASHSEED", "0"),
    ("PYTHONUTF8", "1"),
)
_PY_TOOL_ENV = (*_PY_ENV, ("NO_COLOR", "1"))
# npm talks to the registry and nags by default; a render wants neither. Its
# cache is the shared toolchain one, so a workspace snapshot never carries it.
_NPM_ENV = (
    ("NO_COLOR", "1"),
    ("npm_config_update_notifier", "false"),
    ("npm_config_fund", "false"),
    ("npm_config_audit", "false"),
    ("npm_config_prefer_offline", "true"),
    ("npm_config_cache", "{toolcache}/npm"),
)
_GO_ENV = (
    ("GOPROXY", "off"),
    ("GOFLAGS", "-mod=mod"),
    ("GOTOOLCHAIN", "local"),
    ("GOCACHE", "{toolcache}/go-build"),
    ("GOPATH", "{toolcache}/go-path"),
    ("GOMODCACHE", "{toolcache}/go-mod"),
    ("CGO_ENABLED", "0"),
)
_CARGO_ENV = (("CARGO_HOME", "{toolcache}/cargo"), ("CARGO_TERM_COLOR", "never"))

LANGUAGES: tuple[Language, ...] = (
    Language(
        name="python",
        exts=(".py", ".pyw", ".pyi"),
        lexer="python",
        scope_keywords=_PY_SCOPE,
        gate="ast",
        toolchains=(
            Toolchain(
                # `uv run main.py` is how a modern project runs a script; for a
                # lone file it prints exactly what `python main.py` does. In a
                # `uv` stack the real uv binary wins (see resolve_command).
                launchers=(("python",), ("python3",), ("py",), ("uv", "run")),
                probe=("{python}", "-VV"),
                run=("{python}", "-E", "-s", "-B", "{file}"),
                env=_PY_ENV,
            ),
        ),
        tools=(
            Toolchain(
                launchers=(("pytest",), ("python", "-m", "pytest"), ("python3", "-m", "pytest")),
                probe=("{python}", "-m", "pytest", "--version"),
                # No cache dir: a .pytest_cache would make the second run's
                # output depend on the first (`--lf`, "rerun" hints).
                run=("{python}", "-s", "-m", "pytest", "-p", "no:cacheprovider", "{args}"),
                env=_PY_TOOL_ENV,
                passthrough=True,
                build_timeout_s=60.0,
            ),
            Toolchain(
                launchers=(("python", "-m", "unittest"), ("python3", "-m", "unittest")),
                probe=("{python}", "-c", "import unittest"),
                run=("{python}", "-s", "-m", "unittest", "{args}"),
                env=_PY_TOOL_ENV,
                passthrough=True,
            ),
            Toolchain(
                launchers=(("python", "manage.py"), ("python3", "manage.py")),
                probe=("{python}", "-c", "import django"),
                run=("{python}", "-s", "manage.py", "{args}"),
                env=_PY_TOOL_ENV,
                passthrough=True,
                needs="manage.py",
                build_timeout_s=60.0,
            ),
        ),
    ),
    Language(
        name="javascript",
        exts=(".js", ".mjs", ".cjs"),
        lexer="javascript",
        scope_keywords=_BRACE_SCOPE,
        deny=(
            (
                r"require\s*\(\s*['\"](?:node:)?(?:child_process|fs|net|http|https|dgram|cluster|worker_threads|vm)['\"]",
                "requiring a system module",
            ),
            (
                r"\bfrom\s+['\"](?:node:)?(?:child_process|fs|net|http|https|dgram|cluster|worker_threads|vm)['\"]",
                "importing a system module",
            ),
            (r"\bfetch\s*\(|\bXMLHttpRequest\b|\bWebSocket\b", "network access"),
            (r"\bnew\s+Function\s*\(", "dynamic code construction"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("node",),),
                probe=("node", "--version"),
                run=("node", "--no-warnings", "{file}"),
                image="node:22-slim",
                env=(("NODE_OPTIONS", ""), ("NODE_PATH", "")),
            ),
        ),
        tools=(
            Toolchain(
                launchers=(("npm", "test"),),
                probe=("npm", "--version"),
                run=("npm", "test", "{args}"),
                env=_NPM_ENV,
                passthrough=True,
                needs="package.json",
                build_timeout_s=120.0,
            ),
            Toolchain(
                launchers=(("npm", "run"),),
                probe=("npm", "--version"),
                run=("npm", "run", "{args}"),
                env=_NPM_ENV,
                passthrough=True,
                needs="package.json",
                build_timeout_s=120.0,
            ),
            Toolchain(
                launchers=(("node", "--test"),),
                probe=("node", "--version"),
                run=("node", "--test", "{args}"),
                env=(("NO_COLOR", "1"),),
                passthrough=True,
                build_timeout_s=60.0,
            ),
        ),
    ),
    Language(
        name="typescript",
        exts=(".ts", ".mts", ".cts"),
        lexer="typescript",
        scope_keywords=_BRACE_SCOPE,
        deny=(
            (
                r"\bfrom\s+['\"](?:node:)?(?:child_process|fs|net|http|https|vm)['\"]",
                "importing a system module",
            ),
            (r"\bfetch\s*\(|\bXMLHttpRequest\b|\bWebSocket\b", "network access"),
        ),
        toolchains=(
            # Every one of these type-checks or transpiles before it runs a line,
            # so they get a build budget rather than the interpreted-code one.
            Toolchain(
                launchers=(("tsx",),),
                probe=("tsx", "--version"),
                run=("tsx", "{file}"),
                build_timeout_s=60.0,
            ),
            Toolchain(
                launchers=(("ts-node",),),
                probe=("ts-node", "--version"),
                run=("ts-node", "{file}"),
                build_timeout_s=60.0,
            ),
            Toolchain(
                launchers=(("deno", "run"),),
                probe=("deno", "--version"),
                image="denoland/deno:2.1.4",
                run=("deno", "run", "--no-remote", "--quiet", "{file}"),
                build_timeout_s=60.0,
            ),
            Toolchain(
                launchers=(("bun", "run"),),
                probe=("bun", "--version"),
                image="oven/bun:1",
                run=("bun", "run", "{file}"),
                build_timeout_s=60.0,
            ),
        ),
    ),
    Language(name="tsx", exts=(".tsx", ".jsx"), lexer="tsx", scope_keywords=_BRACE_SCOPE),
    Language(
        name="go",
        exts=(".go",),
        lexer="go",
        scope_keywords=_BRACE_SCOPE,
        deny=(
            (r"\"(?:os/exec|net|net/http|syscall)\"", "importing a system package"),
            (
                r"\bos\s*\.\s*(?:Remove(?:All)?|Create|WriteFile|Rename|Chmod)\b",
                "filesystem writes",
            ),
            (r"\bexec\s*\.\s*Command\b", "process execution"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("go", "run"),),
                probe=("go", "version"),
                run=("go", "run", "{file}"),
                image="golang:1.23",
                # Offline: a module fetch fails loudly instead of stalling a render.
                # GOCACHE is the shared persistent one — a throwaway build cache
                # means recompiling fmt and the runtime on every step, which alone
                # blows the timeout.
                env=_GO_ENV,
                build_timeout_s=90.0,
            ),
        ),
        tools=(
            Toolchain(
                launchers=(("go", "test"),),
                probe=("go", "version"),
                run=("go", "test", "{args}"),
                env=_GO_ENV,
                passthrough=True,
                build_timeout_s=120.0,
            ),
        ),
    ),
    Language(
        name="rust",
        exts=(".rs",),
        lexer="rust",
        scope_keywords=_BRACE_SCOPE,
        deny=(
            (r"\bstd\s*::\s*(?:process|net)\b", "process or network access"),
            (
                r"\bstd\s*::\s*fs\s*::\s*(?:remove_\w+|write|create_dir\w*|rename)\b",
                "filesystem writes",
            ),
            (r"\bFile\s*::\s*create\b", "opening a file for writing"),
            (r"\bunsafe\s*\{", "unsafe blocks"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("rustc",),),
                probe=("rustc", "--version"),
                image="rust:1.82-slim",
                compile=("rustc", "-O", "--edition", "2021", "{file}", "-o", "{exe}"),
                run=("{exe}",),
            ),
        ),
        # --offline: a crate fetch fails loudly instead of stalling a render.
        tools=tuple(
            Toolchain(
                launchers=(("cargo", sub),),
                probe=("cargo", "--version"),
                run=("cargo", sub, "--offline", "{args}"),
                env=_CARGO_ENV,
                passthrough=True,
                needs="Cargo.toml",
                build_timeout_s=300.0,
            )
            for sub in ("run", "test")
        ),
    ),
    Language(
        name="java",
        exts=(".java",),
        lexer="java",
        scope_keywords=_BRACE_SCOPE,
        deny=(
            (r"\bimport\s+java\.(?:net|nio\.file)\b", "importing a system package"),
            (r"\bFiles\s*\.\s*(?:write|delete|createFile|move)\b", "filesystem writes"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("java",),),
                probe=("java", "-version"),
                image="eclipse-temurin:25-jdk",
                # JDK 11+ single-file source mode: compiles in memory, one command.
                run=("java", "-XX:TieredStopAtLevel=1", "{file}"),
                build_timeout_s=60.0,
            ),
        ),
    ),
    Language(
        name="c",
        exts=(".c", ".h"),
        lexer="c",
        scope_keywords=_BRACE_SCOPE,
        deny=_C_FAMILY_DENY,
        toolchains=(
            Toolchain(
                launchers=(("gcc",), ("cc",)),
                probe=("gcc", "--version"),
                image="gcc:14",
                compile=("gcc", "-O2", "-std=c17", "-Wall", "{file}", "-o", "{exe}"),
                run=("{exe}",),
            ),
            Toolchain(
                launchers=(("clang",),),
                probe=("clang", "--version"),
                compile=("clang", "-O2", "-std=c17", "-Wall", "{file}", "-o", "{exe}"),
                run=("{exe}",),
            ),
        ),
    ),
    Language(
        name="cpp",
        exts=(".cpp", ".cc", ".cxx", ".hpp", ".hh"),
        lexer="cpp",
        scope_keywords=_BRACE_SCOPE,
        deny=_C_FAMILY_DENY,
        toolchains=(
            Toolchain(
                launchers=(("g++",),),
                probe=("g++", "--version"),
                image="gcc:14",
                compile=("g++", "-O2", "-std=c++20", "-Wall", "{file}", "-o", "{exe}"),
                run=("{exe}",),
            ),
            Toolchain(
                launchers=(("clang++",),),
                probe=("clang++", "--version"),
                compile=("clang++", "-O2", "-std=c++20", "-Wall", "{file}", "-o", "{exe}"),
                run=("{exe}",),
            ),
        ),
    ),
    Language(
        name="ruby",
        exts=(".rb",),
        lexer="ruby",
        scope_keywords=_BRACE_SCOPE,
        deny=(
            (
                r"\brequire\s+['\"](?:socket|net/\w+|open-uri|fileutils|open3)['\"]",
                "requiring a system library",
            ),
            (_BACKTICK_SHELL + r"|%x[\{\(\[]", "shell interpolation"),
            (r"\bFile\s*\.\s*(?:delete|unlink|write)\b", "filesystem writes"),
            (r"\bFile\s*\.\s*open\s*\([^)]*['\"][wa]", "opening a file for writing"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("ruby",),),
                probe=("ruby", "--version"),
                image="ruby:3.3-slim",
                run=("ruby", "--disable-gems", "{file}"),
            ),
        ),
    ),
    Language(
        name="php",
        exts=(".php",),
        lexer="php",
        scope_keywords=_BRACE_SCOPE,
        deny=(
            (
                r"\b(?:shell_exec|passthru|proc_open|pcntl_\w+|curl_\w+|fsockopen)\s*\(",
                "process or network access",
            ),
            (r"\b(?:unlink|file_put_contents|fwrite|rmdir|rename)\s*\(", "filesystem writes"),
            (r"\bfile_get_contents\s*\(\s*['\"]https?://", "network access"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("php",),),
                probe=("php", "--version"),
                image="php:8.3-cli",
                run=("php", "-n", "-d", "display_errors=1", "{file}"),
            ),
        ),
    ),
    Language(
        name="perl",
        exts=(".pl", ".pm"),
        lexer="perl",
        scope_keywords=("sub", "package"),
        deny=(
            (r"\buse\s+(?:Socket|LWP|IO::Socket|Net::\w+)\b", "network libraries"),
            (r"\b(?:unlink|rmdir|rename)\s*[\(\s]", "filesystem writes"),
            (_BACKTICK_SHELL + r"|\bqx[\{\(]", "shell interpolation"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("perl",),),
                probe=("perl", "--version"),
                run=("perl", "-w", "{file}"),
                image="perl:5.40-slim",
            ),
        ),
    ),
    Language(
        name="lua",
        exts=(".lua",),
        lexer="lua",
        scope_keywords=("function",),
        deny=(
            (r"\bos\s*\.\s*(?:execute|remove|rename|tmpname)\b", "process or filesystem access"),
            (r"\bio\s*\.\s*(?:open|popen)\b", "filesystem or process access"),
            (r"\brequire\s*\(?\s*['\"]socket", "network libraries"),
            (r"\bload(?:string)?\s*\(", "dynamic code construction"),
        ),
        toolchains=(Toolchain(launchers=(("lua",),), probe=("lua", "-v"), run=("lua", "{file}")),),
    ),
    Language(
        name="r",
        exts=(".r", ".R"),
        lexer="r",
        scope_keywords=("function",),
        deny=(
            (r"\b(?:system|system2|shell)\s*\(", "process execution"),
            (
                r"\b(?:file\.remove|unlink|writeLines|write\.csv|download\.file)\s*\(",
                "filesystem or network access",
            ),
        ),
        toolchains=(
            Toolchain(
                launchers=(("Rscript",),),
                probe=("Rscript", "--version"),
                image="r-base:4.4.1",
                run=("Rscript", "--vanilla", "{file}"),
            ),
        ),
    ),
    Language(
        name="julia",
        exts=(".jl",),
        lexer="julia",
        scope_keywords=("function", "struct", "module"),
        deny=(
            (r"\brun\s*\(\s*`", "process execution"),
            (r"\busing\s+(?:Sockets|HTTP|Downloads)\b", "network libraries"),
            (r"\b(?:rm|write|open)\s*\([^)]*['\"][wa]", "filesystem writes"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("julia",),),
                probe=("julia", "--version"),
                image="julia:1.11",
                run=("julia", "--startup-file=no", "--history-file=no", "{file}"),
            ),
        ),
    ),
    Language(
        name="swift",
        exts=(".swift",),
        lexer="swift",
        scope_keywords=_BRACE_SCOPE,
        deny=(
            (r"\bimport\s+Network\b", "network libraries"),
            (r"\bURLSession\b", "network access"),
            (r"\bFileManager\s*\.\s*default\s*\.\s*(?:removeItem|createFile)", "filesystem writes"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("swift",),),
                probe=("swift", "--version"),
                image="swift:6.0",
                run=("swift", "{file}"),
                build_timeout_s=90.0,
            ),
        ),
    ),
    Language(
        name="haskell",
        exts=(".hs",),
        lexer="haskell",
        scope_keywords=("data", "newtype", "class", "instance", "module", "type"),
        deny=(
            (
                r"\bimport\s+(?:System\.Process|Network\.\w+|System\.Directory)\b",
                "system libraries",
            ),
            (r"\bwriteFile\b|\bremoveFile\b", "filesystem writes"),
            (r"\bunsafePerformIO\b", "unsafe IO"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("runghc",),),
                probe=("runghc", "--version"),
                image="haskell:9.10",
                run=("runghc", "{file}"),
                build_timeout_s=90.0,
            ),
            Toolchain(
                launchers=(("runhaskell",),),
                probe=("runhaskell", "--version"),
                run=("runhaskell", "{file}"),
                build_timeout_s=90.0,
            ),
        ),
    ),
    Language(
        name="elixir",
        exts=(".ex", ".exs"),
        lexer="elixir",
        scope_keywords=("defmodule", "defstruct", "defp", "def"),
        deny=(
            (r"\bSystem\s*\.\s*cmd\b|\b:os\s*\.\s*cmd\b", "process execution"),
            (r"\bFile\s*\.\s*(?:write|rm|rm_rf|mkdir)\b", "filesystem writes"),
            (r"\b:(?:gen_tcp|httpc|ssl)\b", "network libraries"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("elixir",),),
                probe=("elixir", "--version"),
                image="elixir:1.17",
                run=("elixir", "{file}"),
                build_timeout_s=60.0,
            ),
        ),
    ),
    Language(
        name="zig",
        exts=(".zig",),
        lexer="zig",
        scope_keywords=("fn", "struct", "const"),
        deny=(
            (r"\bstd\s*\.\s*(?:process|net|ChildProcess)\b", "process or network access"),
            (r"\bstd\s*\.\s*fs\s*\.\s*\w*(?:delete|create|write)", "filesystem writes"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("zig", "run"),),
                probe=("zig", "version"),
                run=("zig", "run", "{file}"),
                build_timeout_s=90.0,
                env=(("ZIG_GLOBAL_CACHE_DIR", "{toolcache}/zig"),),
            ),
        ),
    ),
    Language(
        name="terraform",
        exts=(".tf", ".tfvars"),
        lexer="terraform",
        scope_keywords=("resource", "variable", "output", "module", "data", "locals"),
        # HCL itself runs nothing, but a few blocks hand the host a shell or a
        # network: provisioners run commands, the `external` data source runs a
        # program, `http` fetches a URL. A lesson's .tf never needs them to show
        # the plan/apply loop, and a script must not be a way to run commands.
        deny=(
            (r'provisioner\s+"(?:local-exec|remote-exec|file)"', "provisioners"),
            (r'data\s+"(?:external|http)"', "external programs or network data sources"),
        ),
        # A tool, not a file launcher: `terraform` acts on the whole folder.
        tools=(
            Toolchain(
                launchers=(("terraform",),),
                probe=("terraform", "version"),
                # `terraform init` / `plan` / `apply -auto-approve` / `output`,
                # forwarded as written. Run with a persistent `"workspace"` so
                # state from `apply` is there for the next `plan`.
                run=("terraform", "{args}"),
                env=(
                    ("TF_IN_AUTOMATION", "1"),
                    ("TF_INPUT", "0"),
                    ("TF_CLI_ARGS", "-no-color"),
                    ("CHECKPOINT_DISABLE", "1"),
                ),
                passthrough=True,
                build_timeout_s=120.0,
            ),
        ),
    ),
    Language(
        name="bash",
        exts=(".sh", ".bash"),
        lexer="bash",
        scope_keywords=("function",),
        # A shell script is nothing but process execution, so the universal gate
        # would refuse every one of them. It is skipped for bash (see
        # `_gate_patterns`) in favour of this explicit list of the commands a
        # teaching script has no business running.
        deny=(
            (
                r"\b(?:rm|rmdir|mv|dd|mkfs|shred|chown|chmod|kill|pkill|shutdown|reboot)\b",
                "a destructive command",
            ),
            (r"\b(?:curl|wget|nc|ncat|netcat|ssh|scp|ftp|telnet)\b", "network access"),
            (r"\b(?:sudo|su|doas)\b", "privilege escalation"),
            (r"(?:>|>>)\s*/", "writing outside the work directory"),
            (r":\s*\(\s*\)\s*\{.*\|.*&", "a fork bomb"),
            (r"\beval\b|\bsource\b", "dynamic script inclusion"),
        ),
        toolchains=(
            Toolchain(
                launchers=(("bash",),),
                probe=("bash", "--version"),
                image="bash:5.2",
                run=("bash", "--noprofile", "--norc", "{file}"),
                # On Windows, PATH's `bash` is System32's WSL launcher, which
                # runs in a different filesystem namespace and cannot see the
                # work directory. Git for Windows' bash can, so it goes first.
                prefer=(
                    r"C:\Program Files\Git\bin\bash.exe",
                    r"C:\Program Files (x86)\Git\bin\bash.exe",
                    "/usr/bin/bash",
                    "/bin/bash",
                ),
            ),
            Toolchain(
                launchers=(("sh",),),
                probe=("sh", "--version"),
                run=("sh", "{file}"),
                prefer=(r"C:\Program Files\Git\usr\bin\sh.exe", "/bin/sh"),
            ),
        ),
    ),
    # Highlight-only entries: no toolchain a single file can meaningfully run,
    # so `run` steps for these keep the script's written output. They are listed
    # to pin the lexer and the breadcrumb keywords.
    Language(name="csharp", exts=(".cs",), lexer="csharp", scope_keywords=_BRACE_SCOPE),
    Language(name="kotlin", exts=(".kt", ".kts"), lexer="kotlin", scope_keywords=_BRACE_SCOPE),
    Language(name="scala", exts=(".scala",), lexer="scala", scope_keywords=_BRACE_SCOPE),
    Language(name="dart", exts=(".dart",), lexer="dart", scope_keywords=_BRACE_SCOPE),
    Language(name="sql", exts=(".sql",), lexer="sql"),
    Language(name="html", exts=(".html", ".htm"), lexer="html"),
    Language(name="css", exts=(".css",), lexer="css"),
    Language(name="scss", exts=(".scss", ".sass"), lexer="scss"),
    Language(name="json", exts=(".json", ".jsonc"), lexer="json"),
    Language(name="yaml", exts=(".yml", ".yaml"), lexer="yaml"),
    Language(name="toml", exts=(".toml",), lexer="toml"),
    Language(name="markdown", exts=(".md", ".markdown"), lexer="markdown"),
    Language(name="text", exts=(".txt", ".log"), lexer="text"),
)

_BY_NAME = {lang.name: lang for lang in LANGUAGES}
_BY_EXT = {ext.lower(): lang for lang in LANGUAGES for ext in lang.exts}


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------


def _split_command(cmd: str) -> list[str]:
    """Split like a shell. On Windows backslashes are path separators, so POSIX
    escaping would eat them; that mode keeps the quotes on a token, so a
    matched pair is stripped here to give `-k 'a and b'` the same one argument
    on every platform."""
    if os.name != "nt":
        return shlex.split(cmd)
    return [
        p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "'\"" else p
        for p in shlex.split(cmd, posix=False)
    ]


def by_name(name: str) -> Language | None:
    return _BY_NAME.get((name or "").strip().lower())


@lru_cache(maxsize=512)
def for_filename(name: str) -> Language | None:
    """The registered language for `name`, or None when the extension isn't one
    we have an entry for. None is not a failure — highlighting falls back to
    Pygments' own filename guess, which knows far more extensions than this
    table ever will."""
    ext = os.path.splitext((name or "").lower())[1]
    return _BY_EXT.get(ext)


def lexer_name(filename: str, lang: str = "") -> str:
    """Pygments lexer name for a file. An explicit `lang` wins; otherwise the
    extension decides. Empty means "let Pygments guess from the filename"."""
    if lang:
        found = by_name(lang)
        return found.lexer if found else lang
    found = for_filename(filename)
    return found.lexer if found else ""


def language_id(filename: str, lang: str = "") -> str:
    """Stable identifier for cache keys — never empty, so two files that
    highlight differently can never share a cached sprite."""
    if lang:
        return lang.strip().lower()
    found = for_filename(filename)
    if found:
        return found.name
    return os.path.splitext((filename or "").lower())[1].lstrip(".") or "text"


@lru_cache(maxsize=64)
def declaration_re(lang_id: str) -> re.Pattern:
    """Regex matching a declaration header, with groups (indent, keyword, name)
    — the contract `_scope_chain` relies on.

    Modifiers (`pub`, `public`, `static`, `export`, `async`, …) are consumed
    before the keyword, so `public static void main` and `export class Foo` both
    anchor on the keyword a reader cares about.
    """
    lang = by_name(lang_id)
    keywords = lang.scope_keywords if lang and lang.scope_keywords else _BRACE_SCOPE
    # Longest first, so "defmodule" wins over "def" and "newtype" over "type".
    alts = "|".join(re.escape(k) for k in sorted(set(keywords), key=len, reverse=True))
    modifiers = (
        r"(?:(?:pub(?:lic)?|private|protected|internal|static|final|abstract|"
        r"override|export|default|async|inline|extern|const|sealed|open|suspend)\s+)*"
    )
    return re.compile(rf"^(\s*){modifiers}({alts})\s+([A-Za-z_$][\w$]*)")


# ---------------------------------------------------------------------------
# Command resolution — turns an authored `cmd` string into an execution plan,
# or explains why it can't. Pure: no filesystem, no subprocess.
# ---------------------------------------------------------------------------

_SHELL_META = re.compile(r"[|&;<>$`\n\r]")
# Flags a compile command may carry. They are validated and then discarded —
# the real argv comes from the Toolchain, never from the script.
_SAFE_FLAG = re.compile(r"^-(?:o|O[0-3sgz]?|W[\w-]+|std=[\w+:.-]+|g|pedantic|f[\w-]+|I|l[\w-]+)$")
_ARTIFACT = re.compile(r"^(?:\./|\.\\)?([A-Za-z_][\w.-]*?)(?:\.exe)?$")

#: Launchers registered as a shorthand for a real tool (`uv run x.py` → python).
#: When a stack installs that tool, the tool itself runs instead.
_STACK_FIRST = frozenset({"uv"})

PHASE_BOTH = "both"  # compile if needed, then run: `python x.py`, `go run x.go`
PHASE_COMPILE = "compile"  # compiler only, show its diagnostics: `gcc x.c -o x`
PHASE_ARTIFACT = "artifact"  # run what a previous compile step produced: `./x`


@dataclass(frozen=True)
class CommandPlan:
    language: Language
    toolchain: Toolchain
    target: str
    phase: str
    artifact: str = ""
    flags: tuple[str, ...] = field(default=())
    #: Forwarded arguments for a passthrough tool (`-q test_cart.py`).
    args: tuple[str, ...] = field(default=())

    @property
    def compiles(self) -> bool:
        return bool(self.toolchain.compile)


def _valid_target(token: str) -> bool:
    return not (
        token.startswith("-")
        or ".." in token
        or os.path.isabs(token)
        or token.startswith("\\")
        or ":" in token
    )


def _launcher_match(parts: list[str]) -> tuple[Language, Toolchain, int] | None:
    """Longest-prefix match of `parts` against every registered launcher, so
    `go run` beats a hypothetical bare `go` and `bun run` beats `bun`."""
    best: tuple[Language, Toolchain, int] | None = None
    for lang in LANGUAGES:
        for tool in (*lang.toolchains, *lang.tools):
            for launcher in tool.launchers:
                n = len(launcher)
                if len(parts) >= n and tuple(parts[:n]) == launcher:
                    if best is None or n > best[2]:
                        best = (lang, tool, n)
    return best


_COMPILER_NAMES = frozenset(
    launcher[0]
    for lang in LANGUAGES
    for tool in lang.toolchains
    if tool.compile
    for launcher in tool.launchers
    if len(launcher) == 1
)


def _compiled_sources(files) -> list[str]:
    out = []
    for name in files:
        lang = for_filename(name)
        if lang and any(t.compile for t in lang.toolchains):
            out.append(name)
    return out


def _artifact_name(target: str, flags) -> str:
    flags = list(flags)
    if "-o" in flags:
        idx = flags.index("-o")
        if idx + 1 < len(flags):
            return os.path.basename(flags[idx + 1])
    return os.path.splitext(os.path.basename(target))[0]


def resolve_command(
    cmd: str, files, *, extra_bins: frozenset[str] = frozenset(), bins_language: str = ""
) -> tuple[CommandPlan | None, str]:
    """Turn `cmd` into a CommandPlan, or return (None, reason).

    `extra_bins` are executables a stack environment installed (`uvicorn`,
    `django-admin`, `vitest`); in that stack's workspace each one is usable as
    a passthrough tool. A registered launcher always wins over them.

    Recognized shapes::

        python main.py        run a script
        go run main.go        run via a subcommand launcher
        gcc main.c -o app     compile only; the terminal shows diagnostics
        ./app                 run the artifact a previous compile produced
    """
    if not cmd or not cmd.strip():
        return None, "no command"
    if _SHELL_META.search(cmd):
        return None, f"command {cmd!r} contains shell metacharacters"
    try:
        parts = _split_command(cmd)
    except ValueError:
        return None, f"command {cmd!r} could not be parsed"
    if not parts:
        return None, "no command"

    match = _launcher_match(parts)
    stack_lang = by_name(bins_language)
    if match is not None and parts[0] in _STACK_FIRST and parts[0] in extra_bins:
        match = None  # a lesson about uv runs the real `uv run`, venv and all
    if match is None and parts[0] in extra_bins and stack_lang is not None:
        return _resolve_tool(stack_lang, _stack_tool(parts[0]), parts[:1], parts[1:], files)
    if match is None:
        return _resolve_artifact(parts, files)

    lang, tool, n = match
    launcher, rest = parts[:n], parts[n:]
    if tool.passthrough:
        return _resolve_tool(lang, tool, launcher, rest, files)

    flags: list[str] = []
    targets: list[str] = []
    expect_value = False
    for token in rest:
        if expect_value:
            expect_value = False
            flags.append(token)
            continue
        if token.startswith("-"):
            if not _SAFE_FLAG.match(token):
                return None, f"flag {token!r} is not allowed in an executed command"
            flags.append(token)
            expect_value = token in ("-o", "-I")
            continue
        targets.append(token)

    if len(targets) != 1:
        return None, (f"command {cmd!r} must name exactly one source file (found {len(targets)})")
    target = targets[0]
    if not _valid_target(target):
        return None, f"{target!r} is not a usable relative source path"
    if target not in files:
        return None, f"{target!r} is not one of the script's files"

    target_lang = for_filename(target)
    if target_lang is None or target_lang.name != lang.name:
        found = target_lang.name if target_lang else "an unrecognized"
        return None, f"{' '.join(launcher)!r} cannot run {found} file {target!r}"

    # A bare compiler invocation (`gcc x.c`) prints diagnostics, not program
    # output. A launcher that also runs (`go run`, `java`) never does.
    compile_only = len(launcher) == 1 and launcher[0] in _COMPILER_NAMES
    phase = PHASE_COMPILE if (tool.compile and compile_only) else PHASE_BOTH
    return CommandPlan(lang, tool, target, phase, _artifact_name(target, flags), tuple(flags)), ""


# A path that climbs out of the work dir, or is absolute (POSIX, UNC, drive).
# A bare drive prefix counts: `C:Windows` is drive-relative on Windows.
_ESCAPING = re.compile(r"(?:^|[\\/=])\.\.(?:[\\/]|$)|^[\\/]|^[A-Za-z]:|=[\\/]|=[A-Za-z]:")


def _resolve_tool(
    lang: Language, tool: Toolchain, launcher: list[str], rest: list[str], files
) -> tuple[CommandPlan | None, str]:
    """`pytest -q test_cart.py`, `python manage.py migrate`, `npm test`.

    The arguments are the tool's business — a pytest `-k` expression, a Django
    subcommand, a test id like `test_cart.py::test_add` — so they are forwarded
    rather than parsed. What *is* checked is that none of them reaches outside
    the work dir, since argv is still never handed to a shell."""
    name = " ".join(launcher)
    for token in rest:
        if _ESCAPING.search(token):
            return None, f"argument {token!r} to {name!r} points outside the workspace"
    if tool.needs and tool.needs not in files:
        return None, f"{name!r} needs {tool.needs!r} among the script's files"
    target = next((t for t in rest if t in files), tool.needs)
    return CommandPlan(lang, tool, target, PHASE_BOTH, args=tuple(rest)), ""


@lru_cache(maxsize=256)
def _stack_tool(name: str) -> Toolchain:
    """A passthrough tool for an executable found in a stack environment. No
    probe: the file being in the environment is the proof it is installed."""
    return Toolchain(
        launchers=((name,),),
        probe=(),
        run=(name, "{args}"),
        env=(("NO_COLOR", "1"),),
        passthrough=True,
        build_timeout_s=120.0,
    )


def is_tool_command(cmd: str) -> bool:
    """Whether `cmd` starts with a passthrough tool's launcher (`pytest`,
    `npm test`), regardless of whether the script's files make it runnable."""
    if not cmd or _SHELL_META.search(cmd):
        return False
    try:
        parts = _split_command(cmd)
    except ValueError:
        return False
    match = _launcher_match(parts)
    return bool(match and match[1].passthrough)


def _resolve_artifact(parts: list[str], files) -> tuple[CommandPlan | None, str]:
    """`./app` — run the binary a previous compile step produced. The runner is
    stateless (a fresh work dir per step), so the source is recompiled; this
    resolves which source that is."""
    if len(parts) != 1:
        return None, f"{' '.join(parts)!r} is not a recognized run command"
    m = _ARTIFACT.match(parts[0])
    if not m:
        return None, f"{parts[0]!r} is not a recognized run command"
    stem = m.group(1)

    compiled = _compiled_sources(files)
    candidates = [name for name in compiled if os.path.splitext(os.path.basename(name))[0] == stem]
    if not candidates:
        # `gcc main.c -o app` then `./app`: the artifact was renamed, so fall
        # back to the sole compilable source rather than guessing between many.
        if len(compiled) == 1:
            candidates = compiled
        elif not compiled:
            return None, f"{parts[0]!r} has no compilable source among the script's files"
        else:
            return None, (
                f"{parts[0]!r} is ambiguous — {len(compiled)} compilable sources "
                f"({', '.join(sorted(compiled))}); name the artifact after its source"
            )

    target = candidates[0]
    lang = for_filename(target)
    if lang is None:  # unreachable: _compiled_sources only yields known languages
        return None, f"{target!r} has no registered language"
    tool = next((t for t in lang.toolchains if t.compile), None)
    if tool is None:
        return None, f"{lang.name} has no compiling toolchain"
    return CommandPlan(lang, tool, target, PHASE_ARTIFACT, stem), ""


# ---------------------------------------------------------------------------
# Source gate
# ---------------------------------------------------------------------------


def _gate_patterns(lang: Language) -> tuple[tuple[str, str], ...]:
    if lang.name == "bash":
        return lang.deny
    return _UNIVERSAL + lang.deny


@lru_cache(maxsize=256)
def _compiled_gate(lang_name: str) -> tuple[tuple[re.Pattern, str], ...]:
    lang = by_name(lang_name)
    if lang is None:
        return ()
    flags = re.IGNORECASE if lang.name == "bash" else 0
    return tuple((re.compile(p, flags), reason) for p, reason in _gate_patterns(lang))


def check_source(name: str, source: str, allow: frozenset[str] = frozenset()) -> str | None:
    """Pattern gate for one non-Python file. Returns a refusal reason, or None.
    A reason listed in `allow` (a stack's exemption, e.g. "requiring a system
    module" for an HTTP server lesson) is skipped.

    Python never reaches here — `code_runner` gates it on the AST, which is both
    stricter and free of the false positives a regex over source text invites.
    """
    lang = for_filename(name)
    if lang is None or lang.gate != "pattern" or not lang.executable:
        return None
    for pattern, reason in _compiled_gate(lang.name):
        if reason in allow:
            continue
        if pattern.search(source or ""):
            return f"{reason} is not allowed in executed code"
    return None


def executable_names() -> list[str]:
    return sorted(lang.name for lang in LANGUAGES if lang.executable)


def launcher_prefixes() -> list[str]:
    """Every accepted `cmd` prefix, for error messages and docs."""
    return sorted(
        " ".join(launcher)
        for lang in LANGUAGES
        for tool in lang.toolchains
        for launcher in tool.launchers
    )
