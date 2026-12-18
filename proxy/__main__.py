"""Read a dedicated MPEG-TS subscriber pipe. No shared input or network listener."""
import argparse
from datetime import datetime
import json
import os
import select
import sys

from .branch import Branch, Profile
from .timeline import Epoch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root")
    parser.add_argument("config", type=argparse.FileType())
    args = parser.parse_args()
    options = json.load(args.config)
    epoch = options["epoch"]
    epoch["utc_anchor"] = datetime.fromisoformat(epoch["utc_anchor"])
    branch = Branch(args.root, Epoch(**epoch), Profile(**options.get("profile", {})))
    print(json.dumps(branch.status()), flush=True)
    while not branch.done.is_set():
        if branch.input.qsize() >= 96:
            branch.done.wait(.01)
            continue
        if select.select([sys.stdin], [], [], .5)[0]:
            data = os.read(0, 32768)
            if not data or not branch.offer(data):
                break
    state = branch.finish()
    print(json.dumps(state))
    return int(bool(state["failure"]))


if __name__ == "__main__":
    sys.exit(main())
