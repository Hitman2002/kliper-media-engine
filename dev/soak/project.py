"""One random Docker project. Never select mutation targets by name or prefix."""
import base64
import hashlib
import json
import os
import re
import secrets
from pathlib import Path

from media import channels, require
from resources import CAP, FF, LIMITS, MARGIN, MTX, docker

LABEL = "io.kliper.soak.owner"
PROJECT = "com.docker.compose.project"


def save(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2))
    temp.replace(path)


def verify(row, project, owner, role, ident):
    labels = row["Labels"] if role == "net" else row["Config"]["Labels"]
    name = project + "-" + role
    require(row["Id"] == ident and row["Name"].lstrip("/") == name and
            labels.get(LABEL) == owner and labels.get(PROJECT) == project,
            "ownership mismatch: " + name)


def setup(root, observer=None):
    users = []
    for i, name in enumerate(channels()):
        folder = root/name
        folder.mkdir()
        (folder/"out").mkdir()
        key = secrets.token_hex(24)
        (folder/"key").write_text(key)
        digest = base64.b64encode(hashlib.sha256(key.encode()).digest()).decode()
        users.append(dict(user=name, **{"pass": "sha256:"+digest},
                          permissions=[dict(action="publish", path=name)]))
        save(folder/"config.json", dict(
            channel_id=name, enabled=True, mode="listener", bind_host="0.0.0.0",
            bind_port=11020+i, stream_id_policy="disabled", latency_ms=120,
            encryption=False, allowed_cidrs=["0.0.0.0/0"], allow_public_cidr=True,
            reconnect_policy=dict(initial_ms=200, max_ms=1000), configuration_revision=1,
            test_output_path="/output/record.ts", health_path="/output/health.json",
            max_output_bytes=CAP, min_free_bytes=MARGIN, output_queue_bytes=4194304,
            file_sink_enabled=True, file_sink_required=True,
            media_sink=dict(enabled=True, required=True, host="media", port=8890,
                            path=name, user=name, password_file="/key", queue_bytes=4194304)))
    users.append(dict(user="any", permissions=[dict(action="read")]))
    if observer:
        digest = base64.b64encode(hashlib.sha256(observer.encode()).digest()).decode()
        users.insert(0, dict(user="observer", **{"pass": "sha256:"+digest},
                             permissions=[dict(action="metrics"), dict(action="pprof")]))
    save(root/"media.yml", dict(logLevel="warn", authInternalUsers=users,
                                api=False, metrics=bool(observer), pprof=bool(observer),
                                playback=False, rtsp=False,
                                rtmp=False, webrtc=False, moq=False, srt=True, hls=True,
                                hlsVariant="mpegts", hlsAlwaysRemux=True, hlsSegmentCount=10,
                                paths={n: dict(source="publisher") for n in channels()}))


