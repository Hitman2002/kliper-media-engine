"""Independent state-space models of the F2 v5 migration abort (B4) and the approved/unapproved merge-back (B5).
Design evidence, NOT product code. Every protocol step is ONE atomic effect (rename / transaction / marker replace);
a crash is any pause between two effects, so the model explores every reachable (marker, files, data) state and
requires a deterministic next step from each (no state may be unexplained or declared successful without proof).

PART 1  migration abort as a multi-step, restartable protocol
  a1  marker replace: abort_intent=1           (only allowed: F legacy, no published P, phase <= M3)
  a2  rename scratch   B (.partial or published, unrecorded or recorded) -> *.rejected.<id>; partial backup -> *.rejected.<id>
  a3  marker replace: abort_artifacts = published backups (verified against F)
  a4  rename LAYOUT -> LAYOUT.aborted.<id>      (durable evidence; backups whitelisted by it)
  While abort_intent is set, --resume is refused (state ABORTING); only --abort continues.  F is never touched.
PART 2  merge-back with data: approved/unapproved G2, backup history, quarantine, late valid writes, 2 cycles
  rows: a1,a2 valid (session + frozen identity match), l1 late valid (acked after earlier cycle), c1 identity conflict, d1 orphan
  Invariants (checked in EVERY reachable state):
    V  every valid row is present in live P / merged P file, or in F legacy tables, (never only in a backup)
    C  conflict/orphan rows never appear in F legacy session tables; after G3 they are in quarantine
    A  F merge COMMIT never happens for a report with conflicts that was not approved (ack bound to report digest)
    H  every completed backup file is named by marker, LAYOUT.history or evidence (no unexplained artefact)
    Q  a quarantined row is never re-imported into P by re-split/reconcile
Negative controls (each must be detected): v4 abort, abort without evidence, merge ignoring approval, history dropped,
row lost at G3, conflict attributed to a session, quarantine re-imported.
"""
import json
import sys
from collections import deque

A1, A2, L1, C1, D1 = 1, 2, 4, 8, 16
VALID = A1 | A2 | L1
BAD = C1 | D1


# ================================================================== PART 1
# state = (ph, ab, bk, B, P, Fl, ev, kept)
#   ph  None|M0..M5|active     ab 0 none,1 intent,2 listed      bk/B 0 none,1 partial,2 published,3 rejected
#   Fl  0 legacy,1 split-WAL,2 split   ev: LAYOUT.aborted.<id> exists   kept: a completed backup retained from an aborted id
def cls1(s, rules="v5"):
    ph, ab, bk, B, P, Fl, ev, kept = s
    if ph is None:
        if rules == "v4abort":
            if (bk, B, P, Fl) == (0, 0, 0, 0) and not kept: return "LEGACY", "fresh"
            return "UNKNOWN", None
        known_bk = bk in (0, 3) or (bk == 2 and ev)
        known_B = B in (0, 3)
        if P == 0 and Fl == 0 and known_bk and known_B and (ev or (bk == 0 and B == 0)):
            return "LEGACY", "fresh"
        return "UNKNOWN", None
    if ph == "active":
        return ("ACTIVE", "none") if (Fl == 2 and B == 0 and ab == 0) else ("UNKNOWN", None)
    if ab >= 1:
        if rules == "v4abort": return "UNKNOWN", None
        if P == 1 or Fl != 0: return "UNKNOWN", None
        if ab == 1:
            if B in (1, 2): return "ABORTING", "a2_B"
            if bk == 1: return "ABORTING", "a2_bk"
            return "ABORTING", "a3_list"
        if ab == 2: return "ABORTING", "a4_rename"
    # forward protocol (ab == 0)
    if ph == "M0" and Fl == 0 and P == 0 and B in (0, 3):
        return "MIGRATING", {0: "bk_create", 1: "bk_reset", 2: "bk_record", 3: "bk_create"}[bk]
    if ph == "M1" and Fl == 0 and P == 0 and bk == 2:
        return "MIGRATING", {0: "B_create", 1: "B_reset", 2: "B_record", 3: "B_create"}[B]
    if ph == "M2" and Fl == 0 and P == 0 and bk == 2 and B == 2: return "MIGRATING", "verify"
    if ph == "M3" and Fl == 0 and bk == 2:
        if B == 2 and P == 0: return "MIGRATING", "publish"
        if B == 0 and P == 1: return "MIGRATING", "record_M4"
    if ph == "M4" and bk == 2 and P == 1 and B == 0:
        return "MIGRATING", {0: "F_commit", 1: "F_checkpoint", 2: "record_M5"}[Fl]
    if ph == "M5" and Fl == 2 and P == 1 and B == 0: return "MIGRATING", "activate"
    return "UNKNOWN", None


