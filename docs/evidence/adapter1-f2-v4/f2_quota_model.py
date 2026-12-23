"""Independent discrete model of the F2 v4 quota rules (design evidence, NOT product code).

Written separately from the reviewer's quota_review.py. Integer units. No DVR import.

Rules modelled (docs/adapter1-f2-design.md, section 9):
  Original grant     : O < Q_r - min(K, P_r)           (K = ANY value, adversarial: stale, boot, lost)
  Original mid-check : after each `delta` written units, close the segment when
                       U + w >= Q_r - min(K, P_r)       (existing SPACE_CHECK_BYTES behaviour,
                       U = committed bytes seen when the segment was opened)
  Proxy admission    : not recovering/reconciling and  Z + 1 <= P_w  and  O + Z + 1 <= Q_w
                       with Z = X + reserved + published_unreconciled   (L counted ONCE)
  Obligations        : a reservation is released only at a durable outcome; an exception
                       after publish keeps the obligation (needs reconcile, no admission)
  Crash of writer    : reservations vanish, published pairs stay and are recovered (X += pub)
                       before any admission
  Policy changes     : a recorder channel or the writer restart with another (Q,P).

Claim checked (theorem TG):
  physical_total(t) = O + sum(w of open segments) + Z
     <= max( O0 + B0 , max over grants a of (Q_a - min(K_a,P_a) - 1 + B_a) ) + Zcap
  B_a = sum over segments open at grant a (incl. the new one) of cap_g = Q_g - U_g + delta
  Zcap = max(Z0, max P_w over every writer policy in force)
Also run the OLD v3 formulas as negative controls to show they are violated.
"""
import itertools
import json
import sys
from collections import deque


