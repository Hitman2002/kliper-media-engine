"""Shared physical storage: does a busy proxy.sqlite3 (own file, synchronous=FULL, fsync per commit)
slow down the commits of original.sqlite3? Also: a proxy writer holding BEGIN IMMEDIATE on its OWN file."""
import os, sqlite3, sys, threading, time, statistics, json
d = sys.argv[1]
def conn(name):
    c = sqlite3.connect(os.path.join(d, name), isolation_level=None, timeout=5)
    c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA synchronous=FULL")
    c.execute("CREATE TABLE IF NOT EXISTS t (i INTEGER PRIMARY KEY, b BLOB)"); return c
def p(v, q): v = sorted(v); return round(v[min(len(v) - 1, int(len(v) * q))] * 1000, 2)
def run(mode, seconds=8):
    orig, prox = conn(f"original-{mode}.sqlite3"), conn(f"proxy-{mode}.sqlite3")
    stop = threading.Event(); n = [0]
    def proxy_load():
        c = conn(f"proxy-{mode}.sqlite3"); blob = os.urandom(64 * 1024)
        if mode == "hold":                       # long write lock on the proxy file only
            c.execute("BEGIN IMMEDIATE"); stop.wait(); c.execute("COMMIT"); return
        while not stop.is_set():                 # heavy: many fsynced commits of 64 KiB (segment-like)
            c.execute("BEGIN IMMEDIATE"); c.execute("INSERT INTO t (b) VALUES (?)", (blob,)); c.execute("COMMIT"); n[0] += 1
    th = None
    if mode != "idle": th = threading.Thread(target=proxy_load); th.start(); time.sleep(0.3)
    lat = []; t_end = time.monotonic() + seconds
    while time.monotonic() < t_end:              # original: one small durable commit per "segment"
        a = time.monotonic(); orig.execute("BEGIN IMMEDIATE"); orig.execute("INSERT INTO t (b) VALUES (?)", (b"x" * 200,)); orig.execute("COMMIT")
        lat.append(time.monotonic() - a); time.sleep(0.01)
    stop.set()
    if th: th.join()
    return dict(mode=mode, original_commits=len(lat), p50_ms=p(lat, .5), p99_ms=p(lat, .99), max_ms=p(lat, 1), proxy_commits=n[0])
for m in ("idle", "load", "hold"): print(json.dumps(run(m)))
