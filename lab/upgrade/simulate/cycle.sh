# Sourced by campaign.sh parts. check, apply, verify, repeated apply, rollback, verify, apply.
cycle() {
 local label=$1
 expect "$label check" upg check
 expect "$label apply" upg apply
 expect "$label six targets new" hashes new
 expect "$label KillMode=mixed loaded" test "$(systemctl show kliper-gw@01 -p KillMode --value)/$(systemctl show kliper-gw@01 -p NeedDaemonReload --value)" = mixed/no
 refused "$label repeated apply" 'already applied' apply
 refused "$label check after apply" 'already applied' check
 expect "$label rollback" upg rollback
 expect "$label six targets old" hashes old
 expect "$label KillMode=control-group loaded" test "$(systemctl show kliper-gw@01 -p KillMode --value)" = control-group
 expect "$label state rolled-back" grep -qx rolled-back $SAVE/state
 expect "$label repeated rollback is a no-op" upg rollback
 expect "$label second apply" upg apply
 expect "$label six targets new again" hashes new
}