def step1(s, a, rules="v5"):
    ph, ab, bk, B, P, Fl, ev, kept = s
    t = dict(
        fresh=("M0", 0, 0, 0, P, Fl, ev, kept or (bk == 2 and ev)),
        bk_create=(ph, ab, 2, B, P, Fl, ev, kept), bk_reset=(ph, ab, 3 if rules == "v5" else 0, B, P, Fl, ev, kept),
        bk_record=("M1", ab, bk, B, P, Fl, ev, kept),
        B_create=(ph, ab, bk, 2, P, Fl, ev, kept), B_reset=(ph, ab, bk, 3 if rules == "v5" else 0, P, Fl, ev, kept),
        B_record=("M2", ab, bk, B, P, Fl, ev, kept), verify=("M3", ab, bk, B, P, Fl, ev, kept),
        publish=(ph, ab, bk, 0, 1, Fl, ev, kept), record_M4=("M4", ab, bk, B, P, Fl, ev, kept),
        F_commit=(ph, ab, bk, B, P, 1, ev, kept), F_checkpoint=(ph, ab, bk, B, P, 2, ev, kept),
        record_M5=("M5", ab, bk, B, P, Fl, ev, kept), activate=("active", ab, bk, B, P, Fl, ev, kept),
        a2_B=(ph, ab, bk, 3, P, Fl, ev, kept), a2_bk=(ph, ab, 3, B, P, Fl, ev, kept),
        a3_list=(ph, 2, bk, B, P, Fl, ev, kept),
        a4_rename=(None, 0, bk, B, P, Fl, True, kept),
    )
    return t[a]


def crashes1(s, a):
    ph, ab, bk, B, P, Fl, ev, kept = s
    if a == "bk_create": return [(ph, ab, 1, B, P, Fl, ev, kept)]
    if a == "B_create": return [(ph, ab, bk, 1, P, Fl, ev, kept)]
    return []


def can_start_abort(s):
    ph, ab, bk, B, P, Fl, ev, kept = s
    return ph in ("M0", "M1", "M2", "M3") and ab == 0 and P == 0 and Fl == 0


def part1(rules="v5"):
    init = (None, 0, 0, 0, 0, 0, False, False)
    seen = {init}; todo = deque([init]); rep = dict(states=0, unknown=[], aborting=0, unexplained_forward=[], backup_lost=[], f_changed=[], abort_started=0, abort_refused_with_P=0, tab=[])
    while todo:
        s = todo.popleft(); rep["states"] += 1
        c, a = cls1(s, rules)
        rep["tab"].append((s, c, a))
        if c == "UNKNOWN": rep["unknown"].append(s)
        if c == "ABORTING": rep["aborting"] += 1
        nxt = []
        if a not in (None, "none"):
            if rules == "v4abort" and a == "fresh": pass
            nxt.append(("fwd:" + a, step1(s, a, rules)))
            for t in crashes1(s, a): nxt.append(("crash:" + a, t))
        elif c == "MIGRATING": rep["unexplained_forward"].append(s)
        if can_start_abort(s):
            if rules == "v4abort":
                # v3/v4 abort: two independent unsynchronised steps (no durable intent, no evidence)
                ph, ab, bk, B, P, Fl, ev, kept = s
                if B in (1, 2): nxt.append(("abort:B", (ph, 0, bk, 3, P, Fl, ev, kept)))
                nxt.append(("abort:LAYOUT", (None, 0, bk if bk != 1 else 0, B, P, Fl, False, kept)))
            elif rules == "noevidence":
                ph, ab, bk, B, P, Fl, ev, kept = s
                nxt.append(("abort:silent", (None, 0, bk, 0 if B in (1, 2) else B, P, Fl, False, kept)))
            else:
                ph, ab, bk, B, P, Fl, ev, kept = s
                nxt.append(("a1_intent", (ph, 1, bk, B, P, Fl, ev, kept))); rep["abort_started"] += 1
        elif s[0] in ("M0", "M1", "M2", "M3", "M4", "M5") and s[1] == 0 and (s[4] == 1 or s[5] != 0):
            rep["abort_refused_with_P"] += 1
        for name, t in nxt:
            if s[2] == 2 and t[2] != 2 and name != "fwd:fresh": rep["backup_lost"].append((s, name))
            if t[5] != s[5] and not name.startswith(("fwd:F_", "crash")): rep["f_changed"].append((s, name))
            if name.startswith("a") and t[5] != s[5]: rep["f_changed"].append((s, name))
            if t not in seen: seen.add(t); todo.append(t)
    return rep


def converge1(rep):
    bad = []
    for s, c, a in rep["tab"]:
        cur = s
        for _ in range(40):
            c2, a2 = cls1(cur)
            if c2 in ("ACTIVE", "LEGACY") and cur[0] in (None, "active"):
                break
            if a2 in (None, "none"): bad.append(s); break
            cur = step1(cur, a2)
        else: bad.append(s)
    return bad


