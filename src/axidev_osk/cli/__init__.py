"""Command-line entry point: start the keyboard with options, or run a headless administration command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from . import check, linux


def build_parser() -> argparse.ArgumentParser:
    """Build the Axidev OSK command parser without importing the GUI runtime."""

    parser = argparse.ArgumentParser(prog="axidev-osk")
    parser.add_argument(
        "--context",
        metavar="ENTRY,...",
        help="start the keyboard and give its profile these comma-separated entries, after those of AXIDEV_OSK_CONTEXT",
    )
    platforms = parser.add_subparsers(dest="platform", metavar="{linux,check}")
    linux.register_commands(platforms.add_parser("linux", help="manage Linux integration"))
    check.register_command(
        platforms.add_parser(
            "check",
            help="find configuration problems in the bundled config",
            description="Explore the states the bundled config's callbacks reach and report every problem found.",
        )
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Start the keyboard with the given options, or dispatch one headless command."""

    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["internal"]:
        from . import internal

        return internal.main(args[1:])
    parser = build_parser()
    namespace = parser.parse_args(args)
    if namespace.platform is None:
        if namespace.context is None:
            parser.error("a command or --context is required")
        from ..app import main as app_main

        return app_main(context=namespace.context)
    if namespace.context is not None:
        parser.error("--context only applies when starting the keyboard")
    return namespace.handler(namespace, args)


__all__ = ["build_parser", "main"]
