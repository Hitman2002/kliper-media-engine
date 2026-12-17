U="db api mtx authority broker supervisor"
for u in $U; do eval A_$u=$(systemctl show kliper-$u -p CPUUsageNSec --value); done
sleep 60
for u in $U; do eval a=\$A_$u; b=$(systemctl show kliper-$u -p CPUUsageNSec --value); m=$(systemctl show kliper-$u -p MemoryCurrent --value); M=$(systemctl show kliper-$u -p MemoryPeak --value); echo "$u cpu%=$(( (b-a)/600000000 )).$(( (b-a)/6000000 % 100 )) mem=$((m/1048576))MiB peak=$((M/1048576))MiB"; done
free -m; df -h / | tail -1; uptime
