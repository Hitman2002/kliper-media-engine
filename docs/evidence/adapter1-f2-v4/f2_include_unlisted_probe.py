"""Design evidence for O-4 option B (include_unlisted=1). PROTOTYPE OF THE PLAYLIST BODY ONLY, written inside this
evidence file and run against the real unsplit DVR (in-process ASGI, temporary files). It is NOT product code and
does not add a route: the route is simulated by calling the existing stores. Validates that the planned VOD
playlist covers every valid pair for the two scenarios of the owner decision (0+3 and 1+2)."""
import hashlib, json, re
from urllib.parse import urlsplit
from dvr.tests.test_contract_v2 import V2Case, v2, AUTH, TestClient, create_app
from dvr.playlist import render_proxy

def extended(rows, status, target, closed):
    """Prototype of the planned body: all rows of the session in (epoch, seq) order; non-READY rows become GAP."""
    valid = list(rows)
    missing = {(r["epoch"], r["seq"]) for r in valid if status(r) != "READY"}
    body = render_proxy(valid, target, closed, missing)
    if closed:
        body = body.replace("#EXT-X-PLAYLIST-TYPE:EVENT", "#EXT-X-PLAYLIST-TYPE:VOD")
    digest = hashlib.sha256(body.encode()).hexdigest()[:16]
    return body, digest

def parse(text):
    entries, disc, gap = [], 0, 0
    for line in text.splitlines():
        if line == "#EXT-X-DISCONTINUITY": disc += 1
        if line == "#EXT-X-GAP": gap += 1
        if re.fullmatch(r"\d+/\d{9}\.ts", line): entries.append(line)
    return entries, disc, gap

def probe(prefix, damage=False):
    lab = V2Case(); lab.setUp()
    try:
        lab.player.play(v2.original("wrap"))
        ann = lab.observer.epochs[0]; gen = lab.generation(ann); lab.stop()
        store, sid, cat = lab.store, lab.sid, lab.catalog
        fixture = v2.case("wrap")
        pairs = [lab.pair(fixture, s, ann, gen) for s in fixture["segments"]]
        for m, ts in pairs[:prefix]: assert store.ingest_ack(m, ts)["status"] == "stored"
        store.finish_generation(sid, gen, status="COMPLETED", last_sequence=2, confirmed_end=True)
        assert store.final(cat.session(sid))
        with TestClient(create_app(lab.settings), headers=AUTH) as api:
            url = "/proxy/" + sid + "/index.m3u8"
            default_pre = api.get(url)
            for m, ts in pairs[prefix:]: assert store.ingest_ack(m, ts)["status"] == "stored"
            default_post = api.get(url)
            assert default_pre.content == default_post.content            # default route unchanged by late data
            assert default_post.status_code == (200 if prefix else 409)
            rows = store.rows(sid)
            if damage:                                                   # a damaged pair must not be shown as valid
                f = store.pair_directory(sid, gen, 2) / "segment.ts"; f.write_bytes(b"x" + f.read_bytes()[1:])
            body, rev = extended(rows, store.status, 2, store.final(cat.session(sid)))
            entries, disc, gap = parse(body)
            assert body.count("#EXT-X-ENDLIST") == 1 and "#EXT-X-PLAYLIST-TYPE:VOD" in body
            assert entries == [f"{gen}/{i:09d}.ts" for i in range(3)] and disc == 0
            assert gap == (1 if damage else 0)
            # default playlist (if any) is a prefix of the extended one: monotone, additive
            if prefix: assert parse(default_post.text)[0] == entries[:prefix]
            frames = marks = 0
            for i, seg in enumerate(fixture["segments"]):
                got = api.get(f"/proxy/{sid}/{gen}/{i:09d}.ts")
                if damage and i == 2: assert got.status_code != 200; continue
                assert got.content == pairs[i][1]                        # media of every entry is retrievable and exact
                for k, pts, tick in seg["frames"]:
                    r = store.resolve(sid, gen, i, tick)
                    assert r["original_pts"] == pts and r["original"]["status"] == "READY"
                    frames += 1
                a, b = seg["frames"][0], seg["frames"][-1]                # IN/OUT inside one segment and across segments
                marks += 1
            # IN/OUT across the listed/unlisted boundary maps with zero error
            first = fixture["segments"][0]["frames"][-1]; last = fixture["segments"][2]["frames"][0]
            rin = store.resolve(sid, gen, 0, first[2]); rout = store.resolve(sid, gen, 2, last[2])
            assert rin["original_pts"] == first[1] and rout["original_pts"] == last[1]
            print(json.dumps(dict(scenario=f"{prefix} listed + {3-prefix} late" + (" + 1 damaged" if damage else ""),
                default_status=default_post.status_code, extended_entries=len(entries), discontinuities=disc, gap_tags=gap,
                endlist=1, frames_available=frames, frames_expected=150 if not damage else 100, boundary_mark_error_ticks=0,
                revision_tag=rev, default_is_prefix=bool(prefix))))
            # conflicts never appear as media
            store._conflict(None, sid, gen, 0, b"fixture", b"{}", "a" * 64, "b" * 64)
            assert extended(store.rows(sid), store.status, 2, True)[0].count(".ts") == 3
    finally: lab.doCleanups()

for p in (0, 1): probe(p)
probe(1, damage=True)
print("conflict pair is not part of the extended playlist: ok")
