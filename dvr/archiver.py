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

from . import feed_journal
from .catalog import Catalog, Conflict
from .playlist import render, render_proxy
from .proxy_store import ProxyStore
from .settings import Settings
from .storage import Storage, publish, write_atomic

log = logging.getLogger("kliper.dvr")


def file_sha256(path: Path) -> str:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


class LocalArchive:
    def __init__(self, root):
        self.root = Path(root)

    def put_proxy(self, session, store: ProxyStore) -> None:
        """Copy every proxy pair with its map, and the epoch references."""
        rows = store.rows(session["id"])
        if not rows:
            return
        target = self.root / session["id"] / "proxy"
        for row in rows:
            directory = target / str(row["epoch"])
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            name = f"{row['seq']:09d}"
            for source, suffix, digest in (
                ("segment.ts", ".ts", row["ts_sha256"]),
                ("map.json", ".json", row["map_sha256"]),
            ):
                final = directory / (name + suffix)
                if not final.exists():
                    partial = directory / f".{name}{suffix}.partial"
                    with open(partial, "wb") as write:
                        write.write(store.read(row, source))
                        write.flush()
                        os.fsync(write.fileno())
                    publish(partial, final)
                if file_sha256(final) != digest:
                    raise OSError(f"checksum mismatch: {final.name}")
        listed = [row for row in rows if row["listed"]]
        write_atomic(
            target / "index.m3u8",
            render_proxy(listed, store.target_seconds, store.final(session)),
        )
        write_atomic(
            target / "catalog.json",
            json.dumps(
                {
                    "epochs": store.epochs(session["id"]),
                    "generations": store.generations(session["id"]),
                    "segments": rows,
                    "gaps": store.gaps(session["id"]),
                    "time_gaps": store.time_gaps(session["id"]),
                    "drops": store.drops(session["id"]),
                    "losses": store.losses(session["id"]),
                    "feed_events": store.feed_events(session["id"]),
                    "feed_evidence": feed_journal.evidence(
                        session, store.storage.session_directory(session["id"])
                    ),
                    "complete": store.complete(session["id"]),
                },
                indent=1,
            ),
        )

    def put(self, session: dict, segments: list, source: Path, timelines=()) -> None:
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
            json.dumps(
                {"session": session, "segments": segments, "timelines": timelines},
                indent=1,
                default=lambda o: o.hex() if isinstance(o, bytes) else str(o),
            ),
        )


def run_once(catalog: Catalog, storage: Storage, archive: LocalArchive) -> None:
    proxy = ProxyStore(catalog, storage)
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
                catalog.timelines(session["id"]),
            )
            archive.put_proxy(session, proxy)
            state, error = "archived", None
        except (OSError, Conflict) as failure:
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
