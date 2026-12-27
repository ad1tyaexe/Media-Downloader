"""Media conversion with FFmpeg, using safe argument lists (never a shell)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from rich.console import Console
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
)
from rich.table import Column

from .console import get_console, spinner_name, symbol
from .errors import ConversionError, clean_message, friendly_ffmpeg_error

VIDEO_FORMATS = ("mp4", "mkv", "webm", "mov")
AUDIO_FORMATS = ("mp3", "m4a", "wav", "flac", "opus")
OUTPUT_FORMATS = (*VIDEO_FORMATS, *AUDIO_FORMATS)

LOSSLESS_AUDIO_CODECS = ("flac", "pcm_s16le", "pcm_s24le", "alac")
LOSSY_AUDIO_CODECS = ("aac", "mp3", "opus", "vorbis", "libmp3lame", "libopus")

# Encoder names to try, in order of preference, for each codec family.
VIDEO_ENCODERS: dict[str, tuple[str, ...]] = {
    "h264": ("libx264",),
    "hevc": ("libx265",),
    "vp9": ("libvpx-vp9",),
    "av1": ("libsvtav1", "libaom-av1"),
}
AUDIO_ENCODERS: dict[str, tuple[str, ...]] = {
    "aac": ("aac",),
    "mp3": ("libmp3lame",),
    "opus": ("libopus",),
    "vorbis": ("libvorbis",),
    "flac": ("flac",),
    "pcm_s16le": ("pcm_s16le",),
}
AUDIO_FORMAT_CODEC = {
    "mp3": "mp3",
    "m4a": "aac",
    "wav": "pcm_s16le",
    "flac": "flac",
    "opus": "opus",
}
DEFAULT_AUDIO_CODEC = {"mp4": "aac", "mov": "aac", "mkv": "aac", "webm": "opus"}
DEFAULT_VIDEO_CODEC = {"mp4": "h264", "mov": "h264", "mkv": "h264", "webm": "vp9"}

# Streaming codecs a container can hold when copying without re-encoding (None = any).
CONTAINER_VIDEO_CODECS: dict[str, set[str] | None] = {
    "mp4": {"h264", "hevc", "av1", "vp9", "mpeg4"},
    "mov": {"h264", "hevc", "mpeg4", "prores"},
    "mkv": None,
    "webm": {"vp8", "vp9", "av1"},
}
CONTAINER_AUDIO_CODECS: dict[str, set[str] | None] = {
    "mp4": {"aac", "mp3", "ac3", "eac3", "alac", "opus", "flac"},
    "mov": {"aac", "mp3", "ac3", "eac3", "alac", "pcm_s16le"},
    "mkv": None,
    "webm": {"opus", "vorbis"},
    # Audio-only output formats
    "mp3": {"mp3"},
    "m4a": {"aac", "alac"},
    "wav": {"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8"},
    "flac": {"flac"},
    "opus": {"opus"},
}

CRF_VALUES = (18, 23, 28)


@dataclass
class ConversionPlan:
    input_path: Path
    output_path: Path
    target_format: str
    video_codec: str = "auto"   # auto, copy, h264, hevc, vp9, av1
    audio_codec: str = "auto"   # auto, copy, aac, mp3, opus, vorbis, flac, pcm_s16le
    audio_bitrate: str | None = None  # e.g. "192k"
    video_bitrate: str | None = None  # e.g. "4000k"
    height: int | None = None
    crf: int | None = None
    overwrite: bool = False

    @property
    def kind(self) -> str:
        return "video" if self.target_format in VIDEO_FORMATS else "audio"


# --------------------------------------------------------------------------
# Validation helpers (shared by CLI and interactive flows)
# --------------------------------------------------------------------------

def normalize_target(value: str) -> str:
    text = (value or "").lower().strip().lstrip(".")
    if text not in OUTPUT_FORMATS:
        raise ConversionError(
            f"Unsupported output format '{value}'. Choose from: {', '.join(OUTPUT_FORMATS)}."
        )
    return text


def parse_bitrate(value: str | int | None, label: str = "bitrate") -> str | None:
    """'192', '192k' -> '192k'; empty -> None."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text.endswith("k"):
        text = text[:-1].strip()
    if not text.isdigit() or int(text) <= 0:
        raise ConversionError(f"'{value}' is not a valid {label}. Use a number of kbps, such as 192 or 4000.")
    return f"{int(text)}k"


