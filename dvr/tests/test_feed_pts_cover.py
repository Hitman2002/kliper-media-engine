"""F1.4: the PTS cover of a refused block with real B-frames (H.264 and HEVC).

Decode order is not PTS order: the last unit of a block is not its highest PTS.
The oracle here is independent of the recorder: the observer parses the bytes it
was OFFERED (the video PES starts in each chunk) and the evidence must cover
every one of those PTS values, for refused, raising and partly accepted blocks.
"""

import subprocess
import unittest

from dvr import feed_journal as fj
from dvr import mpegts
from dvr.catalog import Catalog
from dvr.tests.test_contract_v2 import Capture, V2Case

STREAMS = {
    # name: (codec, encoder arguments)
    "h264_bf0": ("libx264", ["-bf", "0", "-g", "25"]),
    "h264_bf2": ("libx264", ["-bf", "2", "-g", "25"]),
    "h264_bf4_pyramid": (
        "libx264",
        ["-bf", "4", "-g", "50", "-x264-params", "b-pyramid=normal:bframes=4"],
    ),
    "h264_open_gop": (
        "libx264",
        ["-bf", "3", "-g", "30", "-x264-params", "open-gop=1:bframes=3:keyint=30"],
    ),
    "hevc_bf3": (
        "libx265",
        ["-x265-params", "bframes=3:b-pyramid=1:keyint=25:log-level=error"],
    ),
    "hevc_open_gop": (
        "libx265",
        ["-x265-params", "bframes=4:open-gop=1:keyint=30:log-level=error"],
    ),
}
_cache = {}


def stream(name):
    """A 8 s, 25 fps synthetic stream encoded with real B-frames (cached)."""
    if name not in _cache:
        encoder, extra = STREAMS[name]
        _cache[name] = subprocess.check_output(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                "testsrc2=s=256x144:r=25:d=8", "-an", "-c:v", encoder,
                "-preset", "ultrafast", "-sc_threshold", "0", *extra,
                "-f", "mpegts", "pipe:1",
            ],
            timeout=120,
        )  # fmt: skip
    return _cache[name]


def video_pts(data: bytes):
    """PTS of every video PES that starts in these bytes (independent of the
    recorder: it reads the bytes, not the recorder's state)."""
    found = []
    for offset in range(0, len(data) - 187, 188):
        packet = data[offset : offset + 188]
        if packet[0] != 0x47 or not mpegts.payload_start(packet):
            continue
        body = mpegts.payload_of(packet)
        if len(body) > 9 and body[:3] == b"\0\0\1" and 0xE0 <= body[3] <= 0xEF:
            times = mpegts.pes_times(packet)
            if times:
                found.append(times[0])
    return found


def without_pts(data: bytes, every: int):
    """The same stream with the PTS flag cleared in every Nth video PES start."""
    out, count = bytearray(data), 0
    for offset in range(0, len(out) - 187, 188):
        packet = bytes(out[offset : offset + 188])
        if not mpegts.payload_start(packet):
            continue
        body = mpegts.payload_of(packet)
        if len(body) > 9 and body[:3] == b"\0\0\1" and 0xE0 <= body[3] <= 0xEF:
            count += 1
            if count % every == 0:
                start = 188 - len(body)
                out[offset + start + 7] &= 0x3F  # no PTS, no DTS
    return bytes(out)


# --- a synthetic transport stream with an exact, chosen decode order ---------------

PAT_PID, PMT_PID, VIDEO_PID = 0, 0x100, 0x101


def crc_less(section: bytes) -> bytes:
    return section + b"\0\0\0\0"  # the recorder never checks the CRC


def ts(pid, payload, counter, first):
    """One or more 188-byte packets; the last one is padded by an adaptation field."""
    out, offset = [], 0
    while offset < len(payload) or first:
        room = 184
        chunk = payload[offset : offset + room]
        offset += len(chunk)
        head = bytes([0x47, (0x40 if first else 0) | pid >> 8, pid & 0xFF])
        if len(chunk) < room:
            pad = room - len(chunk)
            adaptation = bytes([pad - 1]) + (
                b"\0" + b"\xff" * (pad - 2) if pad > 1 else b""
            )
            out.append(head + bytes([0x30 | counter[pid] & 15]) + adaptation + chunk)
        else:
            out.append(head + bytes([0x10 | counter[pid] & 15]) + chunk)
        counter[pid] += 1
        first = False
        if offset >= len(payload):
            break
    return b"".join(out)


def stamp(prefix, value):
    return bytes(
        [
            prefix << 4 | (value >> 30 & 7) << 1 | 1,
            value >> 22 & 0xFF,
            (value >> 15 & 0x7F) << 1 | 1,
            value >> 7 & 0xFF,
            (value & 0x7F) << 1 | 1,
        ]
    )