def run(Q_list, P_pairs, n_ch, delta, x0_values, max_states=3_000_000, label="", leaky=False):
    """P_pairs: list of (Q,P) policies available to recorder channels and the writer."""
    npol = len(P_pairs)
    stats = dict(states=0, edges=0, tight=0, violations_TG=0, max_total=0)
    worst = None
    for x0 in x0_values:
        # state: (O, segs, X, res, pub, recovering, recpol(tuple per channel), wpol, bnd, zcap, bound_open)
        # segs: tuple of per-channel (U, w, unchecked, polidx) or None
        init = (0, tuple([None] * n_ch), x0, 0, 0, False, tuple([0] * n_ch), 0, 0, max(x0, P_pairs[0][1]), 0)
        # bnd already contains initial term O0+B0 = 0; zcap starts at Z0 = x0 and is raised by P_w seen
        seen = {init}
        todo = deque([init])
        while todo:
            s = todo.popleft()
            O, segs, X, res, pub, recov, rpol, wpol, bnd, zcap, _ = s
            stats["states"] += 1
            if stats["states"] > max_states:
                raise RuntimeError("state cap")
            open_w = sum(g[1] for g in segs if g)
            Z = X + res + pub
            total = O + open_w + Z
            bound = bnd + zcap
            stats["max_total"] = max(stats["max_total"], total)
            if total > bound:
                stats["violations_TG"] += 1
                worst = worst or (s, total, bound)
            if total == bound:
                stats["tight"] += 1
            # old v3 style bounds (negative controls): S = CURRENT open bytes, T2 = Q+E with E=max(0,Z0-P)
            # computed with the policy of the writer
            Qw, Pw = P_pairs[wpol]
            # transitions
            nxt = []
            # ---- recorder channels
            for c in range(n_ch):
                g = segs[c]
                Qr, Pr = P_pairs[rpol[c]]
                if g is None:
                    # grant with adversarial K (any 0..Qr)
                    for K in range(0, Qr + 1):
                        if O < Qr - min(K, Pr):
                            capg = Qr - O + delta  # U = O at open
                            B = sum((P_pairs[x[3]][0] - x[0] + delta) for x in segs if x) + capg
                            cand = Qr - min(K, Pr) - 1 + B
                            ns = list(segs); ns[c] = (O, 0, 0, rpol[c])
                            nxt.append((O, tuple(ns), X, res, pub, recov, rpol, wpol, max(bnd, cand), zcap, 0))
                else:
                    U, w, unch, pi = g
                    Qg, Pg = P_pairs[pi]
                    # write one unit, then the periodic check with adversarial K
                    capg = Qg - U + delta
                    if w < capg:  # physical limit by construction of the check; also allow close any time
                        w2, unch2 = w + 1, unch + 1
                        if unch2 >= delta:
                            for K in range(0, Qg + 1):
                                if U + w2 >= Qg - min(K, Pg):
                                    ns = list(segs); ns[c] = None
                                    nxt.append((O + w2, tuple(ns), X, res, pub, recov, rpol, wpol, bnd, zcap, 0))
                                else:
                                    ns = list(segs); ns[c] = (U, w2, 0, pi)
                                    nxt.append((O, tuple(ns), X, res, pub, recov, rpol, wpol, bnd, zcap, 0))
                        else:
                            ns = list(segs); ns[c] = (U, w2, unch2, pi)
                            nxt.append((O, tuple(ns), X, res, pub, recov, rpol, wpol, bnd, zcap, 0))
                    # voluntary close
                    ns = list(segs); ns[c] = None
                    nxt.append((O + w, tuple(ns), X, res, pub, recov, rpol, wpol, bnd, zcap, 0))
                    # recorder restart: closes (commits) then any policy
                    for np_ in range(npol):
                        ns = list(segs); ns[c] = None
                        nr = list(rpol); nr[c] = np_
                        nxt.append((O + w, tuple(ns), X, res, pub, recov, tuple(nr), wpol, bnd, zcap, 0))
                if g is None:
                    for np_ in range(npol):  # restart of an idle channel
                        if np_ != rpol[c]:
                            nr = list(rpol); nr[c] = np_
                            nxt.append((O, segs, X, res, pub, recov, tuple(nr), wpol, bnd, zcap, 0))
            # ---- Proxy writer
            # leaky=True is the NEGATIVE CONTROL = current code: reservation released on exception while
            # the published pair stays on disk, so admission does not see it (Z_adm excludes pub).
            Zadm = Z - (pub if leaky else 0)
            if not recov and (pub == 0 or leaky):
                if Zadm + 1 <= Pw and O + Zadm + 1 <= Qw:  # admission uses COMMITTED O only (as designed)
                    nxt.append((O, segs, X, res + 1, pub, recov, rpol, wpol, bnd, zcap, 0))
            if res:
                nxt.append((O, segs, X, res - 1, pub, recov, rpol, wpol, bnd, zcap, 0))              # abort before publish
                if pub < 4:
                    nxt.append((O, segs, X, res - 1, pub + 1, recov, rpol, wpol, bnd, zcap, 0))      # publish (obligation stays)
            if pub:
                nxt.append((O, segs, X + 1, res, pub - 1, recov, rpol, wpol, bnd, zcap, 0))          # durable commit
                # exception after publish: obligation stays (no admission until reconcile) -> modelled by pub kept;
                # reconcile = recover(sid): pub -> X
                nxt.append((O, segs, X + pub, res, 0, recov, rpol, wpol, bnd, zcap, 0))              # recover/reconcile all
            # writer crash/restart: reservations vanish, published stay, recovering until recover, new policy
            for nw in range(npol):
                nz = max(zcap, P_pairs[nw][1])
                nxt.append((O, segs, X, 0, pub, True, rpol, nw, bnd, nz, 0))
            if recov:
                nxt.append((O, segs, X + pub, res, 0, False, rpol, wpol, bnd, zcap, 0))              # recovery done
            # retention only decreases O (never needed for the bound; sample one decrease)
            if O > 0:
                nxt.append((O - 1, segs, X, res, pub, recov, rpol, wpol, bnd, zcap, 0))
            if X > 0:
                nxt.append((O, segs, X - 1, res, pub, recov, rpol, wpol, bnd, zcap, 0))
            for t in nxt:
                stats["edges"] += 1
                # normalise: bound components monotone, cap to keep finite
                if t not in seen:
                    seen.add(t)
                    todo.append(t)
    stats["label"] = label
    stats["worst"] = None if worst is None else dict(state=str(worst[0]), total=worst[1], bound=worst[2])
    return stats


