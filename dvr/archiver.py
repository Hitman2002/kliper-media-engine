"""Copy requested sessions to the archive target: ``python -m dvr.archiver --config F``.

Only a local directory target exists. A remote target (Storage Box) has to offer
the same ``put``. The recording itself is never removed or changed.
"""

import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import signal
import time

from .catalog import Catalog
from .playlist import render
from .settings import Settings
from .storage import Storage, publish, write_atomic

log = logging.getLogger("kliper.dvr")


def file_sha256(path: Path) -> str:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


class LocalArchive:
    def __init__(self, root):
        self.root = Path(root)

    def put(self, session: dict, segments: list, source: Path) -> None:
        """Copy and verify every segment; safe to repeat after an interruption."""
        target = self.root / session["id"]
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        for segment in segments:
            final = target / segment["name"]
            if not final.exists():
                partial = target / f".{segment['name']}.partial"
                with (
                    open(source / segment["name"], "rb") as read,
                    open(partial, "wb") as write,
                ):
                    while block := read.read(1 << 20):
                        write.write(block)
                    write.flush()
                    os.fsync(write.fileno())
                publish(partial, final)
            if file_sha256(final) != segment["sha256"]:
                raise OSError(f"checksum mismatch: {segment['name']}")
        write_atomic(target / "index.m3u8", render(session, segments))
        write_atomic(
            target / "session.json",
            json.dumps({"session": session, "segments": segments}, indent=1),
        )


def run_once(catalog: Catalog, storage: Storage, archive: LocalArchive) -> None:
    for session in catalog.all(
        "SELECT * FROM sessions WHERE archive_state IN ('requested','archiving')"
    ):
        catalog.db.execute(
            "UPDATE sessions SET archive_state='archiving' WHERE id=?", (session["id"],)
        )
        try:
            archive.put(
                session,
                catalog.segments(session["id"]),
                storage.session_directory(session["id"]),
            )
            state, error = "archived", None
        except OSError as failure:
            log.warning("archive of %s failed: %s", session["id"], failure)
            state, error = "failed", "archive_copy_failed"
        with catalog.transaction():
            catalog.db.execute(
                "UPDATE sessions SET archive_state=?, archive_error=? WHERE id=?",
                (state, error, session["id"]),
            )
            catalog.finish_operations(session["id"], "archive", error)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    settings = Settings.load(parser.parse_args().config)
    if not settings.archive_root:
        raise SystemExit("archive_root is not configured")
    storage = Storage(settings.root, settings.quota_bytes, settings.min_free_bytes)
    catalog = Catalog(storage.catalog_path)
    stopping = []
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stopping.append(True))
    while not stopping:
        run_once(catalog, storage, LocalArchive(settings.archive_root))
        time.sleep(1)


if __name__ == "__main__":
    main()
