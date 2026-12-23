"""Independent discrete model of the F2 v5 quota rules with the REAL write mechanics (design evidence, NOT product code).

Difference from f2_quota_model.py (v4): the per-segment limit is NOT imposed by construction. A segment is
written packet by packet exactly like dvr/segmenter.py:
  open  : T bytes (PAT/PMT) are written at once and are NOT counted in `unchecked`          (segmenter.py 317-320)
  packet: w += p; unchecked += p; when unchecked >= I the space check runs with the snapshot U taken at open:
          refuse when U + w >= Q_r - min(K, P_r), K adversarial;   unchecked is NOT reset at open (carry-over)
  refuse: the segment becomes an ORPHAN (kept on disk, not in O)                              (segmenter.py 186-201, 150-165)
  close : O += w (voluntary close at any moment)
Everything else as in v4: adversarial K, grants, obligation ledger L, recovering, policy/quota changes, restarts.

Checked (nothing is cut by construction):
  TG-a : O + sum(w of open segments) + Z <= max(O0+B0, max over grants a of (Q_a - min(K_a,P_a) - 1 + B_a)) + Zcap
         B_a = sum of cap'_g over segments open at grant a (incl. the new one), cap'_g = C + max(T, Q_g - U_g - 1),
         C = p * ceil(I/p)
  TG-b : at every state every open segment satisfies w <= cap'_g, and every orphan at its birth w <= cap'_g
  physical = TG-a total + orphan bytes; orphan bytes are reported (not bounded by TG; bounded only by M / retry rate)
Negative controls: (1) v4 cap  Q-U+I+p  ; (2) cap without the initial table burst  C+Q-U-1 ; (3) leaky obligation release.
"""
import json
import sys
from collections import deque