def tables(counter, stream_type):
    pat = b"\0" + crc_less(
        bytes([0, 0xB0, 13, 0, 1, 0xC1, 0, 0, 0, 1, 0xE0 | PMT_PID >> 8, PMT_PID & 255])
    )
    pmt = b"\0" + crc_less(
        bytes(
            [2, 0xB0, 18, 0, 1, 0xC1, 0, 0, 0xE0 | VIDEO_PID >> 8, VIDEO_PID & 255]
            + [0xF0, 0, stream_type, 0xE0 | VIDEO_PID >> 8, VIDEO_PID & 255, 0xF0, 0]
        )
    )
    return ts(PAT_PID, pat, counter, True) + ts(PMT_PID, pmt, counter, True)


def pattern(kind):
    """Decode-order list of display slots of one closed GOP (a permutation)."""
    if kind == "ipp":
        return list(range(12))
    if kind == "ibbp":
        order = [0]
        for m in range(4):
            order += [m * 3 + 3, m * 3 + 1, m * 3 + 2]
        return order
    if kind == "pyramid":
        return [0, 4, 2, 1, 3, 8, 6, 5, 7, 12, 10, 9, 11, 17, 14, 13, 16, 15]
    if kind == "hierarchical":
        return [0, 8, 4, 2, 1, 3, 6, 5, 7, 16, 12, 10, 9, 11, 14, 13, 15]
    raise KeyError(kind)


CODECS = {
    "h264": (0x1B, b"\x67", b"\x65", b"\x41"),
    "hevc": (0x24, b"\x40\x01", b"\x26\x01", b"\x02\x01"),
}


def synthetic(kind, codec, groups=14, start=900_000):
    """GOPs of ``kind``: every unit has its own PTS/DTS and a different size, units
    span several TS packets, GOP boundaries fall at different offsets in a chunk."""
    stream_type, parameter, idr, trail = CODECS[codec]
    order = pattern(kind)
    delay = max(k - slot for k, slot in enumerate(order))
    counter = {PAT_PID: 0, PMT_PID: 0, VIDEO_PID: 0}
    out = [tables(counter, stream_type)]
    decode = 0
    for group in range(groups):
        base = start + group * len(order) * 3600
        for k, slot in enumerate(order):
            pts = base + slot * 3600 + delay * 3600
            dts = start + decode * 3600
            key = k == 0
            size = 5200 if key else 500 + (decode * 379) % 1500
            nal = b"\0\0\0\1" + (parameter + b"\xab" * 20 + b"\0\0\0\1" if key else b"")
            es = nal + (idr if key else trail) + b"\xab" * size
            pes = b"\0\0\1\xe0\0\0\x80\xc0\x0a" + stamp(3, pts) + stamp(1, dts) + es
            out.append(ts(VIDEO_PID, pes, counter, True))
            decode += 1
        if group % 5 == 4:
            out.append(tables(counter, stream_type))
    return b"".join(out)


class Offered(Capture):
    """Keeps what each ``data`` call was offered; refuses or raises by policy."""

    def __init__(self, policy):
        super().__init__()
        self.policy, self.calls, self.pts = policy, 0, []

    def data(self, value):
        self.calls += 1
        self.pts.append(video_pts(value))
        verdict = self.policy(self.calls)
        if verdict == "raise":
            raise RuntimeError("observer failed")
        return verdict


class CoverCase(V2Case):
    def setUp(self):
        super().setUp()
        self.stop()  # the session of setUp is not used: one per stream below

    def run_stream(self, data, policy):
        """Record ``data`` into a fresh session whose observer follows ``policy``."""
        self.observer = Offered(policy)
        self.channel.observer = self.observer
        self.sid = self.start()
        self.player.play(data)
        self.stop()
        db = Catalog(self.storage.catalog_path)
        try:
            row = db.session(self.sid)
        finally:
            db.close()
        return fj.evidence(
            {**dict(row), "state": "completed"},
            self.storage.session_directory(self.sid),
        )

    def assert_covered(self, evidence, chunks):
        ranges = evidence["ranges"]
        for chunk in chunks:
            for pts in chunk:
                self.assertTrue(
                    any(r["from_pts"] <= pts <= r["to_pts"] for r in ranges),
                    (pts, ranges),
                )


