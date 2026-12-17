"""ANSI-aware console logger safe for Windows PowerShell/CMD and non-TTY pipes."""

from __future__ import annotations

import os
import sys
from typing import Any


def _enable_windows_ansi() -> bool:
    """Enable VT100 ANSI escape processing on Windows consoles when attached to a TTY."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        enable_vt = 0x0004
        if mode.value & enable_vt:
            return True
        return bool(kernel32.SetConsoleMode(handle, mode.value | enable_vt))
    except Exception:
        return False


class Logger:
    """Structured terminal logger with optional ANSI colors."""

    def __init__(self, use_color: bool | None = None) -> None:
        if use_color is None:
            no_color = bool(os.environ.get("NO_COLOR"))
            is_tty = hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
            use_color = (not no_color) and is_tty and _enable_windows_ansi()
        self.use_color = use_color

    def _prefix(self, tag: str, ansi_code: str) -> str:
        if self.use_color:
            return f"\033[{ansi_code}m{tag}\033[0m"
        return tag

    @staticmethod
    def _format(msg: str, *args: Any, **kwargs: Any) -> str:
        if args:
            return msg % args
        if kwargs:
            return msg.format(**kwargs)
        return msg

    def success(self, msg: str, *args: Any, **kwargs: Any) -> None:
        print(f"{self._prefix('[+]', '92')} {self._format(msg, *args, **kwargs)}")

    def info(self, msg: str, *args: Any, **kwargs: Any) -> None:
        print(f"{self._prefix('[*]', '94')} {self._format(msg, *args, **kwargs)}")

    def warn(self, msg: str, *args: Any, **kwargs: Any) -> None:
        print(f"{self._prefix('[!]', '93')} {self._format(msg, *args, **kwargs)}")

    def error(self, msg: str, *args: Any, **kwargs: Any) -> None:
        print(
            f"{self._prefix('[-]', '91')} {self._format(msg, *args, **kwargs)}",
            file=sys.stderr,
        )


log = Logger()
