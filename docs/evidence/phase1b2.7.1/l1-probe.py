"""Run the real SystemdSlot against a harmless user-manager test unit."""
import collections, os, sys, time, traceback
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from gi.repository import Gio, GLib
from control_plane import systemd_slot as S

UNIT = "kliper-probe-l1.service"
FRAG = Path(os.environ["XDG_RUNTIME_DIR"]) / "systemd/user" / UNIT
FRAG.parent.mkdir(parents=True, exist_ok=True)
FRAG.write_text("[Unit]\nDescription=Kliper L-1 probe\n[Service]\nType=exec\nExecStart=/usr/bin/sleep 30\n")
bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
S.UNIT, S.FRAGMENT = UNIT, FRAG
S.CGROUP = f"/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service/app.slice/{UNIT}"

class Probe(S.SystemdSlot):
    def __init__(self):
        self.gio, self.glib, self.bus, self.observer, self.removed = Gio, GLib, bus, False, {}
        bus.signal_subscribe(S.BASE, S.BASE + ".Manager", "JobRemoved", S.MANAGER, None,
                             Gio.DBusSignalFlags.NONE, self._removed)
        self._manager("Subscribe", None)
    def _call(self, path, interface, method, params):
        reply = super()._call(path, interface, method, params)
        if method == "GetAll" and "User" in reply[0]:
            reply[0]["User"] = "kl-gw01"   # a user manager cannot switch users
        return reply

p = Probe()
p._manager("Reload", None); time.sleep(0.5)
failures, ok = collections.Counter(), collections.Counter()
try:
    for _ in range(int(sys.argv[2])):
        for verb in ("start", "stop"):
            try:
                p.settle(verb, p.submit(verb)); ok[verb] += 1
            except Exception as e:
                f = [x for x in traceback.extract_tb(e.__traceback__) if x.filename.endswith("systemd_slot.py")]
                failures[(verb, type(e).__name__, f[-1].line if f else str(e)[:80])] += 1
            time.sleep(0.15)
finally:
    p._manager("StopUnit", GLib.Variant("(ss)", (UNIT, "replace")))
    time.sleep(0.3); FRAG.unlink(); p._manager("Reload", None)
print("consistent:", dict(ok))
for k, n in failures.most_common(): print(n, k)
