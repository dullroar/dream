"""The command `dream status`: show the runs and their states.

`execute()` lists the pending and the completed runs of the repository. With `--all` it
lists them for each authorized repository. It reads only the local state store. It makes
no provider call.
"""
from __future__ import annotations

import argparse
import json
from typing import Any

from dream import batch_runner, engine, policy, repo_identity
from dream.config import Config
from dream.errors import EXIT_OK
from dream.state import StateStore


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command."""
    parser.add_argument("--all", action="store_true", help="Show the runs of all authorized repositories.")


def _describe(store: StateStore, row: dict[str, Any]) -> dict[str, Any]:
    phases = {item["phase"]: item["state"] for item in store.list_phases(row["run_id"])}
    return {
        "run_id": row["run_id"],
        "clone_id": row["clone_id"],
        "repo_root": row["repo_root"],
        "mode": row["mode"],
        "provider": row["provider"],
        "state": row["state"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "phases": phases,
        "pending": row["state"] in batch_runner.UNFINISHED_RUN_STATES,
    }


def list_runs(store: StateStore, clone_ids: list[str]) -> list[dict[str, Any]]:
    """Return the runs of the clones, oldest first."""
    found = []
    for clone_id in clone_ids:
        found.extend(_describe(store, row) for row in store.list_runs(clone_id))
    return found


def execute(args: argparse.Namespace, config: Config) -> int:
    """Print the runs. Return the exit code."""
    if getattr(args, "all", False):
        clone_ids = sorted(policy.load())
    else:
        clone_ids = [repo_identity.resolve(args.repo).clone_id]
    with StateStore() as store:
        runs = list_runs(store, clone_ids)
    if args.run:
        runs = [item for item in runs if item["run_id"] == args.run]
    pending = [item for item in runs if item["pending"]]
    completed = [item for item in runs if not item["pending"]]
    if args.json:
        print(json.dumps({"pending": pending, "completed": completed}, sort_keys=True))
        return EXIT_OK
    for title, items in (("Pending runs", pending), ("Completed runs", completed)):
        print(f"{title}: {len(items)}")
        for item in items:
            phase_text = ", ".join(f"{name}={state}" for name, state in item["phases"].items()) or "no phase"
            print(f"  {item['run_id']}  {item['state']}  {item['mode']}  {item['repo_root']}  ({phase_text})")
    if not runs:
        print("No run.")
    elif any(item["state"] == engine.READY_FOR_REVIEW for item in runs):
        print("To review a run, run: dream review --run RUN_ID")
    return EXIT_OK


def run(args: argparse.Namespace, config: Config) -> int:
    return execute(args, config)