# ================================================================== PART 2
# state = (ph, ack, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late_done, aborted)
#   ph None(legacy-terminal)|active|G0..G5
#   ack 0/1 approval of the current report digest      bkF/bkP 0 none 1 partial 2 published (completed backups are known via marker/history)
#   Fm 0 split,1 merged-WAL,2 merged   P: live proxy.sqlite3 exists   Pm: *.merged-* exists
#   Pr rows in P (or Pm)   Fr rows in F legacy proxy tables   Q quarantine rows in F
#   hist_ok: every completed backup is named (False = history lost)   cyc completed merges   late_done late write done this cycle
def needs_ack(Pr): return bool(Pr & C1)


def cls2(s, rules):
    ph, ack, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab = s
    if ph is None:
        return ("LEGACY", "resplit") if (Fm == 2 and P == 0 and Pm == 1 and cyc <= 1) else (("LEGACY", "none") if Fm == 2 and P == 0 and Pm == 1 else ("UNKNOWN", None))
    if ph == "active": return ("ACTIVE", "merge_start") if (Fm == 0 and P == 1 and Pm == 0) else ("UNKNOWN", None)
    if not hist_ok and (bkF == 2 or bkP == 2): return "UNKNOWN", None       # unexplained completed backup
    if ph == "G0" and Fm == 0 and P == 1 and Pm == 0:
        for n, v in (("bkF", bkF), ("bkP", bkP)):
            if v == 1: return "MERGING", n + "_reset"
        if bkF == 0: return "MERGING", "bkF_create"
        if bkP == 0: return "MERGING", "bkP_create"
        return "MERGING", "record_G1"
    if ph == "G1" and Fm == 0 and P == 1 and Pm == 0 and bkF == 2 and bkP == 2: return "MERGING", "classify"
    if ph == "G2":
        if Fm == 0 and P == 1 and Pm == 0 and bkF == 2 and bkP == 2:
            if needs_ack(Pr) and not ack and rules != "no_approval": return "MERGING_NEEDS_ACK", "ack"
            return "MERGING", "F_commit"
        if Fm == 1 and P == 1: return "MERGING", "F_checkpoint"
        if Fm == 2 and P == 1: return "MERGING", "record_G3"
    if ph == "G3" and Fm == 2 and P == 1: return "MERGING", "verify_G4"
    if ph == "G4":
        if Fm == 2 and P == 1: return "MERGING", "P_rename"
        if Fm == 2 and P == 0 and Pm == 1: return "MERGING", "record_G5"
    if ph == "G5" and Fm == 2 and P == 0 and Pm == 1: return "MERGING", "final"
    return "UNKNOWN", None


