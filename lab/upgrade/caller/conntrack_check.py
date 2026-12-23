"""Prove that no UDP conntrack entry of the Caller/Listener port pair remains in THIS network namespace.

Run it in the slot namespace, immediately before the nft profile is switched, and chain the switch to its
exit status so that nothing is changed unless the proof succeeded:

    ip netns exec kl-gw01 python3 -I conntrack_check.py --wait 150 && nft -f gateway-caller-switch.nft

It only reads. It never flushes conntrack, never touches another namespace and never changes a sysctl.
Exit 0: no entry for the ports (and the table was readable). Exit 1: an entry remains after --wait.
Exit 2: nothing can be read, which proves nothing. Both 1 and 2 must stop the procedure.

Sources: the per-port table /proc/net/nf_conntrack (root in the guest, the normal case). Where that file does
not exist (an unprivileged user namespace, as in the CI regression) the namespace's own entry counter
nf_conntrack_count must be 0, which is stricter, never weaker. --require-table forbids the fallback, so the
guest procedure always uses the per-port proof.
Output carries counts and the longest remaining timeout only, never addresses.
"""

import argparse
import re
import sys
import time

PORTS = (12020, 12021)
TABLE = "/proc/net/nf_conntrack"
COUNT = "/proc/sys/net/netfilter/nf_conntrack_count"


def entries(text, ports=PORTS):
    """Return (timeout_seconds, line_proto) for each UDP entry that names one of the ports."""
    found = []
    for line in text.splitlines():
        fields = line.split()
        if "udp" not in fields[:4]:
            continue
        numbers = {int(v) for k, v in (f.split("=", 1) for f in fields if re.fullmatch(r"[sd]port=\d+", f))}
        if numbers & set(ports):
            # "ipv4 2 udp 17 <remaining seconds> src=..."
            remaining = next((int(f) for f in fields[3:6] if f.isdigit() and f != "17"), 0)
            found.append(remaining)
    return found


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", default=TABLE)
    parser.add_argument("--ports", default=",".join(map(str, PORTS)))
    parser.add_argument("--count-file", default=COUNT)
    parser.add_argument("--require-table", action="store_true")
    parser.add_argument("--wait", type=float, default=0, help="seconds to keep waiting for expiry")
    parser.add_argument("--interval", type=float, default=2)
    args = parser.parse_args(argv)
    ports = tuple(int(p) for p in args.ports.split(","))
    deadline = time.monotonic() + args.wait
    while True:
        source = "table"
        try:
            with open(args.file) as stream:
                left = entries(stream.read(), ports)
        except OSError as error:
            if args.require_table:
                print(f"conntrack table unreadable ({error.__class__.__name__}): nothing is proven", file=sys.stderr)
                return 2
            try:
                with open(args.count_file) as stream:
                    total = int(stream.read().strip())
                source, left = "counter", [0] * total
            except (OSError, ValueError):
                print("neither the conntrack table nor its counter is readable: nothing is proven", file=sys.stderr)
                return 2
        if not left:
            print(f"conntrack clear ({source}): no UDP entry for ports " + args.ports)
            return 0
        if time.monotonic() >= deadline:
            print(f"conntrack NOT clear ({source}): {len(left)} entr{'y' if len(left) == 1 else 'ies'}{', longest ' + str(max(left)) + ' s left' if source == 'table' else ''}")
            return 1
        time.sleep(min(args.interval, max(0.05, deadline - time.monotonic())))


if __name__ == "__main__":
    sys.exit(main())
