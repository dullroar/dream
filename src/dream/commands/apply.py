"""The command `dream apply`: apply the approved actions after a new validation.

This file is a stub. A later plan step fills it.
"""
from __future__ import annotations

import argparse

from dream.config import Config
from dream.errors import EXIT_NOT_IMPLEMENTED, DreamError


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


def run(args: argparse.Namespace, config: Config) -> int:
    raise DreamError("not implemented", EXIT_NOT_IMPLEMENTED)
