import time
from test_systemd import SampleTests,Bus
from control_plane.slot_authority import in_time
from control_plane.process_backend import Unavailable
for desc,b in [('stable',Bus()),('last stable',Bus(MainPID=[321,0]*4+[321])),('changing',Bus(MainPID=[321,0]*5)),('last mismatch',Bus(MainPID=[321,0]*4+[999]))]:
 t=SampleTests(); t.setUp()
 try:
  s=t.adapter(b)
  r=s._read_unit
  def slow(p):
   time.sleep(.007)
   return r(p)
  s._read_unit=slow
  start=time.monotonic()
  try: s.inspect(); result='sample OK'
  except Exception as e: result=type(e).__name__
  try: in_time(start); budget='within'
  except Unavailable: budget='late'
  print(desc,result,b.reads,round((time.monotonic()-start)*1000,2),budget)
 finally:t.doCleanups()
