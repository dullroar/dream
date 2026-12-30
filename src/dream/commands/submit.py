"""The command `dream submit`: submit a dream for the repository with the Batch API.

`execute()` starts or resumes a run with `orchestrator.start`, submits the first phase that
is ready and returns at once. It does not wait for the provider. It prints the run id and
the real state. `dream collect` gets the results later.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path
from typing import Any

from dream import batch_runner, engine, orchestrator, pricing, repo_identity
from dream.config import REPO_CONFIG_FILE_NAME, Config, for_clone, merge_repo_config, require_models
from dream.errors import EXIT_FAILED, EXIT_OK, UsageError
from dream.provider_select import get_provider
from dream.state import StateStore


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command. It has only the options of all commands."""


def _named_run(store: StateStore, identity: Any, run_id: str) -> engine.Run:
    run = engine.Run.open(store, run_id)
    if run.row()["clone_id"] != identity.clone_id:
        raise UsageError(f"The run {run_id} is not a run of this repository.")
    return run


def execute(
    args: argparse.Namespace,
    config: Config,
    provider: Any = None,
    *,
    home: Path | None = None,
    table: pricing.PriceTable | None = None,
) -> int:
    """Submit the dream and print the result. Return the exit code.

    `provider` is the provider object. Without it the function selects the provider of the
    configuration. `home` and `table` are for tests.
    """
    identity = repo_identity.resolve(args.repo)
    config = for_clone(config, identity.clone_id)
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
            run = _named_run(store, identity, args.run)
        else:
            started = orchestrator.start(identity, config, store, provider, orchestrator.MODE_BATCH, options)
            run = started.run if started.result == orchestrator.STARTED else None
        if run is not None:
            outcome = batch_runner.advance(run, provider, config, identity=identity, table=table, poll=False)

    if args.json:
        data: dict[str, Any] = {
            "result": outcome.outcome if outcome is not None else started.result,
            "warnings": list(warnings),
            "start": started.to_dict() if started is not None else None,
            "run": outcome.to_dict() if outcome is not None else None,
        }
        print(json.dumps(data, sort_keys=True))
    else:
        for line in warnings:
            print(line)
        if started is not None:
            for line in started.lines():
                print(line)
        if outcome is not None:
            for line in outcome.lines():
                print(line)
            if outcome.state in batch_runner.UNFINISHED_RUN_STATES:
                print(f'To get the results later, run: dream collect --repo "{identity.root}"')
    if started is not None and started.result == orchestrator.SOURCES_UNAVAILABLE:
        return EXIT_FAILED
    return EXIT_OK


def run(args: argparse.Namespace, config: Config) -> int:
    return execute(args, config)
