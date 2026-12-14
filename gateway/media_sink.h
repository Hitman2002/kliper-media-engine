#ifndef KLIPER_MEDIA_SINK_H
#define KLIPER_MEDIA_SINK_H

#include <stddef.h>
#include <stdint.h>

#include "queue_lock.h"

typedef struct {
    char host[256];
    char path[128];
    char user[128];
    char password_file[512];
    int port;
    int latency_ms;
    int queue_bytes;
} MediaSinkConfig;

typedef struct {
    uint64_t offered_bytes;
    uint64_t enqueued_bytes;
    uint64_t sent_bytes;
    uint64_t dropped_bytes;
    uint64_t dropped_packets;
    uint64_t discontinuities;
    uint64_t reconnects;
    uint64_t errors;
    size_t capacity_bytes;
    size_t occupancy_bytes;
    size_t high_water_bytes;
    int connected;
    int process_alive;
    int writer_failed;
    /* offered = sent + occupancy + in_flight + dropped + unknown. */
    uint64_t in_flight_bytes;
    uint64_t unknown_bytes;
    int64_t last_progress_ms;
    /* Publisher socket statistics, summed over all publish connections.
     * Sender drops were accepted by srt_sendmsg2 and later discarded by libsrt.
     * libsrt 1.5.3 counts each drop operation as one "packet", so
     * pktSndDropTotal is an event count; only the byte total measures the loss. */
    int transport_active;
    uint64_t sent_packets;
    uint64_t sent_wire_bytes;
    uint64_t lost_packets;
    uint64_t retransmitted_packets;
    uint64_t sender_drop_events;
    uint64_t sender_dropped_bytes;
    uint64_t send_buffer_packets;
    uint64_t send_buffer_bytes;
    uint64_t confirmed_closes;
    uint64_t incomplete_closes;
    uint64_t unconfirmed_packets;
    /* Queue mutex held by the writer for longer than the bounded wait. While
     * lock_blocked is set the other fields are the last ones that could be read.
     * The drop totals are already included in the dropped totals above. */
    int lock_blocked;
    int lock_stalled;
    uint64_t lock_timeouts;
    uint64_t lock_wait_max_us;
    uint64_t lock_wait_overrun_max_us;
    uint64_t lock_dropped_bytes;
    uint64_t lock_dropped_packets;
} MediaSinkStats;

typedef struct MediaSink MediaSink;

int media_sink_start(MediaSink **sink, const MediaSinkConfig *config, LockBudget *budget);
int media_sink_enqueue(MediaSink *sink, const unsigned char *data, size_t len);
void media_sink_source_boundary(MediaSink *sink);
void media_sink_snapshot(MediaSink *sink, MediaSinkStats *stats);
int media_sink_check(MediaSink *sink);
int media_sink_stop(MediaSink *sink, MediaSinkStats *final_stats);

#endif
