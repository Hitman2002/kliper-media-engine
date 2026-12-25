import json, errno, os, hashlib, time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from contextlib import contextmanager
from proxy import renditions as r
from proxy.test_renditions_live import write_window, view
@contextmanager
def setup():
    with TemporaryDirectory() as t:
        d=Path(t);write_window(d,0,[0,1],0);assert r.publish(d)==2
        yield d,view(d)[0]
def answer(d,uri):
    try:return r.serve(d,uri)[0]
    except (FileNotFoundError,r.Expired):return None
def old_state(d,e):
    w=d/e/r.WINDOW; previous=w.read_bytes()
    l=d/e/json.loads(previous)['ledger']['file'];return w,previous,l,l.read_bytes()
def truth(label,ok):
    print(("PASS " if ok else "FAIL ")+label,flush=True)
    return ok
results=[]
for bad in ("#EXTINF:2.0,\n","#EXT-X-MEDIA-SEQUENCE:1\n","#EXT-X-DISCONTINUITY\n","#EXT-X-ENDLIST\n#EXT-X-ENDLIST\n"):
    with setup() as (d,e):
        w,previous,l,lb=old_state(d,e);master=answer(d,"master.m3u8")
        write_window(d,1,[1,2],0);idx=d/"index.m3u8";idx.write_text(idx.read_text()+bad)
        try:r.publish(d); rejected=False
        except r.SegmentError:rejected=True
        results.append(truth("reject-before-commit "+bad.strip().replace("\n","|"),rejected and w.read_bytes()==previous and answer(d,"master.m3u8")==master))
with setup() as (d,e):
    mark=d/r.STATE
    results.append(truth("initial epoch has mark 1",mark.exists() and json.loads(mark.read_text()).get(e)==1))
for mode in ("intact","missing","lower","empty"):
    with setup() as (d,e):
        w,previous,l,lb=old_state(d,e)
        write_window(d,1,[1,2],0);r.publish(d)
        u=f"{e}/a0/000000002.ts";before=answer(d,u)
        w.write_bytes(previous);l.write_bytes(lb)
        if mode=="missing":(d/r.STATE).unlink(missing_ok=True)
        elif mode=="lower":(d/r.STATE).write_text(json.dumps({e:1}))
        elif mode=="empty":(d/r.STATE).write_text("{}")
        r.reap(d)
        fresh=answer(d,"master.m3u8")
        results.append(truth("recovery does not advertise missing segment "+mode,fresh is None or all(answer(d,f"{e}/{tr}/000000000.ts") is not None for tr in ("v","a0","a1"))))
        write_window(d,1,[1,2],lambda i:int(i==2));r.publish(d)
        after=answer(d,u)
        results.append(truth("old URI immutable "+mode,after in (None,before)))
for fault in ("EIO","EACCES","invalid"):
    with setup() as (d,e):
        u=f"{e}/a0/000000000.ts";before=answer(d,u)
        write_window(d,0,[0,1],1);r.publish(d)
        marker=d/e/r.RETIRED
        real=Path.read_text
        def read(p,*a,**k):
            if p==marker:
                if fault=="invalid":return "not-int"
                raise OSError(getattr(errno,fault),"injected read")
            return real(p,*a,**k)
        with patch.object(Path,"read_text",read):
            try:r.reap(d,grace=30);error=False
            except (r.RecoveryError,OSError):error=True
        results.append(truth("retention error preserved and reported "+fault,error and (d/e).is_dir() and answer(d,u)==before))
with setup() as (d,e):
    u=f"{e}/a0/000000000.ts";before=answer(d,u);old=r._retire;seen=[]
    def probe(*a,**k):
        seen.append((answer(d,"master.m3u8"),answer(d,u)));return old(*a,**k)
    with patch.object(r,"_retire",probe):r.withdraw(d)
    results.append(truth("old URI continuous while root withdrawn",seen==[(None,before)] and answer(d,u)==before))
with setup() as (d,e):
    u=f"{e}/a0/000000000.ts";before=answer(d,u);clock=[time.time_ns()]
    write_window(d,0,[0,1],1);swap=r._swap
    def delayed(*a,**k):
        clock[0]+=31*10**9;return swap(*a,**k)
    with patch.object(r.time,"time_ns",side_effect=lambda:clock[0]),patch.object(r,"_swap",delayed):
        r.publish(d,grace=30)
        kept0=answer(d,u)==before
        clock[0]+=29*10**9;r.reap(d,grace=30);kept29=answer(d,u)==before
        clock[0]+=2*10**9;r.reap(d,grace=30);expired31=answer(d,u) is None
    results.append(truth("replacement retention: available at +0 and +29 s, expired at +31 s",kept0 and kept29 and expired31))
print(f"TOTAL {sum(results)}/{len(results)}")

raise SystemExit(0 if all(results) else 1)
