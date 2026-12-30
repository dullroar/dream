"""The command `dream apply`: apply the approved actions after a new validation.

`execute()` does the work of the command. It finds the run, then calls `dream.apply.apply()`
with the selected actions (`--actions ID[,ID...]` or `--all-approved`). It prints the changed
files, the rollback instructions and the warnings. With `--json` it prints the result as JSON.
With `--dry-run` it does all checks and writes nothing.

The command never runs `git add`, `git commit` or `git push`.
"""
from __future__ import annotations

import argparse
import json

from dream import apply as apply_module
from dream import engine, repo_identity
from dream.commands.review import select_run
from dream.config import Config, for_clone
from dream.errors import EXIT_OK
from dream.state import StateStore


def action_ids(text: str) -> list[str]:
    """Change `ID[,ID...]` into a list of identifiers. An identifier occurs one time in the result."""
    ids = [part.strip() for part in text.split(",")]
    if not all(ids):
        raise argparse.ArgumentTypeError("write the action identifiers as ID[,ID...] with no empty identifier")
    return list(dict.fromkeys(ids))


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--actions", metavar="ID[,ID...]", type=action_ids, default=None, help="The actions to apply.")
    group.add_argument("--all-approved", action="store_true", help="Apply all approved actions.")


def _print_result(result: apply_module.ApplyResult) -> None:
    if result.dry_run:
        print(f"Dry run. The tool wrote nothing. The checks of the run {result.run_id} passed.")
        if result.head_changed:
            print("HEAD changed after the dream. The hash of each target is the same, thus the apply can continue.")
        return
    print(f"Applied {len(result.applied)} action(s) of the run {result.run_id}: {', '.join(result.applied)}")
    for item in result.files:
        print(f"- {item['path']}: before {item['before'] or 'none'}, after {item['after'] or 'none'}")
    if result.head_changed:
        print("HEAD changed after the dream. The hash of each target was the same, thus the tool applied the actions.")
    print("Rollback:")
    for line in result.rollback:
        print(f"  {line}")
    for warning in result.link_warnings:
        print(f"Warning {warning['code']} in {warning['path']}: {warning['message']}")
    for warning in result.index_warnings:
        print(f"Warning: {warning['message']}")
    print(f"Run state: {result.run_state}.")


def execute(args: argparse.Namespace, config: Config) -> int:
    """Apply the selected actions and print the result."""
    identity = repo_identity.resolve(args.repo if args.repo is not None else ".")
    with StateStore() as store:
        row = select_run(store, identity.clone_id, args.run)
        run = engine.Run.open(store, row["run_id"])
        result = apply_module.apply(
            run,
            getattr(args, "actions", None),
            identity,
            all_approved=bool(getattr(args, "all_approved", False)),
            config=for_clone(config, identity.clone_id),
            dry_run=bool(getattr(args, "dry_run", False)),
        )
    if args.json:
        print(json.dumps(result.to_dict(), sort_keys=True))
    else:
        _print_result(result)
    return EXIT_OK


def run(args: argparse.Namespace, config: Config) -> int:
    return execute(args, config)
