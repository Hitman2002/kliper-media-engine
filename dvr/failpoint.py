"""Crash points for tests: ``KLIPER_FAILPOINT=<name>`` kills the process there.

The process receives a real SIGKILL (no handlers, no atexit, no flushing of
anything the OS has not yet been given), so a test sees exactly what a power-less
crash leaves behind. Without the variable ``hit`` is one comparison and nothing
else; production never sets it.
"""

import os
import signal

_NAME = os.environ.get("KLIPER_FAILPOINT") or None


def hit(name: str) -> None:
    if _NAME is not None and name == _NAME:
        os.kill(os.getpid(), signal.SIGKILL)
