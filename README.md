# Media Downloader

![Version](https://img.shields.io/badge/version-2.1.0-blue)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![Platform](https://img.shields.io/badge/platform-Linux-lightgrey)
![License](https://img.shields.io/badge/license-MIT-green)

A terminal media downloader and converter for Linux, built on [yt-dlp](https://github.com/yt-dlp/yt-dlp) and FFmpeg. Use it through an interactive dashboard or straight from the command line.

## Table of Contents

- [Features](#features)
- [Supported Websites](#supported-websites)
- [Requirements](#requirements)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Interactive Mode](#interactive-mode)
- [Command Line Usage](#command-line-usage)
- [Settings](#settings)
- [Files and Privacy](#files-and-privacy)
- [Updating and Uninstalling](#updating-and-uninstalling)
- [Troubleshooting](#troubleshooting)
- [Project Structure](#project-structure)
- [Running Tests](#running-tests)
- [Contributing](#contributing)
- [Responsible Use](#responsible-use)
- [License](#license)

## Features

| Feature | What it does |
|---|---|
| **Video download** | Choose resolution, codec preference, exact format ID and MP4, MKV or original container |
| **Audio download** | MP3, M4A, WAV, FLAC, OPUS or the original audio |
| **Playlist download** | Whole playlist or selected items, as video or audio, skipping already downloaded entries |
| **Subtitles** | Manual subtitles or automatic captions in SRT or VTT |
| **Media information** | View details, formats, streams and subtitles without downloading |
| **Media converter** | Convert local video and audio files with FFmpeg |
| **Download queue** | Persistent queue with pause, resume, cancel, retry and 1–8 parallel downloads |
| **Download history** | Search past downloads, locate saved files and retry failed ones |
| **Settings** | Saved defaults for folder, quality, formats, filename template, theme and more |
| **Dependency manager** | Check, install and update what the program needs, with confirmation first |

## Supported Websites

Website support comes from [yt-dlp](https://github.com/yt-dlp/yt-dlp). These are common examples:

| Website | Typical content | Notes |
|---|---|---|
| YouTube | Videos, Shorts, playlists, subtitles | |
| Vimeo | Videos | Some videos need sign-in |
| Dailymotion | Videos, playlists | |
| SoundCloud | Audio tracks, sets | |
| Facebook | Public videos | |
| Instagram | Public posts and reels | Often asks for sign-in |
| X (Twitter) | Videos in public posts | |
| Reddit | Videos in public posts | |
| TikTok | Public videos | |
| Twitch | Videos and clips | |

See the [full list of yt-dlp supported sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md). A listed site can still fail when the website changes. This app has no option for cookies or login, so content that requires sign-in will not download. DRM-protected content, such as films on paid streaming services, is not supported.

To check a link without downloading it, use either method. Both show the media information.

**From the dashboard:**

1. Run `media-downloader`.
2. Choose **Media Information** (key `5`) and press Enter.
3. Paste the video or playlist link and press Enter.

**From the command line:**

```bash
media-downloader info "URL"
```


## Requirements

- Linux (automatic FFmpeg installation works only on APT-based systems; on others, install FFmpeg yourself)
- Python 3.9 or newer
- FFmpeg and FFprobe
- Python packages, installed with the program: `yt-dlp`, `rich`, `questionary`, `typer`, `mutagen`

## Installation

### Recommended: pipx

The commands below use APT. On other Linux systems, install FFmpeg and pipx with your package manager.

```bash
sudo apt update
sudo apt install -y ffmpeg pipx python3-venv
pipx ensurepath          # then open a new terminal
```

Clone or unpack the project, then install it:

```bash
git clone https://github.com/ad1tyaexe/Media-Downloader.git
cd Media-Downloader
pipx install .
```

Check the installation:

```bash
media-downloader --version
media-downloader --help
```

### Install from a release ZIP

1. Install FFmpeg, pipx and unzip. On APT-based Linux:

   ```bash
   sudo apt update
   sudo apt install -y ffmpeg pipx python3-venv unzip
   pipx ensurepath          # then open a new terminal
   ```

2. Open the repository's **Releases** page and download **Source code (zip)** from the latest release.

3. Unzip it and install:

   ```bash
   cd ~/Downloads
   unzip Media-Downloader-2.1.0.zip
   cd Media-Downloader-2.1.0
   pipx install .
   ```

4. Check the installation:

   ```bash
   media-downloader --version
   media-downloader --help
   ```

The ZIP and folder names depend on the repository name and release tag, so use the names of the file you downloaded.

### Run from source

```bash
cd Media-Downloader
python3 main.py          # or: python3 -m media_downloader
```

If something is missing, the program offers to install it. Python packages go into `~/.local/share/media-downloader/venv` (or the active virtual environment). FFmpeg is installed with APT only after you confirm.

## Quick Start

```bash
# Open the dashboard
media-downloader

# Download a video at up to 720p
media-downloader video "https://example.com/watch?v=..." -r 720

# Download audio as M4A at 256 kbps
media-downloader audio "https://example.com/watch?v=..." -f m4a -q 256

# Convert a local file
media-downloader convert clip.mkv --to mp4
```

When running from source, replace `media-downloader` with `python3 main.py`.

## Interactive Mode

Run `media-downloader` with no command. Pick a menu entry with the arrow keys or its shortcut key, then press Enter.

| Key | Menu entry |
|---|---|
| `1` | Video Downloader |
| `2` | Audio Downloader |
| `3` | Playlist Downloader |
| `4` | Subtitle Manager |
| `5` | Media Information |
| `6` | Media Converter |
| `7` | Download Queue |
| `8` | Download History |
| `9` | Settings |
| `0` | Dependency Manager |
| `a` | About |
| `b` | Exit |

Good to know:

- Adding to the queue from the dashboard supports **video** and **audio** tasks, using your saved defaults. To queue a playlist, use `queue add --type playlist`.
- Exiting the dashboard pauses unfinished queue tasks. You can resume them later.

## Command Line Usage

```text
media-downloader [--version] [--help]
media-downloader video URL [options]
media-downloader audio URL [options]
media-downloader playlist URL [options]
media-downloader subtitles URL [options]
media-downloader info URL
media-downloader convert INPUT --to FORMAT [options]
media-downloader queue COMMAND
media-downloader history COMMAND
media-downloader settings COMMAND
media-downloader deps [options]
media-downloader about
```

Options you leave out for folder, quality, container, audio format and bitrate come from [Settings](#settings).

### video

| Option | Description |
|---|---|
| `-r, --resolution` | `best` or a maximum height such as `720` or `1080p` |
| `-f, --format-id` | Exact format ID from `info` |
| `-c, --container` | `mp4`, `mkv` or `auto` |
| `--codec` | Preference: `any`, `h264`, `vp9`, `av1`, `hevc` |
| `-o, --output` | Custom filename without extension |
| `-t, --template` | yt-dlp filename template (not together with `-o`) |
| `-d, --directory` | Output folder |
| `--embed-metadata` | Embed title, uploader and date |
| `--embed-thumbnail` | Embed cover image (MP4 and MKV only) |
| `--sub-langs en,es` | Also save subtitle files |
| `--auto-subs` | Use automatic captions for `--sub-langs` |
| `--sub-format` | `srt` (default) or `vtt` |
| `--resume / --no-resume` | Resume partial downloads (default: resume) |

### audio

| Option | Description |
|---|---|
| `-f, --format` | `mp3`, `m4a`, `wav`, `flac`, `opus`, `original` |
| `-q, --quality` | `128`, `192`, `256` or `320` kbps (not applied to WAV or FLAC) |
| `-o, --output` | Custom filename without extension |
| `-t, --template` | yt-dlp filename template |
| `-d, --directory` | Output folder |
| `--embed-metadata` | Embed metadata |
| `--embed-thumbnail` | Embed cover art (MP3, M4A, FLAC, OPUS) |

### playlist

```bash
media-downloader playlist "https://example.com/playlist?list=..." --items 1,3,5-7
media-downloader playlist "https://example.com/playlist?list=..." --audio -f mp3
```

| Option | Description |
|---|---|
| `-i, --items` | Items to download, such as `1,3,5-7` (default: all) |
| `-a, --audio` | Audio only |
| `-f, --format`, `-q, --quality` | Audio format and bitrate, with `--audio` |
| `-r, --resolution` | Video resolution |
| `-c, --container`, `--codec` | Video container and codec preference |
| `-d, --directory` | Output folder |
| `--skip-existing / --no-skip-existing` | Skip entries already downloaded |
| `--embed-metadata`, `--embed-thumbnail` | Embed metadata or cover art |
| `--sub-langs`, `--auto-subs`, `--sub-format` | Save subtitle files |
| `--resume / --no-resume` | Resume partial downloads |

Files are saved as `Playlist name/1 - Title [id].ext`. Skipped entries are tracked in `.media-downloader-archive.txt` inside the output folder. Playlists do not use your filename template.

### subtitles

```bash
media-downloader subtitles "https://example.com/watch?v=..."            # list languages (exits with code 1)
media-downloader subtitles "https://example.com/watch?v=..." -l en,es
media-downloader subtitles "https://example.com/watch?v=..." -l en --auto -f vtt
```

Options: `-l, --lang`, `--auto`, `-f, --format` (`srt` or `vtt`), `-o, --output`, `-d, --directory`.

### info

```bash
media-downloader info "https://example.com/watch?v=..."
```

Shows media or playlist details. Nothing is downloaded.

### convert

| Option | Description |
|---|---|
| `--to` (required) | `mp4`, `mkv`, `webm`, `mov`, `mp3`, `m4a`, `wav`, `flac`, `opus` |
| `-o, --output` | Output path (default: next to the input file) |
| `--video-codec` | `auto`, `copy`, `h264`, `hevc`, `vp9`, `av1` |
| `--audio-codec` | `auto`, `copy`, `aac`, `mp3`, `opus`, `vorbis`, `flac`, `pcm_s16le` |
| `--video-bitrate` | Video bitrate in kbps |
| `--audio-bitrate` | Audio bitrate in kbps (not for FLAC or WAV) |
| `-r, --resolution` | Target height, or `source` |
| `--crf` | Quality from 0 to 51, lower is better (default 23) |
| `-y, --overwrite` | Replace an existing output file |

The converter keeps the first video and first audio stream. Subtitle and data streams are not copied. It writes to a temporary file first, so a failed conversion does not leave a partial output file. Available codecs depend on your FFmpeg build.

### queue

| Command | Description |
|---|---|
| `queue add URL [--type video\|audio\|playlist]` | Add a task (default type: video) |
| `queue list` | Show all tasks |
| `queue run [--only ID]` | Run queued tasks |
| `queue pause ID` | Pause a task and keep the partial file |
| `queue resume ID` | Queue a paused task again |
| `queue cancel ID` | Cancel a task |
| `queue remove ID` | Remove a task that is not running |
| `queue retry ID` | Retry a failed or cancelled task |
| `queue clear [--yes]` | Remove completed, failed and cancelled tasks |
| `queue concurrency [1-8]` | Show or set the parallel download limit |

`queue add` takes most download options. Note that audio format is `--format` and exact video format is `--format-id` here (no `-f`).

```bash
media-downloader queue add "https://example.com/watch?v=..." --type audio -q 320
media-downloader queue run
```

The same URL and type cannot be added again while it is queued, running or paused. Only one queue runner can be active per user.

### history

| Command | Description |
|---|---|
| `history list [--search TEXT] [--status STATUS] [--limit N]` | Recent entries (default 20) |
| `history search TEXT [--limit N]` | Search the history |
| `history retry ID [--no-run]` | Retry a failed, interrupted or cancelled download |
| `history locate ID [--open]` | Show the saved file, or open its folder |
| `history clear [--yes]` | Delete history entries (files are kept) |

Statuses: `completed`, `skipped`, `failed`, `interrupted`, `cancelled`.

### settings

```bash
media-downloader settings show
media-downloader settings set default_video_quality 720
media-downloader settings reset
media-downloader settings path
```

### deps

| Command | Description |
|---|---|
| `deps` | Check dependencies |
| `deps --install` | Install missing dependencies |
| `deps --update-ytdlp` | Update yt-dlp |

Commands are shown before they run and need confirmation. Add `--yes` to confirm in scripts.

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | Error or failed operation |
| `2` | Wrong command syntax, such as an unknown option |
| `130` | Cancelled with Ctrl+C |

## Settings

| Setting | Default | Values |
|---|---|---|
| `default_download_dir` | `~/Downloads` | A folder path |
| `default_video_quality` | `best` | `best` or a height |
| `default_video_format` | `mp4` | `mp4`, `mkv`, `auto` |
| `default_audio_format` | `mp3` | `mp3`, `m4a`, `wav`, `flac`, `opus`, `original` |
| `default_audio_bitrate` | `192` | `128`, `192`, `256`, `320` |
| `preferred_subtitle_language` | `en` | A language code |
| `filename_template` | `%(title).180B.%(ext)s` | A yt-dlp template |
| `terminal_theme` | `default` | `default`, `high-contrast`, `mono` |
| `max_concurrent_downloads` | `2` | `1` to `8` |
| `playlist_skip_existing` | `true` | `true`, `false` |
| `playlist_embed_metadata` | `true` | `true`, `false` (dashboard playlist screen only) |
| `confirm_downloads` | `true` | `true`, `false` (dashboard only) |

### Display options

| Environment variable | Effect |
|---|---|
| `NO_COLOR=1` | Turn off colours |
| `MEDIA_DOWNLOADER_ASCII=1` | Use plain ASCII symbols |

## Files and Privacy

| Data | Default location |
|---|---|
| Settings | `~/.config/media-downloader/settings.json` |
| History and queue | `~/.local/share/media-downloader/state.db` |

`XDG_CONFIG_HOME` and `XDG_DATA_HOME` are respected. `MEDIA_DOWNLOADER_CONFIG_DIR` and `MEDIA_DOWNLOADER_DATA_DIR` override the folders.

The history and queue store your links and download choices. They have no fields for passwords, cookies or login tokens, and links containing a username or password are rejected. A token that is part of an ordinary link is stored with that link.

## Updating and Uninstalling

```bash
# Update the app (from the project folder)
git pull
pipx install . --force

# Update yt-dlp only
media-downloader deps --update-ytdlp

# Uninstall
pipx uninstall media-downloader
```

Uninstalling keeps your downloads. To also delete settings, history and queue data:

```bash
rm -rf ~/.config/media-downloader ~/.local/share/media-downloader
```

## Troubleshooting

| Problem | What to try |
|---|---|
| "externally managed environment" during install | Install with `pipx` as shown above |
| FFmpeg or FFprobe not found | `sudo apt install ffmpeg`, then run `media-downloader deps` |
| A site that used to work now fails | Run `media-downloader deps --update-ytdlp` |
| "Another download queue is already running" | Wait for it to finish, or pause or cancel its tasks |
| Running without a command in a script only prints help | The dashboard needs a terminal; use a subcommand |

The program does not try to bypass DRM, sign-in or region restrictions.

## Project Structure

```text
media-downloader/
├── main.py                       # Launcher for running from source
├── media_downloader/
│   ├── __init__.py               # Version and app name
│   ├── __main__.py               # Allows python3 -m media_downloader
│   ├── main.py                   # Entry point of the media-downloader command
│   ├── cli.py                    # Command-line interface
│   ├── dashboard.py              # Main menu
│   ├── flows.py                  # Interactive screens
│   ├── ui.py                     # Logo, tables, panels and messages
│   ├── prompts.py                # Prompt styles and helpers
│   ├── console.py                # Console, themes and colour detection
│   ├── engine.py                 # Shared yt-dlp download engine
│   ├── requests.py               # Download request used by all interfaces
│   ├── metadata.py               # URL checks and media information
│   ├── video.py                  # Video downloads
│   ├── audio.py                  # Audio downloads
│   ├── playlist.py               # Playlist downloads
│   ├── subtitles.py              # Subtitles and captions
│   ├── converter.py              # FFmpeg conversions
│   ├── queue.py                  # Download queue
│   ├── history.py                # Download history
│   ├── settings.py               # User settings
│   ├── storage.py                # Data folders and database
│   ├── deps.py                   # Dependency checks and installation
│   ├── dependency_manager.py     # Dependency Manager
│   └── errors.py                 # Error types and messages
├── tests/
│   ├── conftest.py
│   ├── pty_driver.py
│   ├── test_audit_regressions.py
│   ├── test_cli.py
│   ├── test_core_logic.py
│   ├── test_deps.py
│   ├── test_integration_downloads.py
│   ├── test_phase2.py
│   ├── test_phase2_cli.py
│   ├── test_phase2_ui.py
│   ├── test_tui_integration.py
│   ├── test_tui_phase2.py
│   ├── test_ui.py
│   └── plugins/
│       └── yt_dlp_plugins/
│           └── extractor/
│               └── localtest.py  # Test-only yt-dlp extractor
├── .gitignore
├── LICENSE
├── README.md
├── pyproject.toml
└── requirements.txt
```

## Running Tests

```bash
python3 -m venv .venv
.venv/bin/pip install -e . pytest
.venv/bin/pytest -q
```

- On APT-based Linux, install `python3-venv` first. `pip` needs internet access to download packages.
- Install FFmpeg first. Without it, the download integration tests and terminal tests are skipped.
- Keep port `8765` on `127.0.0.1` free.
- Skip the interactive terminal tests with `.venv/bin/pytest -q -m "not tui"`.

## Contributing

Issues and pull requests are welcome. Please run the tests before opening a pull request.

## Responsible Use

Download only content that you have the right to download, and follow the terms of the site you use.

## License

Released under the [MIT License](LICENSE).
