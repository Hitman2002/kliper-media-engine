"""Lab-only recorder: the accepted DVR recorder with the real Proxy branch attached as observer.

`dvr.recorder` stays unchanged. This wrapper gives its Channel the same ProxyBridge that
dev/dvr_proxy_lab.py uses (real proxy.branch, CPU backend, 144p), so the Proxy plays back the very
packets the Original DVR stored. Lab code only; production coupling is not part of this lab.
"""

import argparse
import logging
import os
from queue import Queue
from threading import Thread
from pathlib import Path
import signal
import sys

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "dev")]

import dvr.recorder as recorder  # noqa: E402
from dvr.settings import Settings  # noqa: E402
from dvr.storage import Storage  # noqa: E402
from dvr_proxy_lab import ProxyBridge  # noqa: E402


class LabBridge(ProxyBridge):
    """The shim of dev/dvr_proxy_lab.py with a deeper hand-over queue.

    Its 256-chunk queue (about 8 s of a 720p 8 Mb/s feed) overflowed after ~10 s in the lab and the recorder
    dropped the observer ("observer_failed"; the DVR recorded that as unconfirmed loss). The depth is lab-only and
    set through LAB_PROXY_QUEUE; the production hand-over is the bounded FIFO of docs/proxy-integration.md.
    """

    def epoch(self, value):
        self.queue = Queue(int(os.environ.get("LAB_PROXY_QUEUE", "4096")))
        thread = Thread(target=self.run, args=(value, self.queue), daemon=True)
        thread.start()
        self.threads.append(thread)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--channel", required=True)
    parser.add_argument("--work", required=True, help="scratch directory of the proxy workers")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings.load(arguments.config)
    storage = Storage(settings.root, settings.quota_bytes, settings.min_free_bytes)
    work = Path(arguments.work)
    work.mkdir(parents=True, exist_ok=True)
    bridge = LabBridge(work, storage, work / "live")
    original = recorder.Channel
    recorder.Channel = lambda *args, **kwargs: original(*args, observer=bridge, **kwargs)
    stopping = []
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stopping.append(True))
    recorder.serve(settings, arguments.channel, lambda: bool(stopping))


if __name__ == "__main__":
    main()
