"""One recorder process per channel: ``python -m dvr.recorder --config F --channel ID``.

It accepts the gateway's DVR connection and writes the channel's active session.
A slow disk blocks only this process; the gateway's bounded queue then drops for
the DVR branch and the loss appears here as a sequence gap.
"""

import argparse
import fcntl
import json
import logging
import os
import select
import signal
import socket
import sqlite3

from .catalog import Catalog, now_us
from .mpegts import Program, Splitter, pid_of
from .segmenter import SessionWriter
from .settings import Settings
from .storage import Storage
from .wire import Decoder

log = logging.getLogger("kliper.dvr")


class Channel:
    """Stream state of one channel, independent of which session is active."""

    def __init__(self, channel_id, catalog, storage, settings, observer=None):
        self.id = channel_id
        self.observer = observer  # same packets and epochs for the proxy branch
        self.catalog, self.storage, self.settings = catalog, storage, settings
        self.program = Program()
        self.splitter = Splitter()
        self.generation = self.sequence = None
        self.last_data_us = 0
        self.writer = None
        self.stats = {
            "records": 0,
            "bytes": 0,
            "gaps": 0,
            "lost_messages": 0,
            "connections": 0,
        }

    def attach_observer(self, observer):
        """Give the proxy branch a new consumer without touching the recording."""
        self.observer = observer
        if self.writer:
            self.writer.attach_observer(observer)

    def feed_wait(self, timeout=5.0):
        """Wait until the proxy feed of the active session is open (tests and
        start-up only: the recording itself never waits for it)."""
        if self.writer:
            self.writer.feed_advance(wait=timeout)

    def record(self, record):
        """Consume one gateway record, marking every break before its data."""
        reason = None
        if self.generation is not None:
            if record.generation != self.generation:
                reason = "source_reconnect"
            elif record.sequence != self.sequence + 1:
                reason = "data_loss"
                self.stats["gaps"] += 1
                self.stats["lost_messages"] += max(
                    record.sequence - self.sequence - 1, 0
                )
        if reason:
            self.splitter = Splitter()
            if reason == "source_reconnect":
                self.program = Program()
            if self.writer:
                self.writer.break_timeline(reason)
        self.generation, self.sequence = record.generation, record.sequence
        self.last_data_us = now_us()
        self.stats["records"] += 1
        self.stats["bytes"] += len(record.payload)
        for packet in self.splitter.feed(record.payload):
            if self.program.is_table(pid_of(packet)):
                self.program.observe(packet)
            if self.writer and self.program.ready:
                self.writer.packet(packet, self.program, record.received_us)
        if self.writer and self.writer.stop_boundary:
            # The Stop waited for the unit in flight and its boundary has come: end the session now.
            self.writer.finalize()
            self.writer = None

    def control(self):
        """Apply what the catalog asks for; runs a few times per second."""
        session = self.catalog.active_session(self.id)
        if self.writer and (not session or session["id"] != self.writer.id):
            self.writer.release_feed()
            self.writer = None
        if session and not self.writer:
            self.writer = SessionWriter(
                self.catalog, self.storage, self.settings, session, self.observer
            )
            with self.catalog.transaction():
                self.catalog.db.execute(
                    "UPDATE sessions SET state='waiting_signal' WHERE id=? AND state='pending'",
                    (session["id"],),
                )
                self.catalog.finish_operations(session["id"], "start")
        if session and session["stop_requested"]:
            wait_us = int(self.settings.stop_wait_seconds * 1_000_000)
            if not self.writer.stop_wait(now_us(), self.last_data_us, wait_us):
                self.writer.finalize()
                self.writer = None
        idle_us = self.settings.idle_close_seconds * 1_000_000
        if (
            self.writer
            and self.writer.segment
            and now_us() - self.last_data_us > idle_us
        ):
            self.writer.break_timeline("signal_lost")

    def heartbeat(self, connected: bool):
        stats = dict(
            self.stats,
            connected=connected,
            last_data_us=self.last_data_us,
            discarded_bytes=self.writer.discarded_bytes if self.writer else 0,
        )
        self.catalog.db.execute(
            "INSERT OR REPLACE INTO recorders VALUES (?,?,?)",
            (self.id, now_us(), json.dumps(stats)),
        )

    def shutdown(self):
        """Publish the open segment; the session stays active and resumes later."""
        if self.writer:
            self.writer.close_segment(seal=True)
            self.writer._end_epoch()
            self.writer.release_feed()


def serve(settings: Settings, channel_id: str, stop=lambda: False):
    storage = Storage(settings.root, settings.quota_bytes, settings.min_free_bytes)
    lock = open(storage.root / "run" / f"{channel_id}.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # one recorder per channel
    catalog = Catalog(storage.catalog_path)
    channel = Channel(channel_id, catalog, storage, settings)
    path = storage.socket_path(channel_id)
    path.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o600)
    server.listen(1)
    connection, decoder = None, None
    next_control = next_heartbeat = 0
    try:
        while not stop():
            readable = select.select(
                [server] + ([connection] if connection else []), [], [], 0.2
            )[0]
            if server in readable:
                if connection:
                    connection.close()
                connection, decoder = server.accept()[0], Decoder()
                channel.stats["connections"] += 1
            elif connection and connection in readable:
                try:
                    data = connection.recv(1 << 18)
                    for record in decoder.feed(data):
                        try:
                            channel.record(record)
                        except (OSError, sqlite3.Error):
                            # The next record shows as a gap if this one was lost.
                            log.exception("channel %s: record not stored", channel_id)
                except (ValueError, ConnectionError):
                    log.warning("channel %s: broken input, reconnecting", channel_id)
                    data = b""
                if not data:
                    connection.close()
                    connection = None
            if now_us() >= next_control:
                next_control = now_us() + 200_000
                try:
                    channel.control()
                    if now_us() >= next_heartbeat:
                        next_heartbeat = now_us() + 1_000_000
                        channel.heartbeat(connection is not None)
                except (OSError, sqlite3.Error):
                    log.exception(
                        "channel %s: control step failed, will retry", channel_id
                    )
    finally:
        channel.shutdown()
        server.close()
        path.unlink(missing_ok=True)
        catalog.close()
        lock.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--channel", required=True)
    arguments = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    settings = Settings.load(arguments.config)
    if arguments.channel not in settings.channels:
        raise SystemExit("unknown channel")
    stopping = []
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stopping.append(True))
    serve(settings, arguments.channel, lambda: bool(stopping))


if __name__ == "__main__":
    main()
