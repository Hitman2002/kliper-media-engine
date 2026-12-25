from pathlib import Path
from unittest.mock import patch
from tempfile import TemporaryDirectory
from proxy import renditions as r
from proxy.test_renditions_live import write_window,view
import os,sys,subprocess,time,hashlib
if len(sys.argv)>1:
 with patch.object(r,'_retire',side_effect=lambda *a:os._exit(92)):r.withdraw(sys.argv[1])
 sys.exit(1)
def get(d,u):
 try:return hashlib.sha256(r.serve(d,u)[0]).hexdigest()[:12]
 except (FileNotFoundError,r.Expired) as x:return type(x).__name__
for mode in ['withdraw','crash','control','delayed','withdraw','crash']:
 with TemporaryDirectory() as t:
  d=Path(t);write_window(d,0,[0,1],0);assert r.publish(d)==2
  e=view(d)[0];u=e+'/a0/000000000.ts';print(mode,'before',get(d,u))
  if mode=='withdraw':
   real=r._retire
   def pause(*args):
    print('during withdrawal','root',get(d,'master.m3u8'),'old',get(d,u));real(*args)
   with patch.object(r,'_retire',pause):r.withdraw(d)
  elif mode=='crash':
   assert subprocess.run([sys.executable,__file__,t]).returncode==92
   print('child killed before retire','root',get(d,'master.m3u8'),'old',get(d,u),'intent',(d/r.WITHDRAWING).exists())
   r.reap(d)
  else:
   write_window(d,0,[0,1],1);swap=r._swap;clock=[time.time_ns()]
   def delayed(root,epoch):
    if mode=='delayed':clock[0]+=31*10**9
    print('immediately before swap',get(d,u));swap(root,epoch)
   with patch.object(r.time,'time_ns',side_effect=lambda:clock[0]),patch.object(r,'_swap',delayed):
    assert r.publish(d,grace=30)==2
  print(mode,'immediately after',get(d,u))
