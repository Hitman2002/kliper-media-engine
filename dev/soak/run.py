#!/usr/bin/env python3
"""Phase 1A.3. The one-hour mode is explicit and requires a calibration record."""
import argparse
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO/"dev"))
import local_docker as guard
from media import channels, fixtures, require
from monitor import finish, health, monitor
from project import Project, save
from resources import FF, MTX, cmd, docker, preflight

BASE = "9a2e783793b3623df3b176a10babb2f89f6b0ffb"
ROOT = Path(f"/tmp/kliper-soak-{os.getuid()}")
SOURCES = ROOT/"sources"


def private(path):
    require(path.is_dir() and path.resolve() == path and path.stat().st_uid == os.getuid()
            and not path.stat().st_mode & 0o077, "unsafe run path")


def report_to(root, report):
    save(root/"report.json", report)
    rows = [f"# {report['mode']} · {report['status']}", "",
            f"SHA {report['sha']}", f"Reason {report.get('reason','—')}",
            f"Measured {report['seconds']:.2f} s, {report['samples']} samples",
            f"Peak {report['peak_cores']:.2f} cores, {report['peak_bytes']/2**30:.3f} GiB",
            "", "| Channel | RX | File | SRT | HLS segments |", "|---|---:|---:|---:|---:|"]
    if not report["samples"]:
        rows[4:] = ["No live samples collected.", ""]
    final = root/"final-health.json"
    if final.exists():
        if not report["samples"]:
            rows += ["| Channel | RX | File | SRT | HLS segments |", "|---|---:|---:|---:|---:|"]
        for n, h in json.loads(final.read_text()).items():
            f, m = h["sinks"]["file"], h["sinks"]["media"]
            rows.append(f"| {n} | {h['received_bytes']} | {f['written_bytes']} | "
                        f"{m['srt_accepted_bytes']} | {report.get('segments',{}).get(n,0)} |")
    if "cleanup_error" in report:
        rows += ["", "Cleanup failed: " + report["cleanup_error"]]
    if report.get("resources"):
        rows += ["", "## Host preflight", ""]
        for key, val in report["resources"].items():
            unit = f"{val:.2f}%" if key == "cpu_busy_percent" else f"{val/2**30:.3f} GiB"
            rows.append(f"- {key}: {unit}")
    (root/"report.md").write_text("\n".join(rows)+"\n")
    print(root, json.dumps(report), flush=True)


