from pathlib import Path
from tempfile import TemporaryDirectory
import json, hashlib
from proxy import renditions as r
from proxy.test_renditions_live import write_window, view
with TemporaryDirectory() as t:
 d=Path(t);write_window(d,0,[0,1],0);r.publish(d);e=view(d)[0]
 w=d/e/r.WINDOW;old=w.read_bytes();l=d/e/json.loads(old)['ledger']['file'];lb=l.read_bytes()
 mark=d/r.STATE;mb=mark.read_bytes() if mark.exists() else None
 write_window(d,0,[0,1,2],0);r.publish(d)
 uri=e+'/a0/000000002.ts';before=r.serve(d,uri)[0]
 w.write_bytes(old);l.write_bytes(lb)
 if mb is None:mark.unlink(missing_ok=True)
 else:mark.write_bytes(mb)
 r.reap(d)
 write_window(d,0,[0,1,2],lambda i:int(i==2));r.publish(d)
 try:after=r.serve(d,uri)[0]
 except (FileNotFoundError,r.Expired):after=None
 print("coherent rollback of window+ledger+mark, old segments all remain; same URI changed:",after is not None and after!=before)

raise SystemExit(1 if after is not None and after!=before else 0)
