"""The command `dream collect`: get the results of the provider and advance the phases that are ready.

This file is a stub. A later plan step fills it.
"""
from __future__ import annotations

import argparse

from dream.config import Config
from dream.errors import EXIT_NOT_IMPLEMENTED, DreamError


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command."""
    parser.add_argument("--all", action="store_true", help="Collect the runs of all authorized repositories.")


def run(args: argparse.Namespace, config: Config) -> int:
    raise DreamError("not implemented", EXIT_NOT_IMPLEMENTED)
