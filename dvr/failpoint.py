"""Crash points for tests: ``KLIPER_FAILPOINT=<name>`` kills the process there.

Only the test suite sets the variable. In normal operation ``hit`` is one
comparison with ``None``. The kill is ``os._exit(137)``: no handler, no flush,
no ``finally`` runs, which is what a SIGKILL or a power cut leaves behind.
"""

import os

_NAME = os.environ.get("KLIPER_FAILPOINT") or None


def hit(name: str) -> None:
    if _NAME is not None and name == _NAME:
        os._exit(137)
