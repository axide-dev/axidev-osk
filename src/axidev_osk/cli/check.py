"""``axidev-osk check``: explore a config's states and report every problem found."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path


def register_command(parser: argparse.ArgumentParser) -> None:
    """Set up the ``check`` command, which checks one config."""

    parser.add_argument(
        "config",
        nargs="?",
        type=Path,
        help="the config file to check; by default, the first one the keyboard would load",
    )
    parser.add_argument(
        "--depth",
        type=_depth,
        help="how many state units may differ from the start; overrides every profile's check_depth",
    )
    parser.set_defaults(handler=run_check)


def _depth(text: str) -> int:
    depth = int(text)
    if depth < 0:
        raise argparse.ArgumentTypeError("the depth must be at least 0")
    return depth


def run_check(namespace: argparse.Namespace, argv: Sequence[str]) -> int:
    """Print which config is checked, its problems, and how many states were explored; return 1 on a problem."""

    del argv
    # Imported here so the parser stays free of the engine; nothing starts the GUI.
    from ..config_check import check_source, format_report
    from ..config_files import config_sources, file_source

    source = config_sources()[0] if namespace.config is None else file_source(namespace.config.absolute())
    print(f"Checking {source.name}")
    report = check_source(source, namespace.depth)
    print(format_report(report))
    return 0 if report.ok else 1
