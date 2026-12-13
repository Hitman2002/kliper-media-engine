# Local measurement record

Environment: WSL Ubuntu 24.04, Docker context `default`, daemon `docker-desktop`. Every container and network used for these probes was disposable and local. No shared-server endpoint was contacted. Sources were FFmpeg-generated video and audio; outputs were temporary MPEG-TS files. The probe records actual output bytes divided by sender wall time, cgroup v2 `cpu.stat usage_usec` divided by monotonic wall time, writer health counters, `ffprobe` video/audio streams, and full `ffmpeg -xerror` decode.

| Probe | Elapsed | Actual Mbps | CPU cores | Received / written bytes | Queue high-water | Drop bytes | Decode |
|---|---:|---:|---:|---:|---:|---:|---|
| Base 720p50 requested 8 Mbps, old pipe | 6.91 s to failure | 6.195 | not sampled | 5,352,924 output | not exposed | fatal `output_queue_full` | not run |
| Base low source 160x120 10 fps | 60.74 s | 0.354 | 0.4916 | not retained | not exposed | 0 reported | not run |
| New same low source | 60.94 s | 0.353 | 0.0151 | not retained | not retained | 0 | not run |
| New near 1 Mbps | 60.7 s | 1.175 | 0.0274 | not retained | not retained | 0 | not run |
| New 720p50 requested 8 Mbps | 60.63 s | 8.859 | 0.0449 | not retained | 79,248 | 0 | passed |
| New 1080p50 requested 10 Mbps | 60.49 s | 10.849 | 0.0464 | not retained | 68,952 | 0 | passed |
| New 1080p50 requested 15 Mbps | 60.44 s | 15.794 | 0.0566 | not retained | 104,632 | 0 | passed |
| New 720p50 requested 8 Mbps | 600.98 s | 8.981 | 0.0598 | 674,639,316 / 674,639,316 | 266,168 | 0 | passed |
| New 1080p50 requested 15 Mbps | 600.7 s | 15.972 | 0.0666 | 1,199,332,464 / 1,199,332,464 | 467,684 | 0 | passed |
| New VBR 1080p50, CRF 20, five-second GOP | 60.78 s | 20.408 | 0.0861 | 155,051,308 / 155,051,308 | 481,852 | 0 | passed |

The VBR probe's complete one-second packet bins ranged from 18.789 to 23.581 Mbps. The first attempt lacked per-second bins (10.289 Mbps overall); a second ABR attempt reached only 10.416 Mbps peak at 10.306 Mbps overall. The final CRF result is the meaningful burst test. MPEG-TS `ffprobe` packet flags did not yield a trustworthy keyframe count, so no keyframe count is asserted.

At a measured 8 Mbps class signal, 1/4/8 MiB ring candidates were run for 15 seconds. Their high-water marks were 91,424 / 51,184 / 110,192 bytes respectively, with zero reported loss and successful full decode. The differences reflect scheduling, not a monotonic buffer-size effect. The 4 MiB default retains burst headroom inside the 256 MiB pilot memory limit.

The old low-source CPU sample was saturated by the 0.5-core cgroup limit. The new gateway uses 0.0274 cores near 1 Mbps, 0.0449 at 8.859 Mbps, and 0.0464 at 10.849 Mbps, each over at least 60 seconds. The 15 Mbps and VBR samples also remained below 0.15 cores. These are local-container measurements, not promises for another host or storage device.