class BFrameCoverTest(CoverCase):
    def test_every_pts_of_a_refused_block_is_covered_whatever_the_gop(self):
        for name in STREAMS:
            with self.subTest(stream=name):
                evidence = self.run_stream(
                    stream(name),
                    lambda n: n < 3,  # refused from the third call
                )
                refused = self.observer.pts[2:]
                self.assertTrue(any(refused), name)
                self.assert_covered(evidence, refused)
                # "complete" = the journal holds every event; the loss is IN it
                self.assertEqual(evidence["reliability"], "complete", name)
                self.assertTrue(evidence["ranges"], name)

    def test_the_cover_is_the_minimum_and_maximum_not_the_last_unit(self):
        # Chunks hold units in decode order; a block's cover must reach the lowest
        # and highest PTS of ALL its units. Refuse one whole block: the call that
        # starts a multi-unit stretch (pyramid) and check low/high exactly.
        for name in ("h264_bf4_pyramid", "hevc_bf3", "h264_open_gop"):
            with self.subTest(stream=name):
                evidence = self.run_stream(
                    stream(name),
                    lambda n: n != 5,  # only the fifth call refused
                )
                chunk = self.observer.pts[4]
                self.assertTrue(chunk, name)
                ranges = evidence["ranges"]
                self.assertTrue(any(r["from_pts"] <= min(chunk) for r in ranges), name)
                self.assertTrue(any(max(chunk) <= r["to_pts"] for r in ranges), name)
                self.assert_covered(evidence, [chunk])

    def test_a_raising_observer_owes_the_whole_block(self):
        for name in ("h264_bf2", "hevc_open_gop"):
            with self.subTest(stream=name):
                evidence = self.run_stream(
                    stream(name), lambda n: "raise" if n == 4 else True
                )
                self.assert_covered(evidence, [self.observer.pts[3]])
                self.assertEqual(evidence["reliability"], "complete")

    def test_ranges_stay_inside_the_stream(self):
        evidence = self.run_stream(stream("h264_bf4_pyramid"), lambda n: n < 3)
        everything = [p for c in self.observer.pts for p in c]
        for r in evidence["ranges"]:
            self.assertGreaterEqual(r["from_pts"], min(everything))
            self.assertLessEqual(r["to_pts"], max(everything))

    def test_the_buffer_keeps_four_numbers_not_a_list(self):
        seen = []

        def policy(call):
            writer = self.channel.writer
            seen.append(
                (writer.tap_from, writer.tap_high, writer.tap_exact, writer.unit_known)
            )
            return True

        self.run_stream(stream("h264_bf4_pyramid"), policy)
        for state in seen:
            for value in state:
                self.assertIsInstance(value, (int, bool, type(None)), state)

    def test_a_unit_without_a_readable_pts_is_never_complete(self):
        data = without_pts(stream("h264_bf2"), every=7)
        evidence = self.run_stream(data, lambda n: n < 3)
        self.assertEqual(evidence["reliability"], "unverified", evidence)
        self.assertIn("unverified_events", evidence["reasons"])

    def test_synthetic_gop_structures_h264_and_hevc(self):
        for codec in CODECS:
            for kind in ("ipp", "ibbp", "pyramid", "hierarchical"):
                with self.subTest(codec=codec, gop=kind):
                    evidence = self.run_stream(synthetic(kind, codec), lambda n: n < 3)
                    refused = self.observer.pts[2:]
                    self.assertTrue(any(refused), (codec, kind))
                    self.assert_covered(evidence, refused)
                    self.assertEqual(evidence["reliability"], "complete")
                    if kind != "ipp":  # decode order really differs from PTS order
                        self.assertTrue(
                            any(c and max(c) != c[-1] for c in refused),
                            (codec, kind, "no reordered block in the sample"),
                        )

    def test_a_block_ends_on_a_lower_pts_than_its_maximum(self):
        # The reviewer's shape: the last unit in decode order is not the highest PTS.
        evidence = self.run_stream(synthetic("pyramid", "h264"), lambda n: n != 4)
        chunk = self.observer.pts[3]
        self.assertGreater(max(chunk), chunk[-1], chunk)
        self.assertTrue(
            any(
                r["from_pts"] <= min(chunk) and max(chunk) <= r["to_pts"]
                for r in evidence["ranges"]
            ),
            (min(chunk), max(chunk), evidence["ranges"]),
        )

    def test_split_units_and_chunk_boundaries_in_every_phase(self):
        # Units of 500..2000 B span 3-12 packets; shifting the stream by whole
        # packets moves every chunk boundary relative to the units.
        for pad in range(0, 8):
            with self.subTest(pad=pad):
                data = synthetic("pyramid", "h264")
                head = data.index(b"\x47\x41\x01")  # the first video packet
                null = bytes([0x47, 0x1F, 0xFF, 0x10]) + b"\xff" * 184
                data = data[:head] + null * pad + data[head:]
                evidence = self.run_stream(data, lambda n: n < 3)
                self.assert_covered(evidence, self.observer.pts[2:])

    def test_a_synthetic_unit_without_pts_is_unverified(self):
        data = without_pts(synthetic("ibbp", "h264"), every=9)
        evidence = self.run_stream(data, lambda n: n < 3)
        self.assertEqual(evidence["reliability"], "unverified", evidence)

    def test_a_healthy_stream_with_b_frames_stays_complete(self):
        for name in ("h264_bf4_pyramid", "hevc_bf3"):
            evidence = self.run_stream(stream(name), lambda n: True)
            self.assertEqual(evidence["reliability"], "complete", (name, evidence))
            self.assertEqual(evidence["ranges"], [], name)


if __name__ == "__main__":
    unittest.main()
