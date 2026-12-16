"""Fixed Gio system bus adapter. Importing this module never contacts systemd."""

from hashlib import sha256
import json
from pathlib import Path
import stat
import time
from uuid import UUID

from .runtime_integrity import verify_runtime
from .slot_authority import Observation, UNIT, require
from .process_backend import BackendError

BASE = "org.freedesktop.systemd1"
MANAGER = "/org/freedesktop/systemd1"
CGROUP = "/system.slice/" + UNIT
ROOT = Path("/opt/kliper-lab/alpine")
BINARY = ROOT / "usr/local/bin/kliper-gateway"
FRAGMENT = Path("/etc/systemd/system") / UNIT
APPROVAL = Path("/etc/kliper-lab/verified-artifact")


def trusted(path):
    """Require immutable-to-service regular files on administrator-controlled paths."""
    for part in (path, *path.parents):
        st = part.lstat()
        require(
            st.st_uid == 0 and not st.st_mode & 0o022 and not stat.S_ISLNK(st.st_mode)
        )
    require(path.is_file())
    return path.read_bytes()


def verify_artifact():
    """Recheck reviewed unit, executable and read-only mount before issuing Start."""
    import os

    approval = json.loads(trusted(APPROVAL))
    require(
        approval["slot"] == 1
        and approval["approved"] is True
        and approval["unit_sha256"] == sha256(trusted(FRAGMENT)).hexdigest()
        and approval["elf_sha256"] == sha256(trusted(BINARY)).hexdigest()
        and ROOT.is_mount()
        and os.statvfs(ROOT).f_flag & os.ST_RDONLY
    )
    verify_runtime(ROOT, approval, trusted)
    return approval["elf_sha256"]


def listener_bound():
    """Authority runs in the slot network namespace and reads the kernel UDP table."""
    with open("/proc/net/udp") as entries:
        next(entries)
        rows = [line.split() for line in entries if line.split()[1].endswith(":2EF4")]
    if not rows:
        return False
    require(len(rows) == 1 and rows[0][1] == "0100007F:2EF4" and rows[0][7] == "24201")
    return True


class SystemdSlot:
    """Use only the system manager and exactly one fixed service. No process signals."""

    def __init__(self, observer=False):
        from gi.repository import Gio, GLib

        self.gio, self.glib = Gio, GLib
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        self.observer = observer
        self.removed = {}
        if not observer:
            self.bus.signal_subscribe(
                BASE,
                BASE + ".Manager",
                "JobRemoved",
                MANAGER,
                None,
                Gio.DBusSignalFlags.NONE,
                self._removed,
            )
            self._manager("Subscribe", None)

    def _removed(self, bus, sender, path, interface, signal, args):
        job, _, unit, result = args.unpack()
        if unit == UNIT:
            self.removed[job] = result
            if len(self.removed) > 32:
                self.removed.pop(next(iter(self.removed)))

    def _call(self, path, interface, method, params):
        return self.bus.call_sync(
            BASE,
            path,
            interface,
            method,
            params,
            None,
            self.gio.DBusCallFlags.NO_AUTO_START,
            400,
            None,
        ).unpack()

    def _manager(self, method, params):
        return self._call(MANAGER, BASE + ".Manager", method, params)

    def artifact(self):
        """Verify the independently signed-off immutable lab installation."""
        return verify_artifact()

    def submit(self, verb):
        """Nonblocking dispatch leaves Stop able to replace an outstanding Start."""
        require(not self.observer)
        method, mode = {
            "start": ("StartUnit", "fail"),
            "stop": ("StopUnit", "replace"),
        }[verb]
        (path,) = self._manager(method, self.glib.Variant("(ss)", (UNIT, mode)))
        return int(path.rsplit("/", 1)[1])

    def inspect(self):
        """Cross-check unit identity, pending jobs, cgroup and main PID, never PID alone."""
        ctx = self.glib.MainContext.default()
        while ctx.pending():
            ctx.iteration(False)
        (path,) = self._manager("LoadUnit", self.glib.Variant("(s)", (UNIT,)))

        def props(interface):
            return self._call(
                path,
                "org.freedesktop.DBus.Properties",
                "GetAll",
                self.glib.Variant("(s)", (BASE + "." + interface,)),
            )[0]

        u = props("Unit")
        s = props("Service")
        require(
            u["Id"] == UNIT
            and u["LoadState"] == "loaded"
            and not u["NeedDaemonReload"]
            and u["FragmentPath"] == str(FRAGMENT)
            and not u["DropInPaths"]
            and s["User"] == "kl-gw01"
            and s["ControlGroup"] in ("", CGROUP)
        )
        jobs = [j[0] for j in self._manager("ListJobs", None)[0] if j[1] == UNIT]
        require(jobs == ([u["Job"][0]] if u["Job"][0] else []))
        group = Path("/sys/fs/cgroup" + CGROUP)
        try:
            flags = dict(
                line.split()
                for line in (group / "cgroup.events").read_text().splitlines()
            )
            empty = flags["populated"] == "0"
        except FileNotFoundError:
            require(not group.exists() and (group.parent / "cgroup.events").is_file())
            empty = True
        pid = s["MainPID"]
        if pid:
            require(str(pid) in (group / "cgroup.procs").read_text().splitlines())
        active = u["ActiveState"] in ("active", "activating")
        require(active or u["ActiveState"] in ("failed", "inactive", "deactivating"))
        if not active and u["ActiveState"] == "deactivating" and not jobs:
            raise BackendError("unstable unit")
        invocation = UUID(bytes=bytes(u["InvocationID"])) if u["InvocationID"] else None
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        return Observation(
            boot,
            str(invocation) if invocation and invocation.int else None,
            active,
            empty,
            u["Job"][0],
            pid,
            s["ExecMainStatus"] if not active else None,
            self.observer and listener_bound(),
        )

    def settle(self, verb, job):
        """Observe JobRemoved when available, with a short window for a queued Stop."""
        deadline = time.monotonic() + 0.25
        while time.monotonic() < deadline:
            state = self.inspect()
            if job in self.removed:
                require(self.removed[job] == "done")
                return self.inspect()
            if verb == "start" and state.active and state.pid and state.invocation:
                return state
            time.sleep(0.01)
        return self.inspect()
