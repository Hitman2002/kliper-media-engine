"""One recorded session in a child process, for the A1/A2 crash tests.

``python -m dvr.tests.feed_crash ROOT MODE``; the parent sets ``KLIPER_FAILPOINT``
so the child is killed (SIGKILL) at a durable step. Modes: ``healthy`` (the
observer takes everything), ``refuse`` (it refuses from the third block),
``enospc`` (run inside ``unshare -Urm``: a really full tmpfs). The observer
appends one byte to ``ROOT.offered`` per call, so the parent can prove that
nothing was offered before the journal and its mark were durable (I1).
"""

import json
import os
import subprocess
import sys
import threading
import time
import uuid

from dvr import feed_journal
from dvr.catalog import Catalog
from dvr.recorder import Channel
from dvr.segmenter import TAP_CHUNK_BYTES
from dvr.settings import Settings
from dvr.storage import Storage
from dvr.tests import v2
from dvr.tests.test_contract_v2 import Player

CHANNEL = "11111111-1111-4111-8111-111111111111"
root, mode = sys.argv[1], sys.argv[2]
offered_path = root.rstrip("/") + ".offered"


class Observer:
    def __init__(self):
        self.calls = 0
        self.entered = threading.Event()  # concurrent_callback: A is inside data()
        self.release = threading.Event()
        self.blocked_thread = None

    def _mark(self):
        with open(offered_path, "ab") as handle:
            handle.write(b"x")

    def epoch(self, value):
        self._mark()

    def data(self, value):
        self._mark()
        self.calls += 1
        if mode == "bframes":
            # every block is refused; what was offered is logged for the oracle
            from dvr.tests.test_feed_pts_cover import video_pts

            with open(root.rstrip("/") + ".pts", "a") as handle:
                handle.write(json.dumps(video_pts(value)) + "\n")
            return False
        if mode == "concurrent_callback" and threading.current_thread() is (
            self.blocked_thread
        ):  # the callback began before E1 and refuses after intake closed
            self.entered.set()
            self.release.wait(20)
            return False
        return not (mode in ("refuse", "timeout_data") and self.calls >= 3)

    def end(self, value):
        self._mark()


if mode == "enospc":
    os.makedirs(root, exist_ok=True)
    subprocess.run(
        ["mount", "-t", "tmpfs", "-o", "size=700k", "none", root], check=True
    )
settings = Settings(
    root=root, channels={CHANNEL: {}}, quota_bytes=1 << 30, min_free_bytes=0
)
storage = Storage(root, settings.quota_bytes, 0)
catalog = Catalog(storage.catalog_path)
channel = Channel(CHANNEL, catalog, storage, settings, Observer())
catalog.request("t", str(uuid.uuid4()), "start", {"channel_id": CHANNEL})
channel.control()
session = channel.writer.id
result = {"session": session}

if mode == "enospc":
    channel.feed_wait()
    feed = channel.writer.feed
    with open(f"{root}/ballast", "wb") as ballast:  # leave 60 KiB
        ballast.write(b"x" * (storage.free_bytes() - 60_000))
    deadline = time.monotonic() + 20
    for index in range(100_000):  # more records than the free space holds
        feed.note(1, "unconfirmed", "offer_refused", index * 10, index * 10 + 5)
        if feed.broken or time.monotonic() > deadline:
            break
        if index % 256 == 255:
            time.sleep(0.06)
    result.update(broken=feed.broken, flags=feed.flags, notes=index + 1)
    os.unlink(f"{root}/ballast")  # the catalog needs room to finish the session
