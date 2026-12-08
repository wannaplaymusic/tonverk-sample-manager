"""Lightweight non-blocking WAV audition player using macOS `afplay`."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class SampleAuditionPlayer:
    """Plays single WAV samples without blocking the UI thread."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None
        self._afplay = shutil.which("afplay")

    @property
    def is_supported(self) -> bool:
        return self._afplay is not None

    def stop(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=0.3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
        self._proc = None

    def play(self, path: Path) -> bool:
        self.stop()
        if not self._afplay or not path.is_file():
            return False
        try:
            self._proc = subprocess.Popen(
                [self._afplay, str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            self._proc = None
            return False
