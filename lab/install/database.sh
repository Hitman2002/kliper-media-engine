#!/bin/bash
# No distro cluster, TCP listener, implicit role reuse or automatic gateway activation.
source "$(dirname "$0")/guest.sh"
[[ ${1:-} = --prepare-private-cluster ]]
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
