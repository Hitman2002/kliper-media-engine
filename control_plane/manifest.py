"""Private bounded records under an existing service-owned directory."""

import json
import os
from pathlib import Path
import stat
from uuid import uuid4

from .process_backend import BackendError


def _directory(path: Path):
    """Walk every directory component without following links."""
    if not path.is_absolute() or ".." in path.parts:
        raise BackendError("absolute private path required")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            nxt = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise BackendError("unsafe directory")
        return fd
    except BaseException:
        os.close(fd)
        raise


class Records:
    """JSON records named only by trusted slot and generation numbers."""

    def __init__(self, path: Path):
        self.path = path

    def read(self, name):
        """Return None only for a missing record. Reject ambiguous or unsafe files."""
        if not name or "/" in name or name in (".", ".."):
            raise BackendError("invalid record name")
        try:
            directory = _directory(self.path)
            try:
                try:
                    fd = os.open(
                        name,
                        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                        dir_fd=directory,
                    )
                except FileNotFoundError:
                    return None
                with os.fdopen(fd, "rb") as source:
                    info = os.fstat(fd)
                    if (
                        not stat.S_ISREG(info.st_mode)
                        or info.st_uid != os.getuid()
                        or stat.S_IMODE(info.st_mode) != 0o600
                        or info.st_nlink != 1
                    ):
                        raise BackendError("unsafe record")
                    raw = source.read(4097)
                    data = json.loads(raw)
                    if (
                        not isinstance(data, dict)
                        or len(raw) > 4096
                        or json.dumps(data, sort_keys=True).encode() != raw
                    ):
                        raise BackendError("invalid record")
                    return data
            finally:
                os.close(directory)
        except (OSError, ValueError, RecursionError):
            raise BackendError("record unreadable") from None

    def write(self, name, data):
        """Publish exactly one fsynced record and sync its directory."""
        tmp = f".{uuid4().hex}.tmp"
        if not name or "/" in name or name in (".", ".."):
            raise BackendError("invalid record name")
        try:
            directory = _directory(self.path)
            try:
                fd = os.open(
                    tmp,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=directory,
                )
                with os.fdopen(fd, "wb") as dest:
                    dest.write(json.dumps(data, sort_keys=True).encode())
                    dest.flush()
                    os.fsync(dest.fileno())
                os.replace(tmp, name, src_dir_fd=directory, dst_dir_fd=directory)
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError:
            raise BackendError("record not durable") from None
