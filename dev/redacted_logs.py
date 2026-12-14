#!/usr/bin/env python3
"""Show only local development container logs with generated secrets redacted."""
import os
from pathlib import Path
import re
import subprocess
import sys

from local_docker import DOCKER, require_local

if len(sys.argv) != 2 or sys.argv[1] not in {"gateway", "mediamtx"}:
    raise SystemExit("usage: redacted_logs.py {gateway|mediamtx}")
require_local()
root = Path(os.environ.get("KLIPER_DEV_ROOT", "/tmp/kliper-engine-dev"))
container = f"kliper-engine-dev-{sys.argv[1]}-1"
result = subprocess.run([*DOCKER, "logs", "--tail", "80", container],
                        capture_output=True, text=True, check=False)
output = result.stdout + result.stderr
for name in ("publish_password", "read_password"):
    secret = (root / "secrets" / name).read_text(encoding="ascii").strip()
    output = output.replace(secret, "[REDACTED]")
output = re.sub(r"publish:pilot:gateway_publish:[A-Za-z0-9]+", "publish:pilot:gateway_publish:[REDACTED]", output)
print(output[-8000:])
sys.exit(result.returncode)
