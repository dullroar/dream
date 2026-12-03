"""The command `dream authorize`: permit, or stop, the submission of this repository to a provider.

This file is a stub. A later plan step fills it.
"""
from __future__ import annotations

import argparse

from dream.config import PROVIDERS, Config
from dream.errors import EXIT_NOT_IMPLEMENTED, DreamError
from dream.policy import CLASSIFICATIONS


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


def run(args: argparse.Namespace, config: Config) -> int:
    raise DreamError("not implemented", EXIT_NOT_IMPLEMENTED)
