"""The command `dream collect`: get the results of the provider and advance the phases that are ready.

`execute()` holds the collect lock. It collects the unfinished batch runs of the current
repository, or with `--all` of each authorized repository. A failure of one run does not
stop the other runs. A second call for the same state changes nothing and submits nothing.
Thus a scheduler can run the command at any time.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path
from typing import Any, Callable

from dream import batch_runner, engine, locks, policy, pricing, repo_identity
from dream.config import REPO_CONFIG_FILE_NAME, Config, for_clone, merge_repo_config
from dream.errors import EXIT_FAILED, EXIT_OK, DreamError
from dream.provider_select import get_provider
from dream.state import StateStore


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command."""
    parser.add_argument("--all", action="store_true", help="Collect the runs of all authorized repositories.")


def _provider_for(config: Config, name: str) -> Any:
    return get_provider(dataclasses.replace(config, models=dataclasses.replace(config.models, provider=name)))


def _runs(store: StateStore, args: argparse.Namespace) -> list[dict[str, Any]]:
    if getattr(args, "all", False):
        clone_ids = sorted(policy.load())
    else:
        clone_ids = [repo_identity.resolve(args.repo).clone_id]
    rows = []
    for clone_id in clone_ids:
        for row in store.list_runs(clone_id):
            if row["mode"] != batch_runner.MODE_BATCH or row["state"] not in batch_runner.UNFINISHED_RUN_STATES:
                continue
            if args.run and row["run_id"] != args.run:
                continue
            rows.append(row)
    return rows


def _config_for(config: Config, root: str) -> Config:
    if not root:
        return config
    path = Path(root) / REPO_CONFIG_FILE_NAME
    merged, _ = merge_repo_config(config, path)
    return merged


def execute(
    args: argparse.Namespace,
    config: Config,
    provider: Any = None,
    *,
    provider_factory: Callable[[Config, str], Any] | None = None,
    table: pricing.PriceTable | None = None,
) -> int:
    """Collect the runs and print the result of each. Return the exit code.

    `provider` is one provider object for all runs (for tests). Without it the function
    makes the provider of each run with `provider_factory`.
    """
    factory = provider_factory or _provider_for
    reports: list[dict[str, Any]] = []
    with locks.collect_lock():
        with StateStore() as store:
            for row in _runs(store, args):
                report: dict[str, Any] = {"run_id": row["run_id"], "repo_root": row["repo_root"]}
                try:
                    run_config = _config_for(for_clone(config, row["clone_id"]), row["repo_root"] or "")
                    if args.max_cost_usd is not None:
                        run_config = dataclasses.replace(
                            run_config,
                            budget=dataclasses.replace(run_config.budget, max_cost_usd=args.max_cost_usd),
                        )
                    run_provider = provider if provider is not None else factory(run_config, row["provider"] or "")
                    result = batch_runner.collect(
                        engine.Run.open(store, row["run_id"]), run_provider, run_config, table=table
                    )
                    report.update(result.to_dict())
                    report["lines"] = result.lines()
                except DreamError as exc:
                    # One failure does not stop the other runs.
                    report.update({"error": str(exc), "exit_code": exc.exit_code})
                reports.append(report)

    failed = [item for item in reports if "error" in item]
    if args.json:
        print(json.dumps({"runs": [{k: v for k, v in item.items() if k != "lines"} for item in reports]}, sort_keys=True))
    else:
        if not reports:
            print("No unfinished batch run to collect.")
        for item in reports:
            if "error" in item:
                print(f"Run: {item['run_id']}")
                print(f"Error: {item['error']}")
            else:
                for line in item["lines"]:
                    print(line)
    return EXIT_FAILED if failed else EXIT_OK


def run(args: argparse.Namespace, config: Config) -> int:
    return execute(args, config)
