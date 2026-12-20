"""Local storage: one directory per session, atomic publication, no overwrite."""

import os
from pathlib import Path


def fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_atomic(path: Path, text: str) -> None:
    """Replace a derived file (playlist, manifest) in one step."""
    temporary = path.with_name(f".{path.name}.tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    fsync_directory(path.parent)


def publish(partial: Path, final: Path) -> None:
    """Give a fsynced file its public name; fails rather than overwrite."""
    os.link(partial, final)
    os.unlink(partial)
    fsync_directory(final.parent)


class Storage:
    def __init__(self, root, quota_bytes: int, min_free_bytes: int):
        self.root = Path(root)
        self.quota_bytes = quota_bytes
        self.min_free_bytes = min_free_bytes
        (self.root / "sessions").mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.root / "run").mkdir(exist_ok=True, mode=0o700)

    @property
    def catalog_path(self) -> Path:
        return self.root / "catalog.sqlite3"

    def session_directory(self, session_id: str) -> Path:
        return self.root / "sessions" / session_id

    def socket_path(self, channel_id: str) -> Path:
        return self.root / "run" / f"{channel_id}.sock"

    def free_bytes(self) -> int:
        stats = os.statvfs(self.root)
        return stats.f_bavail * stats.f_frsize

    def refusal(self, used_bytes: int):
        """Why more media must not be written now, or None. Not a hard quota:
        other writers of the filesystem are not limited by it."""
        if used_bytes >= self.quota_bytes:
            return "quota_exceeded"
        if self.free_bytes() < self.min_free_bytes:
            return "low_disk_space"
        return None