def run(mode):
    root = ROOT/("kliper-soak-"+secrets.token_hex(8))
    root.mkdir()
    print(root, flush=True)
    project = Project(root)
    if mode == "calibrate":
        (ROOT/"calibration.json").unlink(missing_ok=True)
    sha = cmd("git", "rev-parse", "HEAD")
    report = dict(sha=sha, mode=mode, status="NO-GO", samples=0,
                  peak_cores=0, peak_bytes=0, seconds=0)
    stop_requested = False
    started = False

    def stop(*_):
        nonlocal stop_requested
        stop_requested = True

    def abort():
        require(not stop_requested and not (root/"ABORT").exists(), "operator abort")

    def check(stage):
        snapshot = preflight(root, records, mode != "preflight")
        save(root/(stage+".json"), snapshot)
        report["resources"] = dict(available=snapshot["memory"]["MemAvailable:"],
                                   cpu_busy_percent=snapshot["cpu_busy_percent"],
                                   disk_free=snapshot["free"], disk_required=snapshot["required"])
        require(not snapshot["problems"], ", ".join(snapshot["problems"]))
        require(sha == snapshot["sha"], "HEAD changed")
        abort()

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    try:
        private(SOURCES)
        records = json.loads((SOURCES/"sources.json").read_text())
        check("preflight")
        catalog, actual = fixtures(SOURCES)
        require(actual == records, "changed sources")
        save(root/"sources.json", actual)
        cmd("git", "merge-base", "--is-ancestor", BASE, "HEAD")
        require(not cmd("git", "diff", "--name-only", BASE, "HEAD", "--", "gateway"),
                "gateway differs from accepted base")
        if mode == "preflight":
            check("verified")
            report["status"] = "GO"
        else:
            guard.require_local()
            if mode == "soak":
                result = json.loads((ROOT/"calibration.json").read_text())
                require(result == dict(sha=sha, records=records), "calibrate this revision first")
                ci = json.loads(cmd("gh", "run", "list", "--commit", sha, "--workflow",
                                    "gateway-ci.yml", "-L", "1", "--json", "conclusion,headSha"))
                require(ci and ci[0] == dict(headSha=sha, conclusion="success"), "missing green CI")
            for image in (FF, MTX):
                docker("image", "inspect", "--format", "{{.Id}}", image)
            gateway = docker("build", "--builder", "default", "--quiet",
                             "--build-arg", "GATEWAY_SOURCE_SHA="+sha, "gateway", timeout=300)
            save(root/"images.json", dict(gateway=gateway, media=MTX, sender=FF))
            check("before-create")
            report["status"] = "FAIL"
            project.prepare(gateway, SOURCES)
            report["status"] = "NO-GO"
            check("before-start")
            report["status"] = "FAIL"
            project.start(["media"])
            time.sleep(1)
            project.start(["gw-"+n for n in channels()])
            deadline = time.monotonic()+25
            while True:
                abort()
                require(time.monotonic() < deadline, "listeners not ready")
                if all((root/n/"out/health.json").exists() and health(project,n)["state"] == "Listening"
                       for n in channels()):
                    break
                time.sleep(.25)
            abort()
            project.start(["tx-"+n for n in channels()])
            started = True
            monitor(project, catalog, 3600 if mode == "soak" else 30, report, abort)
            abort()
            finish(project, True)
            started = False
            abort()
            report["status"] = "PASS"
    except (Exception, SystemExit) as exc:
        report["reason"] = str(exc)
    finally:
        if started:
            try:
                finish(project, False)
            except Exception as exc:
                report["drain_error"] = str(exc)
        if project.ids:
            try:
                for role in project.containers():
                    if not role.startswith(("gw-", "tx-", "media")):
                        continue
                    with (root/(role+".log")).open("w") as log:
                        subprocess.run([*guard.DOCKER, "logs", "--tail", "40", project.ids[role]],
                                       stdout=log, stderr=subprocess.STDOUT, timeout=5, check=True)
            except Exception as exc:
                report["log_error"] = str(exc)
            try:
                project.cleanup()
                Project(root).cleanup()
                report["cleanup"] = "verified twice"
            except (Exception, SystemExit) as exc:
                report.update(status="FAIL", cleanup_error=str(exc))
        report_to(root, report)
    if report["status"] == "PASS" and mode == "calibrate":
        save(ROOT/"calibration.json", dict(sha=sha, records=records))
    return {"PASS": 0, "GO": 0, "NO-GO": 2, "FAIL": 1}[report["status"]]


def main():
    os.umask(0o077)
    os.chdir(REPO)
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["sources", "preflight", "calibrate", "soak", "cleanup"])
    parser.add_argument("--run")
    args = parser.parse_args()
    ROOT.mkdir(exist_ok=True)
    private(ROOT)
    if args.mode == "sources":
        if not SOURCES.exists():
            SOURCES.mkdir()
            _, records = fixtures(SOURCES, True)
            save(SOURCES/"sources.json", records)
        else:
            private(SOURCES)
            _, records = fixtures(SOURCES)
            require(json.loads((SOURCES/"sources.json").read_text()) == records, "source mismatch")
        print("10 distinct sources verified")
        return 0
    if args.mode == "cleanup":
        guard.require_local_engine()
        guard.reject_server_environment()
        require(args.run and Path(args.run).name == args.run, "specify a run name")
        private(ROOT/args.run)
        Project(ROOT/args.run).cleanup()
        return 0
    return run(args.mode)


if __name__ == "__main__":
    sys.exit(main())
