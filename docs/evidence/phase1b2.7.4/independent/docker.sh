for s in actual cycle; do
 timeout 75 docker -H unix:///var/run/docker.sock run --pull never --rm --network none --tmpfs /sys/fs/cgroup -v "$U:/package:ro" -v "$W/app12:/medium:ro" -v "$O/$s.sh:/probe.sh:ro" ubuntu:24.04@sha256:b70dd3c4c01054b2d52f59986b17a9b070612a0a8eee1bc8a8dde885bd120e18 bash /probe.sh "$F" "$H" >"$O/$s.log" 2>&1
 echo "exit=$?" >>"$O/$s.log"
done
