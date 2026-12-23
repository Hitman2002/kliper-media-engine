"""Local probe (design evidence): disk and WAL cost of the M1/M2/M5 and G1/G3 steps on a catalog built with the
REAL legacy schema of the DVR (dvr.catalog.SCHEMA + dvr.proxy_store SCHEMA/MIGRATION). No F2 code exists.
Writes only into a private temporary directory."""
import json, os, sqlite3, sys, tempfile
sys.path.insert(0, os.environ.get("KLIPER_ROOT", "."))
from dvr import catalog, proxy_store

def size(path): return os.path.getsize(path) if os.path.exists(path) else 0

def build(path, proxy_rows, session_rows):
    db = sqlite3.connect(path); db.execute("PRAGMA journal_mode=WAL")
    db.executescript(catalog.SCHEMA); db.executescript(proxy_store.SCHEMA); db.executescript(proxy_store.MIGRATION)
    for name, definition in proxy_store.COLUMNS:
        db.execute(f"ALTER TABLE proxy_segments ADD COLUMN {name} {definition}")
    db.execute("ALTER TABLE proxy_generations ADD COLUMN end_digest TEXT")
    for i in range(session_rows):
        db.execute("INSERT INTO sessions (id,channel_id,state,created_us,feed_expected) VALUES (?,?,?,?,0)",
                   (f"s{i:06d}", "c", "completed", i))
        for q in range(24):
            db.execute("INSERT INTO segments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (f"s{i:06d}", q, 0, f"{q:09d}.ts", 1000, "a" * 64, 2.0, q, q, q, q, 0, 1))
    per = max(1, proxy_rows // max(1, session_rows))
    for i in range(session_rows):
        for q in range(per):
            db.execute("INSERT INTO proxy_segments (session_id,epoch,seq,ts_bytes,ts_sha256,map_bytes,map_sha256,"
                       "content_sha256,utc_us,utc_end_us,duration,proxy_start,proxy_end,original_start,original_end,"
                       "listed,created_us,contract_version,original_timeline,unlisted_reason) VALUES "
                       "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (f"s{i:06d}", 0, q, 5000, "b" * 64, 900, "c" * 64, "d" * 64, q, q + 1, 2.0, q, q + 1, q, q + 1, 1, q, "2.0", 0, None))
    db.commit(); db.execute("PRAGMA wal_checkpoint(TRUNCATE)"); db.close()

def measure(proxy_rows, session_rows):
    with tempfile.TemporaryDirectory(prefix="f2space.") as d:
        f = os.path.join(d, "catalog.sqlite3"); build(f, proxy_rows, session_rows)
        F = size(f)
        # M1: backup
        bk = os.path.join(d, "bk.sqlite3"); c = sqlite3.connect(f); c.execute(f"VACUUM INTO '{bk}'"); c.close()
        BK = size(bk)
        # M2: build B = proxy tables only (fresh file, DELETE journal)
        b = os.path.join(d, "b.sqlite3"); c = sqlite3.connect(b); c.execute("PRAGMA journal_mode=DELETE")
        c.executescript(proxy_store.SCHEMA); c.executescript(proxy_store.MIGRATION)
        for name, definition in proxy_store.COLUMNS: c.execute(f"ALTER TABLE proxy_segments ADD COLUMN {name} {definition}")
        c.execute("ALTER TABLE proxy_generations ADD COLUMN end_digest TEXT")
        c.execute("ATTACH ? AS f", (f,)); c.execute("INSERT INTO proxy_segments SELECT * FROM f.proxy_segments")
        c.commit(); c.execute("DETACH f"); c.close(); B = size(b)
        # M5: DROP in F, WAL size at commit before checkpoint
        c = sqlite3.connect(f); c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA wal_autocheckpoint=0")
        secure = c.execute("PRAGMA secure_delete").fetchone()[0]
        c.execute("BEGIN IMMEDIATE")
        for t in ("proxy_epochs", "proxy_segments", "proxy_conflicts", "proxy_generations", "proxy_losses", "proxy_drops"):
            c.execute(f"DROP TABLE {t}")
        c.commit(); WAL5 = size(f + "-wal"); c.execute("PRAGMA wal_checkpoint(TRUNCATE)"); c.close()
        # G3: insert proxy rows back (merge) into the split F: WAL growth
        c = sqlite3.connect(f); c.execute("PRAGMA wal_autocheckpoint=0")
        c.executescript(proxy_store.SCHEMA); c.executescript(proxy_store.MIGRATION)
        for name, definition in proxy_store.COLUMNS: c.execute(f"ALTER TABLE proxy_segments ADD COLUMN {name} {definition}")
        c.execute("ATTACH ? AS p", (b,)); c.execute("BEGIN IMMEDIATE")
        c.execute("INSERT INTO main.proxy_segments SELECT * FROM p.proxy_segments"); c.commit()
        WALG3 = size(f + "-wal"); c.execute("PRAGMA wal_checkpoint(TRUNCATE)"); c.close()
        return dict(proxy_rows=proxy_rows, sessions=session_rows, F=F, backup=BK, B=B, WAL_M5=WAL5, WAL_G3=WALG3,
                    F_after_G3=size(f), secure_delete=secure, sqlite=sqlite3.sqlite_version,
                    page=sqlite3.connect(":memory:").execute("PRAGMA page_size").fetchone()[0])

if __name__ == "__main__":
    for pr, sr in ((2000, 50), (20000, 50), (60000, 100), (60000, 2000)):
        r = measure(pr, sr)
        r["M5_need_ratio_WAL_over_F"] = round(r["WAL_M5"] / r["F"], 3)
        r["M2_B_over_F"] = round(r["B"] / r["F"], 3)
        r["G3_WAL_over_B"] = round(r["WAL_G3"] / r["B"], 3)
        print(json.dumps(r))
