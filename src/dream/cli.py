"""Command-line entry points and the command grammar.

Grammar:

    dream [COMMAND] [OPTION...]
    dream-now [OPTION...]
    dream --version | dream --help | dream COMMAND --help

Rules:

1. COMMAND, if present, is the first argument. It is one of:
   submit, status, collect, review, apply, cancel, doctor, purge, authorize, now, kickoff.
2. If the first argument is not a command, the command is `submit`. Thus `dream` is the same
   as `dream submit`, and `dream --dry-run` is the same as `dream submit --dry-run`.
3. `dream-now` is the same as `dream now`. `dream-now` takes options only, not a command.
4. There are no positional arguments after the command. All other arguments are options.
   A repository path is always `--repo PATH`. A word that is not a command and not the value
   of an option is an error.
5. Options do not have short forms or abbreviations, with the exception of `-h` for `--help`.

Options of all commands:

    --repo PATH          The target repository. Default: the current directory.
    --run RUN_ID         The run to use. Default: the command selects the run.
    --json               Write the result as JSON to stdout.
    --dry-run            Show what the command would do. Send nothing and change nothing.
    --max-cost-usd USD   The cost ceiling of this call. It is a finite number, 0 or more.
    --full-audit         Read all sources again, not only the changes since the last dream.

Options of one command:

    status, collect:  --all                 All authorized repositories.
    apply:            --actions ID[,ID...]  The actions to apply.
                      --all-approved        Apply all approved actions.
                      (`--actions` and `--all-approved` exclude each other.)
    authorize:        --provider NAME       A provider to permit. Repeat it for more providers.
                      --classification personal|work|public
                      --allow-transcripts   Permit the session transcripts as a source.
                      --revoke              Remove the authorization of the repository.

Exit codes: see `dream.errors`. A failure prints its message to stderr. With `--json`, a failure
prints one JSON object `{"error": MESSAGE, "exit_code": CODE}` to stdout and nothing to stderr.

Each command is a module in `dream.commands` with two functions:
`configure(parser)` adds the options of that command, and `run(args, config) -> int` does the work.
The `args` namespace has `command` (the command name), `prog`, `repo` (a `pathlib.Path`), `run`,
`json`, `dry_run`, `max_cost_usd` (a float or None), `full_audit` and the options of the command.
"""
from __future__ import annotations

import argparse
import importlib
import json
import math
import sys
from pathlib import Path
from types import ModuleType

from dream import __version__
from dream.config import Config, load_config
from dream.errors import DreamError, UsageError

DEFAULT_COMMAND = "submit"
NOW_COMMAND = "now"
NOW_PROG = "dream-now"

# The command names, in the sequence of the help text. Each name is a module in dream.commands.
COMMANDS: dict[str, str] = {
    "submit": "Submit a dream for the repository with the Batch API. This is the default command.",
    "status": "Show the runs and their states.",
    "collect": "Get the results of the provider and advance the phases that are ready.",
    "review": "Show the report and the patch of a run.",
    "apply": "Apply the approved actions after a new validation.",
    "cancel": "Cancel a run that is not complete.",
    "doctor": "Examine the configuration, the credentials, the sources and the installation.",
    "purge": "Delete old local artifacts.",
    "authorize": "Permit, or stop, the submission of this repository to a provider.",
    "now": "Run the dream immediately with standard API requests.",
    "kickoff": "Inventory repository readiness or verify a prepared kickoff branch.",
}

_TOP_LEVEL_OPTIONS = ("-h", "--help", "--version")


class _Parser(argparse.ArgumentParser):
    """A parser that raises UsageError. It does not exit, so that `main` reports all errors in one way."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str):
        raise UsageError(f"{message}\n{self.format_usage().rstrip()}")


def command_module(name: str) -> ModuleType:
    """Return the module of one command."""
    if name not in COMMANDS:
        raise UsageError(f"'{name}' is not a command. The commands are: {', '.join(COMMANDS)}.")
    return importlib.import_module(f"dream.commands.{name}")


def _cost(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(f"'{text}' is not a finite number, 0 or more")
    return value


def _run_id(text: str) -> str:
    if not text.strip() or text.startswith("-"):
        raise argparse.ArgumentTypeError("the run identifier is empty or starts with '-'")
    return text


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("options of all commands")
    group.add_argument("--repo", metavar="PATH", type=Path, default=None, help="The target repository. Default: the current directory.")
    group.add_argument("--run", metavar="RUN_ID", type=_run_id, default=None, help="The run to use.")
    group.add_argument("--json", action="store_true", help="Write the result as JSON to stdout.")
    group.add_argument("--dry-run", action="store_true", help="Show what the command would do. Send nothing and change nothing.")
    group.add_argument("--max-cost-usd", metavar="USD", type=_cost, default=None, help="The cost ceiling of this call.")
    group.add_argument("--full-audit", action="store_true", help="Read all sources again, not only the changes since the last dream.")


def _configure_command(parser: argparse.ArgumentParser, name: str) -> None:
    _add_common_options(parser)
    command_module(name).configure(parser)
    parser.set_defaults(command=name)


def build_parser(prog: str = "dream") -> argparse.ArgumentParser:
    """Build the parser. For `dream-now` the parser has the options of `now` and no subcommands."""
    version = f"{prog} {__version__}"
    if prog == NOW_PROG:
        parser = _Parser(prog=prog, description=COMMANDS[NOW_COMMAND] + " The same as `dream now`.")
        parser.add_argument("--version", action="version", version=version)
        _configure_command(parser, NOW_COMMAND)
        return parser
    parser = _Parser(
        prog=prog,
        description="Memory maintenance for one Git repository. With no command, the command is `submit`.",
    )
    parser.add_argument("--version", action="version", version=version)
    subparsers = parser.add_subparsers(metavar="COMMAND", title="commands")
    for name, text in COMMANDS.items():
        _configure_command(subparsers.add_parser(name, help=text, description=text), name)
    return parser


def parse_args(argv: list[str] | None = None, prog: str = "dream") -> argparse.Namespace:
    """Parse the arguments. Raise UsageError for arguments that do not agree with the grammar."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if prog != NOW_PROG and not (arguments and (arguments[0] in COMMANDS or arguments[0] in _TOP_LEVEL_OPTIONS)):
        arguments.insert(0, DEFAULT_COMMAND)
    args = build_parser(prog).parse_args(arguments)
    args.prog = prog
    args.repo = Path.cwd() if args.repo is None else args.repo
    return args


def _wants_json(argv: list[str]) -> bool:
    return "--json" in argv


def main(argv: list[str] | None = None, prog: str = "dream") -> int:
    """Run one command. Return the exit code."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        args = parse_args(arguments, prog)
        config = Config() if args.command == "kickoff" else load_config()
        return int(command_module(args.command).run(args, config) or 0)
    except DreamError as exc:
        if _wants_json(arguments):
            print(json.dumps({"error": str(exc), "exit_code": exc.exit_code}))
        else:
            print(f"{prog}: {exc}", file=sys.stderr)
        return exc.exit_code


def main_now(argv: list[str] | None = None) -> int:
    """The entry point `dream-now`. It is the same as `dream now`."""
    return main(argv, prog=NOW_PROG)
