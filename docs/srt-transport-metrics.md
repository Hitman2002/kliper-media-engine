# SRT transport metrics

The gateway reads `srt_bistats()` on the active accepted or caller socket from libsrt 1.5.3. The pinned C header defines the exact field types: [srt.h v1.5.3](https://github.com/Haivision/srt/blob/v1.5.3/srtcore/srt.h). The [statistics reference](https://github.com/Haivision/srt/blob/v1.5.3/docs/API/statistics.md) explains their intent. `srt_bistats(sock, &stats, 0, 1)` does not clear interval counters.

| Health field | libsrt field | Meaning |
| --- | --- | --- |
| `connection_received_packets` | `pktRecvTotal` | Packet arrivals during current connection |
| `connection_received_wire_bytes` | `byteRecvTotal` | Received transport bytes, not gateway payload bytes |
| `connection_detected_loss_packets` | `pktRcvLossTotal` | Gaps detected by the receiver; many can later recover |
| `connection_unrecoverable_drop_packets` | `pktRcvDropTotal` | Packets discarded by the receiver |
| `connection_retransmitted_packets` | `pktRcvRetrans` | Retransmitted packets observed by the receiver; exposed by this header as an interval field and used without clearing |
| `rtt_ms` | `msRTT` | Current SRT round-trip estimate |
| `receive_buffer_bytes`, `receive_buffer_ms` | `byteRcvBuf`, `msRcvBuf` | Current receive buffer occupancy |
| `receive_mbps` | `mbpsRecvRate` | libsrt receive bitrate estimate |
| `connection_duration_ms` | `msTimeStamp` | libsrt elapsed connection statistic timestamp |

Connection fields are zero when no SRT source is active. `runtime_session_*` sums the final snapshot of each completed source connection plus the active connection snapshot in this gateway process. They reset on gateway restart. `connection_index` increments for each accepted connection. If libsrt rejects final statistics after disconnect, the gateway uses its last valid snapshot and sets `last_connection_stats_complete=false`; therefore completed-session totals may undercount the final fraction of that connection. They must not be described as exact accounting in that case.

The older top-level `packet_loss` mirrors active `pktRcvLossTotal` for compatibility; new consumers should use `srt_transport`. `received_bytes` counts gateway payload bytes from `srt_recvmsg2`, so it need not match transport wire bytes. `sinks.file.dropped_bytes` and `sinks.media.dropped_bytes` are output queue losses, entirely separate from SRT loss or receiver drops. `continuity_ok` is false after an output drop or observed unrecoverable SRT drop in the gateway runtime session. Detected network loss with successful retransmission does not itself mean missing media.

The controlled local test applies `tc netem loss 1%` only to a disposable sender container's `eth0`, never the host. The test must show a rise in `connection_detected_loss_packets` with zero output queue drops. It does not prove exact end-to-end byte identity under network impairment; the standard broadcast tests provide that comparison without impairment.
