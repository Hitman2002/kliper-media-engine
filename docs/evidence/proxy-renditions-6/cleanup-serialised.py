from pathlib import Path as P
from proxy import renditions as r
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import tempfile,shutil,threading,time
src=P('media/match/0')
with tempfile.TemporaryDirectory() as t,ThreadPoolExecutor(2) as ex:
 d=P(t)
 for x in [src/'index.m3u8',*src.glob('*.ts')]:shutil.copy(x,d)
 r.publish(d);old=(d/'.view').resolve()
 paused=threading.Event();resume=threading.Event();real=r._current
 cleaner=[]
 def snapshot(root):
  x=real(root)
  if threading.current_thread().ident in cleaner:
   paused.set();assert resume.wait(10)
  return x
 def clean():
  cleaner.append(threading.current_thread().ident);r.reap(d,grace=0)
 with patch.object(r,'_current',snapshot):
  pending=ex.submit(clean)
  assert paused.wait(5)
  pub=ex.submit(r.publish,d,names=['A','B'])
  time.sleep(1);print('publish waits for the cleaner:',not pub.done())
  resume.set();pending.result();print('publish result',pub.result())
 new=(d/'.view').resolve()
 print('old (retired, grace 30 not elapsed) kept:',old.exists(),'new exists:',new.exists(),'master:',(d/'master.m3u8').exists(),'view resolves:',(d/'.view').resolve().is_dir())
