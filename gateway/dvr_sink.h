#ifndef KLIPER_DVR_SINK_H
#define KLIPER_DVR_SINK_H

/* Third output branch: hands the original MPEG-TS messages to the channel's DVR
 * recorder over a Unix stream socket. A missing, slow or broken recorder only
 * fills this branch's bounded queue; ingest and the other sinks are unaffected.
 *
 * Wire record, little endian, followed by `length` payload bytes (dvr/wire.py):
 *   magic "KDV1" | u32 length | u32 source_generation | u32 reserved |
 *   u64 sequence | u64 receive time, UTC microseconds
 * The sequence also advances for dropped messages, so the recorder sees every
 * loss as a gap. */
#include <stddef.h>
#include <stdint.h>

#include "queue_lock.h"

#define DVR_SINK_HEADER 32
#define DVR_SINK_PAYLOAD 1456

typedef struct {
    char socket_path[108];
    int queue_bytes;
} DvrSinkConfig;

/* offered = sent + queued + in_flight + dropped, in payload bytes, except while
 * the writer holds the queue lock. "Sent" means written to the socket, not
 * stored by the recorder. */
typedef struct {
    uint64_t offered_bytes, sent_bytes, dropped_bytes, dropped_messages;
    uint64_t connections, errors;
    uint64_t queued_bytes, in_flight_bytes;
    size_t capacity_bytes, occupancy_bytes, high_water_bytes;
    int connected, process_alive;
} DvrSinkStats;

typedef struct DvrSink DvrSink;

int dvr_sink_start(DvrSink **sink, const DvrSinkConfig *config, LockBudget *budget);
void dvr_sink_enqueue(DvrSink *sink, const unsigned char *data, size_t len);
void dvr_sink_source_boundary(DvrSink *sink);
void dvr_sink_snapshot(DvrSink *sink, DvrSinkStats *stats);
/* Returns 1 once, when the writer's death is first observed. */
int dvr_sink_check(DvrSink *sink);
void dvr_sink_stop(DvrSink *sink, DvrSinkStats *final_stats);

#endif