else:
    player = Player(channel)
    if mode == "bframes":
        with open(os.environ["KLIPER_TEST_TS"], "rb") as handle:
            player.play(handle.read())
    else:
        player.play(v2.original("restart"))  # also opens the gate (feed_wait)
    feed = channel.writer.feed
    if mode in ("timeout_late", "timeout_data"):
        # The disk stalls for 1 s once the feed is being closed; the deadline is
        # 0.3 s. timeout_late: the empty queue means CLOSED is what stalls (A2.6);
        # timeout_data: unwritten ranges stall first (A2.7).
        channel.writer.feed_close_seconds = 0.3
        original = feed._sync

        def stalled(fd):
            if feed.close_requested:
                time.sleep(1.0)
            return original(fd)

        feed._sync = stalled
    if mode == "rogue_before_fence":
        # A caller outside the recorder thread notes an event after E4 and before
        # the final fence (the E5 transaction): E5 must not confirm.
        import threading as _t

        from dvr import failpoint as _fp

        _hit = _fp.hit

        def _inject(name):
            if name == "e5.before_commit":
                th = _t.Thread(
                    target=lambda: feed.note(1, "unconfirmed", "offer_refused", 5, 6)
                )
                th.start()
                th.join()
            _hit(name)

        _fp.hit = _inject
    if mode == "concurrent_callback":
        # A real flush_tap() on thread A is inside observer.data() before E1; the
        # finish runs on this thread; A returns False only after E1 closed intake.
        from dvr import failpoint as _fp

        observer = channel.writer.observer
        writer_ = channel.writer
        # a multi-frame block: PTS 1 018 800 .. 1 080 000 (18 frames), 3 chunks
        writer_.tap += b"\0" * (TAP_CHUNK_BYTES * 2 + 1316)
        writer_.tap_from, writer_.tap_high = 1_018_800, 1_080_000
        writer_.unit = (1_062_000, False)  # B-frames: the last unit is not the highest
        worker = threading.Thread(target=writer_.flush_tap)
        observer.blocked_thread = worker
        worker.start()
        assert observer.entered.wait(10)
        _hit2 = _fp.hit

        def _on_e1(name):
            if name == "e1.intake_closed":
                observer.release.set()
                time.sleep(0.2)  # the callback returns while E1 is being decided
            _hit2(name)

        _fp.hit = _on_e1
    if mode in ("serial_block", "serial_raise", "serial_second_chunk"):
        # The same 18-frame, 3-chunk block, flushed on this thread, refused / raising
        # / refused from the second chunk on; then the normal stop (SIGKILL after E5).
        writer_ = channel.writer
        writer_.tap += b"\0" * (TAP_CHUNK_BYTES * 2 + 1316)
        writer_.tap_from, writer_.tap_high = 1_018_800, 1_080_000
        writer_.unit = (1_062_000, False)  # B-frames: the last unit is not the highest
        observer = writer_.observer
        original_data = observer.data

        def _data(value, _o=original_data, _calls=[0]):
            _calls[0] += 1
            if mode == "serial_raise":
                raise RuntimeError("observer failed")
            if mode == "serial_second_chunk" and _calls[0] == 1:
                return True
            return False

        observer.data = _data
        writer_.flush_tap()
    if mode == "inflight_stuck":
        # A producer entered before E1 and is delayed past the deadline while the
        # disk is blocked; the fence must not close around it.
        import threading as _t

        channel.writer.feed_close_seconds = 0.3
        assert feed.enter()
        original = feed._sync

        def stalled(fd):
            if feed.close_requested:
                time.sleep(1.0)
            return original(fd)

        feed._sync = stalled
        _t.Timer(
            1.5,
            lambda: (feed.note(1, "unconfirmed", "offer_refused", 5, 6), feed.leave()),
        ).start()
    if mode == "overflow":
        original = feed._sync

        def slow(fd):  # the first batch is slow: the ring fills behind it
            time.sleep(0.8)
            feed._sync = original
            return original(fd)

        feed._sync = slow
        for index in range(2500):
            feed.note(index % 4, "unconfirmed", "offer_refused", index, index)

writer = channel.writer
catalog.request(
    "t", str(uuid.uuid4()), "stop", {"channel_id": CHANNEL, "session_id": session}
)
channel.control()
if writer.feed is not None and writer.feed.thread is not None:
    writer.feed.thread.join(10)  # let a late write finish before the evidence is read
row = catalog.session(session)
result["state"] = row["state"]
found = feed_journal.evidence(row, storage.session_directory(session))
found["ranges"] = len(found["ranges"])  # the count is enough here
result["evidence"] = found
result["segments"] = len(catalog.segments(session))
print(json.dumps(result))
