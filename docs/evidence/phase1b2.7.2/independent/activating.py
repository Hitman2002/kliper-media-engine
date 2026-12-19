import test_systemd as ts
import unittest
from dataclasses import replace
from unittest.mock import patch
class Cases(ts.SlotTests):
 def test_activating_without_pid(self):
  self.op('start')
  def settle(verb,job):
   self.live=self.system.obs
   self.system.obs=replace(self.live,pending=job,pid=0,empty=False,bound=False)
   print("during",self.system.obs)
   return self.system.obs
  with patch.object(self.system,'settle',side_effect=settle):
   self.worker.poll()
  print("first", self.status(),self.system.calls)
  self.system.obs=self.live
  self.worker.poll()
  print("stable",self.status(),self.system.calls)
  self.assertFalse(self.status()['quarantined'])
unittest.main(defaultTest='Cases.test_activating_without_pid')