def run(P_pairs, n_ch, p, I, T, x0_values=(0,), max_states=20_000_000, label="", cap_mode="v5", leaky=False, u_init=(0,)):
    C = p * -(-I // p)
    npol = len(P_pairs)
    st = dict(states=0, edges=0, viol_TG_a=0, viol_cap=0, viol_orphan=0, max_orphan_bytes_one=0, tight=0, worst=None)

    def cap(Qg, U):
        if cap_mode == "v5":
            return C + max(T, Qg - U - 1)
        if cap_mode == "v4":
            return Qg - U + I + p            # v4: Q-U+delta, delta = one check interval + one packet
        if cap_mode == "no_table":
            return C + (Qg - U - 1)          # forgets the burst written at open
        raise ValueError

    for x0 in x0_values:
      for u0 in u_init:
        init = (0, tuple([None] * n_ch), tuple([u0] * n_ch), x0, 0, 0, False, tuple([0] * n_ch), 0, 0, max(x0, P_pairs[0][1]))
        seen = {init}
        todo = deque([init])
        while todo:
            s = todo.popleft()
            O, segs, unch, X, res, pub, recov, rpol, wpol, bnd, zcap = s
            st["states"] += 1
            if st["states"] > max_states:
                raise RuntimeError("state cap")
            open_w = sum(g[1] for g in segs if g)
            Z = X + res + pub
            total = O + open_w + Z
            bound = bnd + zcap
            if total > bound:
                st["viol_TG_a"] += 1
                st["worst"] = st["worst"] or dict(state=str(s), total=total, bound=bound)
            if total == bound:
                st["tight"] += 1
            for g in segs:
                if g and g[1] > cap(P_pairs[g[3]][0], g[0]):
                    st["viol_cap"] += 1
            Qw, Pw = P_pairs[wpol]
            nxt = []

            def put(**kw):
                d = dict(O=O, segs=segs, unch=unch, X=X, res=res, pub=pub, recov=recov, rpol=rpol, wpol=wpol, bnd=bnd, zcap=zcap)
                d.update(kw)
                nxt.append((d["O"], d["segs"], d["unch"], d["X"], d["res"], d["pub"], d["recov"], d["rpol"], d["wpol"], d["bnd"], d["zcap"]))

            for c in range(n_ch):
                g = segs[c]
                Qr, Pr = P_pairs[rpol[c]]
                if g is None:
                    for K in range(0, Qr + 1):                      # adversarial K at grant
                        if O < Qr - min(K, Pr):
                            B = sum(cap(P_pairs[x[3]][0], x[0]) for x in segs if x) + cap(Qr, O)
                            cand = Qr - min(K, Pr) - 1 + B
                            ns = list(segs); ns[c] = (O, T, 0, rpol[c])   # T bytes written at open, unchecked untouched
                            put(segs=tuple(ns), bnd=max(bnd, cand))
                else:
                    U, w, _, pi = g
                    Qg, Pg = P_pairs[pi]
                    w2, u2 = w + p, unch[c] + p
                    if u2 >= I:                                      # periodic check, K adversarial
                        for K in range(0, Qg + 1):
                            ns = list(segs); nu = list(unch); nu[c] = 0
                            if U + w2 >= Qg - min(K, Pg):             # refused -> orphan
                                if w2 > cap(Qg, U):
                                    st["viol_orphan"] += 1
                                st["max_orphan_bytes_one"] = max(st["max_orphan_bytes_one"], w2)
                                ns[c] = None
                            else:
                                ns[c] = (U, w2, 0, pi)
                            put(segs=tuple(ns), unch=tuple(nu))
                    else:
                        ns = list(segs); ns[c] = (U, w2, 0, pi); nu = list(unch); nu[c] = u2
                        put(segs=tuple(ns), unch=tuple(nu))
                    ns = list(segs); ns[c] = None                    # voluntary close: commit
                    put(O=O + w, segs=tuple(ns))
                    for np_ in range(npol):                          # recorder restart (commit, any policy)
                        ns = list(segs); ns[c] = None; nr = list(rpol); nr[c] = np_
                        nu = list(unch); nu[c] = 0
                        put(O=O + w, segs=tuple(ns), unch=tuple(nu), rpol=tuple(nr))
                if g is None:
                    for np_ in range(npol):
                        if np_ != rpol[c]:
                            nr = list(rpol); nr[c] = np_
                            put(rpol=tuple(nr))
            Zadm = Z - (pub if leaky else 0)
            if not recov and (pub == 0 or leaky):
                if Zadm + 1 <= Pw and O + Zadm + 1 <= Qw:
                    put(res=res + 1)
            if res:
                put(res=res - 1)
                if pub < 4:
                    put(res=res - 1, pub=pub + 1)
            if pub:
                put(X=X + 1, pub=pub - 1)
                put(X=X + pub, pub=0)
            for nw in range(npol):
                put(res=0, recov=True, wpol=nw, zcap=max(zcap, P_pairs[nw][1]))
            if recov:
                put(X=X + pub, pub=0, recov=False)
            if O > 0:
                put(O=O - 1)
            if X > 0:
                put(X=X - 1)
            for t in nxt:
                st["edges"] += 1
                if t not in seen:
                    seen.add(t)
                    todo.append(t)
    st["label"] = label
    st["params"] = dict(p=p, I=I, T=T, C=C, cap_mode=cap_mode, leaky=leaky)
    return st


if __name__ == "__main__":
    ok = True
    print("# negative controls (each MUST violate)")
    for mode, lk, cfg in (("v4", False, dict(P_pairs=[(10, 3)], n_ch=1, p=2, I=5, T=4)),
                          ("no_table", False, dict(P_pairs=[(10, 3)], n_ch=1, p=2, I=5, T=4)),
                          ("v5", True, dict(P_pairs=[(5, 2)], n_ch=1, p=1, I=1, T=0))):
        r = run(label=f"NEG {mode} leaky={lk}", cap_mode=mode, leaky=lk, **cfg)
        print(json.dumps(r))
        bad = r["viol_TG_a"] + r["viol_cap"] + r["viol_orphan"]
        assert bad > 0, "negative control did not detect"
    print("# v5 rules")
    cfgs = [
        dict(P_pairs=[(6, 2)], n_ch=2, p=2, I=3, T=2, label="Q6 P2 n2 p2 I3 T2 (C=4)"),
        dict(P_pairs=[(7, 2)], n_ch=1, p=3, I=4, T=3, label="Q7 P2 n1 p3 I4 T3 (C=6)"),
        dict(P_pairs=[(6, 2)], n_ch=3, p=2, I=2, T=2, label="Q6 P2 n3 p2 I2 T2 (C=2)"),
        dict(P_pairs=[(6, 2)], n_ch=2, p=2, I=3, T=4, u_init=(0, 1, 2), label="Q6 P2 n2 T4 long tables, carry u0"),
        dict(P_pairs=[(6, 2), (6, 1)], n_ch=2, p=2, I=3, T=2, x0_values=(0, 2), label="P2<->P1 n2 inherited X0=2"),
        dict(P_pairs=[(6, 2), (5, 1)], n_ch=2, p=2, I=3, T=2, x0_values=(0, 2), label="Q6P2<->Q5P1 n2 X0=2"),
    ]
    for cfg in cfgs:
        r = run(**cfg)
        print(json.dumps(r))
        ok &= r["viol_TG_a"] == 0 and r["viol_cap"] == 0 and r["viol_orphan"] == 0
    sys.exit(0 if ok else 1)
