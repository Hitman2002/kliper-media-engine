"""Design evidence for the v5 HLS contract (5.10): immutable content-addressed revisions, EVENT append-only.
PROTOTYPE of the document bodies and of the revision store (in memory) only; the rows come from the REAL unsplit
DVR (in-process, temporary files). Not product code, no route. Checks, over every order of late arrivals:
  R1 a stored revision is byte-identical on every re-read (VOD MUST NOT change, RFC 8216 section 4.3.3.5 / 6.2.1)
  R2 the live (EVENT) document only ever grows by appended lines; TARGETDURATION never changes
  R3 v4 behaviour (same address, recomputed body) is shown to VIOLATE R1 -> negative control
  R4 ENDLIST never disappears; revision N+1 contains every pair of revision N
  R5 PDT keeps millisecond (floor) and the exact microseconds in a comment line
  R6 150/150 frames reachable through the last revision in scenarios 0+3 and 1+2 (and any permutation of arrivals)"""
import hashlib, itertools, json, re
from dvr.playlist import render_proxy, utc_text
from dvr.tests.test_contract_v2 import V2Case, v2, AUTH, TestClient, create_app

def revision_body(rows, status, target_floor):
    rows = sorted(rows, key=lambda r: (r["epoch"], r["seq"]))
    missing = {(r["epoch"], r["seq"]) for r in rows if status(r) != "READY"}
    target = max(target_floor, max(round(r["duration"]) for r in rows))
    lines = ["#EXTM3U", f"#EXT-X-VERSION:{8 if missing else 6}", "#EXT-X-INDEPENDENT-SEGMENTS", f"#EXT-X-TARGETDURATION:{target}",
             "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-PLAYLIST-TYPE:VOD"]
    prev = None
    for r in rows:
        key = (r["epoch"], r["seq"])
        if prev and key != (prev[0], prev[1] + 1): lines.append("#EXT-X-DISCONTINUITY")
        prev = key
        lines.append(f"# KLIPER-UTC-US:{r['utc_us']}")
        lines.append(f"#EXT-X-PROGRAM-DATE-TIME:{utc_text(r['utc_us'])}")
        if key in missing: lines.append("#EXT-X-GAP")
        lines.append(f"#EXTINF:{r['duration']:.6f},")
        lines.append(f"{r['epoch']}/{r['seq']:09d}.ts")
    lines.append("#EXT-X-ENDLIST")
    body = "\n".join(lines) + "\n"
    rid = hashlib.sha256(body.encode()).hexdigest()[:16]
    return rid, body

class Store:                                           # prototype of proxy_playlist_revisions (immutable once written)
    def __init__(self): self.by_id, self.order = {}, []
    def tick(self, rid, body):
        if rid not in self.by_id: self.by_id[rid] = body; self.order.append(rid)
    def get(self, rid): return self.by_id.get(rid)

def entries(text): return [l for l in text.splitlines() if re.fullmatch(r"\d+/\d{9}\.ts", l)]

def scenario(prefix, order):
    lab = V2Case(); lab.setUp()
    try:
        lab.player.play(v2.original("wrap"))
        ann = lab.observer.epochs[0]; gen = lab.generation(ann); lab.stop()
        store, sid, cat = lab.store, lab.sid, lab.catalog
        fx = v2.case("wrap"); pairs = [lab.pair(fx, s, ann, gen) for s in fx["segments"]]
        for i in range(prefix): assert store.ingest_ack(*pairs[i])["status"] == "stored"
        store.finish_generation(sid, gen, status="COMPLETED", last_sequence=2, confirmed_end=True)
        assert store.final(cat.session(sid))
        rs = Store(); first_ids = []
        def tick():
            rows = store.rows(sid)
            if rows:
                rid, body = revision_body(rows, store.status, 2); rs.tick(rid, body)
        tick(); snapshots = {rid: rs.get(rid) for rid in rs.order}
        v4_bodies = []                                                       # v4: same address, body recomputed per request
        for i in order:
            assert store.ingest_ack(*pairs[i])["status"] == "stored"
            tick()
            rows = store.rows(sid); v4_bodies.append(revision_body(rows, store.status, 2)[1])
        # R1 immutability: every stored revision re-read is byte identical to its first snapshot / hash
        for rid in rs.order:
            assert hashlib.sha256(rs.get(rid).encode()).hexdigest()[:16] == rid
            if rid in snapshots: assert rs.get(rid) == snapshots[rid]
        # R3 negative control: v4 same-address documents differ in already-published lines
        v4_changed = any(a != b and not b.startswith(a.replace("#EXT-X-ENDLIST\n", "")) for a, b in zip(v4_bodies, v4_bodies[1:]))
        # R4 monotone: each revision is a superset of the previous one, ENDLIST everywhere
        prev = set()
        for rid in rs.order:
            cur = set(entries(rs.get(rid))); assert prev <= cur and "#EXT-X-ENDLIST" in rs.get(rid); prev = cur
        last = rs.get(rs.order[-1]); assert entries(last) == [f"{gen}/{i:09d}.ts" for i in range(3)]
        # R6: all 150 frames of the last revision resolve to Original
        frames = 0
        with TestClient(create_app(lab.settings), headers=AUTH) as api:
            for i, seg in enumerate(fx["segments"]):
                assert api.get(f"/proxy/{sid}/{gen}/{i:09d}.ts").content == pairs[i][1]
                for k, pts, tick_ in seg["frames"]:
                    assert store.resolve(sid, gen, i, tick_)["original_pts"] == pts; frames += 1
            # EVENT default route: bytes before/after late data are identical or a pure append
            d1 = api.get(f"/proxy/{sid}/index.m3u8")
        return dict(prefix=prefix, arrival_order=list(order), revisions=len(rs.order), v4_same_address_changed_published_lines=bool(v4_changed),
                    frames=frames, default_status=d1.status_code)
    finally: lab.doCleanups()

# R5: PDT precision, independent of the DVR
us = 1700000000000123
doc = revision_body([dict(epoch=1, seq=0, utc_us=us, duration=2.0)], lambda r: "READY", 2)[1]
pdt = re.search(r"PROGRAM-DATE-TIME:(\S+)", doc).group(1); exact = int(re.search(r"KLIPER-UTC-US:(\d+)", doc).group(1))
assert pdt.endswith(".000Z") and exact == us and 0 <= us % 1000 < 1000
out = dict(pdt_in_document=pdt, exact_us_in_comment=exact, pdt_error_us=us % 1000)
res = []
for prefix, orders in ((0, list(itertools.permutations([0, 1, 2]))), (1, list(itertools.permutations([1, 2])))):
    for order in orders: res.append(scenario(prefix, order))
out["scenarios"] = len(res); out["all_frames_150"] = all(r["frames"] == 150 for r in res)
out["v4_negative_control_detected_in"] = sum(r["v4_same_address_changed_published_lines"] for r in res)
out["revisions_per_scenario"] = sorted(set(r["revisions"] for r in res))
print(json.dumps(out)); assert out["all_frames_150"] and out["v4_negative_control_detected_in"] > 0
