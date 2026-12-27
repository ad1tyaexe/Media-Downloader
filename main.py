"""Backward-compatible launcher: ``python3 main.py ...`` from the source folder.

The installed command ``media-downloader`` (pipx) calls the same entry point.
"""

from media_downloader.main import main

if __name__ == "__main__":
    main()
