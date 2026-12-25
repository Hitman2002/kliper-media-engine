from pathlib import Path
from tempfile import TemporaryDirectory
from proxy import renditions as r
from proxy.test_renditions_live import write_window,view
for suffix in ['','#EXTINF:2.000,\n','#EXT-X-MEDIA-SEQUENCE:1\n','#EXT-X-DISCONTINUITY\n','#EXT-X-ENDLIST\n#EXT-X-ENDLIST\n']:
 with TemporaryDirectory() as t:
  d=Path(t);write_window(d,0,[0,1],0);assert r.publish(d)==2;e=view(d)[0];w=d/e/r.WINDOW;b=w.read_bytes()
  write_window(d,1,[1,2],0);idx=d/'index.m3u8';idx.write_text(idx.read_text()+suffix)
  try:rc=r.publish(d)
  except Exception as err:rc=repr(err)
  def health():
   try:return view(d)[1]['v'][0]
   except Exception as err:return repr(err)
  print('suffix',repr(suffix),'publish',rc,'previous record retained',b==w.read_bytes(),'serve',health())
  r.reap(d);print('after reap',health())