def parse_crf(value: str | int | None) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    if not text.isdigit() or not 0 <= int(text) <= 51:
        raise ConversionError(f"'{value}' is not a valid CRF value. Use a number from 0 to 51.")
    return int(text)


def parse_height(value: str | int | None) -> int | None:
    """'source'/'original'/'' -> None; '720'/'720p' -> 720."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in ("", "source", "original", "keep", "none"):
        return None
    text = text.removesuffix("p")
    if not text.isdigit() or not 16 <= int(text) <= 8640:
        raise ConversionError(f"'{value}' is not a valid resolution height. Use a number like 720 or 1080.")
    return int(text)


def default_output_path(input_path: str | Path, target_format: str) -> Path:
    source = Path(input_path).expanduser()
    if source.suffix.lower().lstrip(".") == target_format:
        return source.with_name(f"{source.stem}-converted.{target_format}")
    return source.with_suffix(f".{target_format}")


def container_allows_video(container: str, codec: str | None) -> bool:
    allowed = CONTAINER_VIDEO_CODECS.get(container)
    return allowed is None or (codec is not None and codec in allowed)


def container_allows_audio(container: str, codec: str | None) -> bool:
    allowed = CONTAINER_AUDIO_CODECS.get(container)
    return allowed is None or (codec is not None and codec in allowed)


# --------------------------------------------------------------------------
# Probing and encoder detection
# --------------------------------------------------------------------------

@lru_cache(maxsize=32)
def _probe_cached(path: str, mtime_ns: int, size: int) -> dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise ConversionError("FFprobe was not found. Install FFmpeg (it includes FFprobe) and try again.")
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, text=True, timeout=60, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ConversionError(f"Could not run FFprobe: {exc}") from exc
    if result.returncode != 0:
        detail = clean_message(result.stderr) or "FFprobe could not read the file."
        raise ConversionError(f"Could not read media file: {detail.splitlines()[0]}")
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise ConversionError("Could not read media file: FFprobe returned invalid data.") from exc

    streams = data.get("streams") or []
    video = next(
        (
            s for s in streams
            if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
        ),
        None,
    )
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    media_format = data.get("format") or {}
    duration: float | None = None
    for candidate in (
        media_format.get("duration"),
        (video or {}).get("duration"),
        (audio or {}).get("duration"),
    ):
        try:
            if candidate not in (None, "", "N/A"):
                duration = float(candidate)
                break
        except (TypeError, ValueError):
            continue
    return {
        "path": path,
        "size": size,
        "duration": duration,
        "has_video": video is not None,
        "has_audio": audio is not None,
        "video_codec": (video or {}).get("codec_name"),
        "audio_codec": (audio or {}).get("codec_name"),
        "width": (video or {}).get("width"),
        "height": (video or {}).get("height"),
        "format_name": media_format.get("format_name"),
    }


def probe_media(path: str | Path) -> dict[str, Any]:
    """Inspect a local media file with FFprobe."""
    source = Path(path).expanduser()
    if not source.exists():
        raise ConversionError(f"The file does not exist: {source}")
    if not source.is_file():
        raise ConversionError(f"That is not a file: {source}")
    resolved = source.resolve()
    try:
        stat_result = resolved.stat()
    except OSError as exc:
        raise ConversionError(f"Could not read the file: {exc}") from exc
    return dict(_probe_cached(str(resolved), stat_result.st_mtime_ns, stat_result.st_size))


@lru_cache(maxsize=1)
def available_encoders() -> frozenset[str]:
    """Names of the encoders this FFmpeg build provides."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return frozenset()
    try:
        output = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    encoders: set[str] = set()
    in_table = False
    for line in output.splitlines():
        if line.strip().startswith("------"):
            in_table = True
            continue
        if not in_table:
            continue
        parts = line.split()
        if len(parts) >= 2:
            encoders.add(parts[1])
    return frozenset(encoders)


