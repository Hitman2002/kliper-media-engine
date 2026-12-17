"""Read-only and self-cleaning steps of the Start path. Submits no job and writes no marker."""
import os, sys
from pathlib import Path
role = sys.argv[1]
try:
    if role in ("broker", "authority"):
        from control_plane.systemd_slot import SystemdSlot
        from control_plane.manifest import Records
        o = SystemdSlot(observer=role == "authority").inspect()
        print("inspect ok: vacant", o.vacant())
        directory = Path("/var/lib/kl-" + role)
        records = Records(directory)
        records.write("diagprobe", {"probe": 1})
        assert records.read("diagprobe") == {"probe": 1}
        (directory / "diagprobe").unlink(missing_ok=True)
        print("records ok:", sorted(os.listdir(directory)))
    else:
        import json
        from control_plane.systemd_backend import INPUT, TEMPLATE, publish
        publish(json.loads(TEMPLATE.read_text()) | {"channel_id": "probe"})
        info = (INPUT / "channel.json").stat()
        print("publish ok:", oct(info.st_mode), info.st_uid, info.st_gid)
        (INPUT / "channel.json").unlink()
except Exception as error:
    print("FAILED", type(error).__name__, error)
