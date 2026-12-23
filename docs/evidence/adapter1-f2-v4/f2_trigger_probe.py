"""Design evidence: the per-session revision counter can be maintained by SQLite triggers (UPSERT, so the counter
exists before the first event), covers INSERT/UPDATE/DELETE and ignores a lease-only UPDATE. Real generations schema."""
import os, sqlite3, sys, json
sys.path.insert(0, os.environ.get("KLIPER_ROOT", "."))
from dvr import proxy_store

COVER = {  # table -> columns that are NOT part of the archived manifest (excluded from UPDATE OF)
    "proxy_epochs": [], "proxy_segments": [], "proxy_generations": ["lease_until_us"],
    "proxy_losses": [], "proxy_drops": [], "proxy_conflicts": [], "proxy_playlist_state": [],
}

def setup():
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.executescript(proxy_store.SCHEMA.replace("REFERENCES sessions(id)", ""))
    db.executescript(proxy_store.MIGRATION.replace("REFERENCES sessions(id)", ""))
    for name, definition in proxy_store.COLUMNS: db.execute(f"ALTER TABLE proxy_segments ADD COLUMN {name} {definition}")
    db.execute("ALTER TABLE proxy_generations ADD COLUMN end_digest TEXT")
    db.execute("CREATE TABLE proxy_playlist_state (session_id TEXT PRIMARY KEY, closed_us INTEGER NOT NULL)")
    db.execute("CREATE TABLE proxy_accounting (session_id TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0)")
    for t, excl in COVER.items():
        cols = [r[1] for r in db.execute(f"PRAGMA table_info({t})")]
        upd = [c for c in cols if c not in excl]
        sid_new, sid_old = "NEW.session_id", "OLD.session_id"
        bump = lambda ref: (f"INSERT INTO proxy_accounting(session_id,revision) VALUES({ref},1) "
                            f"ON CONFLICT(session_id) DO UPDATE SET revision=revision+1;")
        db.execute(f"CREATE TRIGGER {t}_i AFTER INSERT ON {t} BEGIN {bump(sid_new)} END")
        db.execute(f"CREATE TRIGGER {t}_u AFTER UPDATE OF {','.join(upd)} ON {t} BEGIN {bump(sid_new)} "
                   f"INSERT INTO proxy_accounting(session_id,revision) SELECT OLD.session_id,1 WHERE OLD.session_id IS NOT NEW.session_id "
                   f"ON CONFLICT(session_id) DO UPDATE SET revision=revision+1; END")
        db.execute(f"CREATE TRIGGER {t}_d AFTER DELETE ON {t} BEGIN {bump(sid_old)} END")
    return db

def rev(db, sid): 
    r = db.execute("SELECT revision FROM proxy_accounting WHERE session_id=?", (sid,)).fetchone()
    return r[0] if r else 0

db = setup(); out = {}
sid = "s1"
assert rev(db, sid) == 0                                  # S2: session without events has implicit revision 0
db.execute("INSERT INTO proxy_generations (session_id,generation,contract_version,state,reserved_us) VALUES (?,?,?,?,?)", (sid, 1, "2.0", "STARTING", 1))
out["first_event_creates_counter"] = rev(db, sid)         # 1: the UPSERT creates the row (a plain UPDATE would hit 0 rows)
before = rev(db, sid)
db.execute("UPDATE proxy_generations SET lease_until_us=99 WHERE session_id=?", (sid,))
out["lease_only_update_bumps"] = rev(db, sid) - before    # 0
db.execute("UPDATE proxy_generations SET state='COMPLETED', end_digest='x', lease_until_us=100 WHERE session_id=?", (sid,))
out["state+digest+lease_update_bumps"] = rev(db, sid) - before   # 1
before = rev(db, sid)
cols = [r[1] for r in db.execute("PRAGMA table_info(proxy_generations)") if r[1] not in ("session_id", "generation", "lease_until_us")]
missed = []
for c in cols:   # every non-lease column, updated ALONE, must bump
    v = db.execute(f"SELECT {c} FROM proxy_generations").fetchone()[0]
    nv = (v + 1) if isinstance(v, int) else "z" + str(v)
    b = rev(db, sid); db.execute(f"UPDATE proxy_generations SET {c}=?", (nv,))
    if rev(db, sid) != b + 1: missed.append(c)
out["columns_checked"] = len(cols); out["columns_not_covered"] = missed
b = rev(db, sid); db.execute("DELETE FROM proxy_generations"); out["delete_bumps"] = rev(db, sid) - b
b = rev(db, sid)
try:
    db.execute("BEGIN"); db.execute("INSERT INTO proxy_drops VALUES (?,?,?,?,?,?,?)", (sid, 1, 1, 0, 1, "r", 1)); inside = rev(db, sid); db.execute("ROLLBACK"); out["inside_txn_bumped"] = inside - b
except Exception as e: out["err"] = str(e)
out["rollback_leaves_counter"] = rev(db, sid) - b         # 0: the counter is part of the same transaction

# ---- every covered table, every column alone, INSERT / UPDATE / DELETE (reviewer: the probe must cover each table)
def value(decl, name, n):
    d = (decl or "").upper()
    if "INT" in d: return n
    if "REAL" in d or "FLOA" in d: return float(n)
    if "BLOB" in d: return bytes([n % 255])
    return f"v{n}"
cov = {}
for t, excl in COVER.items():
    cols = list(db.execute(f"PRAGMA table_info({t})"))
    names = [c[1] for c in cols]
    sidv = "S_" + t
    row = {c[1]: (sidv if c[1] == "session_id" else value(c[2], c[1], 1)) for c in cols}
    before = rev(db, sidv)
    db.execute(f"INSERT INTO {t}({','.join(names)}) VALUES({','.join('?' * len(names))})", [row[n] for n in names])
    ins = rev(db, sidv) - before
    missed, wrongly = [], []
    for c in cols:
        n = c[1]
        if n == "session_id": continue
        b = rev(db, sidv)
        db.execute(f"UPDATE {t} SET {n}=? WHERE session_id=?", (value(c[2], n, 7), sidv))
        d = rev(db, sidv) - b
        if n in excl and d != 0: wrongly.append(n)
        if n not in excl and d != 1: missed.append(n)
    b = rev(db, sidv); db.execute(f"DELETE FROM {t} WHERE session_id=?", (sidv,)); dele = rev(db, sidv) - b
    cov[t] = dict(columns=len(cols), insert=ins, update_missed=missed, excluded_but_bumped=wrongly, delete=dele)
    assert ins == 1 and not missed and not wrongly and dele == 1, (t, cov[t])
out["every_table_every_column"] = cov
print(json.dumps(out))
assert out["lease_only_update_bumps"] == 0 and out["state+digest+lease_update_bumps"] == 1 and not missed and out["delete_bumps"] == 1 and out["rollback_leaves_counter"] == 0
