"""Dependency checking, environment detection and guarded installation.

This module uses only the Python standard library, so it can run before Rich,
Questionary, Typer, yt-dlp or mutagen are importable. The interactive startup
check and the Dependency Manager both build on the functions in this module.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

MIN_PYTHON = (3, 9)
SUPPORTED_DISTROS = ("kali", "debian", "ubuntu")
UPDATE_PACKAGES = ("yt-dlp",)

# import name -> pip package name
PIP_PACKAGES = {
    "yt_dlp": "yt-dlp",
    "rich": "rich",
    "questionary": "questionary",
    "typer": "typer",
    "mutagen": "mutagen",
}

# Isolated environment used when the app is run straight from source
# (when installed with pipx or inside a venv, that environment is used instead).
APP_VENV = Path.home() / ".local" / "share" / "media-downloader" / "venv"


@dataclass(frozen=True)
class Missing:
    name: str
    kind: str  # "python", "apt" or "pip"
    package: str


@dataclass(frozen=True)
class DependencyInfo:
    """One component shown in the dashboard and the Dependency Manager."""

    name: str
    kind: str  # "python", "tool" or "package"
    ok: bool
    detail: str


@dataclass(frozen=True)
class SystemStatus:
    """Snapshot of everything the dashboard and Dependency Manager display."""

    app_version: str
    os_name: str
    os_id: str
    os_like: tuple[str, ...]
    supported_os: bool
    kernel: str
    python: DependencyInfo
    yt_dlp: DependencyInfo
    ffmpeg: DependencyInfo
    ffprobe: DependencyInfo
    packages: tuple[DependencyInfo, ...]
    missing: tuple[Missing, ...]

    @property
    def components(self) -> tuple[DependencyInfo, ...]:
        return (self.python, self.yt_dlp, self.ffmpeg, self.ffprobe, *self.packages)

    @property
    def all_ok(self) -> bool:
        return not self.missing

    @property
    def missing_names(self) -> list[str]:
        return [item.name for item in self.missing]


# --------------------------------------------------------------------------
# Checking
# --------------------------------------------------------------------------

def in_virtualenv() -> bool:
    return sys.prefix != sys.base_prefix


def app_venv_python() -> Path:
    return APP_VENV / "bin" / "python"


def find_missing() -> list[Missing]:
    """Return everything that is required but not available."""
    missing: list[Missing] = []
    if sys.version_info < MIN_PYTHON:
        missing.append(Missing(f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer", "python", "python3"))
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            missing.append(Missing(binary, "apt", "ffmpeg"))
    for module, package in PIP_PACKAGES.items():
        if importlib.util.find_spec(module) is None:
            missing.append(Missing(package, "pip", package))
    return missing


def source_entry() -> Path | None:
    """Path of the ``main.py`` launcher when the app runs from a source tree."""
    package_dir = Path(__file__).resolve().parent
    candidate = package_dir.parent / "main.py"
    if candidate.is_file():
        return candidate
    return None


def reexec_in_app_venv() -> None:
    """Restart inside the app's own venv if it has the packages we lack here."""
    if in_virtualenv() or not app_venv_python().exists():
        return
    if not any(item.kind == "pip" for item in find_missing()):
        return
    entry = source_entry()
    if entry is None:
        return
    source_dir = entry.parent
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(source_dir), env.get("PYTHONPATH", "")) if part
    )
    python = str(app_venv_python())
    sys.stdout.flush()
    os.execve(python, [python, str(entry), *sys.argv[1:]], env)


def _parse_os_release() -> dict[str, str]:
    """Read /etc/os-release into a dictionary (empty on other systems)."""
    path = Path("/etc/os-release")
    data: dict[str, str] = {}
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return data
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        data[key.strip()] = value.replace('\\"', '"').replace("\\\\", "\\")
    return data


def os_info() -> tuple[str, str, tuple[str, ...], bool]:
    """(pretty name, id, id_like, supported) for the current system."""
    data = _parse_os_release()
    if not data:
        name = f"{platform.system()} {platform.release()}".strip()
        return name, platform.system().lower(), (), False
    pretty = data.get("PRETTY_NAME") or data.get("NAME") or "Linux"
    os_id = (data.get("ID") or "").lower()
    os_like = tuple(part.lower() for part in (data.get("ID_LIKE") or "").split())
    supported = os_id in SUPPORTED_DISTROS or any(part in SUPPORTED_DISTROS for part in os_like)
    return pretty, os_id, os_like, supported


def os_label() -> str:
    """Short operating-system label for the dashboard."""
    name, _, _, _ = os_info()
    machine = platform.machine()
    if machine:
        return f"{name} · {machine}"
    return name


def is_supported_distro() -> bool:
    return os_info()[3]