def _encoder_for(family: str, encoders: frozenset[str], table: dict[str, tuple[str, ...]]) -> str | None:
    for name in table.get(family, ()):
        if name in encoders:
            return name
    return None


def available_video_codecs(encoders: frozenset[str] | None = None) -> list[str]:
    encoders = available_encoders() if encoders is None else encoders
    return ["copy"] + [family for family in VIDEO_ENCODERS if _encoder_for(family, encoders, VIDEO_ENCODERS)]


def available_audio_codecs(encoders: frozenset[str] | None = None) -> list[str]:
    encoders = available_encoders() if encoders is None else encoders
    return ["copy"] + [family for family in AUDIO_ENCODERS if _encoder_for(family, encoders, AUDIO_ENCODERS)]


# --------------------------------------------------------------------------
# Building and running FFmpeg commands
# --------------------------------------------------------------------------

def _ffmpeg_binary() -> str:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise ConversionError("FFmpeg was not found. Install it from the Dependency Manager and try again.")
    return ffmpeg


def build_command(plan: ConversionPlan, source: dict[str, Any]) -> list[str]:
    """Validate a conversion plan and return the FFmpeg argument list."""
    ffmpeg = _ffmpeg_binary()
    fmt = normalize_target(plan.target_format)
    kind = "video" if fmt in VIDEO_FORMATS else "audio"
    src = Path(plan.input_path).expanduser().resolve()
    out = Path(plan.output_path).expanduser().resolve()
    if out == src:
        raise ConversionError("The output file must be different from the input file.")
    if kind == "video" and not source.get("has_video"):
        raise ConversionError("The input file has no video stream. Choose an audio format instead.")
    if kind == "audio" and not source.get("has_audio"):
        raise ConversionError("The input file has no audio stream to convert.")
    if plan.height is not None and plan.height <= 0:
        raise ConversionError("The resolution height must be a positive number.")

    encoders = available_encoders()
    video_args: list[str] = []
    audio_args: list[str] = []

    if kind == "video":
        vcodec = (plan.video_codec or "auto").strip().lower()
        if vcodec == "auto":
            vcodec = DEFAULT_VIDEO_CODEC[fmt]
        if vcodec == "copy":
            if plan.height or plan.video_bitrate:
                raise ConversionError(
                    "Video codec 'copy' cannot change the resolution or video bitrate. Pick a codec such as h264."
                )
            if not container_allows_video(fmt, source.get("video_codec")):
                raise ConversionError(
                    f"The source video codec ({source.get('video_codec') or 'unknown'}) cannot be copied "
                    f"into {fmt.upper()}. Choose another video codec."
                )
            video_args += ["-c:v", "copy"]
        elif vcodec in VIDEO_ENCODERS:
            encoder = _encoder_for(vcodec, encoders, VIDEO_ENCODERS)
            if encoder is None:
                raise ConversionError(
                    f"FFmpeg on this system has no encoder for {vcodec.upper()}. Available codecs: "
                    f"{', '.join(available_video_codecs(encoders))}."
                )
            video_args += ["-c:v", encoder]
            if plan.height:
                video_args += ["-vf", f"scale=-2:{plan.height}"]
            if plan.video_bitrate:
                video_args += ["-b:v", plan.video_bitrate]
            else:
                crf = plan.crf if plan.crf is not None else 23
                if encoder in ("libx264", "libx265"):
                    video_args += ["-preset", "medium", "-crf", str(crf)]
                else:
                    video_args += ["-crf", str(crf), "-b:v", "0"]
            if vcodec == "hevc" and fmt in ("mp4", "mov"):
                video_args += ["-tag:v", "hvc1"]
        else:
            raise ConversionError(
                f"Unsupported video codec '{plan.video_codec}'. Choose auto, copy, h264, hevc, vp9 or av1."
            )

        if source.get("has_audio"):
            acodec = (plan.audio_codec or "auto").strip().lower()
            if acodec == "auto":
                acodec = DEFAULT_AUDIO_CODEC[fmt]
            if acodec == "copy":
                if plan.audio_bitrate:
                    raise ConversionError("Audio codec 'copy' cannot change the bitrate.")
                if not container_allows_audio(fmt, source.get("audio_codec")):
                    raise ConversionError(
                        f"The source audio codec ({source.get('audio_codec') or 'unknown'}) cannot be copied "
                        f"into {fmt.upper()}. Choose another audio codec."
                    )
                audio_args += ["-c:a", "copy"]
            elif acodec in AUDIO_ENCODERS:
                encoder = _encoder_for(acodec, encoders, AUDIO_ENCODERS)
                if encoder is None:
                    raise ConversionError(
                        f"FFmpeg on this system has no encoder for {acodec.upper()}. Available codecs: "
                        f"{', '.join(available_audio_codecs(encoders))}."
                    )
                audio_args += ["-c:a", encoder]
                if plan.audio_bitrate:
                    if acodec in ("flac", "pcm_s16le"):
                        raise ConversionError("Bitrate adjustment does not apply to lossless audio (FLAC, WAV).")
                    audio_args += ["-b:a", plan.audio_bitrate]
                    if encoder == "libopus":
                        audio_args += ["-vbr", "on"]
            else:
                raise ConversionError(
                    f"Unsupported audio codec '{plan.audio_codec}'. Choose auto, copy, aac, mp3, opus, vorbis, flac or pcm_s16le."
                )
        else:
            audio_args += ["-an"]

        command = [
            ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-nostats",
            "-progress", "pipe:1",
            "-y" if plan.overwrite else "-n",
            "-i", str(src),
            "-sn", "-dn",
            "-map", "0:v:0", "-map", "0:a:0?",
            *video_args, *audio_args,
        ]
        if fmt in ("mp4", "mov"):
            command += ["-movflags", "+faststart"]
        command.append(str(out))
        return command

    # Audio extraction / conversion
    if plan.height:
        raise ConversionError("Resolution does not apply when extracting audio.")
    acodec = (plan.audio_codec or "auto").strip().lower()
    if acodec == "auto":
        acodec = AUDIO_FORMAT_CODEC[fmt]
    if acodec == "copy":
        if plan.audio_bitrate:
            raise ConversionError("Audio codec 'copy' cannot change the bitrate.")
        if not container_allows_audio(fmt, source.get("audio_codec")):
            raise ConversionError(
                f"The source audio codec ({source.get('audio_codec') or 'unknown'}) cannot be copied "
                f"into {fmt.upper()}. Choose another audio codec."
            )
        audio_args += ["-c:a", "copy"]
    elif acodec in AUDIO_ENCODERS:
        encoder = _encoder_for(acodec, encoders, AUDIO_ENCODERS)
        if encoder is None:
            raise ConversionError(
                f"FFmpeg on this system has no encoder for {acodec.upper()}. Available codecs: "
                f"{', '.join(available_audio_codecs(encoders))}."
            )
        audio_args += ["-c:a", encoder]
        if plan.audio_bitrate:
            if acodec in ("flac", "pcm_s16le"):
                raise ConversionError("Bitrate adjustment does not apply to lossless audio (FLAC, WAV).")
            audio_args += ["-b:a", plan.audio_bitrate]
            if encoder == "libopus":
                audio_args += ["-vbr", "on"]
    else:
        raise ConversionError(
            f"Unsupported audio codec '{plan.audio_codec}'. Choose auto, copy, aac, mp3, opus, vorbis, flac or pcm_s16le."
        )

    return [
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-nostats",
        "-progress", "pipe:1",
        "-y" if plan.overwrite else "-n",
        "-i", str(src),
        "-vn", "-sn", "-dn",
        "-map", "0:a:0",
        *audio_args,
        str(out),
    ]


