#ifndef KLIPER_MEDIA_SINK_H
#define KLIPER_MEDIA_SINK_H

#include <stddef.h>
#include <stdint.h>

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
    int64_t last_progress_ms;
} MediaSinkStats;

typedef struct MediaSink MediaSink;

int media_sink_start(MediaSink **sink, const MediaSinkConfig *config);
int media_sink_enqueue(MediaSink *sink, const unsigned char *data, size_t len);
void media_sink_source_boundary(MediaSink *sink);
void media_sink_snapshot(MediaSink *sink, MediaSinkStats *stats);
int media_sink_check(MediaSink *sink);
int media_sink_stop(MediaSink *sink, MediaSinkStats *final_stats);

#endif
