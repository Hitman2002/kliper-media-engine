from pathlib import Path
import json,sys,tempfile,subprocess,hashlib
ds=json.loads(Path('../outputs/evidence/map.json').read_text())
assert not any(e['depth']==0 and e['present'] for e in ds)
start=4096*512;end=41940992*512
with tempfile.TemporaryFile(dir='.') as f,open(sys.argv[1],'rb') as b:
 f.truncate(end-start)
 for e in ds:
  if not e['data']:continue
  assert e['depth']==1 and not e['compressed']
  i=max(start,e['start']);j=min(end,e['start']+e['length'])
  if i>=j:continue
  b.seek(e['offset']+i-e['start']);f.seek(i-start)
  while i<j:
   x=b.read(min(j-i,2**20));assert x;f.write(x);i+=len(x)
 f.flush()
 def read(cmd):return subprocess.check_output(['debugfs','-R',cmd,'/proc/self/fd/'+str(f.fileno())],pass_fds=(f.fileno(),),stderr=subprocess.DEVNULL)
 print(read('cat /usr/lib/os-release').decode().splitlines()[0])
 status=read('cat /var/lib/dpkg/status');assert status==Path('testapt/guest-dpkg-status').read_bytes()
 print('dpkg/status equality',hashlib.sha256(status).hexdigest(),status.count(b'Status: install ok installed'))
 for path in ['/etc/postgresql-common','/etc/postgresql','/var/lib/postgresql','/usr/bin/chvt','/usr/bin/flock','/usr/sbin/runuser','/usr/bin/openssl','/usr/bin/gpgv','/usr/bin/systemd-sysusers','/usr/bin/unshare','/usr/bin/findmnt','/usr/bin/mount','/usr/bin/sha256sum','/usr/bin/diff','/usr/bin/cmp','/usr/share/keyrings/ubuntu-archive-keyring.gpg','/usr/bin/ls','/usr/bin/grep','/etc/polkit-1/rules.d','/usr/bin/lsblk','/usr/bin/awk','/usr/bin/realpath','/usr/bin/getent','/usr/bin/mountpoint','/usr/bin/python3','/usr/sbin/ip','/usr/sbin/sysctl','/usr/bin/ss','/usr/bin/pgrep','/usr/bin/hostname','/usr/bin/tar','/usr/bin/sort','/usr/bin/cut','/usr/bin/install','/usr/bin/kmod','/usr/bin/bash']:
  print(path,bool(read('stat '+path)))
 print('groups',[g.split(':')[0] for g in read('cat /etc/group').decode().splitlines() if g.split(':')[0] in ('video','audio','render')])
 for fn in ['/usr/bin/systemd-sysusers','/usr/lib/x86_64-linux-gnu/systemd/libsystemd-shared-255.so']:
  data=read('cat '+fn);assert data[:4]==b'\x7fELF';out=Path('guestbin')/Path(fn).name;out.write_bytes(data);out.chmod(0o500);print(fn,hashlib.sha256(data).hexdigest())
