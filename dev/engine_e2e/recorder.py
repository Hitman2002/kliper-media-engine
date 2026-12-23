"""E2E recorder: the accepted DVR recorder with the real Proxy branch attached, plus the Live link the control plane serves.

`dvr.recorder` is unchanged. The bridge is dev/dvr_proxy_lab.py's, with a deeper hand-over queue (lab only) and one
addition: when an epoch starts it points ``<live>/<channel UUID>`` at that epoch's Proxy work directory, which is the
"current Proxy live window" the control plane's edge reads. A production coordinator owns this link; here it is a shim.
"""

import argparse
import logging
import os
from pathlib import Path
from queue import Queue
import signal
import sys
from threading import Thread

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "dev")]

import dvr.recorder as recorder  # noqa: E402
from dvr.settings import Settings  # noqa: E402
from dvr.storage import Storage  # noqa: E402
from dvr_proxy_lab import ProxyBridge  # noqa: E402


class LiveBridge(ProxyBridge):
    def __init__(self, root, storage, work, live_link):
        super().__init__(root, storage, work)
        self.live_link = Path(live_link)

    def epoch(self, value):
        self.queue = Queue(int(os.environ.get("LAB_PROXY_QUEUE", "4096")))
        thread = Thread(target=self.run, args=(value, self.queue), daemon=True)
        thread.start()
        self.threads.append(thread)
        target = self.work / value["session"] / str(value["discontinuity"])
        temporary = self.live_link.with_name(self.live_link.name + ".new")
        temporary.unlink(missing_ok=True)
        temporary.symlink_to(target)
        temporary.replace(self.live_link)  # atomic: a reader sees the old or the new window, never neither


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--channel", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--live", required=True, help="directory that holds one link per channel UUID")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings.load(arguments.config)
    storage = Storage(settings.root, settings.quota_bytes, settings.min_free_bytes)
    work = Path(arguments.work)
    work.mkdir(parents=True, exist_ok=True)
    bridge = LiveBridge(work, storage, work, Path(arguments.live) / arguments.channel)
    original = recorder.Channel
    recorder.Channel = lambda *args, **kwargs: original(*args, observer=bridge, **kwargs)
    stopping = []
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stopping.append(True))
    recorder.serve(settings, arguments.channel, lambda: bool(stopping))


if __name__ == "__main__":
    main()
