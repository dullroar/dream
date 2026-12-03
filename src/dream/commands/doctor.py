"""The command `dream doctor`: examine the configuration, the credentials, the sources and the installation.

This file is a stub. A later plan step fills it.
"""
from __future__ import annotations

import argparse

from dream.config import Config
from dream.errors import EXIT_NOT_IMPLEMENTED, DreamError


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command. It has only the options of all commands."""


def run(args: argparse.Namespace, config: Config) -> int:
    raise DreamError("not implemented", EXIT_NOT_IMPLEMENTED)
