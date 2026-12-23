from dvr.segmenter import SessionWriter,SPACE_CHECK_BYTES as I
from dvr.playlist import render_proxy,utc_text
from dvr.storage import Storage
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from f2_migration_model import classify_m,classify_g,abort_g
import hashlib
with TemporaryDirectory() as t:
 O=188*100000;Q=O+1;delta=I+188
 s=SessionWriter.__new__(SessionWriter)
 s.directory=Path(t);s.next_seq=0;s.anchor=(0,0);s.unchecked=0;s.tapping=False;s.feed_phase='off'
 s.catalog=NS(used_bytes=lambda:O)
 s.storage=NS(refusal=lambda value:Storage.refusal(NS(quota_bytes=Q,min_free_bytes=0,free_bytes=lambda:10**9),value))
 packet=b'\x47\x1f\xff\x10'+bytes(184)
 from dvr.mpegts import Program
 import dvr
 prog=Program()
 raw=(Path(dvr.__file__).parent/"tests/fixtures/dvr-2c1/original/wrap.ts").read_bytes()
 for j in range(0,len(raw),188):
  prog.observe(raw[j:j+188])
  if prog.ready:break
 assert len(prog.tables(False))==376
 s._open(prog,0,0,0,True)
 for _ in range((I-1)//188):s.packet(packet,prog,0)
 s.segment.handle.close()
 size=s.segment.partial.stat().st_size
 print('open with 2 table packets; prior to first quota check',O,Q,I,s.unchecked,size,'cap',Q-O+delta,'excess',size-(Q-O+delta))
 assert size>Q-O+delta and s.unchecked<I
for state in [('M2',2,0,0,0,False),('M3',2,0,0,0,False)]:
 print('abort interrupted after B removal',state,classify_m(state))
 assert classify_m(state)[0]=='UNKNOWN'
print('needs_ack vs approved share tuple',classify_g(('G2',2,2,0,1,0,False)))
print('backup history not represented',abort_g(('G1',2,2,0,1,0,False))==abort_g(('G0',0,0,0,1,0,False)))
for closed in [False,True]:
 def body(ids):
  rows=[dict(epoch=1,seq=i,utc_us=1700000000000123+i*2000000,duration=2) for i in ids]
  raw=render_proxy(rows,2,closed)
  if closed:raw=raw.replace('TYPE:EVENT','TYPE:VOD')
  return raw.replace('#EXTM3U\n','#EXTM3U\n# KLIPER-PLAYLIST v1 revision='+hashlib.sha256(raw.encode()).hexdigest()[:16]+'\n')
 a,b,c=map(body,([0],[0,2],[0,1,2]))
 assert a==body([0]) and b!=c and not b.startswith(a)
 print('closed',closed,'append-only',b.startswith(a),'immutable',b==c,'endlist',c.count('#EXT-X-ENDLIST'))
 for n,s in enumerate([a,b,c]):Path(f'{closed}-{n}.m3u8').write_text(s)
print('PDT',utc_text(1700000000000123),'loss_us=123')
for x,y in [(250,0),(200,50)]:print('U,Z',600+x,x+y+10)
import f2_migration_model as m
import itertools
t=m.explore_g()[1]
print('G0 in author exploration',sum(s[0]=='G0' for s,_,_ in t))
for i,j in itertools.product(range(3),repeat=2):
 s=('G0',i,j,0,1,0,False)
 seen=set()
 while s[0]!=None:
  assert s not in seen
  seen.add(s)
  s=m.step_g(s,m.classify_g(s)[1])
 assert m.classify_g(s)[0]=='LEGACY'
 print('extra G0',i,j,'converges',len(seen))
old=m.abort_g
def lost(s):
 a=old(s)
 if a is not None:return ('active',0,0,0,1,0,False)
m.abort_g=lost
print('control: discard all history',m.explore_g()[0])
