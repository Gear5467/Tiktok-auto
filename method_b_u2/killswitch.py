"""Kill switch (safety rule 5): `q` on the Mac keyboard or volume-down on the phone.

Both set the same threading.Event; the bot checks it before every tap and inside every wait.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from typing import Callable


def is_volume_down(line: str) -> bool:
    """`adb shell getevent -l` line for a volume-down key press, e.g.
    '/dev/input/event3: EV_KEY       KEY_VOLUMEDOWN       DOWN'"""
    parts = line.split()
    return "EV_KEY" in parts and "KEY_VOLUMEDOWN" in parts and "DOWN" in parts


class KeyboardKill:
    """Reads single keys from the terminal (cbreak mode); `q` or `Q` sets the event."""

    def __init__(self, kill: threading.Event, on_kill: Callable[[str], None] | None = None):
        self.kill = kill
        self.on_kill = on_kill
        self._old = None
        self._thread: threading.Thread | None = None
        self.active = False

    def start(self) -> bool:
        if not sys.stdin.isatty():
            return False
        import termios
        import tty
        fd = sys.stdin.fileno()
        self._old = termios.tcgetattr(fd)
        tty.setcbreak(fd)
        self._thread = threading.Thread(target=self._loop, name="kill-keyboard", daemon=True)
        self._thread.start()
        self.active = True
        return True

    def _loop(self) -> None:
        fd = sys.stdin.fileno()
        while not self.kill.is_set():
            try:
                ch = os.read(fd, 1)
            except OSError:
                return
            if ch in (b"q", b"Q"):
                self.kill.set()
                if self.on_kill:
                    self.on_kill("keyboard_q")
                return

    def stop(self) -> None:
        if self._old is not None:
            import termios
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._old)
            self._old = None


class PhoneVolumeKill:
    """Watches `adb shell getevent -l` for KEY_VOLUMEDOWN DOWN."""

    def __init__(self, kill: threading.Event, serial: str | None = None,
                 on_kill: Callable[[str], None] | None = None, adb: str = "adb"):
        self.kill = kill
        self.on_kill = on_kill
        self.cmd = [adb, *(["-s", serial] if serial else []), "shell", "getevent", "-l"]
        self.proc: subprocess.Popen | None = None
        self.active = False

    def start(self) -> bool:
        try:
            self.proc = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         text=True, bufsize=1)
        except OSError:
            return False
        threading.Thread(target=self._loop, name="kill-volume", daemon=True).start()
        self.active = True
        return True

    def _loop(self) -> None:
        assert self.proc and self.proc.stdout
        for line in self.proc.stdout:
            if self.kill.is_set():
                return
            if is_volume_down(line):
                self.kill.set()
                if self.on_kill:
                    self.on_kill("phone_volume_down")
                return
        self.active = False   # adb exited (cable unplugged?)

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
