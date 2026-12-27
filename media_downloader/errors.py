"""Error types and translation of yt-dlp errors into readable messages."""

from __future__ import annotations

import errno
import re
from contextlib import contextmanager
from typing import Iterator

from yt_dlp.utils import YoutubeDLError


class MediaError(Exception):
    """A problem the user can understand (bad URL, unavailable media, ...)."""


class ConversionError(MediaError):
    """A problem during media conversion with FFmpeg."""


class DownloadInterrupted(BaseException):
    """Base class for a download that a user stopped on purpose.

    These derive from ``BaseException`` so yt-dlp does not treat them as
    download errors that can be ignored (for example in a playlist). The
    partial ``.part`` file is kept so the download can continue later.
    """


class DownloadPaused(DownloadInterrupted):
    """The user paused a running download."""


class DownloadCancelled(DownloadInterrupted):
    """The user cancelled a running download."""


class QuietLogger:
    """yt-dlp logger that prints nothing and remembers errors."""

    def __init__(self) -> None:
        self.errors: list[str] = []

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        pass

    def error(self, msg: str) -> None:
        self.errors.append(clean_message(msg))


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

# (substrings to look for in the yt-dlp message, explanation). Order matters:
# specific causes come before the general network hint.
_ERROR_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("no space left", "disk full", "errno 28", "not enough space", "insufficient space"),
        "Not enough free disk space. Free some space or choose another output folder, then try again.",
    ),
    (
        ("permission denied", "errno 13", "read-only file system", "errno 30"),
        "Permission denied. Check the folder and file permissions, or choose another output folder.",
    ),
    (("ffmpeg", "ffprobe"), "FFmpeg could not process the media."),
    (
        ("unsupported url",),
        "This website is not supported by yt-dlp, or no downloadable media was found at this link.",
    ),
    (("private video", "this video is private"), "This video is private."),
    (
        ("sign in", "log in", "login required", "not a bot", "members-only", "members only", "age-restricted"),
        "This media requires an account or sign-in, which this tool does not handle.",
    ),
    (
        ("not available in your country", "geo restrict", "geo-restrict", "in your country"),
        "This media is not available in your region.",
    ),
    (("drm",), "This media is protected by DRM and cannot be downloaded."),
    (("http error 403", "forbidden"), "The website refused the request (access denied)."),
    (
        (
            "http error 500", "http error 502", "http error 503", "http error 504",
            "temporarily unavailable", "service unavailable", "internal server error",
        ),
        "The website is temporarily unavailable. Try again in a few minutes.",
    ),
    (
        ("video unavailable", "has been removed", "no longer available", "does not exist", "http error 404"),
        "This media is unavailable. It may have been removed, or the link may be wrong.",
    ),
    (
        ("connection reset", "connection aborted", "remote end closed", "broken pipe", "incomplete read"),
        "The network connection was interrupted. Check your connection and try again; "
        "the download resumes when possible.",
    ),
    (
        (
            "unable to download", "urlopen error", "timed out", "name or service not known",
            "temporary failure in name resolution", "connection", "getaddrinfo", "network is unreachable",
        ),
        "Could not reach the website. Check your internet connection and the link.",
    ),
    (
        ("invalid format", "requested format is not available", "no such format"),
        "The chosen format is not available for this media. Run 'info' to list the formats.",
    ),
)

_OS_ERROR_HINTS: dict[int, str] = {
    errno.ENOSPC: "Not enough free disk space. Free some space or choose another output folder, then try again.",
    errno.EACCES: "Permission denied. Check the folder and file permissions, or choose another output folder.",
    errno.EPERM: "Permission denied. Check the folder and file permissions, or choose another output folder.",
    errno.EROFS: "The folder is read-only. Choose another output folder.",
    errno.EDQUOT: "The disk quota is full. Free some space, then try again.",
    errno.ENOENT: "A file or folder was not found.",
    errno.EISDIR: "That path is a folder, not a file.",
    errno.ENOTDIR: "That path is not a folder.",
}


def clean_message(message: str) -> str:
    message = _ANSI_RE.sub("", str(message)).strip()
    return re.sub(r"^(ERROR:\s*)+", "", message)


def friendly_error(exc: BaseException) -> str:
    """Turn a yt-dlp exception into something understandable."""
    detail = clean_message(str(exc))
    detail = detail.splitlines()[0] if detail else ""
    if len(detail) > 300:
        detail = detail[:297] + "..."
    lowered = detail.lower()
    for needles, explanation in _ERROR_HINTS:
        if any(needle in lowered for needle in needles):
            return f"{explanation}\nDetails: {detail}"
    return detail or "yt-dlp failed for an unknown reason."


def friendly_os_error(exc: OSError) -> str:
    """Turn a file-system error into a clear message with a recovery hint."""
    code = getattr(exc, "errno", None)
    hint = _OS_ERROR_HINTS.get(code) if isinstance(code, int) else None
    detail = str(exc)
    if hint:
        return f"{hint}\nDetails: {detail}"
    return f"File system error: {detail}"


def friendly_ffmpeg_error(detail: str, returncode: int | None = None) -> str:
    """Explain an FFmpeg failure (disk space, permissions, unknown codec, ...)."""
    text = clean_message(detail or "")
    lowered = text.lower()
    if "no space left" in lowered or "disk full" in lowered:
        return "Conversion failed: not enough free disk space. Free some space or choose another output folder."
    if "permission denied" in lowered:
        return "Conversion failed: permission denied. Check the output folder permissions."
    if "unknown encoder" in lowered or "encoder not found" in lowered:
        return f"Conversion failed: this FFmpeg build lacks the needed encoder. Details: {text[-400:]}"
    if len(text) > 500:
        text = text[-500:]
    fallback = f"FFmpeg exited with code {returncode}." if returncode is not None else "FFmpeg failed."
    lowered = text.lower()
    if "ffmpeg" not in lowered and "error" not in lowered and "invalid" not in lowered:
        prefix = "" if not text else "FFmpeg could not process the media. "
        return f"{prefix}{text or fallback}".strip()
    return text


@contextmanager
def media_errors() -> Iterator[None]:
    """Convert yt-dlp and file-system errors into MediaError."""
    try:
        yield
    except MediaError:
        raise
    except DownloadInterrupted:
        raise
    except YoutubeDLError as exc:
        raise MediaError(friendly_error(exc)) from exc
    except OSError as exc:
        raise MediaError(friendly_os_error(exc)) from exc
