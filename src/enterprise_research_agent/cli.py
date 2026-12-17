"""Command-line interface for Enterprise Research Agent."""

import argparse
import json
from collections.abc import Sequence

from pydantic import ValidationError

from enterprise_research_agent import __version__
from enterprise_research_agent.config import get_settings


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="enterprise-research-agent",
        description="Enterprise research agent with multi-source routing and verifiable citations.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Validate active configuration and print a redacted diagnostic summary.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Execute CLI command and return a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.check_config:
        try:
            settings = get_settings()
        except ValidationError as exc:
            print(f"Configuration error:\n{exc}")
            return 1
        print(json.dumps(settings.public_summary(), indent=2))
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
