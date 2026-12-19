import test_systemd as ts, unittest,time
from dataclasses import replace
class Cases(ts.SlotTests):
 def test_bound_pending(self):
  self.activating()
  self.system.obs=replace(self.live,pending=1)
  self.worker.poll()
  print('before',self.status(),self.system.calls)
  f=self.broker.records.read("fence")
  self.broker.records.write("fence", f|dict(until=time.monotonic()-1))
  for i in range(3): self.worker.poll()
  print('expired',self.status(),self.system.calls)
  self.system.obs=self.live
  self.worker.poll()
  print('finished',self.status(),self.system.calls)
 def test_missing_job(self):
  self.activating()
  f=self.broker.records.read("fence")
  self.broker.records.write("fence", {k:v for k,v in f.items() if k not in ('start_job','invocation')})
  self.system.obs=replace(self.system.obs,pending=99)
  self.worker.poll()
  print('job99',self.status(),self.system.calls)
  self.system.obs=self.live
  self.worker.poll()
  print('finished99',self.status(),self.system.calls)
unittest.main(defaultTest=['Cases.test_bound_pending','Cases.test_missing_job'])
