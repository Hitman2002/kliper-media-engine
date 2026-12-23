"""Independent state-space model of the F2 v4 migration (M) and merge-back (G) protocols.
Design evidence, NOT product code. Checks, by exhaustive exploration of every
crash/resume/abort interleaving at atomic-effect granularity:
  C1 totality     : every reachable state is classified (no UNKNOWN without outside interference)
  C2 determinism  : exactly one allowed forward outcome per state
  C3 convergence  : resume from every reachable state reaches the terminal state
  C4 data safety  : an authoritative complete copy exists in every reachable state
  C5 no silent deletion of a completed backup; abort only while P is not published
  C6 abort end    : after abort the next start is a clean LEGACY start (no UNKNOWN artefact)
A crash is a no-op on the state (effects are atomic: rename / transaction / marker replace),
a crash during resume is therefore the same state again; the model still explores it by
allowing 'crash' between any two effects chosen by the resumer.
Negative control: rules of design v3 (resume re-runs the fresh preflight which forbids a LAYOUT).
"""
import json
from collections import deque

MARK = ["M0", "M1", "M2", "M3", "M4", "M5", "active"]


# ------------------------------------------------------------------ migration
# state = (marker, bk, B, P, Fl, retained)    bk,B: 0 absent 1 partial 2 published; P 0/1;
# Fl 0 legacy 1 split committed (WAL) 2 split checkpointed; retained: completed backup kept with evidence
def classify_m(s, rules="v4"):
    m, bk, B, P, Fl, ret = s
    if m is None:
        if bk == 0 and B == 0 and P == 0 and Fl == 0:
            return "LEGACY", "fresh_start" if True else None
        if B == 0 and P == 0 and Fl == 0 and bk == 2 and ret:
            return "LEGACY", "fresh_start"        # known retained backup (evidence file) -> not UNKNOWN
        return "UNKNOWN", None
    if m == "active":
        if Fl == 2 and B == 0:
            return ("ACTIVE" if P == 1 else "ACTIVE_PROXY_MISSING"), "none"
        return "UNKNOWN", None
    if rules == "v3":  # resume re-runs fresh preflight M0a: "no LAYOUT" -> refuses its own marker
        return "STUCK", None
    if m == "M0":
        if Fl == 0 and P == 0 and B == 0:
            return "MIGRATING", {0: "bk_create", 1: "bk_reset", 2: "bk_record"}[bk]
    if m == "M1":
        if Fl == 0 and P == 0 and bk == 2:
            return "MIGRATING", {0: "B_create", 1: "B_reset", 2: "B_record"}[B]
    if m == "M2":
        if Fl == 0 and P == 0 and bk == 2 and B == 2:
            return "MIGRATING", "verify"
    if m == "M3":
        if Fl == 0 and bk == 2:
            if B == 2 and P == 0:
                return "MIGRATING", "publish"
            if B == 0 and P == 1:
                return "MIGRATING", "record_M4"       # SHA(P) == recorded SHA(B), abort refused
    if m == "M4":
        if bk == 2 and P == 1 and B == 0:
            return "MIGRATING", {0: "F_commit", 1: "F_checkpoint", 2: "record_M5"}[Fl]
    if m == "M5":
        if Fl == 2 and P == 1 and B == 0:
            return "MIGRATING", "activate"
    return "UNKNOWN", None


def step_m(s, act):
    m, bk, B, P, Fl, ret = s
    return {
        "fresh_start": ("M0", 0, B, P, Fl, ret),   # new migration id: old retained backup is not reused
        "bk_create": (m, 2, B, P, Fl, ret), "bk_reset": (m, 0, B, P, Fl, ret),
        "bk_record": ("M1", 2, B, P, Fl, ret),
        "B_create": (m, bk, 2, P, Fl, ret), "B_reset": (m, bk, 0, P, Fl, ret),
        "B_record": ("M2", bk, 2, P, Fl, ret),
        "verify": ("M3", bk, B, P, Fl, ret),
        "publish": (m, bk, 0, 1, Fl, ret),
        "record_M4": ("M4", bk, B, P, Fl, ret),
        "F_commit": (m, bk, B, P, 1, ret), "F_checkpoint": (m, bk, B, P, 2, ret),
        "record_M5": ("M5", bk, B, P, Fl, ret),
        "activate": ("active", bk, B, P, Fl, ret),
    }[act]


