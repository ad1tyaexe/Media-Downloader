"""Shared Rich console, colour palette and terminal capability detection.

Colours follow one palette: cyan/blue for the brand, violet for accents,
green for success, amber for warnings and red for errors. When colour is not
available (``NO_COLOR``, ``TERM=dumb``, a pipe, ...) Rich removes colours, and
all status indicators still carry words such as "OK" or "MISSING".
"""

from __future__ import annotations

import os
import sys
from typing import Any

from rich.console import Console
from rich.theme import Theme

# Hex palette (Airgeddon-inspired: deep blue base, cyan brand, violet accents).
CYAN = "#38bdf8"
CYAN_BRIGHT = "#22d3ee"
BLUE = "#60a5fa"
VIOLET = "#a78bfa"
PINK = "#f472b6"
GREEN = "#4ade80"
AMBER = "#fbbf24"
RED = "#f87171"
SLATE = "#94a3b8"
MUTED = "#64748b"
TEXT = "#e2e8f0"
WHITE = "#f8fafc"

def _build_theme(
    brand: str, accent: str, ok: str, warn: str, err: str, muted: str, key: str,
    title: str, value: str, bar_back: str = "grey30", mono: bool = False,
) -> Theme:
    if mono:
        return Theme(
            {
                "brand": "bold",
                "brand.bold": "bold",
                "accent": "bold",
                "accent.bold": "bold",
                "ok": "bold",
                "warn": "bold",
                "err": "bold",
                "muted": "dim",
                "key": "bold",
                "title": "bold",
                "subtitle": "dim",
                "value": "",
                "file": "underline",
                "bar.back": "grey30",
                "bar.complete": "bold",
                "bar.finished": "bold",
                "bar.pulse": "dim",
                "progress.description": "bold",
                "progress.percentage": "bold",
                "progress.remaining": "dim",
                "progress.elapsed": "dim",
                "progress.data.speed": "bold",
            }
        )
    return Theme(
        {
            "brand": brand,
            "brand.bold": f"bold {brand}",
            "accent": accent,
            "accent.bold": f"bold {accent}",
            "ok": f"bold {ok}",
            "warn": f"bold {warn}",
            "err": f"bold {err}",
            "muted": f"italic {muted}",
            "key": f"bold {key}",
            "title": f"bold {title}",
            "subtitle": f"italic {muted}",
            "value": value,
            "file": f"underline {value}",
            # Rich progress bar styles
            "bar.back": bar_back,
            "bar.complete": brand,
            "bar.finished": ok,
            "bar.pulse": accent,
            "progress.description": f"bold {value}",
            "progress.percentage": f"bold {brand}",
            "progress.remaining": muted,
            "progress.elapsed": muted,
            "progress.data.speed": accent,
        }
    )


THEME = _build_theme(CYAN_BRIGHT, VIOLET, GREEN, AMBER, RED, SLATE, CYAN, WHITE, TEXT)
HIGH_CONTRAST_THEME = _build_theme(
    "#00ffff", "#ffff00", "#00ff00", "#ffd700", "#ff5555", "#d0d0d0", "#00ffff",
    "#ffffff", "#ffffff", bar_back="grey50",
)
MONO_THEME = _build_theme("", "", "", "", "", "", "", "", "", mono=True)
THEMES = {"default": THEME, "high-contrast": HIGH_CONTRAST_THEME, "mono": MONO_THEME}


def current_theme() -> Theme:
    """The Rich theme for the saved terminal theme setting."""
    try:
        from . import settings

        name = settings.get("terminal_theme")
    except Exception:
        name = "default"
    return THEMES.get(name, THEME)


_console: Console | None = None


def color_enabled() -> bool:
    """True when ANSI colour should be used."""
    no_color = os.environ.get("NO_COLOR")
    if no_color is not None and no_color != "":
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    force = os.environ.get("FORCE_COLOR")
    if force is not None and force not in ("", "0"):
        return True
    try:
        return sys.stdout.isatty()
    except Exception:
        return False


def use_unicode() -> bool:
    """True when the output encoding can show our box-drawing and status symbols."""
    if os.environ.get("MEDIA_DOWNLOADER_ASCII", "") not in ("", "0"):
        return False
    encoding = (getattr(sys.stdout, "encoding", "") or "").lower().replace("-", "")
    return "utf" in encoding


def _make_console() -> Console:
    return Console(
        theme=current_theme(),
        no_color=not color_enabled(),
        highlight=False,
        emoji=False,
        markup=True,
        soft_wrap=False,
    )


def get_console() -> Console:
    global _console
    if _console is None:
        _console = _make_console()
    return _console


def set_console(console: Console | None) -> Console | None:
    """Replace the shared console (used by tests). Returns the old console."""
    global _console
    old = _console
    _console = console
    return old


def reset_console() -> None:
    """Drop the shared console so the next use applies the current theme."""
    global _console
    _console = None


def update_console_options(**options: Any) -> Console:
    """Rebuild the shared console with extra options (kept for flexibility)."""
    global _console
    base = {
        "theme": current_theme(),
        "no_color": not color_enabled(),
        "highlight": False,
        "emoji": False,
        "markup": True,
        "soft_wrap": False,
    }
    base.update(options)
    _console = Console(**base)
    return _console


# --------------------------------------------------------------------------
# Symbols (Unicode with an ASCII fallback for limited terminals)
# --------------------------------------------------------------------------

_UNICODE_SYMBOLS = {
    "ok": "✔",
    "fail": "✖",
    "warn": "▲",
    "bullet": "●",
    "arrow": "→",
    "dot": "·",
    "ellipsis": "…",
    "bar_full": "█",
    "bar_empty": "░",
}
_ASCII_SYMBOLS = {
    "ok": "+",
    "fail": "x",
    "warn": "!",
    "bullet": "*",
    "arrow": "->",
    "dot": "-",
    "ellipsis": "...",
    "bar_full": "#",
    "bar_empty": ".",
}


def symbol(name: str) -> str:
    table = _UNICODE_SYMBOLS if use_unicode() else _ASCII_SYMBOLS
    return table.get(name, "")


def spinner_name() -> str:
    return "dots" if use_unicode() else "line"
