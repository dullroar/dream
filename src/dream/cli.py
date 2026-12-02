"""Command-line entry points. This file is a stub. Plan step 19-cli-grammar replaces it."""
from __future__ import annotations

import argparse
import sys

from dream import __version__
from dream.errors import EXIT_NOT_IMPLEMENTED


def build_parser(prog: str = "dream") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog, description="Memory maintenance for one Git repository.")
    parser.add_argument("--version", action="version", version=f"{prog} {__version__}")
    return parser


def main(argv: list[str] | None = None, prog: str = "dream") -> int:
    build_parser(prog).parse_args(argv)
    print(f"{prog}: not implemented yet", file=sys.stderr)
    return EXIT_NOT_IMPLEMENTED


def main_now(argv: list[str] | None = None) -> int:
    return main(argv, prog="dream-now")
