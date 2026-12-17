"""Run inside a transient unit with LoadCredential. Reports what the real reader accepts."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from secret_file import private_file  # noqa: E402 - copied next to this probe

loaded = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "probe"
assert loaded.stat().st_uid == 0 and os.getuid() != 0, "not a systemd-owned credential"
assert private_file(str(loaded)) == "probe-value"
# The same bytes, root-owned and readable by group or everyone, must stay refused.
for other in sys.argv[1:]:
    try:
        private_file(other)
    except (ValueError, PermissionError):
        continue
    sys.exit(f"accepted {other}")
print("credential probe ok")
