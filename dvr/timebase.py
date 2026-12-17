"""The 33-bit, 90 kHz MPEG-TS clock and the one way it is lifted (contract v2.0).

A raw value ``r`` is continued from a reliable reference ``a`` as
``a + ((r - a + M/2) mod M) - M/2``. Exactly half a cycle away is ambiguous and
refused. Negative numbers never get M added blindly, and sorting raw 33-bit
values across a wrap is never done: callers lift in the order of the stream.
"""

CLOCK = 90000
WRAP = 1 << 33
HALF = WRAP // 2
INT64 = 1 << 62  # bound of any PTS this system accepts, far below int64


class AmbiguousClock(ValueError):
    """The raw value is exactly half a cycle from its reference."""


def lift(raw: int, reference: int) -> int:
    if not 0 <= raw < WRAP:
        raise ValueError("not a 33-bit value")
    delta = (raw - reference + HALF) % WRAP  # Python's modulo is never negative
    if delta == 0:
        raise AmbiguousClock(raw)
    return reference + delta - HALF


def lift_stream(units, reference: int):
    """Unwrapped (pts, dts) of video units given as raw pairs in packet order.

    DTS follows the previous DTS (the first one the reference), PTS follows its
    own DTS. Returns the pairs in the same order.
    """
    result, previous = [], reference
    for raw_pts, raw_dts in units:
        dts = lift(raw_dts, previous)
        pts = lift(raw_pts, dts)
        result.append((pts, dts))
        previous = dts
    return result