def _stop_process(process: subprocess.Popen[str]) -> None:
    """Terminate an FFmpeg process and wait for it, killing it if needed."""
    try:
        process.terminate()
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    except OSError:
        pass


def _discard(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def convert(
    plan: ConversionPlan,
    on_progress: Callable[[float, float | None], None] | None = None,
    source: dict[str, Any] | None = None,
) -> Path:
    """Run the planned conversion. Returns the output path or raises ConversionError.

    FFmpeg writes to a temporary file next to the target. The file is renamed
    to the output name only after FFmpeg succeeds, so a failed or interrupted
    conversion never leaves a partial output file and never destroys an
    existing file when overwriting.
    """
    source = probe_media(plan.input_path) if source is None else source
    command = build_command(plan, source)
    src = Path(plan.input_path).expanduser().resolve()
    out = Path(plan.output_path).expanduser().resolve()
    if out == src:
        raise ConversionError("The output file must be different from the input file.")
    if out.exists() and not plan.overwrite:
        raise ConversionError(f"Output file already exists: {out}")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ConversionError(f"Could not create the output folder: {exc}") from exc

    temp = out.with_name(f".{out.stem}.md{os.getpid()}.tmp{out.suffix}")
    command = list(command)
    input_index = command.index("-i")
    for index in range(input_index):
        if command[index] == "-n":
            command[index] = "-y"  # the temporary file is ours to replace
    command[-1] = str(temp)

    duration = source.get("duration")
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            shell=False,
        )
    except OSError as exc:
        raise ConversionError(f"Could not start FFmpeg: {friendly_ffmpeg_error(str(exc))}") from exc

    log: list[str] = []
    keys = {
        "frame", "fps", "stream_0_0_q", "bitrate", "total_size", "out_time_us", "out_time_ms",
        "out_time", "dup_frames", "drop_frames", "speed", "progress",
    }
    try:
        assert process.stdout is not None
        for raw in process.stdout:
            line = raw.strip()
            if not line:
                continue
            key, sep, value = line.partition("=")
            if sep and key in keys:
                if key in ("out_time_us", "out_time_ms") and duration and on_progress:
                    try:
                        seconds = int(value) / 1_000_000
                    except ValueError:
                        continue
                    on_progress(min(max(seconds, 0.0), duration), duration)
                elif key == "progress" and value == "end" and on_progress:
                    on_progress(duration or 1.0, duration or 1.0)
                continue
            log.append(line)
        process.stdout.close()
        returncode = process.wait()
    except BaseException:
        # Includes KeyboardInterrupt: stop FFmpeg and remove the partial file.
        _stop_process(process)
        _discard(temp)
        raise

    if returncode != 0:
        _discard(temp)
        detail = " ".join(clean_message(item) for item in log[-6:]).strip()
        raise ConversionError(friendly_ffmpeg_error(detail, returncode))
    if not temp.exists():
        raise ConversionError("FFmpeg finished but the output file was not created.")
    try:
        os.replace(temp, out)
    except OSError as exc:
        _discard(temp)
        raise ConversionError(f"Could not save the converted file '{out}': {exc}") from exc
    return out


