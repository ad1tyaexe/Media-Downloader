"""Unit tests for dependency checking, plans and guarded command helpers."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from media_downloader import __version__, deps
from media_downloader.deps import DependencyInfo, Missing, SystemStatus


def _status(**overrides) -> SystemStatus:
    ok = DependencyInfo("Python", "python", True, "3.12.0")
    defaults = dict(
        app_version=__version__,
        os_name="Debian GNU/Linux 12",
        os_id="debian",
        os_like=(),
        supported_os=True,
        kernel="6.1.0",
        python=ok,
        yt_dlp=DependencyInfo("yt-dlp", "tool", True, "2026.12.12"),
        ffmpeg=DependencyInfo("FFmpeg", "tool", True, "6.1"),
        ffprobe=DependencyInfo("FFprobe", "tool", True, "6.1"),
        packages=(DependencyInfo("rich", "package", True, "15.0.0"),),
        missing=(),
    )
    defaults.update(overrides)
    return SystemStatus(**defaults)


def test_find_missing_reports_tools_and_packages(monkeypatch):
    monkeypatch.setattr(deps.shutil, "which", lambda name: None)
    monkeypatch.setattr(deps.importlib.util, "find_spec", lambda name: None)
    missing = deps.find_missing()
    names = {(item.name, item.kind, item.package) for item in missing}
    assert ("ffmpeg", "apt", "ffmpeg") in names
    assert ("ffprobe", "apt", "ffmpeg") in names
    for package in ("yt-dlp", "rich", "questionary", "typer", "mutagen"):
        assert (package, "pip", package) in names


def test_find_missing_is_empty_when_everything_exists(monkeypatch):
    monkeypatch.setattr(deps.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(deps.importlib.util, "find_spec", lambda name: object())
    assert deps.find_missing() == []


def test_install_plan_apt_and_pip(monkeypatch):
    monkeypatch.setattr(deps, "is_supported_distro", lambda: True)
    monkeypatch.setattr(deps, "_apt_prefix", lambda: ["sudo"])
    monkeypatch.setattr(deps, "in_virtualenv", lambda: True)
    monkeypatch.setattr(deps, "_pip_target_python", lambda: Path("/env/python"))
    commands, notes = deps.install_plan(
        [Missing("ffmpeg", "apt", "ffmpeg"), Missing("rich", "pip", "rich")]
    )
    assert commands == [
        ["sudo", "apt-get", "update"],
        ["sudo", "apt-get", "install", "-y", "ffmpeg"],
        ["/env/python", "-m", "pip", "install", "--upgrade", "rich"],
    ]
    assert notes == []


def test_install_plan_notes_for_unsupported_system_and_python(monkeypatch):
    monkeypatch.setattr(deps, "is_supported_distro", lambda: False)
    monkeypatch.setattr(deps, "_apt_commands", lambda: None)
    monkeypatch.setattr(deps, "in_virtualenv", lambda: True)
    commands, notes = deps.install_plan(
        [Missing("ffmpeg", "apt", "ffmpeg"), Missing("Python 3.9 or newer", "python", "python3")]
    )
    assert commands == []
    assert any("cannot be installed automatically" in note for note in notes)
    assert any("Python itself cannot be upgraded automatically" in note for note in notes)


def test_install_plan_creates_app_venv_outside_virtualenv(monkeypatch):
    monkeypatch.setattr(deps, "is_supported_distro", lambda: False)
    monkeypatch.setattr(deps, "_apt_commands", lambda: None)
    monkeypatch.setattr(deps, "in_virtualenv", lambda: False)
    monkeypatch.setattr(deps, "app_venv_python", lambda: Path("/home/u/.venv/bin/python"))
    commands, _ = deps.install_plan([Missing("questionary", "pip", "questionary")])
    assert commands == [
        [sys.executable, "-m", "venv", str(deps.APP_VENV)],
        ["/home/u/.venv/bin/python", "-m", "pip", "install", "--upgrade", "questionary"],
    ]


def test_update_plan_targets_yt_dlp(monkeypatch):
    monkeypatch.setattr(deps, "in_virtualenv", lambda: True)
    monkeypatch.setattr(deps, "_pip_target_python", lambda: Path("/env/python"))
    assert deps.update_plan() == [["/env/python", "-m", "pip", "install", "--upgrade", "yt-dlp"]]
    assert deps.update_plan(("yt-dlp", "rich"))[0][-2:] == ["yt-dlp", "rich"]


def test_apt_commands_require_apt_sudo_and_supported_distro(monkeypatch):
    monkeypatch.setattr(deps, "is_supported_distro", lambda: True)
    monkeypatch.setattr(deps.shutil, "which", lambda name: "/usr/bin/" + name if name in ("apt-get", "sudo") else None)
    monkeypatch.setattr(deps.os, "geteuid", lambda: 1000)
    assert deps._apt_commands() == [
        ["sudo", "apt-get", "update"],
        ["sudo", "apt-get", "install", "-y", "ffmpeg"],
    ]
    monkeypatch.setattr(deps.os, "geteuid", lambda: 0)
    assert deps._apt_commands()[0] == ["apt-get", "update"]
    monkeypatch.setattr(deps.shutil, "which", lambda name: None)
    assert deps._apt_commands() is None
    monkeypatch.setattr(deps, "is_supported_distro", lambda: False)
    monkeypatch.setattr(deps.shutil, "which", lambda name: "/usr/bin/" + name)
    assert deps._apt_commands() is None


def test_manual_instructions_apt_system_virtualenv(monkeypatch):
    monkeypatch.setattr(deps, "is_apt_system", lambda: True)
    monkeypatch.setattr(deps, "in_virtualenv", lambda: True)
    lines = deps.manual_instructions(
        [
            Missing("Python 3.9 or newer", "python", "python3"),
            Missing("ffmpeg", "apt", "ffmpeg"),
            Missing("rich", "pip", "rich"),
            Missing("typer", "pip", "typer"),
        ]
    )
    assert lines[0].startswith("sudo apt update && sudo apt install -y python3")
    assert lines[1] == "sudo apt update && sudo apt install -y ffmpeg"
    assert lines[2] == "python3 -m pip install rich typer"


def test_manual_instructions_source_run_uses_app_venv(monkeypatch):
    monkeypatch.setattr(deps, "is_apt_system", lambda: False)
    monkeypatch.setattr(deps, "in_virtualenv", lambda: False)
    lines = deps.manual_instructions([Missing("ffmpeg", "apt", "ffmpeg"), Missing("rich", "pip", "rich")])
    assert lines[0].startswith("# Install FFmpeg")
    assert lines[1] == f"python3 -m venv {deps.APP_VENV}"
    assert lines[2] == f"{deps.APP_VENV}/bin/pip install rich"


def test_guidance_texts_are_lists_of_commands():
    setup = deps.setup_instructions()
    assert "sudo apt update" in setup
    assert any("pipx install ." in line for line in setup)
    guidance = deps.update_guidance()
    assert any("yt-dlp" in line for line in guidance)
    assert any("pipx upgrade media-downloader" in line for line in guidance)


def test_run_command_returns_success_flag_and_never_uses_a_shell(capsys):
    assert deps.run_command([sys.executable, "-c", "print('hello')"]) is True
    assert "hello" in capsys.readouterr().out
    assert deps.run_command([sys.executable, "-c", "raise SystemExit(3)"]) is False
    assert deps.run_command(["/definitely/not/a/program"]) is False
    assert "Could not run command" in capsys.readouterr().out


def test_binary_version_returns_none_for_missing_binary(monkeypatch):
    monkeypatch.setattr(deps.shutil, "which", lambda name: None)
    deps.binary_version.cache_clear()
    assert deps.binary_version("definitely-missing-binary") is None


def test_system_status_shape():
    status = deps.system_status(__version__)
    assert status.app_version == __version__
    assert status.python.ok is True
    assert status.yt_dlp.ok is True
    assert [item.name for item in status.packages] == ["rich", "questionary", "typer", "mutagen"]
    assert len(status.components) == 4 + len(status.packages)
    assert status.missing_names == [item.name for item in status.missing]
    assert status.all_ok == (not status.missing)
    assert isinstance(status.os_name, str) and status.os_name


def test_os_info_and_label():
    name, os_id, os_like, supported = deps.os_info()
    assert isinstance(name, str) and name
    assert isinstance(os_id, str)
    assert isinstance(os_like, tuple)
    assert supported == (os_id in deps.SUPPORTED_DISTROS or any(p in deps.SUPPORTED_DISTROS for p in os_like))
    assert deps.os_label().startswith(name)


def test_in_virtualenv_matches_sys_prefix():
    assert deps.in_virtualenv() == (sys.prefix != sys.base_prefix)