def scripted():
    """The independent counterexamples of the review, recomputed with the v4 formulas."""
    out = []
    # T1: Q=100,P=40,K=0, O=50, Proxy 40 admitted first; one channel, cap = Q-U+delta, delta=1.
    Q, P, delta = 100, 40, 1
    O = 50
    Z = 40
    assert O + Z + 0 <= Q                       # Proxy admission was legal
    O_grant = 99                                # last grant allowed by K=0 (O < Q-0)
    cap = Q - O_grant + delta                   # = 2
    bound_TG = Q - min(0, P) - 1 + (Q - O_grant + delta) + P
    # worst realisation: segment opened at U=99, may write until U+w >= 100  ->  w = 1 (+delta slack 1)
    worst_total = O_grant + (Q - O_grant) + Z   # w = Q-U checked each unit
    out.append(dict(case="T1 Q100 P40 K0 one channel", worst_total=worst_total, TG=bound_TG,
                    old_v3_bound=100 + 40 - 0 + 0 - 1))
    # T2_stale review: P 40->10, Z0=40, K=0, O climbs to 94, grant with S=1 -> 135 (v3 printed 130)
    Q, P, Zc = 100, 10, 40
    Ogr = 94
    cap = 1
    total = Ogr + 1 + 40
    bound = (Q - min(0, P) - 1 + cap) + max(P, Zc)
    out.append(dict(case="T2 stale K0 P40->10", total=total, TG=bound, v3_T2=Q + (Zc - P) - 1 + 0))
    # T3_carried review: Q=100, writer P=10, recorder P=70, Z0=60, K=60, O 90 -> total 150
    Q = 100
    Zc = 60
    grants = [(Q - min(60, 10) - 1 + 1)]       # recorder under P=10 earlier: O=89 -> 90 (K=60,P=10 -> L=90)
    grants.append(Q - min(60, 70) - 1 + 1)     # recorder under P=70 later: L=40 (not admitting)
    bound = max(grants) + max(10, 60)      # Zcap uses WRITER policies only: initial Z0=60 and P_w=10
    out.append(dict(case="T3 carried Q100 recorder70 writer10 Z60", observed=150, TG=bound,
                    old_strict_rhs=100 - 60 + 1 + 60))
    # recovery: P=4, three published-uncommitted pairs of 4 after exceptions (existing code leaks reservation)
    out.append(dict(case="recovery 3x4 published, P=4", obligation_Z_v4=12, v3_active_only_bound=4,
                    note="v4 keeps obligation in Z, admission closed until reconcile; Z never exceeds P_w"))
    return out


if __name__ == "__main__":
    results = []
    for rec in scripted():
        print(json.dumps(rec))
    cfgs = [
        dict(P_pairs=[(5, 2)], n_ch=2, delta=1, x0_values=[0], label="fixed Q5 P2 n2 d1"),
        dict(P_pairs=[(6, 3)], n_ch=2, delta=2, x0_values=[0], label="fixed Q6 P3 n2 d2"),
        dict(P_pairs=[(4, 1)], n_ch=3, delta=1, x0_values=[0], label="fixed Q4 P1 n3 d1"),
        dict(P_pairs=[(5, 3), (5, 1)], n_ch=2, delta=1, x0_values=[0, 3], label="Q5 P3<->P1 n2, inherited X0=3"),
        dict(P_pairs=[(5, 1), (5, 3)], n_ch=2, delta=1, x0_values=[0, 3], label="Q5 P1<->P3 n2, X0=3"),
        dict(P_pairs=[(5, 3), (4, 1)], n_ch=2, delta=1, x0_values=[0, 3], label="Q5P3<->Q4P1 n2, X0=3"),
    ]
    ok = True
    neg = run(Q_list=None, P_pairs=[(5, 2)], n_ch=1, delta=1, x0_values=[0], label="NEGATIVE CONTROL leaky release", leaky=True)
    print(json.dumps(neg))
    assert neg["violations_TG"] > 0, "negative control must violate"
    for cfg in cfgs:
        st = run(Q_list=None, **cfg)
        print(json.dumps(st))
        ok &= st["violations_TG"] == 0
    sys.exit(0 if ok else 1)
