#!/usr/bin/env python3
"""Create only local kliper-engine-dev fixtures; never print generated secrets."""
import hashlib
import base64
import json
import os
from pathlib import Path
import secrets

import output_budget


ROOT = Path("/tmp/kliper-engine-dev")
if (not ROOT.is_absolute() or ROOT.is_symlink() or ROOT.resolve() != ROOT or
        str(ROOT).startswith("/srv/")):
    raise SystemExit("unsafe local development root")
for directory in (ROOT, ROOT / "config", ROOT / "secrets", ROOT / "output"):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink():
        raise SystemExit("symlink development path rejected")
    directory.chmod(0o700)


def password(name: str) -> str:
    path = ROOT / "secrets" / name
    if path.is_symlink():
        raise SystemExit("symlink secret path rejected")
    if not path.exists():
        value = secrets.token_hex(24)
        path.write_text(value, encoding="ascii")
        path.chmod(0o600)
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise SystemExit("unsafe local secret file")
    value = path.read_text(encoding="ascii").strip()
    if len(value) != 48 or not value.isalnum():
        raise SystemExit("invalid local secret file")
    return value


FILE_MAX = int(os.environ.get("KLIPER_DEV_FILE_MAX_BYTES", 8 << 30))
FILE_BUDGET = int(os.environ.get("KLIPER_DEV_FILE_BUDGET_BYTES", 20 << 30))
FREE_RESERVE = 2 << 30
output_budget.check([ROOT / "output" / "pilot.ts"], FILE_MAX, FILE_BUDGET, FREE_RESERVE)

publish = password("publish_password")
read = password("read_password")
hashed = lambda value: "sha256:" + base64.b64encode(hashlib.sha256(value.encode("ascii")).digest()).decode("ascii")
media_config = f"""logLevel: info
logDestinations: [stdout]
authMethod: internal
authInternalUsers:
  - user: gateway_publish
    pass: {hashed(publish)}
    ips: []
    permissions:
      - action: publish
        path: pilot
  - user: preview_read
    pass: {hashed(read)}
    ips: []
    permissions:
      - action: read
        path: pilot
api: no
metrics: no
playback: no
rtsp: no
rtmp: no
webrtc: no
hls: yes
hlsAddress: :8888
hlsVariant: mpegts
hlsAlwaysRemux: yes
srt: yes
srtAddress: :8890
moq: no
pathDefaults:
  record: no
paths:
  pilot:
    source: publisher
"""
media_path = ROOT / "config" / "mediamtx.yml"
if media_path.is_symlink():
    raise SystemExit("symlink media config rejected")
media_path.write_text(media_config, encoding="utf-8")
media_path.chmod(0o600)

gateway_config = {
    "channel_id": "local-pilot", "enabled": True, "mode": "listener",
    "bind_host": "0.0.0.0", "bind_port": 11020,
    "remote_host": None, "remote_port": None,
    "stream_id_policy": "disabled", "expected_stream_id": None,
    "outgoing_stream_id": None, "latency_ms": 120,
    "encryption": False, "passphrase_file": None,
    "allowed_cidrs": ["0.0.0.0/0"], "allow_public_cidr": True,
    "reconnect_policy": {"initial_ms": 200, "max_ms": 1000},
    "configuration_revision": 1,
    "test_output_path": "/output/pilot.ts",
    "max_output_bytes": FILE_MAX,
    "min_free_bytes": FREE_RESERVE,
    "output_queue_bytes": 4194304,
    "file_sink_enabled": True,
    "file_sink_required": False,
    "media_sink": {
        "enabled": True, "required": True, "host": "mediamtx", "port": 8890,
        "path": "pilot", "user": "gateway_publish",
        "password_file": "/run/secrets/publish_password", "queue_bytes": 4194304,
    },
    "health_path": "/output/health.json",
}
gateway_path = ROOT / "config" / "gateway.json"
if gateway_path.is_symlink():
    raise SystemExit("symlink gateway config rejected")
gateway_path.write_text(json.dumps(gateway_config, indent=2), encoding="utf-8")
gateway_path.chmod(0o600)
print(f"Prepared isolated local project at {ROOT}; secret values were not printed.")