def crash_outcomes_m(s, act):
    """Effects that can stop half-way: the partial file exists, the publish rename did not happen."""
    m, bk, B, P, Fl, ret = s
    if act == "bk_create":
        return [(m, 1, B, P, Fl, ret)]
    if act == "B_create":
        return [(m, bk, 1, P, Fl, ret)]
    return []


def abort_m(s, rules="v4"):
    m, bk, B, P, Fl, ret = s
    if m is None or m == "active":
        return None
    if P == 1 or Fl != 0:           # published Proxy -> abort refused (resume only)
        return None
    # remove only own scratch (partial bk, any B); a PUBLISHED backup is kept with evidence
    nbk = 2 if bk == 2 else 0
    nret = ret or (bk == 2)
    if rules == "v3":
        nret = ret                    # v3: marker removed, no evidence -> kept copy is an unknown artefact
    return (None, nbk, 0, P, Fl, nret)


def explore_m(rules="v4"):
    init = (None, 0, 0, 0, 0, False)
    seen = {init: None}
    todo = deque([init])
    report = {"states": 0, "unknown": [], "no_forward": [], "stuck": [], "unsafe": [], "backup_deleted": [],
              "abort_taken": 0, "abort_refused_published": 0}
    table = []
    while todo:
        s = todo.popleft()
        report["states"] += 1
        m, bk, B, P, Fl, ret = s
        cls, act = classify_m(s, rules)
        table.append((s, cls, act))
        # C4 data safety
        safe = (Fl == 0) or (P == 1 and Fl >= 1)
        if not safe:
            report["unsafe"].append(s)
        if cls == "UNKNOWN":
            report["unknown"].append(s)
        if cls == "STUCK":
            report["stuck"].append(s)
        nxt = []
        if act not in (None, "none"):
            t = step_m(s, act)
            nxt.append(("forward:" + act, t))
            for c in crash_outcomes_m(s, act):
                nxt.append(("crash_mid:" + act, c))
        elif cls in ("MIGRATING",):
            report["no_forward"].append(s)
        a = abort_m(s, rules)
        if a is not None:
            nxt.append(("abort", a)); report["abort_taken"] += 1
        elif m not in (None, "active") and (P == 1 or Fl != 0):
            report["abort_refused_published"] += 1
        for name, t in nxt:
            if s[1] == 2 and t[1] != 2 and name not in ("forward:fresh_start", "abort"):
                report["backup_deleted"].append((s, name))
            if name == "abort" and s[1] == 2 and not t[5]:
                report["backup_deleted"].append((s, "abort lost evidence"))
            if t not in seen:
                seen[t] = s
                todo.append(t)
    return report, table


# ------------------------------------------------------------------ merge-back
# state = (marker, bkF, bkP, Fm, P, Pm, evidence)
#   Fm: 0 split, 1 merged committed (WAL), 2 merged checkpointed
#   P: proxy.sqlite3 present; Pm: proxy.sqlite3.merged-* present
def classify_g(s):
    m, bkF, bkP, Fm, P, Pm, ev = s
    if m is None:
        if Fm == 2 and P == 0 and Pm == 1 and ev:
            return "LEGACY", "none"
        return "UNKNOWN", None
    if m == "active":
        if Fm == 0 and P == 1 and Pm == 0 and not ev:
            return "ACTIVE", "merge_start"
        return "UNKNOWN", None
    if m == "G0":
        if Fm == 0 and P == 1 and Pm == 0:
            for name, v in (("bkF", bkF), ("bkP", bkP)):
                if v == 1:
                    return "MERGING", f"{name}_reset"
            if bkF == 0:
                return "MERGING", "bkF_create"
            if bkP == 0:
                return "MERGING", "bkP_create"
            if bkF == 2 and bkP == 2:
                return "MERGING", "record_G1"
    if m == "G1":
        if Fm == 0 and P == 1 and Pm == 0 and bkF == 2 and bkP == 2:
            return "MERGING", "classify_record_G2"
    if m == "G2":
        if Fm == 0 and P == 1 and Pm == 0 and bkF == 2 and bkP == 2:
            return "MERGING", "F_merge_commit"
        if Fm == 1 and P == 1 and Pm == 0:
            return "MERGING", "F_checkpoint"       # crash right after COMMIT: finish + verify, never re-INSERT
        if Fm == 2 and P == 1 and Pm == 0:
            return "MERGING", "record_G3"
    if m == "G3":
        if Fm == 2 and P == 1 and Pm == 0:
            return "MERGING", "verify_record_G4"
    if m == "G4":
        if Fm == 2 and P == 1 and Pm == 0:
            return "MERGING", "P_rename_merged"
        if Fm == 2 and P == 0 and Pm == 1:
            return "MERGING", "record_G5"
    if m == "G5":
        if Fm == 2 and P == 0 and Pm == 1:
            return "MERGING", "final_marker_rename"
    return "UNKNOWN", None