def _progress_bar(console: Console, label: str) -> Progress:
    width = console.width
    desc_width = max(12, min(40, width - 44))
    return Progress(
        SpinnerColumn(spinner_name=spinner_name(), style="brand"),
        TextColumn(
            "[bold]{task.description}",
            table_column=Column(width=desc_width, no_wrap=True, overflow="ellipsis"),
        ),
        BarColumn(
            bar_width=None, complete_style="bar.complete",
            finished_style="bar.finished", pulse_style="bar.pulse",
        ),
        TaskProgressColumn(),
        console=console,
        transient=False,
        expand=True,
    )


def run_conversion(plan: ConversionPlan, console: Console | None = None) -> Path:
    """Run a conversion with a Rich progress bar. Used by the CLI and the interactive flow."""
    console = console or get_console()
    source = probe_media(plan.input_path)
    build_command(plan, source)  # validate before showing progress
    label = f"Converting to {plan.target_format.upper()}"
    progress = _progress_bar(console, label)
    duration = source.get("duration")
    with progress:
        task = progress.add_task(label, total=duration)

        def update(done: float, total: float | None) -> None:
            progress.update(task, completed=done, total=total if total else None)

        output = convert(plan, update, source=source)
        if duration:
            progress.update(task, completed=duration, total=duration)
        else:
            progress.update(task, completed=1, total=1)
    console.print(f"[ok]{symbol('ok')}[/] Converted: {plan.input_path.name} {symbol('arrow')} {output.name}")
    return output