def is_apt_system() -> bool:
    """True when APT is the package manager for this system."""
    _, os_id, os_like, _ = os_info()
    if os_id not in SUPPORTED_DISTROS and not any(part in SUPPORTED_DISTROS for part in os_like):
        return False
    return shutil.which("apt-get") is not None


@lru_cache(maxsize=8)
def binary_version(binary: str) -> str | None:
    """Version string of an external tool (``ffmpeg -version``), or None."""
    path = shutil.which(binary)
    if path is None:
        return None
    try:
        result = subprocess.run(
            [path, "-version"], capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return "installed"
    output = f"{result.stdout}\n{result.stderr}"
    match = re.search(r"\bversion\s+(\S+)", output)
    if match:
        return match.group(1).rstrip(",")
    for line in output.splitlines():
        line = line.strip()
        if line:
            return line.split()[0]
    return "installed"


def package_version(distribution: str, module: str) -> str | None:
    """Installed version of a Python package, or None when it cannot be imported."""
    if importlib.util.find_spec(module) is None:
        return None
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        try:
            loaded = importlib.import_module(module)
            return str(getattr(loaded, "__version__", "installed"))
        except Exception:
            return "installed"


def system_status(app_version: str) -> SystemStatus:
    """Collect OS, tool and Python package information for display."""
    name, os_id, os_like, supported = os_info()
    python_ok = sys.version_info >= MIN_PYTHON
    python_detail = platform.python_version() if python_ok else (
        f"{platform.python_version()} (needs {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+)"
    )

    yt_version = package_version("yt-dlp", "yt_dlp")
    ffmpeg_version = binary_version("ffmpeg")
    ffprobe_version = binary_version("ffprobe")

    packages: list[DependencyInfo] = []
    for module, package in PIP_PACKAGES.items():
        if package == "yt-dlp":
            continue
        version = package_version(package, module)
        packages.append(
            DependencyInfo(package, "package", version is not None, version or "not installed")
        )

    missing = tuple(find_missing())
    return SystemStatus(
        app_version=app_version,
        os_name=name,
        os_id=os_id,
        os_like=os_like,
        supported_os=supported,
        kernel=platform.release(),
        python=DependencyInfo("Python", "python", python_ok, python_detail),
        yt_dlp=DependencyInfo("yt-dlp", "tool", yt_version is not None, yt_version or "not installed"),
        ffmpeg=DependencyInfo("FFmpeg", "tool", ffmpeg_version is not None, ffmpeg_version or "not found"),
        ffprobe=DependencyInfo("FFprobe", "tool", ffprobe_version is not None, ffprobe_version or "not found"),
        packages=tuple(packages),
        missing=missing,
    )


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def _apt_prefix() -> list[str] | None:
    if shutil.which("apt-get") is None:
        return None
    if os.geteuid() != 0:
        if shutil.which("sudo") is None:
            return None
        return ["sudo"]
    return []


def _apt_commands() -> list[list[str]] | None:
    """APT commands to install FFmpeg, or None if APT/sudo is unavailable."""
    prefix = _apt_prefix()
    if prefix is None:
        return None
    if not is_supported_distro():
        return None
    return [
        prefix + ["apt-get", "update"],
        prefix + ["apt-get", "install", "-y", "ffmpeg"],
    ]


def _pip_target_python() -> Path:
    """Interpreter whose environment packages should be installed into."""
    return Path(sys.executable) if in_virtualenv() else app_venv_python()


def _pip_commands(packages: list[str]) -> list[list[str]]:
    commands: list[list[str]] = []
    if not in_virtualenv() and not app_venv_python().exists():
        commands.append([sys.executable, "-m", "venv", str(APP_VENV)])
    commands.append(
        [str(_pip_target_python()), "-m", "pip", "install", "--upgrade", *packages]
    )
    return commands


def install_plan(missing: list[Missing]) -> tuple[list[list[str]], list[str]]:
    """Build the automatic install commands, plus notes on what cannot be automated."""
    commands: list[list[str]] = []
    notes: list[str] = []

    if any(item.kind == "apt" for item in missing):
        apt = _apt_commands()
        if apt is None:
            if not is_supported_distro():
                notes.append(
                    "FFmpeg cannot be installed automatically on this system. "
                    "Use your distribution's package manager."
                )
            else:
                notes.append("FFmpeg cannot be installed automatically (APT or sudo not found).")
        else:
            commands.extend(apt)

    pip_packages = [item.package for item in missing if item.kind == "pip"]
    if pip_packages:
        commands.extend(_pip_commands(pip_packages))

    if any(item.kind == "python" for item in missing):
        notes.append("Python itself cannot be upgraded automatically.")
    return commands, notes


def update_plan(packages: tuple[str, ...] = UPDATE_PACKAGES) -> list[list[str]]:
    """Commands that update Python packages (yt-dlp by default) in the right environment."""
    return _pip_commands(list(packages))


def manual_instructions(missing: list[Missing] | None = None) -> list[str]:
    """Shell commands the user can run themselves."""
    if missing is None:
        missing = find_missing()
    lines: list[str] = []
    apt_system = is_apt_system()
    python_hint = "sudo apt update && sudo apt install -y python3 python3-venv python3-pip"

    if any(item.kind == "python" for item in missing):
        lines.append(python_hint if apt_system else "Install Python 3.9 or newer with your package manager.")
    if any(item.kind == "apt" for item in missing):
        if apt_system:
            lines.append("sudo apt update && sudo apt install -y ffmpeg")
        else:
            lines.append("# Install FFmpeg with your system package manager and make sure it is in PATH")
    pip_packages = [item.package for item in missing if item.kind == "pip"]
    if pip_packages:
        joined = " ".join(pip_packages)
        if in_virtualenv():
            lines.append(f"python3 -m pip install {joined}")
        elif apt_system:
            lines.append("sudo apt install -y python3-venv   # if the next command fails")
            lines.append(f"python3 -m venv {APP_VENV}")
            lines.append(f"{APP_VENV}/bin/pip install {joined}")
        else:
            lines.append(f"python3 -m venv {APP_VENV}")
            lines.append(f"{APP_VENV}/bin/pip install {joined}")
    return lines


def setup_instructions() -> list[str]:
    """Installation guidance for a supported APT system (Kali, Debian, Ubuntu)."""
    return [
        "sudo apt update",
        "sudo apt install -y ffmpeg pipx python3-venv",
        "pipx ensurepath        # open a new terminal afterwards",
        "cd media-downloader    # the project folder (cloned or unpacked)",
        "pipx install .",
    ]


def update_guidance() -> list[str]:
    """Commands that keep the application and its tools up to date."""
    python = shutil.which("python3") or "python3"
    return [
        "Update yt-dlp inside this environment:",
        f"  {python} -m pip install -U yt-dlp",
        "Update a pipx installation of this app:",
        "  pipx upgrade media-downloader    # from the source folder: pipx install . --force",
        "Remove a pipx installation of this app:",
        "  pipx uninstall media-downloader",
        "Update FFmpeg (Kali, Debian, Ubuntu):",
        "  sudo apt update && sudo apt install -y ffmpeg",
    ]


# --------------------------------------------------------------------------
# Running commands safely
# --------------------------------------------------------------------------

def run_command(command: list[str]) -> bool:
    """Run a command without a shell. Returns True on success."""
    print(f"\n$ {shlex.join(command)}")
    try:
        return subprocess.run(command).returncode == 0
    except OSError as exc:
        print(f"Could not run command: {exc}")
        return False


# --------------------------------------------------------------------------
# Startup interaction (plain text, before Rich is available)
# --------------------------------------------------------------------------

def _print_missing(missing: list[Missing]) -> None:
    print("\nMissing dependencies:")
    for item in missing:
        print(f"  - {item.name}")


def _print_manual(missing: list[Missing]) -> None:
    print("\nInstall the missing dependencies with:\n")
    for line in manual_instructions(missing):
        print(f"  {line}")
    print("\nThen start media-downloader again.")


def _ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit(1)


def _install(missing: list[Missing]) -> None:
    commands, notes = install_plan(missing)
    for note in notes:
        print(f"\n{note}")
    if not commands:
        _print_manual(missing)
        sys.exit(1)

    print("\nThe following commands will be run:\n")
    for command in commands:
        print(f"  {shlex.join(command)}")
    if any(command[0] == "sudo" for command in commands):
        print("\nNote: 'sudo' will ask for your password.")
    if _ask("\nProceed with the installation? [y/N] ").lower() not in ("y", "yes"):
        print("Installation cancelled.")
        sys.exit(1)

    for command in commands:
        if not run_command(command):
            print("\nA command failed. Installation stopped.")
            _print_manual(missing)
            sys.exit(1)


def ensure_dependencies() -> None:
    """Check all dependencies; offer to fix anything that is missing."""
    reexec_in_app_venv()
    missing = find_missing()
    if not missing:
        return

    _print_missing(missing)

    if not sys.stdin.isatty():
        _print_manual(missing)
        sys.exit(1)

    print("\n  1. Install automatically")
    print("  2. Show manual installation instructions")
    print("  3. Exit")
    choice = ""
    while choice not in ("1", "2", "3"):
        choice = _ask("\nChoose an option [1-3]: ")

    if choice == "3":
        sys.exit(1)
    if choice == "2":
        _print_manual(missing)
        sys.exit(0)

    _install(missing)
    importlib.invalidate_caches()
    reexec_in_app_venv()  # packages went into the app venv: continue inside it

    still_missing = find_missing()
    if still_missing:
        print("\nSome dependencies are still missing after installation:")
        for item in still_missing:
            print(f"  - {item.name}")
        _print_manual(still_missing)
        sys.exit(1)
    print("\nAll dependencies are installed.\n")
