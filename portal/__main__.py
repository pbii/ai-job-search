"""Run the portal with ``python -m portal``."""

from __future__ import annotations

import argparse
import sys

from .server import PortalError, serve


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m portal",
        description="Jalankan portal web lamarin.ai lokal.",
    )
    parser.add_argument("--host", help="host default dari JOBSEARCH_PORTAL_HOST")
    parser.add_argument("--port", type=int, help="port default dari JOBSEARCH_PORTAL_PORT")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        serve(host=args.host, port=args.port)
    except PortalError as exc:
        print(f"portal: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
