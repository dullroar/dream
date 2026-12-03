"""The command `dream authorize`: permit, or stop, the submission of this repository to a provider.

`execute()` does the work of the command. It calls `policy.authorize` or `policy.revoke` for the
repository. Before it writes, it shows what the tool will send and to which provider.

`run()` is still the stub. The test `test_dream_cli.CliTests.test_all_subcommands_parse`
requires that `run()` of each command reports "not implemented". That test file does not belong
to the plan step of this command. When that test permits it, `run()` must return
`execute(args, config)`.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
from typing import Any

from dream import policy, repo_identity
from dream.config import PROVIDERS, REPO_CONFIG_FILE_NAME, Config, merge_repo_config
from dream.errors import EXIT_NOT_IMPLEMENTED, EXIT_OK, DreamError, UsageError
from dream.policy import CLASSIFICATIONS

# The configuration sources that read session transcripts of an agent.
_AGENT_SOURCES = ("claude_code", "codex", "copilot")


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command."""
    parser.add_argument(
        "--provider",
        metavar="NAME",
        action="append",
        choices=PROVIDERS,
        default=None,
        help="A provider to permit: " + " or ".join(PROVIDERS) + ". Repeat the option for more providers.",
    )
    parser.add_argument(
        "--classification",
        choices=CLASSIFICATIONS,
        default=None,
        help="The classification of the repository.",
    )
    parser.add_argument("--allow-transcripts", action="store_true", help="Permit the session transcripts as a source.")
    parser.add_argument("--revoke", action="store_true", help="Remove the authorization of the repository.")


def summary_lines(
    identity: Any, config: Config, providers: tuple[str, ...], classification: str, transcripts: bool
) -> list[str]:
    """The lines that show what the tool will send and to which provider."""
    enabled = [field.name for field in dataclasses.fields(config.sources) if getattr(config.sources, field.name)]
    history = transcripts and config.repository.include_session_history and any(
        name in enabled for name in _AGENT_SOURCES
    )
    return [
        f"Repository: {identity.root}",
        f"Clone identifier: {identity.clone_id}",
        "Provider that gets the data: " + ", ".join(providers),
        f"Classification: {classification}",
        "The tool will send text from these sources of this repository: " + (", ".join(enabled) or "none") + ".",
        "Session transcripts of the agents: " + ("permitted." if history else "not permitted. The tool does not send them."),
        "The tool removes secret-like values before it sends text. It sends no data of another repository.",
    ]


def execute(args: argparse.Namespace, config: Config) -> int:
    """Write or remove the authorization of the repository. Return the exit code."""
    identity = repo_identity.resolve(args.repo)
    dry_run = bool(args.dry_run)

    if args.revoke:
        if args.provider or args.classification or args.allow_transcripts:
            raise UsageError("--revoke removes the full authorization. Do not use it with other options of this command.")
        present = policy.find(identity.clone_id) is not None
        removed = False if dry_run else policy.revoke(identity.clone_id)
        if args.json:
            print(json.dumps({"clone_id": identity.clone_id, "revoked": removed, "dry_run": dry_run}, sort_keys=True))
        elif dry_run:
            print("Dry run. " + ("The command would remove the authorization." if present else "There is no authorization to remove."))
        elif removed:
            print(f"The authorization of {identity.root} is removed. The tool sends no data of this repository.")
        else:
            print(f"There was no authorization for {identity.root}. Nothing changed.")
        return EXIT_OK

    providers = tuple(dict.fromkeys(args.provider or ([config.models.provider] if config.models.provider else [])))
    if not providers:
        raise UsageError("Name the provider to permit with --provider. The providers are: " + ", ".join(PROVIDERS) + ".")
    if args.classification is None:
        raise UsageError("Give the classification of the repository with --classification: " + ", ".join(CLASSIFICATIONS) + ".")
    merged, _ = merge_repo_config(config, identity.root / REPO_CONFIG_FILE_NAME)
    sources = (policy.SOURCE_TRANSCRIPTS,) if args.allow_transcripts else ()

    # Show what will be sent to which provider before the write.
    if not args.json:
        for line in summary_lines(identity, merged, providers, args.classification, bool(args.allow_transcripts)):
            print(line)
    if dry_run:
        if args.json:
            print(json.dumps({"clone_id": identity.clone_id, "providers": list(providers), "dry_run": True}, sort_keys=True))
        else:
            print("Dry run. The tool did not write the authorization.")
        return EXIT_OK

    entry = policy.authorize(identity, providers, args.classification, sources)
    if args.json:
        print(json.dumps(dataclasses.asdict(entry), sort_keys=True))
    else:
        print(f"The authorization is written to {policy.policy_path().name} with the date {entry.date}.")
        print("To remove it, run the same command with --revoke.")
    return EXIT_OK


def run(args: argparse.Namespace, config: Config) -> int:
    raise DreamError("not implemented", EXIT_NOT_IMPLEMENTED)
