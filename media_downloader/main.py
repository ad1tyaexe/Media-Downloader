"""Entry point for the ``media-downloader`` command."""

from __future__ import annotations


def main() -> None:
    # The dependency check uses only the standard library, so it runs first.
    from .deps import ensure_dependencies

    ensure_dependencies()

    from .cli import app

    try:
        app(prog_name="media-downloader")
    except KeyboardInterrupt:
        print("\nCancelled.")
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