class Project:
    def __init__(self, root):
        self.root = root
        self.project = root.name
        require(re.fullmatch("kliper-soak-[a-f0-9]{16}", self.project), "bad project")
        self.owner = str(Path(__file__).resolve().parent) + ":" + self.project
        self.manifest = root/"ids.json"
        self.ids = json.loads(self.manifest.read_text()) if self.manifest.exists() else {}
        self.labels = ["--label", LABEL+"="+self.owner, "--label", PROJECT+"="+self.project]

    def register(self, role, ident):
        require(re.fullmatch("[0-9a-f]{64}", ident), "invalid Docker ID")
        self.ids[role] = ident
        save(self.manifest, self.ids)

    def network(self):
        require(not self.ids, "project already in use")
        self.register("net", docker("network", "create", "--internal", *self.labels,
                                    self.project+"-net"))

    def create(self, role, image, args, mounts, entry=None):
        size = str(LIMITS[role.split("-")[0]]) + "m"
        opts = ["--pull=never", "--name", self.project+"-"+role,
                "--network", self.ids["net"], "--network-alias", role,
                "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop=ALL",
                "--read-only", "--security-opt=no-new-privileges",
                "--pids-limit=128", "--memory", size, "--memory-swap", size,
                "--restart=no", "--log-driver=local", "--log-opt=max-size=2m",
                "--log-opt=max-file=2", *self.labels]
        if role.startswith("gw-"):
            opts += ["--health-cmd",
                     "/usr/local/bin/kliper-gateway --check-health /output/health.json",
                     "--health-interval=5s", "--health-timeout=3s", "--health-retries=3"]
        for mount in mounts:
            opts += ["-v", mount]
        if entry:
            opts += ["--entrypoint", entry]
        self.register(role, docker("create", *opts, image, *args))

    def prepare(self, gateway, sources, extended=False):
        self.observer = secrets.token_hex(24) if extended else None
        setup(self.root, self.observer)
        self.network()
        self.create("media", MTX, ["/mediamtx.yml"], [f"{self.root}/media.yml:/mediamtx.yml:ro"])
        for i, n in enumerate(channels()):
            p = self.root/n
            self.create("gw-"+n, gateway, ["--config", "/config.json"],
                        [f"{p}/config.json:/config.json:ro", f"{p}/key:/key:ro", f"{p}/out:/output"])
            self.create("tx-"+n, FF, [
                "-nostdin", "-v", "error", "-re", "-stream_loop", "-1", "-i", "/source.ts",
                "-map", "0:v", "-map", "0:a", "-c", "copy", "-muxrate", "9000000",
                "-f", "mpegts", f"srt://gw-{n}:{11020+i}?mode=caller&latency=120000&pkt_size=1316"
            ], [f"{sources}/{n}.ts:/source.ts:ro"], "ffmpeg")

    def inspect(self, roles):
        if not roles:
            return {}
        rows = json.loads(docker("inspect", *(self.ids[r] for r in roles)))
        require(len(rows) == len(roles), "missing container")
        for role, row in zip(roles, rows):
            verify(row, self.project, self.owner, role, self.ids[role])
        return dict(zip(roles, rows))

    def containers(self):
        return [r for r in self.ids if r != "net"]

    def start(self, roles):
        self.inspect(roles)
        docker("start", *(self.ids[r] for r in roles), timeout=60)

    def stop(self, prefix):
        roles = [r for r in self.containers() if r.startswith(prefix)]
        items = self.inspect(roles)
        active = [v["Id"] for v in items.values() if v["State"]["Running"]]
        if active:
            docker("stop", "-t", "10", *active, timeout=60)

    def cleanup(self):
        if not self.ids:
            self.verify_empty()
            return
        # A second cleanup skips only IDs independently confirmed absent.
        found = set(docker("ps", "-aq", "--no-trunc").split())
        roles = [r for r in self.containers() if self.ids[r] in found]
        self.inspect(roles)
        for role in set(self.containers())-set(roles):
            del self.ids[role]
        for prefix in ("tx-", "gw-", "media"):
            self.stop(prefix)
        for role, row in self.inspect(roles).items():
            require(not row["State"]["Running"], "stop failed")
            docker("rm", row["Id"])
            del self.ids[role]
        net = self.ids.get("net")
        if net and net in docker("network", "ls", "-q", "--no-trunc").split():
            row = json.loads(docker("network", "inspect", net))[0]
            verify(row, self.project, self.owner, "net", net)
            require(not row.get("Containers"), "foreign network attachment")
            docker("network", "rm", net)
        self.verify_empty()
        self.ids.clear()
        save(self.root/"cleanup.json", {"complete": True})
        for n in channels():
            (self.root/n/"key").unlink(missing_ok=True)

    def verify_empty(self):
        for listing in (("ps", "-aq"), ("network", "ls", "-q")):
            require(not docker(*listing, "--filter", "label="+LABEL+"="+self.owner),
                    "residual owned resource outside manifest")
