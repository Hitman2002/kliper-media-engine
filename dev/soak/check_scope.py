"""Run with systemd-run --user --scope on a host without delegated I/O."""
import run
from resources import self_group, stats

g = self_group()
result = stats(g)
print(result)
if (g/"io.stat").exists() or result["io"] is not None:
    raise SystemExit("missing-io case not reproduced")
if not all(k in result for k in ("ram", "cpu_us", "oom", "tasks")):
    raise SystemExit("mandatory metrics absent")
print("PASS: missing io.stat, mandatory metrics available")
