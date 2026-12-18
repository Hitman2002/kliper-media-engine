# DRM, ALSA and MPV with the local test file only, under the identity and limits of the live unit.
K=/etc/kliper-lab
ls /dev/dri /dev/snd | tr '\n' ' '; echo; aplay -l | grep -E '^card'; cat /sys/class/drm/card*/status 2>/dev/null | tr '\n' ' '; echo
mpv --version | head -1; echo "groups: $(getent group video render audio | cut -d: -f1 | tr '\n' ' ')"
echo "--- mixer as installed"; amixer -c0 scontents | grep -E "^Simple|Playback .*\[" 
amixer -c0 scontents > /root/mixer.before; alsactl --file /root/mixer.state store 0
amixer -q -c0 sset Master 60% unmute; amixer -q -c0 sset PCM 80% unmute 2>/dev/null
echo "--- mixer during the test"; amixer -c0 sget Master | grep -E 'Playback .*\['
systemd-run -q --collect --unit=kl-live-probe -p User=kl-reader -p Group=kl-reader -p "SupplementaryGroups=video render audio" -p NetworkNamespacePath=/run/netns/kl-reader -p TTYPath=/dev/tty7 -p StandardInput=tty -p StandardOutput=journal -p StandardError=journal -p TTYReset=yes -p TTYVHangup=yes -p TTYVTDisallocate=yes -p DevicePolicy=closed -p "DeviceAllow=char-drm rw" -p "DeviceAllow=char-alsa rw" -p "DeviceAllow=/dev/tty7 rw" -p ProtectSystem=strict -p ProtectHome=yes -p ProtectProc=invisible -p PrivateTmp=yes -p "InaccessiblePaths=-/run/dbus -/run/docker.sock" -p "RestrictAddressFamilies=AF_INET AF_UNIX" -p CapabilityBoundingSet= -p NoNewPrivileges=yes -p MemoryMax=320M -p CPUQuota=80% -p TasksMax=64 /usr/bin/mpv --no-config --no-input-terminal --no-ytdl --vo=drm --ao=alsa --audio-device=alsa/default --hwdec=no --volume=60 --loop-file=inf /opt/kliper-lab/source.ts
chvt 7; sleep 40
cat /proc/asound/card0/pcm0p/sub0/status | head -2
systemctl show kl-live-probe -p ActiveState -p MemoryCurrent -p MemoryPeak -p CPUUsageNSec | tr '\n' ' '; echo; free -m | head -2
systemctl stop kl-live-probe; chvt 1
journalctl -u kl-live-probe --no-pager -o cat | grep -vE '^A-V|AV:' | head -14
alsactl --file /root/mixer.state restore 0; amixer -c0 scontents | diff - /root/mixer.before && echo "mixer restored"
