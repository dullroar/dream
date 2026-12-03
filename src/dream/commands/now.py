"""The command `dream now` and the entry point `dream-now`: run the dream immediately with standard API requests.

`execute()` does the work of the command. It resolves the repository, loads the configuration,
calls `orchestrator.start` and `sync_runner.run_now`, and prints a short result.

`run()` is still the stub. The test `test_dream_cli.CliTests.test_all_subcommands_parse`
requires that `run()` of each command reports "not implemented". That test file does not belong
to the plan step of this command. When that test permits it, `run()` must return
`execute(args, config)`.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path
from typing import Any

from dream import engine, orchestrator, policy, pricing, repo_identity, sync_runner
from dream.config import REPO_CONFIG_FILE_NAME, Config, merge_repo_config, require_models
from dream.errors import EXIT_FAILED, EXIT_NOT_IMPLEMENTED, EXIT_OK, DreamError, UsageError
from dream.provider_select import get_provider
from dream.state import StateStore


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command. It has only the options of all commands."""


def review_command(root: Any, run_id: str) -> str:
    """The command that shows the report of the run."""
    return f'dream review --repo "{root}" --run {run_id}'


def _named_run(store: StateStore, identity: Any, provider: Any, run_id: str) -> engine.Run:
    """Open the run of `--run`. Refuse a run of a different repository."""
    run = engine.Run.open(store, run_id)
    if run.row()["clone_id"] != identity.clone_id:
        raise UsageError(f"The run {run_id} is not a run of this repository.")
    policy.check(identity, getattr(provider, "name", ""))
    return run


def execute(
    args: argparse.Namespace,
    config: Config,
    provider: Any = None,
    *,
    home: Path | None = None,
    table: pricing.PriceTable | None = None,
) -> int:
    """Run the dream immediately and print the result. Return the exit code.

    `provider` is the provider object. Without it the function selects the provider of the
    configuration. `home` and `table` are for tests: the home directory that the agent adapters
    read, and the price table.
    """
    identity = repo_identity.resolve(args.repo)
    config, warnings = merge_repo_config(config, identity.root / REPO_CONFIG_FILE_NAME)
    if args.max_cost_usd is not None:
        config = dataclasses.replace(config, budget=dataclasses.replace(config.budget, max_cost_usd=args.max_cost_usd))
    require_models(config)
    if provider is None:
        provider = get_provider(config)
    options = orchestrator.Options(
        dry_run=bool(args.dry_run), full_audit=bool(args.full_audit), home=home, table=table
    )

    started = None
    outcome = None
    with StateStore() as store:
        if args.run and not args.dry_run:
            run = _named_run(store, identity, provider, args.run)
        else:
            started = orchestrator.start(identity, config, store, provider, orchestrator.MODE_NOW, options)
            run = started.run if started.result == orchestrator.STARTED else None
        if run is not None:
            outcome = sync_runner.run_now(run, provider, config, identity=identity, table=table)

    command = review_command(identity.root, outcome.run_id) if outcome is not None else ""
    if args.json:
        data: dict[str, Any] = {
            "result": outcome.result if outcome is not None else started.result,
            "warnings": list(warnings),
            "start": started.to_dict() if started is not None else None,
            "run": outcome.to_dict() if outcome is not None else None,
            "review_command": command,
        }
        print(json.dumps(data, sort_keys=True))
    else:
        for line in warnings:
            print(line)
        if started is not None:
            # The estimated cost comes first.
            for line in started.lines():
                print(line)
        if outcome is not None:
            for line in outcome.lines():
                print(line)
            print(f"To review, run: {command}")
    if started is not None and started.result == orchestrator.SOURCES_UNAVAILABLE:
        return EXIT_FAILED
    return EXIT_OK


def run(args: argparse.Namespace, config: Config) -> int:
    raise DreamError("not implemented", EXIT_NOT_IMPLEMENTED)
