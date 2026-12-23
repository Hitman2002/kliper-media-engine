"""Independent proof of WHICH network profile is loaded in the slot namespace. Reads only.

Run it in the slot namespace (as root in the guest), once per gate of the procedure, with the profile the gate
requires:

    ip netns exec kl-gw01 python3 -I profile_check.py --expect listener \
        --listener gateway.nft --caller gateway-caller.nft

How: the live `nft list table inet kliper_slot` is compared, byte for byte after trimming trailing blanks,
with the listing that the SAME nft produces when each reference file is loaded into an empty, throw-away
network namespace (`unshare -n`). Both listings therefore come from the same nft version, so there is no
hash to copy between machines: the reference hash of a profile is the SHA-256 of that normalised listing,
printed here for the log.

Exit 0: the live table equals the expected profile. Exit 1: it equals the other profile or neither (the
procedure must stop, whatever the API says). Exit 2: nothing can be determined (no table, no nft, a reference
file that does not load): proves nothing, also stops the procedure.
It never changes the slot namespace and prints only profile names and short hashes, never rules or addresses.
"""

import argparse
import hashlib
import shlex
import subprocess
import sys

TABLE = ("inet", "kliper_slot")


def normalise(text):
    return "\n".join(line.rstrip() for line in text.strip().splitlines()) + "\n"


def digest(text):
    return hashlib.sha256(normalise(text).encode()).hexdigest()


def live(path=None):
    if path:
        return open(path).read()
    done = subprocess.run(["nft", "list", "table", *TABLE], capture_output=True, text=True)
    if done.returncode != 0:
        raise OSError("no table inet kliper_slot in this namespace")
    return done.stdout


def reference(rules, scratch):
    script = 'nft -f "$1" && nft list table inet kliper_slot'
    done = subprocess.run(
        [*scratch, "sh", "-c", script, "sh", rules], capture_output=True, text=True
    )
    if done.returncode != 0:
        raise OSError(f"reference file {rules} does not load")
    return done.stdout


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--expect", choices=("listener", "caller"), required=True)
    parser.add_argument("--listener", required=True, help="the Listener rule file (gateway.nft)")
    parser.add_argument("--caller", required=True, help="the Caller rule file (gateway-caller.nft)")
    parser.add_argument("--scratch", default="unshare -n", help="command that runs one program in a fresh empty network namespace")
    parser.add_argument("--live-file", help="read the live listing from a file (tests only)")
    args = parser.parse_args(argv)
    scratch = shlex.split(args.scratch)
    try:
        actual = digest(live(args.live_file))
        refs = {
            "listener": digest(reference(args.listener, scratch)),
            "caller": digest(reference(args.caller, scratch)),
        }
    except OSError as error:
        print(f"UNKNOWN: {error}")
        return 2
    if refs["listener"] == refs["caller"]:
        print("UNKNOWN: the two reference profiles are identical, nothing can be told apart")
        return 2
    matches = next((name for name, value in refs.items() if value == actual), "neither")
    print(
        f"live={actual[:16]} listener={refs['listener'][:16]} caller={refs['caller'][:16]} "
        f"matches={matches} expected={args.expect}"
    )
    return 0 if matches == args.expect else 1


if __name__ == "__main__":
    sys.exit(main())
