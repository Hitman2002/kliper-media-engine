# The live unit's sandbox and identity. First a local file on the screen, then the real URL.
K=/etc/kliper-lab
P="-p User=kl-reader -p Group=kl-reader -p SupplementaryGroups=video\ render\ audio -p NetworkNamespacePath=/run/netns/kl-reader -p DevicePolicy=closed -p ProtectSystem=strict -p ProtectHome=yes -p ProtectProc=invisible -p PrivateTmp=yes -p CapabilityBoundingSet= -p NoNewPrivileges=yes -p MemoryMax=320M -p CPUQuota=80% -p TasksMax=64"
live() { systemd-run -q --collect --unit=$1 -p User=kl-reader -p Group=kl-reader -p "SupplementaryGroups=video render audio" -p NetworkNamespacePath=/run/netns/kl-reader -p LoadCredential=preview:$K/preview.conf -p TTYPath=/dev/tty7 -p StandardInput=tty -p StandardOutput=journal -p StandardError=journal -p TTYReset=yes -p TTYVHangup=yes -p TTYVTDisallocate=yes -p DevicePolicy=closed -p "DeviceAllow=char-drm rw" -p "DeviceAllow=char-alsa rw" -p "DeviceAllow=/dev/tty7 rw" -p ProtectSystem=strict -p ProtectHome=yes -p ProtectProc=invisible -p PrivateTmp=yes -p "InaccessiblePaths=-/run/dbus -/run/docker.sock" -p "RestrictAddressFamilies=AF_INET AF_UNIX" -p CapabilityBoundingSet= -p NoNewPrivileges=yes -p MemoryMax=320M -p CPUQuota=80% -p TasksMax=64 /bin/sh -c "exec /usr/bin/mpv --no-config --include=\$CREDENTIALS_DIRECTORY/preview --no-input-terminal --no-ytdl --vo=drm --ao=alsa --audio-device=alsa/default --hwdec=no --volume=0 $2"; }
live kl-live-probe "--loop-file=inf /opt/kliper-lab/source.ts"
chvt 7; sleep 30
systemctl show kl-live-probe -p ActiveState -p MemoryCurrent -p CPUUsageNSec | tr '\n' ' '; echo
systemctl stop kl-live-probe; chvt 1
journalctl -u kl-live-probe --no-pager -o cat | grep -vE '^A-V|AV:' | head -20
echo "--- real URL, nothing published: expect 404, not 401"
live kl-live-url http://10.63.2.1:8888/ch01/index.m3u8; chvt 7; sleep 10; chvt 1
journalctl -u kl-live-url --no-pager -o cat | grep -E '40[0-9]|rror|ailed|302|cookie' | head -8
systemctl reset-failed 'kl-live-*' 2>/dev/null; true
