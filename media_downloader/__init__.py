"""Media Downloader — a professional terminal media downloader for Linux.

The package is split into small modules:

- ``deps``         standard-library only dependency checks and guarded installation
- ``console``      Rich console, theme and colour capability detection
- ``errors``       user-facing error types and message translation
- ``metadata``     URL validation, media information extraction and formatting
- ``engine``       shared yt-dlp download engine with Rich progress
- ``video``        video downloads (formats, codecs, containers, embedding)
- ``audio``        audio downloads and FFmpeg conversion
- ``playlist``     playlist detection, selection and downloads
- ``subtitles``    manual subtitles and automatic captions
- ``converter``    safe FFmpeg subprocess conversions with progress
- ``ui``           logo, dashboard widgets, tables, panels and messages
- ``prompts``      Questionary styles and prompt helpers
- ``flows``        interactive flows for every menu entry
- ``dependency_manager``  interactive and CLI dependency management
- ``storage``      user data/config folders and the shared SQLite database
- ``settings``     persistent user settings (validated, with defaults)
- ``history``      persistent SQLite download history
- ``requests``     one download description shared by every interface
- ``queue``        persistent download queue with concurrency limit, pause/resume/cancel
- ``dashboard``    main dashboard and menu loop
- ``cli``          Typer command-line interface
"""

__version__ = "2.1.0"
APP_NAME = "Media Downloader"
