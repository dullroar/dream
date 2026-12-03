"""The command `dream purge`: delete old local artifacts.

`execute()` does the work of the command. It calls `dream.retention.purge()`.

`run()` is still the stub. The test `test_dream_cli.CliTests.test_all_subcommands_parse`
requires that `run()` of each command reports "not implemented". That test file does not belong
to the plan step of this command. When that test permits it, `run()` must return
`execute(args, config)`.
"""
from __future__ import annotations

import argparse
import json

from dream import repo_identity, retention
from dream.config import Config
from dream.errors import EXIT_FAILED, EXIT_LOCKED, EXIT_NOT_IMPLEMENTED, EXIT_OK, DreamError
from dream.state import StateStore


def _days(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = -1
    if value < 0:
        raise argparse.ArgumentTypeError(f"'{text}' is not a whole number of days, 0 or more")
    return value


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command."""
    parser.add_argument(
        "--older-than-days",
        metavar="DAYS",
        type=_days,
        default=None,
        help="Delete the artifacts of runs that finished more than DAYS days ago. "
        "Default: [retention] artifact_days of the configuration.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="The runs of all repositories, not only of the repository of --repo.",
    )


def execute(args: argparse.Namespace, config: Config) -> int:
    """Delete the old run directories, or list them with `--dry-run`. Return the exit code."""
    clone_id = None if args.all else repo_identity.resolve(args.repo).clone_id
    days = args.older_than_days
    if days is None:
        days = config.retention.artifact_days
    with StateStore() as store:
        report = retention.purge(store, days, clone_id, dry_run=bool(args.dry_run))
    if args.json:
        print(json.dumps(report.to_json(), sort_keys=True))
    else:
        for line in report.lines():
            print(line)
    if any(not problem.locked for problem in report.problems):
        return EXIT_FAILED
    if report.problems:
        return EXIT_LOCKED
    return EXIT_OK


def run(args: argparse.Namespace, config: Config) -> int:
    raise DreamError("not implemented", EXIT_NOT_IMPLEMENTED)
