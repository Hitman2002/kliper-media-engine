# Phase 1A.2.1 local measurements (13–14 December 2026)

Zorin OS 18.1, i7-1165G7 (8 threads), 19 GiB RAM, Docker Engine 29.1.3, kernel 7.0. All resources were isolated
`kliper-review-*` containers, networks and images; the running `kliper-engine-dev` stack was not touched. Sources are
synthetic H.264/AAC MPEG-TS, encoded once and sent with `-c copy`. Secrets, logs and media are not stored.

The pause, stop, >2 GiB and ten-channel rows marked † ran on the build before the publish counters were renamed
(identifiers only); the pause and stop rows were then repeated on the renamed build.

## Publish loss (8 Mb/s, mux 9 Mb/s, 60 s, every HLS segment downloaded)

| Case | Sender drop events | Sender dropped bytes | ≈ seconds at 9 Mb/s | HLS largest video PTS step | `continuity_ok` | Incomplete closes |
| --- | --- | --- | --- | --- | --- | --- |
| no fault | 0 | 0 | 0 | 0.02 s | true | 0 |
| MediaMTX paused 2.0 s | 20 | 1,306,916 | 1.16 | 0.94 s | false | 0 |
| MediaMTX paused 2.8 s | 35 | 2,116,728 | 1.88 | 1.80 s | false | 0 |
| MediaMTX stopped 15 s | 0 | 0 | 0 | HLS session restarts | false (queue dropped 21,513,028) | 1 |

Before the fix the same pauses left 0.94 s and 1.8 s gaps while health reported no loss and `continuity_ok=true`.
`pktSndDropTotal` counts drop operations in libsrt 1.5.3, not packets; bytes are the measure. After the MediaMTX restart
the concatenated HLS capture does not pass a strict decode across the session boundary; the File Sink decodes completely.

One earlier no-fault capture † showed a single 120 ms HLS step 0.28 s after stream start, with a complete File Sink and
no counter change. It did not recur: 0 of 8 runs on the fixed build and 0 of 8 on the original build (14 s each), and
not in the repeated control. Its cause is unknown.

An idle publish connection stayed up for 45 s after the source ended (no reconnects, ready, 0 incomplete closes).

## File Sink past 2 GiB † (real writes)

40 Mb/s for 470 s: 2,349,522,480 bytes received = written = accepted by the publish socket, file decode clean
(largest PTS step 52 ms), `stop_reason=none`, no sender or queue drops. Gateway 0.133 cores, anon 9.3 MiB, cgroup peak
256.8 MiB (page cache; 45,400 limit hits, no OOM kill). MediaMTX 0.37 cores, anon 953 MiB.

## Ten-channel calibration † (not a soak)

Ten gateways, ten File Sinks, ten MediaMTX paths, ten HLS clients; 8 Mb/s for 200 s, 180 s sampled.
10/10 ready and `continuity_ok`; 2,248,835,320 bytes received = written = accepted; 0 queue, sender, receiver drops and
incomplete closes; 390 HLS segments with no sequence gap; all files and captures decode.

| Component | CPU (cores) | Anonymous memory | Other |
| --- | --- | --- | --- |
| one gateway | 0.029–0.030 | 4.4–4.6 MiB + 8 MiB shared queues | cgroup peak 173 MiB, page cache grows to the limit |
| MediaMTX (all paths) | 0.28 | peak 2,308 MiB | |
| one sender | ≈0.021 | peak cgroup 24 MiB | |

MediaMTX anon every 18 s, MiB: 141, 643, 1149, 1457, 1918, 2308, 2106, 1783, 1987, 1727. It rises for about 90 s and then
oscillates between roughly 1.7 and 2.3 GiB. Three minutes do not prove there is no slow growth over an hour.

## B5: effect of the bounded lock (14 December 2026)

Gateway limited to 0.5 CPU and 256 MiB; one run per row, 60 s sampled.

| Stream | Build | Gateway CPU | received = written = accepted | Lock timeouts | Longest lock wait (file / media) |
| --- | --- | --- | --- | --- | --- |
| 9 Mb/s | `9307a9f` | 0.061 | yes | not measured | not measured |
| 9 Mb/s | B5 | 0.062 | yes | 0 / 0 | 0.5 / 1.9 ms |
| 40 Mb/s | `9307a9f` | 0.113 | yes | not measured | not measured |
| 40 Mb/s | B5 | 0.083 | yes | 0 / 0 | 0.5 / 0.7 ms |

The CPU difference at 40 Mb/s comes from one run per build and is not claimed as an improvement.

Writer stopped while holding its mutex for 20 s during a 9 Mb/s stream (test-hook image):

| Stopped | Ingest before / during / after, Mb/s | Healthy sink during | Longest health.json interval during | CPU during | Bounded wait | Peak receive buffer |
| --- | --- | --- | --- | --- | --- | --- |
| file | 8.9 / 9.1 / 9.3 | media 9.1 | 0.36 s | 0.060 | 20.2 ms once | 59 ms |
| media | 8.9 / 9.2 / 8.9 | file 9.2 | 0.35 s | 0.036 | 20.1 ms once | 59 ms |
| both | 8.9 / 9.0 / 8.9 | none | 0.35 s | 0.029 | 20.2 and 20.2 ms once | 150 ms |

No SRT receiver drop in any case; each sink's written or accepted plus dropped bytes equals the received bytes. A stopped
sink loses everything offered while it is stopped (about 22.5 MB each here). The added latency is the single bounded wait
per blocking episode. The higher receive-buffer peak with both stopped was observed once; its cause was not isolated.
Packet latency end to end was not measured.