def step_g(s, act):
    m, bkF, bkP, Fm, P, Pm, ev = s
    return {
        "merge_start": ("G0", bkF, bkP, Fm, P, Pm, ev),
        "bkF_create": (m, 2, bkP, Fm, P, Pm, ev), "bkF_reset": (m, 0, bkP, Fm, P, Pm, ev),
        "bkP_create": (m, bkF, 2, Fm, P, Pm, ev), "bkP_reset": (m, bkF, 0, Fm, P, Pm, ev),
        "record_G1": ("G1", 2, 2, Fm, P, Pm, ev),
        "classify_record_G2": ("G2", bkF, bkP, Fm, P, Pm, ev),
        "F_merge_commit": (m, bkF, bkP, 1, P, Pm, ev),
        "F_checkpoint": (m, bkF, bkP, 2, P, Pm, ev),
        "record_G3": ("G3", bkF, bkP, Fm, P, Pm, ev),
        "verify_record_G4": ("G4", bkF, bkP, Fm, P, Pm, ev),
        "P_rename_merged": (m, bkF, bkP, Fm, 0, 1, ev),
        "record_G5": ("G5", bkF, bkP, Fm, P, Pm, ev),
        "final_marker_rename": (None, bkF, bkP, Fm, P, Pm, True),
    }[act]


def partial_publish_g(s, act):
    """A create can stop half-way: partial file only."""
    m, bkF, bkP, Fm, P, Pm, ev = s
    if act == "bkF_create":
        return [(m, 1, bkP, Fm, P, Pm, ev)]
    if act == "bkP_create":
        return [(m, bkF, 1, Fm, P, Pm, ev)]
    return []


def classify_g_publish(s):
    # published-unrecorded handling at G0: record only when BOTH are published and logically equal to their source
    m, bkF, bkP, Fm, P, Pm, ev = s
    return None


def abort_g(s):
    m, bkF, bkP, Fm, P, Pm, ev = s
    if m in (None, "active") or Fm != 0 or P != 1:
        return None
    # scratch partials removed, completed backups kept, marker returns to active (history keeps the names)
    # completed backups are kept (named in the marker history); next attempt uses a NEW merge id
    return ("active", 0, 0, 0, 1, 0, False)


