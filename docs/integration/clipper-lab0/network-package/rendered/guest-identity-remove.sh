#!/bin/sh
# Guest console only. Prints a plan unless --apply is given; see guest_ops.py for the rules.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
exec python3 -I "$here/guest_ops.py" identity-remove "$@"
