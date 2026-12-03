"""The command `dream cancel`: cancel a run that is not complete.

`execute()` asks the provider to cancel each open batch of the run, then reads the state of
each batch and reports the real outcome. Cost that already accrued can remain. A cancel
does not delete data at the provider.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
from typing import Any

from dream import batch_runner, engine, orchestrator, pricing, repo_identity
from dream.config import Config
from dream.errors import EXIT_OK, UsageError
from dream.provider_select import get_provider
from dream.state import StateStore


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command. It has only the options of all commands."""


def execute(
    args: argparse.Namespace,
    config: Config,
    provider: Any = None,
    *,
    table: pricing.PriceTable | None = None,
) -> int:
    """Cancel the run and print the real outcome. Return the exit code."""
    identity = repo_identity.resolve(args.repo)
    with StateStore() as store:
        if args.run:
            run = engine.Run.open(store, args.run)
            if run.row()["clone_id"] != identity.clone_id:
                raise UsageError(f"The run {args.run} is not a run of this repository.")
        else:
            row = orchestrator.find_unfinished_run(store, identity)
            if row is None:
                raise UsageError("This worktree has no unfinished run to cancel.")
            run = engine.Run.open(store, row["run_id"])
        if run.row()["mode"] != batch_runner.MODE_BATCH:
            raise UsageError(f"The run {run.run_id} is not a batch run. Only a batch run can be cancelled.")
        if args.dry_run:
            print(f"Dry run. The tool would cancel the run {run.run_id}. It sent nothing.")
            return EXIT_OK
        if provider is None:
            name = run.row()["provider"] or config.models.provider
            provider = get_provider(dataclasses.replace(config, models=dataclasses.replace(config.models, provider=name)))
        result = batch_runner.cancel(run, provider, config, table=table)
    if args.json:
        print(json.dumps(result.to_dict(), sort_keys=True))
    else:
        for line in result.lines():
            print(line)
    return EXIT_OK


def run(args: argparse.Namespace, config: Config) -> int:
    return execute(args, config)
