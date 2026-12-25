# SRT transport metrics

The gateway reads `srt_bistats()` on the active accepted or caller socket from libsrt (1.5.7 since GATEWAY-SEC-1; the field types below were written against 1.5.3 and the public `srt.h` differs between the two only in Windows export macros and integer typedefs). The pinned C header defines the exact field types: [srt.h v1.5.3](https://github.com/Haivision/srt/blob/v1.5.3/srtcore/srt.h). The [statistics reference](https://github.com/Haivision/srt/blob/v1.5.3/docs/API/statistics.md) explains their intent. `srt_bistats(sock, &stats, 0, 1)` does not clear interval counters.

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

## Publish connection to MediaMTX

`sinks.media` separates four things that must not be mixed:

| Health field | Meaning |
| --- | --- |
| `srt_accepted_bytes` (same as `sent_bytes`) | Payload handed to the local libsrt send buffer. **Not** proof of delivery. |
| `dropped_bytes`, `dropped_packets` | Lost in the gateway's own bounded queue, or with a failed connection |
| `transport.sender_drop_events`, `transport.sender_dropped_bytes` | Accepted by libsrt and later discarded as too late (`pktSndDropTotal`, `byteSndDropTotal`). See the note below. |
| `transport.confirmed_closes`, `incomplete_closes`, `unconfirmed_packets` | Whether the final statistics of each publish connection are known |

In libsrt 1.5.3 (not re-verified for 1.5.7) the sender adds one "packet" per drop operation, not per discarded packet ([core.cpp `checkNeedDrop`](https://github.com/Haivision/srt/blob/v1.5.3/srtcore/core.cpp), `dropped.count(dbytes)`). `pktSndDropTotal` is therefore an event count and must not be read as lost packets. `byteSndDropTotal` measures the loss: it is the discarded payload plus 44 header bytes per event, and it matched the HLS timestamp gaps in the local pause tests.

`transport` also carries `sent_packets`, `sent_wire_bytes`, `lost_packets`, `retransmitted_packets`, `send_buffer_packets` and `send_buffer_bytes`, summed over publish connections since gateway start. The writer samples `srt_bstats` and `SRTO_SNDDATA` every 100 ms, also while idle. A connection is *confirmed* when its send buffer was seen empty after the last message; before a planned close the writer waits up to 1 s for that. A broken connection, a dead writer or a timeout makes it *incomplete*: packets may be lost that no counter shows. Any sender drop or incomplete close sets `continuity_ok` to false and reports the sink `Degraded`.

An empty send buffer means the peer's SRT stack acknowledged, or libsrt dropped, everything. SRT's receiver can itself skip late packets and still acknowledge past them, so this does **not** prove that MediaMTX processed all content. End-to-end continuity needs a check of the HLS output.

The controlled local test applies `tc netem loss 1%` only to a disposable sender container's `eth0`, never the host. The test must show a rise in `connection_detected_loss_packets` with zero output queue drops. It does not prove exact end-to-end byte identity under network impairment; the standard broadcast tests provide that comparison without impairment.