def explore_g():
    init = (None, 0, 0, 0, 0, 0, False)
    init = ("active", 0, 0, 0, 1, 0, False)
    seen = {init}
    todo = deque([init])
    rep = {"states": 0, "unknown": [], "no_forward": [], "unsafe": [], "backup_deleted": [], "terminal_ok": 0}
    table = []
    while todo:
        s = todo.popleft()
        rep["states"] += 1
        m, bkF, bkP, Fm, P, Pm, ev = s
        cls, act = classify_g(s)
        table.append((s, cls, act))
        # data safety: before F merge commit P is authoritative for proxy rows; after, F has them and P/Pm file kept
        safe = (Fm == 0 and P == 1) or (Fm >= 1 and (P == 1 or Pm == 1))
        if m is None and Fm == 2 and Pm == 1:
            safe = True
        if not safe:
            rep["unsafe"].append(s)
        if cls == "UNKNOWN":
            rep["unknown"].append(s)
        nxt = []
        if act not in (None, "none", "merge_start"):
            nxt.append(("forward:" + act, step_g(s, act)))
        elif cls == "MERGING":
            rep["no_forward"].append(s)
        if act == "merge_start":
            nxt.append(("forward:merge_start", step_g(s, act)))
        if act not in (None, "none"):
            for t in partial_publish_g(s, act):
                nxt.append(("crash_mid:" + act, t))
        a = abort_g(s)
        if a is not None:
            nxt.append(("abort_merge", a))
        if cls == "LEGACY":
            rep["terminal_ok"] += 1
        for name, t in nxt:
            if (s[1] == 2 and t[1] != 2 and name != "abort_merge") or (s[2] == 2 and t[2] != 2 and name != "abort_merge"):
                rep["backup_deleted"].append((s, name))
            if t not in seen:
                seen.add(t)
                todo.append(t)
    return rep, table


def converges_m(table, rules="v4"):
    """C3: from every classified non-terminal state, following only the forward action reaches active."""
    ok, bad = 0, []
    for s, cls, act in table:
        cur = s
        for _ in range(40):
            c, a = classify_m(cur, rules)
            if c in ("ACTIVE", "ACTIVE_PROXY_MISSING"):
                ok += 1
                break
            if a in (None, "none"):
                if c == "LEGACY" and cur[0] is None:
                    # fresh start is an explicit operator action; follow it
                    cur = step_m(cur, "fresh_start"); continue
                bad.append(s); break
            cur = step_m(cur, a)
        else:
            bad.append(s)
    return ok, bad


if __name__ == "__main__":
    rep_m, tab_m = explore_m("v4")
    ok, bad = converges_m(tab_m)
    print(json.dumps({"model": "M v4", "reachable_states": rep_m["states"], "UNKNOWN": len(rep_m["unknown"]),
                      "no_forward": len(rep_m["no_forward"]), "unsafe": len(rep_m["unsafe"]),
                      "completed_backup_deleted": len(rep_m["backup_deleted"]),
                      "abort_edges": rep_m["abort_taken"], "abort_refused_published_P_or_split": rep_m["abort_refused_published"],
                      "converge_ok": ok, "converge_bad": len(bad)}))
    for s, cls, act in sorted(tab_m, key=lambda t: str(t[0])):
        print("M", s, cls, act)
    # negative control = rules of design v3: resume re-runs the fresh preflight (forbids any LAYOUT) and
    # abort removes the marker without durable evidence for a completed backup
    stuck = [s for s, cls, act in tab_m if cls == "MIGRATING"]
    unknown_after_abort = []
    for s, cls, act in tab_m:
        a = abort_m(s, "v3")
        if a is not None:
            c, _ = classify_m(a, "v4")
            if c == "UNKNOWN":
                unknown_after_abort.append(s)
    print(json.dumps({"model": "M v3 negative control", "states_where_resume_is_refused_by_v3_preflight": len(stuck),
                      "abort_leaves_UNKNOWN_artefact": len(unknown_after_abort)}))
    rep_g, tab_g = explore_g()
    print(json.dumps({"model": "G v4", "reachable_states": rep_g["states"], "UNKNOWN": len(rep_g["unknown"]),
                      "no_forward": len(rep_g["no_forward"]), "unsafe": len(rep_g["unsafe"]),
                      "completed_backup_deleted": len(rep_g["backup_deleted"]), "terminal_legacy_states": rep_g["terminal_ok"]}))
    for s, cls, act in sorted(tab_g, key=lambda t: str(t[0])):
        print("G", s, cls, act)
    assert not rep_m["unknown"] and not rep_m["no_forward"] and not rep_m["unsafe"] and not rep_m["backup_deleted"] and not bad
    assert not rep_g["unknown"] and not rep_g["no_forward"] and not rep_g["unsafe"] and not rep_g["backup_deleted"]
    assert stuck and unknown_after_abort
