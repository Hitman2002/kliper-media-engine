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
import results
from stability import DURATIONS, EXTENDED
from resources import inventory, watch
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
    results.summarize(root, report)
    save(root/"report.json", report)
    rows = [f"# {report['mode']} · {report['status']}", "",
            f"SHA {report['sha']}", f"Reason {report.get('reason','—')}",
            f"Measured {report['seconds']:.2f} s, {report['samples']} samples",
            f"Peak {report['peak_cores']:.2f} cores, {report['peak_bytes']/2**30:.3f} GiB",
            ""]
    if not report["samples"]:
        rows[4:] = ["No live samples collected.", ""]
    rows.extend(results.markdown(report))
    if "cleanup_error" in report:
        rows += ["", "Cleanup failed: " + report["cleanup_error"]]
    if report.get("resources"):
        rows += ["", "## Host preflight", ""]
        for key, val in report["resources"].items():
            unit = f"{val:.2f}%" if key == "cpu_busy_percent" else f"{val/2**30:.3f} GiB"
            rows.append(f"- {key}: {unit}")
    (root/"report.md").write_text("\n".join(rows)+"\n")
    print(root, json.dumps({k:report[k] for k in ("status","reason","samples","seconds","resources","cleanup_error","environment_error") if k in report}), flush=True)


def persist_result(root, mode, report, sha, records):
    if mode == EXTENDED:
        save(root/"extended-result.json", report)
    elif mode == "calibrate" and report["status"] == "PASS":
        save(ROOT/"calibration.json", dict(sha=sha, records=records))


def run(mode, approve_soak=False):
    if mode == "soak" and not approve_soak:
        print("NO-GO: soak requires explicit project-owner approval (--approve-soak)")
        return 2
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
    records = {}
    started = False
    image_tag = None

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
        report["environment_before"] = inventory()
        watch(report, "environment_latest")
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
            if mode in DURATIONS:
                ci = json.loads(cmd("gh", "run", "list", "--commit", sha, "--workflow",
                                    "gateway-ci.yml", "-L", "1", "--json", "conclusion,headSha"))
                require(ci and ci[0] == dict(headSha=sha, conclusion="success"), "missing green CI")
            for image in (FF, MTX):
                docker("image", "inspect", "--format", "{{.Id}}", image)
            image_tag = project.project + ":gateway"
            gateway = docker("build", "--builder", "default", "--quiet", "-t", image_tag,
                             "--build-arg", "GATEWAY_SOURCE_SHA="+sha, "gateway", timeout=300)
            save(root/"images.json", dict(gateway=gateway, media=MTX, sender=FF))
            check("before-create")
            report["status"] = "FAIL"
            project.prepare(gateway, SOURCES, extended=True)
            report["status"] = "NO-GO"
            check("before-start")
            report["status"] = "FAIL"
            watch(report, "environment_latest")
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
            watch(report, "environment_latest")
            project.start(["tx-"+n for n in channels()])
            started = True
            monitor(project, catalog, DURATIONS[mode], report, abort)
            abort()
            finish(project, True, report)
            started = False
            abort()
            report["status"] = "PASS"
    except (Exception, SystemExit) as exc:
        report["reason"] = str(exc)
    finally:
        if started:
            try:
                finish(project, False, report)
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
        if image_tag and "gateway" in locals():
            try:
                require(docker("image","inspect","--format","{{.Id}}",image_tag) == gateway,
                        "changed gateway image tag")
                docker("image", "rm", "--no-prune", image_tag)
            except Exception as exc:
                report.update(status="FAIL", image_error=str(exc))
        if "environment_before" in report:
            try:
                watch(report, "environment_after")
            except Exception as exc:
                report.update(status="FAIL", environment_error=str(exc))
        report_to(root, report)
    persist_result(root, mode, report, sha, records)
    return {"PASS": 0, "GO": 0, "NO-GO": 2, "FAIL": 1}[report["status"]]


def main():
    os.umask(0o077)
    os.chdir(REPO)
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["sources", "preflight", *DURATIONS, "cleanup"])
    parser.add_argument("--run")
    parser.add_argument("--approve-soak", action="store_true")
    args = parser.parse_args()
    if args.approve_soak and args.mode != "soak":
        parser.error("--approve-soak is only valid for soak")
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
    return run(args.mode, args.approve_soak)


if __name__ == "__main__":
    sys.exit(main())