def step2(s, a, rules):
    ph, ack, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab = s
    if a == "merge_start": return ("G0", 0, 0, 0, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "bkF_create": return (ph, ack, 2, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "bkP_create": return (ph, ack, bkF, 2, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "bkF_reset": return (ph, ack, 0, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "bkP_reset": return (ph, ack, bkF, 0, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "record_G1": return ("G1", ack, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "classify": return ("G2", ack, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "ack": return (ph, 1, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "F_commit":
        valid, bad = Pr & VALID, Pr & BAD
        if rules == "lose_row": valid &= ~A2                      # NEG: a valid row dropped at G3
        Fr2 = Fr | valid | (bad if rules == "attribute_conflict" else 0)
        Q2 = Q | (bad if rules != "attribute_conflict" else 0)
        return (ph, ack, bkF, bkP, 1, P, Pm, Pr, Fr2, Q2, hist_ok, cyc, late, ab)
    if a == "F_checkpoint": return (ph, ack, bkF, bkP, 2, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "record_G3": return ("G3", ack, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "verify_G4": return ("G4", ack, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "P_rename": return (ph, ack, bkF, bkP, Fm, 0, 1, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "record_G5": return ("G5", ack, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)
    if a == "final": return (None, ack, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc + 1, late, ab)
    if a == "resplit":
        # new split: B built from valid rows of F legacy tables; quarantine rows must NOT come back (rules == 'reimport' breaks it)
        newP = Fr & VALID
        if rules == "reimport": newP |= (Q & BAD)
        return ("active", 0, 0, 0, 0, 1, 0, newP, 0, Q, True, cyc, 0, ab)
    raise ValueError(a)


def part2(rules="v5", max_states=2_000_000):
    inits = []
    for pr in range(32):
        if pr & L1: continue                                            # late rows appear only through the late write
        inits.append(("active", 0, 0, 0, 0, 1, 0, pr, 0, 0, True, 0, 0, 0))
    seen = set(inits); todo = deque(inits)
    rep = dict(states=0, unknown=0, no_forward=0, inv=dict(V=0, C=0, A=0, H=0, Q=0), tab={}, ack_blocked=0, abort_edges=0, examples={})

    def note(k, s):
        rep["inv"][k] += 1; rep["examples"].setdefault(k, str(s))
    while todo:
        s = todo.popleft(); rep["states"] += 1
        if rep["states"] > max_states: raise RuntimeError("cap")
        ph, ack, bkF, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab = s
        c, a = cls2(s, rules)
        rep["tab"][(ph, ack, bkF, bkP, Fm, P, Pm)] = (c, a)
        if c == "UNKNOWN": rep["unknown"] += 1
        # invariants
        live = Pr if (P == 1 or Pm == 1) else 0
        for v in (A1, A2, L1):
            if (Pr & v) and not ((live & v) or (Fr & v)) and ph is not None: note("V", s)
        if ph is None:
            for v in (A1, A2, L1):
                if (Pr & v) and not ((Fr & v)): note("V", s)
        if Fr & BAD: note("C", s)
        if Fm >= 1 and (Pr & C1) and not ack: note("A", s)
        if Fm >= 1 and (Pr & BAD) != ((Q & BAD) & Pr) : note("C", s)
        if not hist_ok and (bkF == 2 or bkP == 2): note("H", s)
        if ph == "active" and (P == 1) and (Q & Pr & BAD): note("Q", s)
        nxt = []
        if a not in (None, "none"):
            nxt.append((a, step2(s, a, rules)))
            if a in ("bkF_create", "bkP_create"):
                if a == "bkF_create": nxt.append(("crash", (ph, ack, 1, bkP, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)))
                else: nxt.append(("crash", (ph, ack, bkF, 1, Fm, P, Pm, Pr, Fr, Q, hist_ok, cyc, late, ab)))
        elif c.startswith("MERGING"): rep["no_forward"] += 1
        if c == "MERGING_NEEDS_ACK": rep["ack_blocked"] += 1
        # abort-merge: only before F commit and while P exists
        if ph in ("G0", "G1", "G2") and Fm == 0 and P == 1:
            keep = hist_ok if rules != "drop_history" else (not (bkF == 2 or bkP == 2))
            nxt.append(("abort_merge", ("active", 0, 0, 0, 0, 1, 0, Pr, Fr, Q, keep or (bkF != 2 and bkP != 2), cyc, late, ab)))
            rep["abort_edges"] += 1
        # late valid write: only in active (acked into live P); once per cycle
        if ph == "active" and P == 1 and not (Pr & L1) and not late:
            nxt.append(("late_write", ("active", 0, 0, 0, 0, 1, 0, Pr | L1, Fr, Q, hist_ok, cyc, 1, ab)))
        for name, t in nxt:
            if t not in seen and t[11] <= 2: seen.add(t); todo.append(t)
    return rep


def converge2(rep, rules):
    bad = 0
    for k, (c, a) in rep["tab"].items():
        pass
    return bad


if __name__ == "__main__":
    ok = True
    print("# PART 1 migration abort")
    r = part1("v5"); bad = converge1(r)
    print(json.dumps(dict(model="abort v5", states=r["states"], UNKNOWN=len(r["unknown"]), ABORTING_states=r["aborting"],
                          no_next_step=len(r["unexplained_forward"]), completed_backup_lost=len(r["backup_lost"]),
                          F_changed=len(r["f_changed"]), abort_refused_published_P=r["abort_refused_with_P"], not_converging=len(bad))))
    ok &= not (r["unknown"] or r["unexplained_forward"] or r["backup_lost"] or r["f_changed"] or bad)
    for rules in ("v4abort", "noevidence"):
        n = part1(rules)
        print(json.dumps(dict(model="NEG " + rules, states=n["states"], UNKNOWN=len(n["unknown"]), completed_backup_lost=len(n["backup_lost"]))))
        assert n["unknown"] or n["backup_lost"], "negative control not detected: " + rules
    print("# PART 2 merge-back with data")
    r2 = part2("v5")
    print(json.dumps(dict(model="merge v5", states=r2["states"], UNKNOWN=r2["unknown"], no_forward=r2["no_forward"], needs_ack_states=r2["ack_blocked"],
                          abort_edges=r2["abort_edges"], violations=r2["inv"])))
    ok &= r2["unknown"] == 0 and r2["no_forward"] == 0 and not any(r2["inv"].values())
    for rules in ("no_approval", "drop_history", "lose_row", "attribute_conflict", "reimport"):
        n = part2(rules)
        print(json.dumps(dict(model="NEG " + rules, states=n["states"], UNKNOWN=n["unknown"], violations=n["inv"], example={k: v[:90] for k, v in n["examples"].items()})))
        assert any(n["inv"].values()) or n["unknown"], "negative control not detected: " + rules
    sys.exit(0 if ok else 1)
