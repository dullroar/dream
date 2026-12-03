"""The command `dream review`: show the report and the patch of a run.

`execute()` does the work of the command. It calls `dream.review.review_run()`, which writes
`report.md`, `actions.json` and `proposed.patch` into the directory of the run. Then it prints
the path of the report. With `--json` it prints the action manifest. With `--dry-run` it writes
nothing.

`--approve ID[,ID...]` and `--reject ID[,ID...]` record the decisions of the user in the action
manifest. A rejected action is not in the patch.

`run()` is still the stub. The test `test_dream_cli.CliTests.test_all_subcommands_parse`
requires that `run()` of each command reports "not implemented". That test file does not belong
to the plan step of this command. When that test permits it, `run()` must return
`execute(args, config)`.
"""
from __future__ import annotations

import argparse
import json
from typing import Any

from dream import engine, repo_identity, review
from dream.config import Config
from dream.errors import EXIT_NOT_IMPLEMENTED, EXIT_OK, DreamError, UsageError
from dream.state import StateStore


def _id_list(text: str) -> list[str]:
    """Parse `ID[,ID...]`. Keep the order. Remove an identifier that occurs a second time."""
    items: list[str] = []
    for part in text.split(","):
        name = part.strip()
        if not name:
            raise argparse.ArgumentTypeError("the list has an empty action identifier")
        if name not in items:
            items.append(name)
    return items


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command."""
    parser.add_argument(
        "--approve",
        metavar="ID[,ID...]",
        type=_id_list,
        default=None,
        help="Record the approval of these actions. `dream apply` applies approved actions only.",
    )
    parser.add_argument(
        "--reject",
        metavar="ID[,ID...]",
        type=_id_list,
        default=None,
        help="Record the rejection of these actions. A rejected action is not in the patch.",
    )


def select_run(store: StateStore, clone_id: str, run_id: str | None) -> dict[str, Any]:
    """Return the row of the run to review.

    With `run_id`, the run must belong to the clone. Without it, the function selects the newest
    run of the clone that is ready for review. If there is none, it selects the newest run.
    """
    if run_id is not None:
        row = store.get_run(run_id)
        if row is None or row["clone_id"] != clone_id:
            raise UsageError(f"This repository has no run {run_id}.")
        return row
    rows = store.list_runs(clone_id)
    if not rows:
        raise DreamError("This repository has no run. Start a dream first.")
    ready = [row for row in rows if row["state"] == engine.READY_FOR_REVIEW]
    return (ready or rows)[-1]


def execute(args: argparse.Namespace, config: Config) -> int:
    """Write the review of the run and print the report path, or the manifest with `--json`."""
    identity = repo_identity.resolve(args.repo)
    dry_run = bool(args.dry_run)
    with StateStore() as store:
        row = select_run(store, identity.clone_id, args.run)
        run = engine.Run.open(store, row["run_id"])
        files = review.review_run(
            run,
            approve=getattr(args, "approve", None) or (),
            reject=getattr(args, "reject", None) or (),
            write=not dry_run,
        )
    if args.json:
        print(json.dumps(files.data, sort_keys=True))
    else:
        result = review.RESULT_TEXTS[files.result]
        if dry_run:
            print(f"Dry run. The tool wrote nothing. Result of the run {run.run_id}: {result}.")
            print(f"The report would be: {files.report}")
        else:
            print(f"Result of the run {run.run_id}: {result}.")
            print(f"Report: {files.report}")
            print(f"Action manifest: {files.manifest}")
            print(f"Patch: {files.patch}")
    return EXIT_OK


def run(args: argparse.Namespace, config: Config) -> int:
    raise DreamError("not implemented", EXIT_NOT_IMPLEMENTED)
