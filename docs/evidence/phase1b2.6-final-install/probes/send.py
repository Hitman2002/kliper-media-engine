"""Type a host file into the guest console as gzip+base64 and verify its digest."""
import base64, gzip, hashlib, subprocess, sys
from pathlib import Path

S = Path(__file__).resolve().parent
for name in sys.argv[1:]:
    data = (S / "finalchk" / name).read_bytes()
    text = base64.b64encode(gzip.compress(data, 9, mtime=0)).decode()
    def run(command):
        subprocess.run([sys.executable, str(S / "guest.py"), "run", command, "120"], check=True, stdout=subprocess.DEVNULL)
    run("install -d -m700 /root/checks && : > /root/checks/b64")
    for i in range(0, len(text), 500):
        run(f"printf %s '{text[i:i + 500]}' >> /root/checks/b64")
    digest = hashlib.sha256(data).hexdigest()
    run(f"base64 -d /root/checks/b64 | gunzip > /root/checks/{name} && echo '{digest}  /root/checks/{name}' | sha256sum -c -")
    print("sent", name, digest)
