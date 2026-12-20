"""ADAPTER-1 reproduction: how long does the recorder thread wait on the SQLite write of a
refused observer block (Segmenter._feed_event), and what is left in the catalog afterwards."""
import sqlite3, sys, threading, time, unittest, json
from dvr import segmenter as seg
from dvr.tests import v2
from dvr.tests.test_contract_v2 import V2Case, Capture

MODE = sys.argv[1]            # none | 350 | long
HOLD = 0 if MODE == "none" else int(MODE) / 1000   # MODE: none | <milliseconds>
RESULT = {}

PROTO = "proto" in sys.argv[2:]
HEALTHY = "healthy" in sys.argv[2:]

class FeedLedger:
    """PROTOTYPE of the proposed fix: the recorder thread only merges into a bounded
    in-memory ledger (no I/O, no SQLite); a flusher thread persists it."""
    LIMIT = 256
    def __init__(self, catalog, session_id):
        self.cat, self.sid = catalog, session_id
        self.lock = threading.Lock(); self.rows = []   # [timeline, kind, reason, low, high]
        self.overflow = False; self.persist_failed = 0; self.closed = False
        self.wake = threading.Event(); self.idle = threading.Event(); self.idle.set()
        self.t = threading.Thread(target=self.run, daemon=True); self.t.start()
    def note(self, timeline, kind, reason, low, high, merge):
        with self.lock:                                   # memory only, microseconds
            last = self.rows[-1] if self.rows else None
            if last and last[:3] == [timeline, kind, reason] and (merge or len(self.rows) >= self.LIMIT):
                last[3], last[4] = min(last[3], low), max(last[4], high)
            elif len(self.rows) >= self.LIMIT:
                self.rows[-1][3] = min(self.rows[-1][3], low); self.rows[-1][4] = max(self.rows[-1][4], high)
                self.rows[-1][2] = "coalesced"; self.overflow = True      # widen, never shrink
            else:
                self.rows.append([timeline, kind, reason, low, high])
            self.idle.clear()
        self.wake.set()
    def run(self):
        while True:
            self.wake.wait(0.05); self.wake.clear()
            with self.lock: batch = [r[:] for r in self.rows]; n = len(self.rows)
            if batch:
                try:
                    with self.cat.transaction():          # own short transaction, flusher thread
                        self.cat.db.execute("DELETE FROM proxy_feed_events WHERE session_id=?", (self.sid,))
                        for r in batch:
                            self.cat.db.execute("INSERT INTO proxy_feed_events (session_id,timeline,kind,reason,from_pts,to_pts,at_us) VALUES (?,?,?,?,?,?,?)", (self.sid, *r, int(time.time()*1e6)))
                    with self.lock:
                        if [r[:] for r in self.rows] == batch: self.idle.set()
                except sqlite3.Error:
                    self.persist_failed += 1; time.sleep(0.1)
            elif self.closed: return
            else:
                with self.lock: self.idle.set()


def Catalog_(case):
    from dvr.catalog import Catalog
    c = Catalog(case.storage.catalog_path); case.addCleanup(c.close); return c

class Probe(V2Case):
    def test_probe(self):
        calls = []           # (thread, seconds) for every _feed_event
        real = seg.SessionWriter._feed_event
        def timed(s, *a, **k):
            t0 = time.monotonic(); real(s, *a, **k); calls.append(time.monotonic() - t0)
        seg.SessionWriter._feed_event = timed
        self.addCleanup(setattr, seg.SessionWriter, "_feed_event", real)
        if PROTO:
            ledgers = {}
            def note(sw, kind, reason, merge=False):
                led = ledgers.get(sw.id) or ledgers.setdefault(sw.id, FeedLedger(sw.catalog if False else Catalog_(self), sw.id))
                low = sw.tap_from if sw.tap_from is not None else sw.unit[0]
                led.note(sw.timeline, kind, reason, low, sw.unit[0], merge)
            seg.SessionWriter._feed_event = note
        locked = threading.Event(); lockers = []
        path = self.storage.catalog_path
        def hold():
            c = sqlite3.connect(path, isolation_level=None, timeout=1)
            c.execute("BEGIN IMMEDIATE"); locked.set(); time.sleep(HOLD); c.execute("COMMIT"); c.close()
        class Refusing(Capture):
            n = 0
            def data(self_, value):
                super().data(value)
                self_.n += 1
                if self_.n == 3 and HOLD:      # the lock appears just as the first block is refused
                    th = threading.Thread(target=hold); th.start(); lockers.append(th); locked.wait(2)
                return True if HEALTHY else self_.n < 3
        self.observer = Refusing(); self.channel.attach_observer(self.observer)
        t0 = time.monotonic()
        gaps = []
        # time every record() call on the recorder thread
        rec = self.channel.record
        def timed_record(r):
            a = time.monotonic(); rec(r); gaps.append(time.monotonic() - a)
        self.channel.record = timed_record
        self.player.play(v2.original("restart"))
        for th in lockers: th.join()
        total = time.monotonic() - t0
        self.stop()
        if PROTO:
            for led in ledgers.values(): led.idle.wait(15); led.closed = True; led.wake.set()
        ev = self.catalog.all("SELECT kind,reason,from_pts,to_pts FROM proxy_feed_events WHERE session_id=?", self.sid)
        RESULT.update(mode=MODE, hold_s=HOLD, refused_blocks=0 if HEALTHY else len(self.observer.blocks) - 2,
            feed_event_calls=len(calls), feed_event_max_s=round(max(calls or [0]), 3),
            feed_event_total_s=round(sum(calls), 3), record_max_s=round(max(gaps), 3),
            record_calls_over_100ms=sum(g > .1 for g in gaps), run_total_s=round(total, 3),
            segments=len(self.catalog.segments(self.sid)), session=self.catalog.session(self.sid)["state"],
            feed_events_in_catalog=ev, proto=PROTO, healthy=HEALTHY)
r = unittest.TextTestRunner(stream=sys.stderr).run(unittest.TestSuite([Probe("test_probe")]))
print(json.dumps(RESULT, default=str))
