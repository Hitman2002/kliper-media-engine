import runpy,hashlib,subprocess
from pathlib import Path
t=runpy.run_path('control_plane/tests/test_lab0a_network.py')
lib=t['lab0a']
d=Path('docs/integration/clipper-lab0/network-package')
head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
listed={s[66:]:s[:64] for s in (d/'PACKAGE-SHA256SUMS').read_text().splitlines()}
files=subprocess.check_output(['git','ls-files',str(d),'lab/network/lab0a/*.py','control_plane/tests/test_lab0a_network.py'],text=True).splitlines()
print('unlisted', [p for p in files if p not in listed and '/evidence/' not in p])
assert all(sha(Path(p))==v for p,v in listed.items())
print(head,sha(d/'PACKAGE-SHA256SUMS'),sha(d/'rendered/SHA256SUMS'))
def report(name,issues,ok=False):
 print('MATCH' if (not issues)==ok else 'DIFFERENCE',name,issues)
def base():
 m=t['draft_manifest']()
 m['package'].update(git_commit=head,inventory_sha256=sha(d/'PACKAGE-SHA256SUMS'))
 return m
def check(m,stage='consent'):
 return lib.problems_manifest(m,stage=stage,now=t['NOW'])
report('draft',check(base(),'draft'),True)
sign=t['sign']
report('consent',check(sign(base())),True)
m=sign(base());del m['signed_off_by']['engine'];report('one signature',check(m))
m=sign(base());m['package']['approval_ref']='OTHER';report('changed approval',check(m))
for name,change in [
 ('phases',lambda m:m['window']['phases_minutes'].update(communication=20,monitoring=15)),
 ('probe',lambda m:m['clipper'].update(probe_sha256='5'*64)),
 ('clipper version bool',lambda m:m['clipper'].update(version=True)),
 ('clipper version object',lambda m:m['clipper'].update(version={'value':'1.2'})),
 ('commit short',lambda m:m['package'].update(git_commit=head[:8])),
 ('approval missing',lambda m:m['package'].pop('approval_ref')),
 ('rotation numeric',lambda m:m['rotation'].update(sec_inc_lab_1_done_before_network=1))]:
 m=base();change(m);report(name,check(sign(m)))
c=t['ClosureRecord']()
print(c.TIMES)
report('complete closure',c.problems(c.record()),True)
for name,change in [
 ('restore true',lambda r:r.update(disk_restored_from_copy=True)),
 ('restore unspecified',lambda r:r.pop('disk_restored_from_copy')),
 ('restore numeric',lambda r:r.update(disk_restored_from_copy=1)),
 ('missing 401',lambda r:r.pop('revocation')),
 ('401 at reload',lambda r:r['revocation'].update(requested_at_utc='2026-12-30T10:50:30Z')),
 ('401 after token destruction',lambda r:r['revocation'].update(requested_at_utc='2026-12-30T10:52:30Z'))]:
 r=c.record();change(r);report(name,c.problems(r))
g=t['GuestOps']();g.setUp()
try:
 initial=g.snapshot()
 for cmd,point in [('apply',2),('apply',None),('identity-add',1),('identity-add',None),('rollback',2),('rollback',None),('rollback',None)]:
  old=g.baseline_bytes()
  v=g.ops(cmd,interrupt=point)
  print(cmd,point,v.returncode,v.points)
  assert v.returncode==(75 if point else 0),v.stderr
  assert all(g.baseline_bytes()[k]==b for k,b in old.items())
 for k in ['ruleset','tokens','units','active']:assert g.snapshot()[k]==initial[k],k
 print('MATCH chained interruptions + double rollback')
finally:g.doCleanups()
g=t['GuestOps']();g.setUp()
try:
 f=g.root/'fake/ruleset'
 f.write_text(g.BASE_RULES+'table inet kliper_lab0a {\n\tchain x {}\n}\n')
 before=f.read_bytes()
 for cmd in ['apply','rollback','rollback']:
  v=g.ops(cmd)
  print('foreign state',cmd,v.returncode,'unchanged',before==f.read_bytes(),v.stdout.strip()[-180:])
finally:g.doCleanups()
import tempfile,json,sys
with tempfile.TemporaryDirectory() as tmp:
 def cli(label,kind,records,*args):
  paths=[]
  for i,obj in enumerate(records):
   p=Path(tmp)/str(i)
   p.write_text(obj if isinstance(obj,str) else json.dumps(obj))
   paths.append(str(p))
  v=subprocess.run([sys.executable,'-I','lab/network/lab0a/lab0a.py','check',kind,*paths,'--now',t['NOW'],*args],text=True,capture_output=True)
  print(label,kind,v.returncode,v.stdout.strip(),v.stderr.strip()[:100])
 m=base();m['clipper']['version']=True
 for phase in ['draft','consent','record']:
  if phase=='consent':sign(m)
  if phase=='record':
   m['rotation']['network_enabled_at_utc']='2026-12-30T10:05:00Z'
   m['record']={'closed_at_utc':'2026-12-30T10:58:00Z'}
  cli('bool version '+phase,'manifest',[m],'--stage',phase)
 r=c.record();r['revocation']['requested_at_utc']='2026-12-30T10:52:30Z'
 cli('after destruction','closure',[r])
 a=t['TokensAndAdapter']().adapter()
 for label in ['same','different']:
  m=base();m['clipper']['client_config_sha256']=hashlib.sha256(json.dumps(a).encode()).hexdigest() if label=='same' else '7'*64
  cli(label,'manifest',[sign(m)],'--stage','consent')
  cli(label,'identity',[m,a,t['UID']])
g=t['GuestOps']();g.setUp()
try:
 for ref in ['APPROVAL-1','APPROVAL-2']:
  v=g.ops('apply',LAB0A_APPROVAL_REF=ref)
  print('same attempt',ref,'exit',v.returncode)
 journal=g.root/'var/lib/kliper-lab0a/attempts/attempt-0001/journal'
 print('approval references in journal',journal.read_text().count('APPROVAL-'))
finally:g.doCleanups()
