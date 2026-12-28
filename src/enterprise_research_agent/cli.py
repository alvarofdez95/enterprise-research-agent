"""Command-line interface for Enterprise Research Agent."""

import argparse
import asyncio
import json
from collections.abc import Sequence

from pydantic import ValidationError

from enterprise_research_agent import __version__
from enterprise_research_agent.config import get_settings
from enterprise_research_agent.graph import run_research
from enterprise_research_agent.observability import configure_json_logging
from enterprise_research_agent.security import BudgetExceededError


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="enterprise-research-agent",
        description="Enterprise research agent with multi-source routing and verifiable citations.",
    )
    parser.add_argument(
        "query",
        nargs="?",
        help="Research question to investigate across configured sources.",
    )
    parser.add_argument(
        "--tenant-id",
        default=None,
        help="Optional tenant identifier propagated to retrieval tools.",
    )
    parser.add_argument(
        "--depth",
        choices=("standard", "deep"),
        default="standard",
        help="Research execution depth ('standard' single-pass or 'deep' multi-round).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="output_json",
        help="Emit the full structured ResearchRunResult as JSON instead of Markdown.",
    )
    parser.add_argument(
        "--audit-logs",
        action="store_true",
        help="Stream single-line JSON audit events during execution.",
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

    if args.query:
        try:
            settings = get_settings()
        except ValidationError as exc:
            print(f"Configuration error:\n{exc}")
            return 1

        if args.audit_logs:
            configure_json_logging(settings.log_level)

        try:
            result = asyncio.run(
                run_research(
                    args.query,
                    depth=args.depth,
                    settings=settings,
                    tenant_id=args.tenant_id,
                )
            )
        except BudgetExceededError as exc:
            print(f"Budget exceeded: {exc}")
            return 2

        if args.output_json:
            print(result.model_dump_json(indent=2))
        else:
            print(result.to_markdown())
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
