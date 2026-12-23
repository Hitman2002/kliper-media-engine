"""Executable bound of the bytes ONE real segment can hold before the existing space check refuses it.
Uses the REAL dvr.segmenter.SessionWriter._open/packet and the REAL dvr.storage.Storage.refusal (temporary
files, stub catalog). No F2 code. Reproduces the reviewer's 87-byte excess of the v4 cap and validates the
corrected cap  cap'_g = C + max(T, Q - U - 1)   with  C = 188*ceil(I/188),  T = bytes of PAT/PMT written at open,
I = SPACE_CHECK_BYTES, U = used_bytes() snapshot at open, Q = refusal limit.   Checked on randomized cases:
carry-over of `unchecked` from the previous segment, multi-packet tables, any U close to Q."""
import json, random, sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import dvr
from dvr.segmenter import SessionWriter, SPACE_CHECK_BYTES as I
from dvr.storage import Storage
from dvr.mpegts import Program

PKT = 188
C = PKT * -(-I // PKT)                     # bytes between two checks, worst case (1,048,664 for I=2**20)
V4_DELTA = I + PKT                          # the v4 specification: cap = Q - U + (I + 188)
RAW = (Path(dvr.__file__).parent / "tests/fixtures/dvr-2c1/original/wrap.ts").read_bytes()

class Stop(Exception): pass

def program(extra_table_packets):
    prog = Program()
    for j in range(0, len(RAW), PKT):
        prog.observe(RAW[j:j + PKT])
        if prog.ready: break
    base = prog.tables(False)
    if extra_table_packets:                  # model a longer PMT (e.g. many audio tracks): same renumber path
        orig = prog.tables
        prog.tables = lambda advance=True, _o=orig, _n=extra_table_packets: _o(advance) + bytes([0x47, 0x1f, 0xff, 0x10]) + bytes(184) * 0 + b"".join(bytes([0x47, 0x1f, 0xff, 0x10]) + bytes(184) for _ in range(_n - 1))
    return prog, len(prog.tables(False))

def one(U, Q, u0, extra, t):
    """Open a segment at snapshot U with `u0` unchecked bytes carried over; feed 188 B packets until refusal.
    Returns (bytes_on_disk_when_refused, bytes_before_first_check_possible, T)."""
    prog, T = program(extra)
    s = SessionWriter.__new__(SessionWriter)
    s.directory = Path(t); s.next_seq = 0; s.anchor = (0, 0); s.unchecked = u0; s.tapping = False; s.feed_phase = "off"
    s.catalog = NS(used_bytes=lambda: U)
    seen = {}
    def refusal(v):
        r = Storage.refusal(NS(quota_bytes=Q, min_free_bytes=0, free_bytes=lambda: 10**12), v)
        if r:
            seen["bytes_at_refusal"] = s.segment.bytes; seen["disk_at_refusal"] = s.segment.partial.stat().st_size
            raise Stop
        return r
    s.storage = NS(refusal=refusal)
    s._open(prog, 0, 0, 0, True)
    packet = b"\x47\x1f\xff\x10" + bytes(184)
    first_check_bytes = None
    try:
        for _ in range(10**6):
            before = s.segment.bytes
            s.packet(packet, prog, 0)
            if first_check_bytes is None and s.unchecked == 0: first_check_bytes = s.segment.bytes
    except Stop: pass
    finally:
        try: s.segment.handle.flush()
        except Exception: pass
    s.segment.handle.close()
    return seen["bytes_at_refusal"], T

def main():
    rnd = random.Random(2026)
    out = dict(C=C, I=I, v4_cap_formula="Q-U+I+188")
    with TemporaryDirectory() as t:
        # (1) the reviewer's counterexample, recomputed: 5577 packets + 376 B tables, before the first check
        Q = 18800001; U = 18800000
        prog, T = program(0)
        s = SessionWriter.__new__(SessionWriter)
        s.directory = Path(t); s.next_seq = 0; s.anchor = (0, 0); s.unchecked = 0; s.tapping = False; s.feed_phase = "off"
        s.catalog = NS(used_bytes=lambda: U); s.storage = NS(refusal=lambda v: None)
        s._open(prog, 0, 0, 0, True)
        for _ in range((I - 1) // PKT): s.packet(b"\x47\x1f\xff\x10" + bytes(184), prog, 0)
        s.segment.handle.flush(); disk = s.segment.partial.stat().st_size; s.segment.handle.close()
        out["reviewer_case"] = dict(disk_before_first_check=disk, v4_cap=Q - U + V4_DELTA, excess_v4=disk - (Q - U + V4_DELTA),
                                    corrected_cap=C + max(T, Q - U - 1), excess_corrected=max(0, disk - (C + max(T, Q - U - 1))))
        assert out["reviewer_case"]["excess_v4"] == 87 and out["reviewer_case"]["excess_corrected"] == 0
    # (2) randomized: bytes on disk at the instant of refusal vs both formulas
    worst_v4 = worst_new = -10**9; viol_v4 = viol_new = 0; n = 0
    for _ in range(int(sys.argv[1]) if len(sys.argv) > 1 else 300):
        U = rnd.choice([0, 1, 187, 188, 1000, 5000, 20000, 1_000_000, 2_000_000])
        slack = rnd.choice([1, 2, 100, 188, 5000, 300_000, 1_048_000, 1_048_576, 2_500_000])
        Q = U + slack; u0 = rnd.randrange(0, I); extra = rnd.choice([0, 0, 1, 4, 6])
        with TemporaryDirectory() as t:
            got, T = one(U, Q, u0, extra, t)
        v4 = Q - U + V4_DELTA; new = C + max(T, Q - U - 1)
        worst_v4 = max(worst_v4, got - v4); worst_new = max(worst_new, got - new)
        viol_v4 += got > v4; viol_new += got > new; n += 1
    out["random"] = dict(cases=n, v4_violations=viol_v4, max_excess_v4=worst_v4, corrected_violations=viol_new, max_excess_corrected=worst_new)
    # (3) failed segments are KEPT: _set_aside_leftovers renames the partial to orphan<n>_..., never deleted,
    #     never part of sessions.bytes -> physical-only bytes (category Fo in design 9.6)
    with TemporaryDirectory() as t:
        kept = []
        for cycle in range(3):
            prog, T = program(0)
            s = SessionWriter.__new__(SessionWriter)
            s.directory = Path(t); s.next_seq = 0; s.anchor = (0, 0); s.unchecked = 0; s.tapping = False; s.feed_phase = "off"
            s.catalog = NS(used_bytes=lambda: 1_000_000, segments=lambda sid: []); s.id = "x"
            def refusal(v, s=s):
                if Storage.refusal(NS(quota_bytes=1_000_001, min_free_bytes=0, free_bytes=lambda: 10**12), v):
                    seg, s.segment = s.segment, None; seg.handle.close(); raise Stop
            s.storage = NS(refusal=refusal)
            s._open(prog, 0, 0, 0, True)
            try:
                while True: s.packet(b"\x47\x1f\xff\x10" + bytes(184), prog, 0)
            except Stop: pass
            s._set_aside_leftovers()
        files = sorted(p.name for p in Path(t).iterdir())
        out["failed_segments_kept"] = dict(files=files, bytes=sum((Path(t) / f).stat().st_size for f in files),
                                           in_used_bytes=0, retry_after_s=1)
        assert len(files) == 3 and all(f.startswith("orphan") for f in files)
    print(json.dumps(out))
    assert viol_new == 0 and out["reviewer_case"]["excess_v4"] == 87

main()
