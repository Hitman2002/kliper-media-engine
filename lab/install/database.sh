#!/bin/bash -p
# --- guard: identical in every installer, checked by control_plane/tests/test_installation.py ---
# Trust boundary. No argument, variable or function name from the caller is believed. The only
# proof of a clean process is what the kernel recorded when it started: an environment of
# exactly HOME=/root and this exact command line. Until that holds, only keywords, assignments,
# redirections and exec are used, so nothing needs a command lookup that an inherited function
# could take over. An abort is an expansion error, which no function can intercept.
POSIXLY_CORRECT=1
kl_stop=
kl_x=${BASH_VERSION:?installer guard: run this with bash}
kl_self=${BASH_SOURCE[0]:?installer guard: run this as a file}
[[ $kl_self = "$0" ]] || kl_x=${kl_stop:?installer guard: do not source an installer}
kl_x="$kl_self$*"
[[ $kl_x != *$'\n'* ]] || kl_x=${kl_stop:?installer guard: newline in the path or an argument}
IFS=
kl_want="/bin/bash--noprofile--norc-p--$kl_self$*"
IFS=$' \t\n'
[[ -r /proc/$$/environ && -r /proc/$$/cmdline ]] || kl_x=${kl_stop:?installer guard: /proc is required}
{ kl_env=$(</proc/$$/environ) kl_cmd=$(</proc/$$/cmdline); } 2>/dev/null
if [[ $kl_env != HOME=/root || $kl_cmd != "$kl_want" ]]; then
 exec /usr/bin/env -i HOME=/root /bin/bash --noprofile --norc -p -- "$kl_self" "$@"
 kl_stop=
 kl_x=${kl_stop:?installer guard: could not restart in a clean environment}
fi
set -euo pipefail
unset POSIXLY_CORRECT kl_stop kl_x kl_self kl_want kl_env kl_cmd
fail() { /usr/bin/printf 'installer guard: %s\n' "$1" >&2; exit 70; }
guard=$(/usr/bin/realpath -e -- "${BASH_SOURCE[0]}") || fail 'installer path'
guard=${guard%/*}/guest.sh
[[ -f $guard && ! -L $guard && -r $guard ]] || fail 'guest.sh is missing or not a regular file'
meta=$(/usr/bin/stat -c '%u %a' -- "$guard") || fail 'guest.sh metadata'
[[ ${meta% *} = 0 ]] && (( (8#${meta#* } & 8#022) == 0 )) || fail 'guest.sh ownership or mode'
sum=$(/usr/bin/sha256sum -- "$guard") || fail 'guest.sh is unreadable'
[[ ${sum%% *} = 8ecc65df6e5e8b84bbf89adcc9e97c0540d75e2ae8094de75a3bf20c3cb9df03 ]] || fail 'guest.sh content differs'
unset -f require_guest
source "$guard" || fail 'guest.sh did not load'
[[ $(type -t require_guest) = function ]] || fail 'guest check is missing'
require_guest || fail 'this is not the approved guest'
# --- end guard ---
# No distro cluster, TCP listener, implicit role reuse or automatic gateway activation.
[[ $# = 1 && $1 = --prepare-private-cluster ]] || fail 'usage: database.sh --prepare-private-cluster'
cd /opt/kliper-lab
pg=/usr/lib/postgresql/18/bin
data=/var/lib/kl-pg
identity=$private/cluster.id
[[ $("$pg/postgres" -V) = *" 18.7"* && ! -L $data && ! -L $identity ]]
exec 9>/run/kliper-db-install.lock
flock -n 9
cluster_id() { runuser -u postgres -- "$pg/pg_controldata" "$data" | awk '/Database system identifier/{print $NF}'; }
admin() { runuser -u postgres -- "$pg/psql" -X -qAt -h /run/kl-pg -p 55432 -v ON_ERROR_STOP=1 "$@"; }
if [[ ! -e $data && ! -e $identity ]]; then
 [[ ! -e /run/kl-pg ]]
 install -d -o postgres -g postgres -m700 "$data"
 runuser -u postgres -- "$pg/initdb" -D "$data" --locale=C.UTF-8 --auth-local=peer --auth-host=scram-sha-256
 cat >> "$data/postgresql.conf" <<'CONF'
listen_addresses = ''
port = 55432
unix_socket_directories = '/run/kl-pg'
unix_socket_permissions = 0770
shared_buffers = '64MB'
max_connections = 30
password_encryption = 'scram-sha-256'
CONF
 cat > "$data/pg_hba.conf" <<'HBA'
local all postgres peer
local kliper kl_migrator,kl_api,kl_supervisor,kl_authority,kl_auditor scram-sha-256
local all all reject
HBA
 systemctl start kliper-db.service
 admin postgres -c 'CREATE DATABASE kliper'
 admin kliper < control_plane/bootstrap.sql
 admin kliper < control_plane/database_acl.sql
 for role in migrator api supervisor authority auditor; do
    pass=$(openssl rand -hex 32)
    printf "ALTER ROLE kl_%s PASSWORD '%s';\n" "$role" "$pass" | admin kliper
    printf 'dbname=kliper user=kl_%s password=%s host=/run/kl-pg port=55432\n' "$role" "$pass" > "$private/$role.dsn"
    unset pass
 done
 admin kliper -c "SELECT oid FROM pg_database WHERE datname='kliper'" > "$private/database.oid"
 cluster_id > "$identity"
else
 [[ -d $data && -f $identity && $(cat "$identity") =~ ^[0-9]+$ && $(cluster_id) = "$(cat "$identity")" ]]
 systemctl start kliper-db.service
fi
[[ $(admin kliper -c "SELECT system_identifier FROM pg_control_system()") = "$(cat "$identity")" ]]
[[ $(admin kliper -c "SELECT oid FROM pg_database WHERE datname='kliper'") = "$(cat "$private/database.oid")" ]]
[[ $(admin kliper -c "SELECT count(*) FROM pg_database WHERE NOT datistemplate AND datname NOT IN ('postgres','kliper')") = 0 ]]
[[ $(admin kliper -c "SELECT count(*) FROM pg_roles WHERE rolname LIKE 'kl\_%' AND NOT rolsuper AND NOT rolcreaterole AND NOT rolcreatedb") = 8 ]]
venv/bin/python -I - <<'PY'
from pathlib import Path
from cryptography.fernet import Fernet
from control_plane.settings import Settings
from control_plane.database import migrate,check_readiness
p=Path('/etc/kliper-lab')
key=Fernet((p/'supervisor.key').read_bytes().strip())
def settings(role):
    return Settings((p/(role+'.dsn')).read_text().strip(),key,())
migrate(settings('migrator'))
check_readiness(settings('api'))
PY
echo 'Dedicated cluster ready'
