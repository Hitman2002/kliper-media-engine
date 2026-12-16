#!/bin/bash
# Build from a clean commit. Review inputs are paths, never commands.
set -euo pipefail
[[ -z $(git status --porcelain) ]]
dest=$(realpath "$1")
out=$(realpath "$2")
[[ ! -e "$dest/SOURCE_SHA" ]]
git rev-parse HEAD > "$dest/SOURCE_SHA"
git archive HEAD control_plane lab docs/lab-installation.md docs/phase1b2.5-results.md | tar -x -C "$dest"
(cd "$dest"; sha256sum -c "$OLDPWD/docs/evidence/phase1b2.5/remediation/payload.sha256"
 python3 -I lab/review/render.py slot
 python3 -I - <<'PY'
from pathlib import Path
import hashlib,re
lock=Path("control_plane/requirements-runtime.lock").read_text()
if {hashlib.sha256(p.read_bytes()).hexdigest() for p in Path("wheels").glob("*.whl")} != set(re.findall("sha256:([a-f0-9]{64})", lock)):
    raise SystemExit("wheel mismatch")
PY
)
bash lab/media/disc.sh "$dest" "$out" KLIPER_APP
