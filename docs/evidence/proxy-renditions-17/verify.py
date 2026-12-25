# PROXY-RENDITION-17: inspect() reports a withdrawn view instead of raising (the new code withdraws what is not whole).
import os,json,hashlib,errno,sys,subprocess,time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from proxy import renditions as r
from proxy.test_renditions_live import write_window,view
def get(d,p):
 try:return hashlib.sha256(r.serve(d,p)[0]).hexdigest()[:16]
 except (r.Expired,FileNotFoundError) as x:return type(x).__name__
def inspect(d):
 try:m=r.serve(d,'master.m3u8')[0].decode()
 except (r.Expired,FileNotFoundError):return 'withdrawn: the master is not served (a view that is not whole is not offered)'
 e=m.splitlines()[-1].split('/')[0];out={}
 for tr in ('v','a0','a1'):
  names=[e+'/'+p for p in r.serve(d,e+'/'+tr+'.m3u8')[0].decode().splitlines() if p.endswith('.ts')]
  out[tr]=[get(d,p) for p in names]
 return e,out
for mode in ('intact','missing','lower','empty','intact'):
 with TemporaryDirectory() as t:
  d=Path(t);write_window(d,0,[0,1],0);assert r.publish(d)==2;e=view(d)[0];w=d/e/r.WINDOW
  old=w.read_bytes();l=d/e/json.loads(old)['ledger']['file'];lb=l.read_bytes()
  write_window(d,1,[1,2],0);assert r.publish(d)==2;u=e+'/a0/000000002.ts';a=get(d,u)
  w.write_bytes(old);l.write_bytes(lb)
  if mode=='missing':(d/r.STATE).unlink()
  if mode=='lower':(d/r.STATE).write_text(json.dumps({e:1}))
  if mode=='empty':(d/r.STATE).write_text('{}')
  r.reap(d);print(mode,'after restore & reap, freshly read master',inspect(d))
  write_window(d,1,[1,2],lambda i:int(i==2));assert r.publish(d)==2
  print(mode,'same epoch',view(d)[0]==e,'previous URI',u,a,'now',get(d,u))
for mode in ('control','read-EIO','slow swap','read-EIO'):
 with TemporaryDirectory() as t:
  d=Path(t);write_window(d,0,[0,1],0);assert r.publish(d)==2;e=view(d)[0];uri=e+'/a0/000000000.ts'
  first=get(d,uri);write_window(d,0,[0,1],1);real=r._swap
  clock=[time.time_ns()]  # ONE simulated clock for the whole run (a constant clock cannot tell +0 from +31 s)
  def wait(root,epoch):
   clock[0]+=31_000_000_000  # the pointer moves 31 s after the announcement
   real(root,epoch)
  if mode=='slow swap':
   with patch.object(r.time,'time_ns',side_effect=lambda:clock[0]),patch.object(r,'_swap',wait):
    assert r.publish(d,grace=30)==2
    kept=[get(d,uri)==first]
    for step in (29,2):  # +0 (above), +29 s, +31 s from the move
     clock[0]+=step*10**9;r.reap(d,grace=30);kept.append(get(d,uri)==first)
   print('slow swap retained at +0, +29 s, +31 s:',kept,'(expected [True, True, False])')
  else:
   assert r.publish(d)==2
   old=Path.read_text;calls=[]
   def fault(p,*args,**kw):
    if p==d/e/r.RETIRED and mode=='read-EIO':
     calls.append(p.name);raise OSError(errno.EIO,'read marker')
    return old(p,*args,**kw)
   with patch.object(Path,'read_text',fault):
    try:res=r.reap(d,grace=30)
    except r.RecoveryError as x:res='RecoveryError (reported, nothing removed)'
    print(mode,'reap result',res,'faults',calls)
  print(mode,'old uri',first,'after',get(d,uri),'exists',(d/e).is_dir())
