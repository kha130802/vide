"""Entrypoint for running the Vide desktop app or building a single-file .exe."""
from __future__ import annotations

import argparse
from typing import Sequence

from src.frontend.app import create_app


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vide Desktop Application")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run initialization and backend checks without opening a GUI window.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    app = create_app(headless=args.headless)
    return app.run()


if __name__ == "__main__":
    raise SystemExit(main())
