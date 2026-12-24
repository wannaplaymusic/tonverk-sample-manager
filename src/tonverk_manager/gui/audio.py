"""Lightweight non-blocking cross-platform WAV audition player (zero external deps)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

try:
    import winsound  # type: ignore[import-not-found]
except ImportError:
    winsound = None


class SampleAuditionPlayer:
    """Plays single WAV samples without blocking the UI thread across macOS, Linux, and Windows."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None
        self._cmd_prefix: list[str] | None = self._detect_cli_player()
        self._use_winsound: bool = sys.platform == "win32" and winsound is not None and self._cmd_prefix is None

    @staticmethod
    def _detect_cli_player() -> list[str] | None:
        if sys.platform == "darwin":
            exe = shutil.which("afplay")
            return [exe] if exe else None
        if sys.platform.startswith("linux"):
            for candidate, extra in (
                ("paplay", []),
                ("aplay", ["-q"]),
                ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet"]),
            ):
                exe = shutil.which(candidate)
                if exe:
                    return [exe, *extra]
        elif sys.platform == "win32":
            exe = shutil.which("ffplay")
            if exe:
                return [exe, "-nodisp", "-autoexit", "-loglevel", "quiet"]
        return None

    @property
    def is_supported(self) -> bool:
        return self._cmd_prefix is not None or self._use_winsound

    def stop(self) -> None:
        if self._use_winsound and winsound is not None:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass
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
        if not path.is_file():
            return False
        if self._use_winsound and winsound is not None:
            try:
                winsound.PlaySound(
                    str(path),
                    winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
                )
                return True
            except Exception:
                return False
        if not self._cmd_prefix:
            return False
        try:
            self._proc = subprocess.Popen(
                [*self._cmd_prefix, str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            self._proc = None
            return False
