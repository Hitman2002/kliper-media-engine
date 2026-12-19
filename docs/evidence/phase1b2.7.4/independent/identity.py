import test_systemd as ts, unittest
from dataclasses import replace
from uuid import uuid4
class Check(ts.SlotTests):
 def test_identity(self):
  for case in ['same','disagree','replacement','wrongboot','empty','noPID','artifact']:
   with self.subTest(case=case):
    self.fresh()
    self.lose_job_identity({})
    original=self.live
    other=replace(original,invocation=str(uuid4()),pid=678)
    authority=ts.Manager()
    self.authority.system=authority
    if case in ['replacement','disagree']: self.system.obs=other
    authority.obs=original if case=='disagree' else self.system.obs
    if case=='wrongboot': authority.obs=replace(original,boot=str(uuid4()))
    if case=='empty': authority.obs=replace(original,empty=True)
    if case=='noPID': authority.obs=replace(original,pid=0)
    if case=='artifact': authority.artifact=lambda:'b'*64
    self.worker.poll()
    s=self.status()
    print(case,original.invocation,self.system.obs.invocation,authority.obs.invocation,s['observed_state'],s['quarantined'],s['runtime_generation'],self.system.calls,len(list((self.root/'a').iterdir())),flush=True)
    self.assertEqual(self.system.calls,['start'])
    self.assertEqual(s['runtime_generation'],1)
    self.assertEqual(s['observed_state']=='listening',case=='same')
unittest.main(defaultTest='Check.test_identity')
