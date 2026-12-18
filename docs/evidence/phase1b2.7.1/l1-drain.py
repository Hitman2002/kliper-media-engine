"""Slow clean stop, then what the adapter reports for the finished unit."""
import sys, time
exec(open("probe.py").read().split("p = Probe()")[0].replace("ExecStart=/usr/bin/sleep 30", "ExecStart=/PATH/TO/l1-slow.sh\\nKillMode=mixed"))
p = Probe(); p._manager("Reload", None); time.sleep(0.5)
try:
    p.settle("start", p.submit("start")); time.sleep(0.3)
    job = p.submit("stop"); during = p.settle("stop", job)
    print("during stop: pending_is_stop_job", during.pending == job, "active", during.active, "pid>0", during.pid > 0)
    time.sleep(2); after = p.inspect()
    print("after stop : vacant", after.vacant(), "invocation", after.invocation, "exit_status", after.exit_status)
finally:
    FRAG.unlink(); p._manager("Reload", None)
