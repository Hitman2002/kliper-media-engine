# H1 — host SRT put, pre uklanjanja mape

Izvršeno 2026-12-12 pre izmene host port mape. Runtime `ss -H -lun` pokazao je `127.0.0.1:11020/udp`; `docker inspect` je potvrdio `127.0.0.1:11020 -> 8890/udp` samo na našem MediaMTX kontejneru. Pinovani sender image: `bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95`. Disposable sender je koristio `--network host`, `--cpus 0.5`, `--memory 512m`, `--memory-swap 512m`, `--read-only`, `--cap-drop ALL` i `no-new-privileges`.

`bash /srv/kliper-engine-staging/source/smoke-host-srt.sh` je poslao sintetički H.264/AAC MPEG-TS na `srt://127.0.0.1:11020?streamid=publish:pilot&pkt_size=1316`. FFprobe nad HLS izlazom je potvrdio video i audio, sa rasponom video vremenskih oznaka **4.800 s**; sender je završio statusom 0. Host FFmpeg nije promenjen. Docker sender je uklonjen po završetku.

Prvi pokušaj je pao na `pthread_create()` pri `pids_limit=64`; drugi je primio SRT, ali je test pogrešno očekivao `#EXTINF` u master playlist-u. Posle ograničenja FFmpeg niti i praćenja HLS master playlist-a test je prošao. Ta dva pokušaja nisu prolazni dokazi.

Spoljni test nedostupnosti host porta sa druge mašine **nije izvršen**. Posle uspešnog host testa mapa UDP 11020 je uklonjena; kasniji `ss` i Docker publish pregled nalaze čitav opseg 11020–11029 slobodnim.
