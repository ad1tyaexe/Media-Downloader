"""Drive interactive terminal programs (Questionary prompts) inside a pseudo terminal.

Used by the TUI integration tests. Linux only (uses pty, termios and fcntl).
"""

from __future__ import annotations

import fcntl
import os
import pty
import re
import select
import struct
import subprocess
import termios
import time

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]|\r")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


class PtySession:
    def __init__(self, cmd: list[str], env: dict[str, str], cols: int = 110, rows: int = 40, cwd: str | None = None):
        self.master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self.proc = subprocess.Popen(
            cmd, stdin=slave, stdout=slave, stderr=slave, env=env, cwd=cwd,
            close_fds=True, start_new_session=True,
        )
        os.close(slave)
        self.raw = b""

    def _absorb(self, timeout: float = 0.2) -> bool:
        ready, _, _ = select.select([self.master], [], [], timeout)
        if not ready:
            return False
        try:
            data = os.read(self.master, 65536)
        except OSError:
            return False
        if not data:
            return False
        # Answer terminal cursor-position queries so prompt_toolkit does not warn.
        if b"\x1b[6n" in data:
            try:
                os.write(self.master, b"\x1b[1;1R")
            except OSError:
                pass
        self.raw += data
        return True

    def text(self, start: int = 0) -> str:
        return strip_ansi(self.raw[start:].decode("utf-8", "replace"))

    def mark(self) -> int:
        return len(self.raw)

    def wait_for(self, needle: str, timeout: float = 20.0, start: int = 0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if needle in self.text(start):
                return True
            self._absorb(0.1)
        return False

    def send(self, data: str, pause: float = 0.25) -> None:
        os.write(self.master, data.encode())
        time.sleep(pause)

    def type_text(self, text: str, pause: float = 0.25) -> None:
        """Clear the current input line and type new text (no Enter)."""
        os.write(self.master, b"\x15")
        time.sleep(0.1)
        os.write(self.master, text.encode())
        time.sleep(pause)

    def send_line(self, text: str = "", pause: float = 0.25) -> None:
        os.write(self.master, text.encode())
        time.sleep(0.15)
        os.write(self.master, b"\r")
        time.sleep(pause)

    def drain(self, seconds: float = 0.4) -> None:
        end = time.time() + seconds
        while time.time() < end:
            self._absorb(0.05)

    def close(self) -> None:
        try:
            self.proc.terminate()
            self.proc.wait(timeout=3)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        try:
            os.close(self.master)
        except OSError:
            pass
