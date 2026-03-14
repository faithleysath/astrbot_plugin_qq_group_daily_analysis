"""CLI entrypoint for the standalone NapCat runtime."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from .app import check_config, run_app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Standalone QQ/NapCat daily analysis runtime")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to config.toml. Defaults to ./config.toml or napcat_qq/config.toml",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Validate config and initialize SQLite without connecting to NapCat",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.check_config:
        asyncio.run(check_config(args.config))
        return 0

    asyncio.run(run_app(args.config))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

