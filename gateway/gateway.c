#define _GNU_SOURCE
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <jansson.h>
#include <netdb.h>
#include <pthread.h>
#include <signal.h>
#include <srt/srt.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/mman.h>
#include <sys/statvfs.h>
#include <syslog.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <sys/prctl.h>

#include "dvr_sink.h"
#include "media_sink.h"
#include "queue_lock.h"

/* Upper bound of the per-channel test file; not a DVR quota or retention. */
#define MAX_OUTPUT_LIMIT (16ULL << 30)
#define MAX_MIN_FREE (1ULL << 40)
#define DEFAULT_MIN_FREE (512ULL << 20)
#define EXIT_OUTPUT_LIMIT 4
#define EXIT_OUTPUT_WRITE 5
#define EXIT_OUTPUT_SPACE 7
#define EXIT_OUTPUT_RESERVE 8
_Static_assert(sizeof(off_t) == 8, "64-bit file offsets required");

/* One process owns one channel. The callback executes before srt_accept. */
typedef struct { struct in_addr network; int prefix; } Cidr;
typedef struct {
    char channel[80], mode[16], bind_host[256], remote_host[256];
    char policy[16], expected[513], outgoing[513], secret_file[512];
    char output[512], health[512];
    int enabled, bind_port, remote_port, latency, encryption, revision;
    int retry_initial, retry_max, retry_attempts, cidr_count;
    int test_output_delay_ms, test_write_chunk_bytes, output_queue_bytes;
    int test_accept_delay_ms, test_accept_option_fault; /* test hooks only; refused in the release image */
    int file_sink_enabled, file_sink_required, media_sink_enabled, media_sink_required;
    uint64_t max_output_bytes, min_free_bytes;
    Cidr cidrs[32];
    MediaSinkConfig media;
    int dvr_sink_enabled;
    DvrSinkConfig dvr;
} Config;
static Config cfg;
static volatile sig_atomic_t stopping;
static pthread_mutex_t owner_lock = PTHREAD_MUTEX_INITIALIZER;
enum owner_phase { IDLE, RESERVED, CONNECTED };
static enum owner_phase owner_phase = IDLE;
static SRTSOCKET owner_socket = SRT_INVALID_SOCK;
static int64_t reserved_at_ms;
static unsigned rejected;
static const char *last_reject = "none";
static uint64_t received_bytes, reconnect_attempts, connect_attempts, bind_failures, dial_passes;
static time_t connected_at, last_packet;
static char state[24] = "Starting";
typedef struct {
    pthread_mutex_t lock;
    atomic_int stop; /* Set without the mutex so shutdown cannot block on it. */
    size_t cap, head, tail, size, high_water;
    uint64_t written_bytes, dropped_bytes, dropped_packets, discontinuities, errors;
    /* Taken from the ring but not yet written; unknown: the writer was killed
     * with them in flight, so they may or may not be in the file. */
    uint64_t in_flight, unknown_bytes;
    int64_t last_progress_ms;
    unsigned char data[];
} OutputQueue;
static OutputQueue *output_queue;
/* Main process only: lock guard and the last values that could be read. */
static LockBudget lock_budget; /* Reset at the start of every ingest step. */
static LockGuard output_guard = {.budget = &lock_budget};
static struct {
    size_t cap, size, high_water;
    uint64_t written_bytes, dropped_bytes, dropped_packets, discontinuities, errors;
    uint64_t in_flight, unknown_bytes;
    int64_t last_progress_ms;
} output_view;
static int output_wake_fd = -1;
static int output_status = -1, writer_alive;
static pid_t output_pid = -1;
static int output_failed, output_fatal, process_alive = 1;
static const char *output_reason = "none";
static int output_dropping;
static int64_t last_output_check_ms;
static int64_t last_output_log_ms;
static int64_t last_media_log_ms;
static MediaSink *media_sink;
static MediaSinkStats media_final_stats;
static DvrSink *dvr_sink;
static DvrSinkStats dvr_final_stats;
static uint64_t source_connection_index;
static SRT_TRACEBSTATS last_srt_stats;
static int last_srt_valid, last_srt_complete = 1;
static uint64_t session_recv_packets, session_recv_wire_bytes, session_loss_events;
static uint64_t session_dropped_packets, session_retrans_packets;
static uint64_t watch_file_written, watch_media_sent;
static int64_t watch_file_since_ms, watch_media_since_ms;

static int64_t mono_ms(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}
static void queue_recover(int rc) {
    if (rc == EOWNERDEAD) {
        /* A dead writer may have changed head before size. Drop the bounded
         * queued region rather than trusting a partially-mutated ring. */
        size_t recoverable = output_queue->size <= output_queue->cap ? output_queue->size : output_queue->cap;
        output_queue->dropped_bytes += recoverable;
        output_queue->discontinuities++;
        output_queue->errors++;
        output_queue->head = output_queue->tail = output_queue->size = 0;
        pthread_mutex_consistent(&output_queue->lock);
        output_failed = 1;
    }
    else if (rc) _exit(5);
}
static void queue_lock(void) { /* Writer process only. */
    queue_recover(pthread_mutex_lock(&output_queue->lock));
}
static void queue_unlock(void) { pthread_mutex_unlock(&output_queue->lock); }
/* Main process only. Returns 1 with the mutex held, 0 if the writer kept it. */
static int producer_lock(void) {
    int rc = bounded_lock(&output_queue->lock, &output_guard);
    if (rc == ETIMEDOUT) return 0;
    queue_recover(rc);
    return 1;
}

static void owner_release(SRTSOCKET socket) {
    pthread_mutex_lock(&owner_lock);
    if (owner_socket == socket) {
        owner_socket = SRT_INVALID_SOCK;
        owner_phase = IDLE;
    }
    pthread_mutex_unlock(&owner_lock);
}

static void reservation_expire(void) {
    SRTSOCKET socket = SRT_INVALID_SOCK;
    pthread_mutex_lock(&owner_lock);
    if (owner_phase == RESERVED) socket = owner_socket;
    pthread_mutex_unlock(&owner_lock);
    if (socket == SRT_INVALID_SOCK) return;
    SRT_SOCKSTATUS status = srt_getsockstate(socket);
    pthread_mutex_lock(&owner_lock);
    if (owner_phase == RESERVED && owner_socket == socket &&
        (status == SRTS_BROKEN || status == SRTS_CLOSING ||
         status == SRTS_CLOSED || status == SRTS_NONEXIST || mono_ms() - reserved_at_ms > 4000)) {
        owner_socket = SRT_INVALID_SOCK;
        owner_phase = IDLE;
        last_reject = "handshake_failed_or_timeout";
    }
    pthread_mutex_unlock(&owner_lock);
}

static void on_signal(int sig) { (void)sig; stopping = 1; }
static void log_event(const char *event, const char *reason) {
    /* Only main thread logs. Jansson escapes configured channel IDs. */
    json_t *line = json_pack("{s:s,s:s,s:s,s:s}", "channel", cfg.channel,
                             "state", state, "event", event, "reason", reason);
    if (!line) return;
    char *encoded = json_dumps(line, JSON_COMPACT);
    if (encoded) { puts(encoded); free(encoded); }
    json_decref(line);
    fflush(stdout);
}
static void set_state(const char *value, const char *reason) {
    snprintf(state, sizeof state, "%s", value);
    log_event("state", reason);
}
/* The writer is reaped, so nothing queued or in flight will be written. Counting
 * what is missing from the received total is safe to repeat and does not trust a
 * ring that the writer may have left half updated. */
static void output_settle(int killed, const char *reason) {
    /* The mutex is now free or has a dead owner. */
    output_guard.blocked = 0;
    if (!output_queue || !producer_lock()) return;
    uint64_t counted = output_queue->written_bytes + output_queue->dropped_bytes +
                       output_queue->unknown_bytes + output_guard.dropped_bytes;
    uint64_t missing = received_bytes > counted ? received_bytes - counted : 0;
    if (missing) {
        uint64_t unknown = !killed ? 0 :
            output_queue->in_flight < missing ? output_queue->in_flight : missing;
        output_queue->unknown_bytes += unknown;
        output_queue->dropped_bytes += missing - unknown;
        output_queue->discontinuities++;
        output_failed = 1;
    }
    output_queue->head = output_queue->tail = output_queue->size = 0;
    output_queue->in_flight = 0;
    queue_unlock();
    if (missing) log_event("output_discontinuity", reason);
}

static void health_write(SRTSOCKET sock) {
    if (!cfg.health[0]) return;
    static int64_t last_written_ms;
    int64_t tick_ms = mono_ms();
    time_t now = time(NULL);
    if (tick_ms - last_written_ms < 250 && process_alive && !stopping && strcmp(state, "Error")) return;
    last_written_ms = tick_ms;
    char tmp[550];
    if (snprintf(tmp, sizeof tmp, "%s.tmp", cfg.health) >= (int)sizeof tmp) return;
    SRT_TRACEBSTATS stats = {0};
    int valid = sock != SRT_INVALID_SOCK && srt_bistats(sock, &stats, 0, 1) == 0;
    if (valid) { last_srt_stats = stats; last_srt_valid = 1; }
    pthread_mutex_lock(&owner_lock);
    unsigned count = rejected;
    const char *reason = last_reject;
    pthread_mutex_unlock(&owner_lock);
    json_t *h = json_pack("{s:s,s:I,s:I,s:I,s:I,s:I,s:f,s:i,s:f,s:i,s:s,s:b}",
        "state", state, "heartbeat_epoch", (json_int_t)now,
        "last_packet_epoch", (json_int_t)last_packet,
        "received_bytes", (json_int_t)received_bytes,
        "connected_seconds", (json_int_t)(connected_at ? now - connected_at : 0),
        "reconnect_attempts", (json_int_t)reconnect_attempts,
        "rtt_ms", valid ? stats.msRTT : 0.0,
        "packet_loss", valid ? stats.pktRcvLossTotal : 0,
        "bitrate_mbps", valid ? stats.mbpsRecvRate : 0.0,
        "rejected", (int)count, "last_reject_reason", reason,
        "signal_present", last_packet && now - last_packet <= 3);
    if (!h) return;
    uint64_t dropped = 0, file_written = 0, file_errors = 0;
    int64_t file_progress_ms = 0;
    size_t file_occupancy = 0;
    uint64_t file_in_flight = 0, file_unknown = 0;
    if (output_queue) {
        if (producer_lock()) {
            output_view.cap = output_queue->cap;
            output_view.size = output_queue->size;
            output_view.high_water = output_queue->high_water;
            output_view.written_bytes = output_queue->written_bytes;
            output_view.dropped_bytes = output_queue->dropped_bytes;
            output_view.dropped_packets = output_queue->dropped_packets;
            output_view.discontinuities = output_queue->discontinuities;
            output_view.errors = output_queue->errors;
            output_view.in_flight = output_queue->in_flight;
            output_view.unknown_bytes = output_queue->unknown_bytes;
            output_view.last_progress_ms = output_queue->last_progress_ms;
            queue_unlock();
        }
        dropped = output_view.dropped_bytes + output_guard.dropped_bytes;
        file_written = output_view.written_bytes;
        file_errors = output_view.errors;
        file_progress_ms = output_view.last_progress_ms;
        file_occupancy = output_view.size;
        file_in_flight = output_view.in_flight;
        file_unknown = output_view.unknown_bytes;
        json_object_set_new(h, "queue_capacity_bytes", json_integer((json_int_t)output_view.cap));
        json_object_set_new(h, "queue_occupancy_bytes", json_integer((json_int_t)output_view.size));
        json_object_set_new(h, "queue_high_water_bytes", json_integer((json_int_t)output_view.high_water));
        json_object_set_new(h, "output_written_bytes", json_integer((json_int_t)output_view.written_bytes));
        json_object_set_new(h, "output_dropped_bytes", json_integer((json_int_t)dropped));
        json_object_set_new(h, "output_dropped_packets", json_integer((json_int_t)(
            output_view.dropped_packets + output_guard.dropped_packets)));
        json_object_set_new(h, "output_discontinuities", json_integer((json_int_t)(
            output_view.discontinuities + output_guard.discontinuities)));
    }
    MediaSinkStats media = {0};
    if (media_sink) media_sink_snapshot(media_sink, &media);
    else media = media_final_stats;
    /* Queued data without writer progress is a stall with or without a source. */
    int64_t now_ms = mono_ms();
    if (!cfg.file_sink_enabled || !file_occupancy || file_written != watch_file_written)
        watch_file_since_ms = 0;
    else if (!watch_file_since_ms) watch_file_since_ms = now_ms;
    watch_file_written = file_written;
    int file_lock_stalled = output_guard.blocked &&
        now_ms - output_guard.blocked_since_ms >= QUEUE_LOCK_STALL_MS;
    int file_stalled = file_lock_stalled ||
        (watch_file_since_ms && now_ms - watch_file_since_ms >= 3800);
    if (!cfg.media_sink_enabled || !media.occupancy_bytes || media.sent_bytes != watch_media_sent)
        watch_media_since_ms = 0;
    else if (!watch_media_since_ms) watch_media_since_ms = now_ms;
    watch_media_sent = media.sent_bytes;
    int media_stalled = media.lock_stalled ||
        (watch_media_since_ms && now_ms - watch_media_since_ms >= 3800);
    /* Every received byte is in exactly one category per enabled sink. Unobserved
     * is non-zero only while a writer holds its queue mutex. */
    uint64_t file_counted = file_written + file_occupancy + file_in_flight + dropped + file_unknown;
    uint64_t file_unobserved = cfg.file_sink_enabled && received_bytes > file_counted ?
                               received_bytes - file_counted : 0;
    uint64_t media_counted = media.sent_bytes + media.occupancy_bytes + media.in_flight_bytes +
                             media.dropped_bytes + media.unknown_bytes;
    uint64_t media_unobserved = cfg.media_sink_enabled && received_bytes > media_counted ?
                                received_bytes - media_counted : 0;
    const char *file_health = !cfg.file_sink_enabled ? "Disabled" :
        output_failed || file_errors || !writer_alive ? "Error" :
        file_stalled ? "Stalled" : dropped || output_guard.blocked ? "Degraded" : "Healthy";
    const char *media_health = !cfg.media_sink_enabled ? "Disabled" :
        !media.process_alive ? "Error" : media_stalled ? "Stalled" :
        !media.connected || media.lock_blocked || media.errors || media.dropped_bytes ||
        media.sender_drop_events || media.incomplete_closes ? "Degraded" : "Healthy";
    int ready = process_alive &&
        (!cfg.file_sink_required || (writer_alive && !output_failed && !file_stalled)) &&
        (!cfg.media_sink_required || (media.process_alive && media.connected && !media_stalled));
    json_object_set_new(h, "connect_attempts", json_integer((json_int_t)connect_attempts));
    json_object_set_new(h, "connect_attempt_limit", json_integer(cfg.retry_attempts));
    json_object_set_new(h, "bind_failures", json_integer((json_int_t)bind_failures));
    json_object_set_new(h, "process_alive", json_boolean(process_alive));
    json_object_set_new(h, "writer_alive", json_boolean(writer_alive));
    json_object_set_new(h, "sink_health", json_string(file_health));
    json_object_set_new(h, "overall_ready", json_boolean(ready));
    json_object_set_new(h, "continuity_ok", json_boolean(!dropped && !media.dropped_bytes &&
                                                        !media.sender_drop_events &&
                                                        !media.incomplete_closes && !media.writer_failed &&
                                                        !file_unknown && !media.unknown_bytes &&
                                                        !(valid && stats.pktRcvDropTotal) &&
                                                        !session_dropped_packets));
    json_t *sinks = json_object();
    json_t *file = json_pack("{s:b,s:b,s:s,s:b,s:b,s:I,s:I,s:I,s:I}",
        "enabled", cfg.file_sink_enabled, "required", cfg.file_sink_required,
        "health", file_health, "process_alive", writer_alive,
        "stalled", file_stalled, "written_bytes", (json_int_t)file_written,
        "dropped_bytes", (json_int_t)dropped, "errors", (json_int_t)file_errors,
        "queue_occupancy_bytes", (json_int_t)file_occupancy);
    if (file) json_object_set_new(file, "last_progress_age_ms",
                                  json_integer(file_progress_ms ? (json_int_t)(now_ms - file_progress_ms) : 0));
    if (file) json_object_set_new(file, "stop_reason", json_string(output_reason));
    if (file) {
        struct statvfs fs;
        uint64_t free_bytes = cfg.file_sink_enabled && !statvfs(cfg.output, &fs) ?
                              (uint64_t)fs.f_bavail * (uint64_t)fs.f_frsize : 0;
        json_object_set_new(file, "in_flight_bytes", json_integer((json_int_t)file_in_flight));
        json_object_set_new(file, "unknown_bytes", json_integer((json_int_t)file_unknown));
        json_object_set_new(file, "unobserved_bytes", json_integer((json_int_t)file_unobserved));
        json_object_set_new(file, "min_free_bytes", json_integer((json_int_t)cfg.min_free_bytes));
        json_object_set_new(file, "filesystem_free_bytes", json_integer((json_int_t)free_bytes));
    }
    if (file) json_object_set_new(file, "lock", json_pack("{s:b,s:I,s:I,s:I,s:I,s:I}",
        "blocked", output_guard.blocked,
        "timeouts", (json_int_t)output_guard.timeouts,
        "wait_max_us", (json_int_t)output_guard.max_wait_us,
        "wait_overrun_max_us", (json_int_t)output_guard.max_overrun_us,
        "dropped_bytes", (json_int_t)output_guard.dropped_bytes,
        "dropped_packets", (json_int_t)output_guard.dropped_packets));
    json_t *media_json = json_pack("{s:b,s:b,s:s,s:b,s:b,s:b,s:I,s:I,s:I,s:I,s:I,s:I,s:I,s:I,s:I}",
        "enabled", cfg.media_sink_enabled, "required", cfg.media_sink_required,
        "health", media_health, "process_alive", media.process_alive,
        "connected", media.connected, "stalled", media_stalled,
        "sent_bytes", (json_int_t)media.sent_bytes,
        "dropped_bytes", (json_int_t)media.dropped_bytes,
        "dropped_packets", (json_int_t)media.dropped_packets,
        "discontinuities", (json_int_t)media.discontinuities,
        "reconnects", (json_int_t)media.reconnects,
        "errors", (json_int_t)media.errors,
        "queue_capacity_bytes", (json_int_t)media.capacity_bytes,
        "queue_occupancy_bytes", (json_int_t)media.occupancy_bytes,
        "queue_high_water_bytes", (json_int_t)media.high_water_bytes);
    if (media_json) {
        json_object_set_new(media_json, "offered_bytes", json_integer((json_int_t)media.offered_bytes));
        json_object_set_new(media_json, "enqueued_bytes", json_integer((json_int_t)media.enqueued_bytes));
        json_object_set_new(media_json, "last_progress_age_ms",
                            json_integer(media.last_progress_ms ?
                                         (json_int_t)(now_ms - media.last_progress_ms) : 0));
        json_object_set_new(media_json, "writer_failed", json_boolean(media.writer_failed));
        json_object_set_new(media_json, "in_flight_bytes", json_integer((json_int_t)media.in_flight_bytes));
        json_object_set_new(media_json, "unknown_bytes", json_integer((json_int_t)media.unknown_bytes));
        json_object_set_new(media_json, "unobserved_bytes", json_integer((json_int_t)media_unobserved));
        json_object_set_new(media_json, "lock", json_pack("{s:b,s:I,s:I,s:I,s:I,s:I}",
            "blocked", media.lock_blocked,
            "timeouts", (json_int_t)media.lock_timeouts,
            "wait_max_us", (json_int_t)media.lock_wait_max_us,
            "wait_overrun_max_us", (json_int_t)media.lock_wait_overrun_max_us,
            "dropped_bytes", (json_int_t)media.lock_dropped_bytes,
            "dropped_packets", (json_int_t)media.lock_dropped_packets));
        /* sent_bytes counts hand-over to the local SRT send buffer only. */
        json_object_set_new(media_json, "srt_accepted_bytes", json_integer((json_int_t)media.sent_bytes));
        json_t *publish = json_pack("{s:b,s:I,s:I,s:I,s:I,s:I,s:I,s:I,s:I,s:I,s:I,s:I}",
            "active", media.transport_active,
            "sent_packets", (json_int_t)media.sent_packets,
            "sent_wire_bytes", (json_int_t)media.sent_wire_bytes,
            "lost_packets", (json_int_t)media.lost_packets,
            "retransmitted_packets", (json_int_t)media.retransmitted_packets,
            "sender_drop_events", (json_int_t)media.sender_drop_events,
            "sender_dropped_bytes", (json_int_t)media.sender_dropped_bytes,
            "send_buffer_packets", (json_int_t)media.send_buffer_packets,
            "send_buffer_bytes", (json_int_t)media.send_buffer_bytes,
            "confirmed_closes", (json_int_t)media.confirmed_closes,
            "incomplete_closes", (json_int_t)media.incomplete_closes,
            "unconfirmed_packets", (json_int_t)media.unconfirmed_packets);
        if (publish) json_object_set_new(media_json, "transport", publish);
    }
    /* Reported only; a DVR problem never changes readiness or the exit code. */
    if (cfg.dvr_sink_enabled && sinks) {
        DvrSinkStats dvr = dvr_final_stats;
        if (dvr_sink) dvr_sink_snapshot(dvr_sink, &dvr);
        json_t *dvr_json = json_pack("{s:s,s:b,s:b,s:I,s:I,s:I,s:I,s:I,s:I,s:I,s:I,s:I}",
            "health", !dvr.process_alive ? "Error" :
                      !dvr.connected || dvr.dropped_bytes ? "Degraded" : "Healthy",
            "process_alive", dvr.process_alive, "connected", dvr.connected,
            "offered_bytes", (json_int_t)dvr.offered_bytes,
            "sent_bytes", (json_int_t)dvr.sent_bytes,
            "dropped_bytes", (json_int_t)dvr.dropped_bytes,
            "dropped_messages", (json_int_t)dvr.dropped_messages,
            "connections", (json_int_t)dvr.connections, "errors", (json_int_t)dvr.errors,
            "queue_capacity_bytes", (json_int_t)dvr.capacity_bytes,
            "queue_occupancy_bytes", (json_int_t)dvr.occupancy_bytes,
            "queue_high_water_bytes", (json_int_t)dvr.high_water_bytes);
        if (dvr_json) json_object_set_new(sinks, "dvr", dvr_json);
    }
    if (file && media_json && sinks) {
        json_object_set_new(sinks, "file", file);
        json_object_set_new(sinks, "media", media_json);
        json_object_set_new(h, "sinks", sinks);
    } else { if (file) json_decref(file); if (media_json) json_decref(media_json); if (sinks) json_decref(sinks); }
    json_t *transport = json_pack("{s:b,s:I,s:I,s:I,s:I,s:I,s:I,s:I,s:I,s:f,s:f,s:I,s:I,s:I,s:I,s:I,s:I}",
        "active", valid, "connection_index", (json_int_t)source_connection_index,
        "connection_received_packets", valid ? (json_int_t)stats.pktRecvTotal : 0,
        "connection_received_wire_bytes", valid ? (json_int_t)stats.byteRecvTotal : 0,
        "connection_detected_loss_packets", valid ? (json_int_t)stats.pktRcvLossTotal : 0,
        "connection_unrecoverable_drop_packets", valid ? (json_int_t)stats.pktRcvDropTotal : 0,
        "connection_retransmitted_packets", valid ? (json_int_t)stats.pktRcvRetrans : 0,
        "receive_buffer_bytes", valid ? (json_int_t)stats.byteRcvBuf : 0,
        "receive_buffer_ms", valid ? (json_int_t)stats.msRcvBuf : 0,
        "rtt_ms", valid ? stats.msRTT : 0.0,
        "receive_mbps", valid ? stats.mbpsRecvRate : 0.0,
        "connection_duration_ms", valid ? (json_int_t)stats.msTimeStamp : 0,
        "runtime_session_received_packets", (json_int_t)(session_recv_packets + (valid ? stats.pktRecvTotal : 0)),
        "runtime_session_received_wire_bytes", (json_int_t)(session_recv_wire_bytes + (valid ? stats.byteRecvTotal : 0)),
        "runtime_session_detected_loss_packets", (json_int_t)(session_loss_events + (valid ? stats.pktRcvLossTotal : 0)),
        "runtime_session_unrecoverable_drop_packets", (json_int_t)(session_dropped_packets + (valid ? stats.pktRcvDropTotal : 0)),
        "runtime_session_retransmitted_packets", (json_int_t)(session_retrans_packets + (valid ? stats.pktRcvRetrans : 0)));
    if (transport) json_object_set_new(h, "srt_transport", transport);
    if (transport) json_object_set_new(transport, "last_connection_stats_complete",
                                       json_boolean(last_srt_complete));
    if (json_dump_file(h, tmp, JSON_COMPACT) == 0) rename(tmp, cfg.health);
    json_decref(h);
}
static const char *str(json_t *o, const char *key) {
    json_t *v = json_object_get(o, key);
    return json_is_string(v) ? json_string_value(v) : NULL;
}
static int integer(json_t *o, const char *key, int def) {
    json_t *v = json_object_get(o, key);
    if (!json_is_integer(v)) return def;
    json_int_t n = json_integer_value(v);
    return n >= INT32_MIN && n <= INT32_MAX ? (int)n : def;
}
static int boolean(json_t *o, const char *key, int def) {
    json_t *v = json_object_get(o, key);
    return json_is_boolean(v) ? json_is_true(v) : def;
}
static int copy(char *dst, size_t cap, const char *src) {
    if (!src || strlen(src) >= cap) return -1;
    memcpy(dst, src, strlen(src) + 1);
    return 0;
}
static const char *safe_string(json_t *o, const char *key) {
    json_t *v = json_object_get(o, key);
    if (!json_is_string(v)) return NULL;
    const char *s = json_string_value(v);
    return strlen(s) == json_string_length(v) ? s : NULL;
}
static int parse_cidr(const char *text, Cidr *out) {
    char ip[64]; const char *slash = strchr(text, '/');
    if (!slash || (size_t)(slash - text) >= sizeof ip) return -1;
    memcpy(ip, text, (size_t)(slash - text)); ip[slash - text] = 0;
    const char *prefix = slash + 1;
    if (!*prefix || (prefix[0] == '0' && prefix[1])) return -1;
    for (const char *p = prefix; *p; ++p) if (*p < '0' || *p > '9') return -1;
    char *end = NULL; long bits = strtol(slash + 1, &end, 10);
    if (!end || end == slash + 1 || *end || bits < 0 || bits > 32 || inet_pton(AF_INET, ip, &out->network) != 1) return -1;
    out->prefix = (int)bits;
    return 0;
}
static int load_config(const char *path) {
    json_error_t err; json_t *root = json_load_file(path, JSON_REJECT_DUPLICATES, &err);
    if (!json_is_object(root)) return -1;
    const char *channel = safe_string(root, "channel_id"), *mode = safe_string(root, "mode");
    const char *policy = safe_string(root, "stream_id_policy"), *bind = safe_string(root, "bind_host");
    const char *remote = safe_string(root, "remote_host"), *expected = safe_string(root, "expected_stream_id");
    const char *outgoing = safe_string(root, "outgoing_stream_id"), *output = safe_string(root, "test_output_path");
    const char *health = safe_string(root, "health_path"), *secret = safe_string(root, "passphrase_file");
    int bad = copy(cfg.channel, sizeof cfg.channel, channel) || !cfg.channel[0] ||
        copy(cfg.mode, sizeof cfg.mode, mode) ||
        (strcmp(cfg.mode, "listener") && strcmp(cfg.mode, "caller")) ||
        copy(cfg.policy, sizeof cfg.policy, policy) ||
        (strcmp(cfg.policy, "disabled") && strcmp(cfg.policy, "optional") && strcmp(cfg.policy, "required")) ||
        copy(cfg.bind_host, sizeof cfg.bind_host, bind) ||
        copy(cfg.output, sizeof cfg.output, output) ||
        copy(cfg.health, sizeof cfg.health, health);
    if (remote && copy(cfg.remote_host, sizeof cfg.remote_host, remote)) bad = 1;
    if (expected && copy(cfg.expected, sizeof cfg.expected, expected)) bad = 1;
    if (outgoing && copy(cfg.outgoing, sizeof cfg.outgoing, outgoing)) bad = 1;
    if (secret && copy(cfg.secret_file, sizeof cfg.secret_file, secret)) bad = 1;
    const char *required_strings[] = {"channel_id", "mode", "stream_id_policy", "bind_host", "test_output_path", "health_path"};
    for (size_t i = 0; i < sizeof required_strings / sizeof required_strings[0]; ++i)
        if (!safe_string(root, required_strings[i])) bad = 1;
    const char *optional_strings[] = {"remote_host", "expected_stream_id", "outgoing_stream_id", "passphrase_file"};
    for (size_t i = 0; i < sizeof optional_strings / sizeof optional_strings[0]; ++i) {
        json_t *v = json_object_get(root, optional_strings[i]);
        if (v && !json_is_null(v) && !safe_string(root, optional_strings[i])) bad = 1;
    }
    cfg.enabled = boolean(root, "enabled", -1);
    cfg.encryption = boolean(root, "encryption", -1);
    int allow_public_cidr = boolean(root, "allow_public_cidr", 0);
    json_t *public_value = json_object_get(root, "allow_public_cidr");
    if (public_value && !json_is_boolean(public_value)) bad = 1;
    cfg.bind_port = integer(root, "bind_port", -1);
    cfg.remote_port = integer(root, "remote_port", -1);
    cfg.latency = integer(root, "latency_ms", -1);
    cfg.revision = integer(root, "configuration_revision", -1);
    json_t *max_value = json_object_get(root, "max_output_bytes");
    json_int_t max_bytes = json_is_integer(max_value) ? json_integer_value(max_value) : -1;
    cfg.max_output_bytes = max_bytes >= 0 ? (uint64_t)max_bytes : 0;
    json_t *free_value = json_object_get(root, "min_free_bytes");
    if (free_value && (!json_is_integer(free_value) || json_integer_value(free_value) < 0 ||
                       (uint64_t)json_integer_value(free_value) > MAX_MIN_FREE)) bad = 1;
    cfg.min_free_bytes = free_value && !bad ? (uint64_t)json_integer_value(free_value) : DEFAULT_MIN_FREE;
    json_t *retry = json_object_get(root, "reconnect_policy");
    cfg.retry_initial = integer(retry, "initial_ms", -1);
    cfg.retry_max = integer(retry, "max_ms", -1);
    /* Optional hard bound on dial passes. Absent means the long-standing unlimited retry. */
    cfg.retry_attempts = 0;
    json_t *attempts = retry ? json_object_get(retry, "max_attempts") : NULL;
    if (attempts && (!json_is_integer(attempts) || json_integer_value(attempts) < 1 ||
                     json_integer_value(attempts) > 1000)) bad = 1;
    else if (attempts) cfg.retry_attempts = (int)json_integer_value(attempts);
    cfg.test_output_delay_ms = integer(root, "test_output_delay_ms", 0);
    cfg.test_write_chunk_bytes = integer(root, "test_write_chunk_bytes", 1456);
    cfg.test_accept_delay_ms = integer(root, "test_accept_delay_ms", 0);
    cfg.test_accept_option_fault = integer(root, "test_accept_option_fault", 0);
    cfg.output_queue_bytes = integer(root, "output_queue_bytes", 4194304);
    cfg.file_sink_enabled = boolean(root, "file_sink_enabled", 1);
    cfg.file_sink_required = boolean(root, "file_sink_required", 1);
    json_t *media = json_object_get(root, "media_sink");
    cfg.media_sink_enabled = boolean(media, "enabled", 0);
    cfg.media_sink_required = boolean(media, "required", 0);
    cfg.media.port = integer(media, "port", -1);
    cfg.media.queue_bytes = integer(media, "queue_bytes", 4194304);
    cfg.media.latency_ms = cfg.latency;
    if (media && !json_is_object(media)) bad = 1;
    if (cfg.media_sink_enabled) {
        if (copy(cfg.media.host, sizeof cfg.media.host, safe_string(media, "host")) ||
            copy(cfg.media.path, sizeof cfg.media.path, safe_string(media, "path")) ||
            copy(cfg.media.user, sizeof cfg.media.user, safe_string(media, "user")) ||
            copy(cfg.media.password_file, sizeof cfg.media.password_file,
                 safe_string(media, "password_file"))) bad = 1;
    }
    json_t *dvr = json_object_get(root, "dvr_sink");
    if (dvr) {
        const char *dvr_key; json_t *dvr_value;
        if (!json_is_object(dvr)) bad = 1;
        else json_object_foreach(dvr, dvr_key, dvr_value)
            if (strcmp(dvr_key, "enabled") && strcmp(dvr_key, "socket_path") &&
                strcmp(dvr_key, "queue_bytes")) bad = 1;
        cfg.dvr_sink_enabled = boolean(dvr, "enabled", 0);
        cfg.dvr.queue_bytes = integer(dvr, "queue_bytes", 8388608);
        if (!json_is_boolean(json_object_get(dvr, "enabled"))) bad = 1;
        if (cfg.dvr_sink_enabled &&
            (copy(cfg.dvr.socket_path, sizeof cfg.dvr.socket_path, safe_string(dvr, "socket_path")) ||
             cfg.dvr.socket_path[0] != '/' ||
             (cfg.dvr.queue_bytes != 1048576 && cfg.dvr.queue_bytes != 4194304 &&
              cfg.dvr.queue_bytes != 8388608 && cfg.dvr.queue_bytes != 33554432))) bad = 1;
    }
    json_t *cidrs = json_object_get(root, "allowed_cidrs");
    if (!json_is_array(cidrs) || json_array_size(cidrs) > 32) bad = 1;
    else for (size_t i = 0; i < json_array_size(cidrs); ++i) {
        json_t *entry = json_array_get(cidrs, i);
        if (!json_is_string(entry) ||
            json_string_length(entry) != strlen(json_string_value(entry)) ||
            parse_cidr(json_string_value(entry), &cfg.cidrs[cfg.cidr_count])) bad = 1;
        else {
            if (cfg.cidrs[cfg.cidr_count].prefix == 0 && !allow_public_cidr) bad = 1;
            ++cfg.cidr_count;
        }
    }
    if (cfg.enabled < 0 || cfg.encryption < 0 ||
        cfg.file_sink_enabled < 0 || cfg.file_sink_required < 0 ||
        cfg.media_sink_enabled < 0 || cfg.media_sink_required < 0 ||
        (cfg.file_sink_required && !cfg.file_sink_enabled) ||
        (cfg.media_sink_required && !cfg.media_sink_enabled) ||
        !json_is_object(retry) ||
        cfg.latency < 20 || cfg.latency > 8000 ||
        cfg.revision < 1 || cfg.retry_initial < 100 || cfg.retry_max < cfg.retry_initial || cfg.retry_max > 60000 ||
        cfg.bind_port < 0 || cfg.bind_port > 65535 || cfg.max_output_bytes < 188 || cfg.max_output_bytes > MAX_OUTPUT_LIMIT ||
        cfg.test_output_delay_ms < 0 || cfg.test_output_delay_ms > 1000 ||
        cfg.test_write_chunk_bytes < 1 || cfg.test_write_chunk_bytes > 1456 ||
        cfg.test_accept_delay_ms < 0 || cfg.test_accept_delay_ms > 2000 ||
        cfg.test_accept_option_fault < 0 || cfg.test_accept_option_fault > 1 ||
        (cfg.output_queue_bytes != 1048576 && cfg.output_queue_bytes != 4194304 &&
         cfg.output_queue_bytes != 8388608)) bad = 1;
    json_t *delay_value = json_object_get(root, "test_output_delay_ms");
    json_t *chunk_value = json_object_get(root, "test_write_chunk_bytes");
    json_t *accept_delay_value = json_object_get(root, "test_accept_delay_ms");
    json_t *accept_fault_value = json_object_get(root, "test_accept_option_fault");
#ifndef KLIPER_TEST_HOOKS
    if (delay_value || chunk_value || accept_delay_value || accept_fault_value) bad = 1;
#endif
    if ((accept_delay_value && !json_is_integer(accept_delay_value)) ||
        (accept_fault_value && !json_is_integer(accept_fault_value))) bad = 1;
    json_t *queue_value = json_object_get(root, "output_queue_bytes");
    if ((delay_value && !json_is_integer(delay_value)) ||
        (chunk_value && !json_is_integer(chunk_value)) ||
        (queue_value && !json_is_integer(queue_value))) bad = 1;
    json_t *file_enabled = json_object_get(root, "file_sink_enabled");
    json_t *file_required = json_object_get(root, "file_sink_required");
    if ((file_enabled && !json_is_boolean(file_enabled)) ||
        (file_required && !json_is_boolean(file_required))) bad = 1;
    if (json_is_object(media)) {
        const char *media_keys[] = {"enabled", "required", "host", "port", "path", "user",
                                    "password_file", "queue_bytes"};
        const char *media_key; json_t *media_value;
        json_object_foreach(media, media_key, media_value) {
            int known = 0;
            for (size_t i = 0; i < sizeof media_keys / sizeof media_keys[0]; ++i)
                if (!strcmp(media_key, media_keys[i])) known = 1;
            if (!known) bad = 1;
        }
        if (!json_is_boolean(json_object_get(media, "enabled")) ||
            (json_object_get(media, "required") && !json_is_boolean(json_object_get(media, "required"))) ||
            (json_object_get(media, "port") && !json_is_integer(json_object_get(media, "port"))) ||
            (json_object_get(media, "queue_bytes") && !json_is_integer(json_object_get(media, "queue_bytes")))) bad = 1;
    }
    if (cfg.media_sink_enabled) {
        if (!cfg.media.host[0] || !cfg.media.path[0] || !cfg.media.user[0] ||
            cfg.media.password_file[0] != '/' || cfg.media.port < 1 || cfg.media.port > 65535 ||
            (cfg.media.queue_bytes != 1048576 && cfg.media.queue_bytes != 4194304 &&
             cfg.media.queue_bytes != 8388608)) bad = 1;
        for (const char *p = cfg.media.path; *p; ++p)
            if (!((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z') ||
                  (*p >= '0' && *p <= '9') || *p == '-' || *p == '_')) bad = 1;
        for (const char *p = cfg.media.user; *p; ++p)
            if (!((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z') ||
                  (*p >= '0' && *p <= '9') || *p == '-' || *p == '_')) bad = 1;
    }
    if (!strcmp(cfg.mode, "listener")) {
        if (cfg.bind_port == 0 || cfg.remote_host[0] || cfg.remote_port != -1 || cfg.outgoing[0] ||
            (!strcmp(cfg.policy, "disabled") && cfg.expected[0]) ||
            (strcmp(cfg.policy, "disabled") && !cfg.expected[0])) bad = 1;
    } else if (!cfg.remote_host[0] || cfg.remote_port < 1 || cfg.remote_port > 65535 ||
               strcmp(cfg.policy, "disabled") || cfg.expected[0] || cfg.cidr_count) bad = 1;
    if (cfg.retry_attempts && strcmp(cfg.mode, "caller")) bad = 1;
    if (cfg.encryption != !!cfg.secret_file[0]) bad = 1;
    const char *int_keys[] = {"bind_port", "latency_ms", "configuration_revision", "max_output_bytes"};
    for (size_t i = 0; i < sizeof int_keys / sizeof int_keys[0]; ++i)
        if (!json_is_integer(json_object_get(root, int_keys[i]))) bad = 1;
    json_t *remote_port = json_object_get(root, "remote_port");
    if (remote_port && !json_is_null(remote_port) && !json_is_integer(remote_port)) bad = 1;
    if (!json_is_boolean(json_object_get(root, "enabled")) ||
        !json_is_boolean(json_object_get(root, "encryption"))) bad = 1;
    if (!json_is_integer(json_object_get(retry, "initial_ms")) ||
        !json_is_integer(json_object_get(retry, "max_ms"))) bad = 1;
    if (cfg.health[0] != '/' || cfg.output[0] != '/') bad = 1;
    const char *allowed_keys[] = {
        "channel_id", "enabled", "mode", "bind_host", "bind_port", "remote_host", "remote_port",
        "stream_id_policy", "expected_stream_id", "outgoing_stream_id", "latency_ms", "encryption",
        "passphrase_file", "allowed_cidrs", "allow_public_cidr", "reconnect_policy",
        "configuration_revision", "test_output_path", "max_output_bytes", "health_path",
        "output_queue_bytes", "test_output_delay_ms", "test_write_chunk_bytes",
        "test_accept_delay_ms", "test_accept_option_fault",
        "file_sink_enabled", "file_sink_required", "media_sink", "min_free_bytes", "dvr_sink"
    };
    const char *key; json_t *value;
    json_object_foreach(root, key, value) {
        int known = 0;
        for (size_t i = 0; i < sizeof allowed_keys / sizeof allowed_keys[0]; ++i)
            if (!strcmp(key, allowed_keys[i])) known = 1;
        if (!known) bad = 1;
    }
    if (json_is_object(retry)) {
        json_object_foreach(retry, key, value)
            if (strcmp(key, "initial_ms") && strcmp(key, "max_ms") && strcmp(key, "max_attempts")) bad = 1;
    }
    json_decref(root);
    return bad ? -1 : 0;
}
static int allowed(const struct sockaddr *addr) {
    if (!addr || addr->sa_family != AF_INET) return 0;
    uint32_t peer = ntohl(((const struct sockaddr_in *)addr)->sin_addr.s_addr);
    for (int i = 0; i < cfg.cidr_count; ++i) {
        uint32_t mask = cfg.cidrs[i].prefix ? 0xffffffffU << (32 - cfg.cidrs[i].prefix) : 0;
        if ((peer & mask) == (ntohl(cfg.cidrs[i].network.s_addr) & mask)) return 1;
    }
    return 0;
}
static int on_listen(void *opaque, SRTSOCKET ns, int version, const struct sockaddr *peer, const char *id) {
    (void)opaque; (void)version;
    const char *reason = NULL;
    size_t len = id ? strnlen(id, 513) : 0;
    if (!allowed(peer)) reason = "cidr_denied";
    else if (len > 512) reason = "id_too_long";
    else if ((!strcmp(cfg.policy, "disabled") && len) ||
             (!strcmp(cfg.policy, "optional") && len && strcmp(id, cfg.expected)) ||
             (!strcmp(cfg.policy, "required") && (!len || strcmp(id, cfg.expected)))) reason = "stream_id_denied";
    pthread_mutex_lock(&owner_lock);
    if (!reason && owner_phase != IDLE) reason = "source_busy";
    if (!reason) {
        owner_socket = ns;
        owner_phase = RESERVED;
        reserved_at_ms = mono_ms();
    } else {
        rejected++;
        last_reject = reason;
    }
    pthread_mutex_unlock(&owner_lock);
    return reason ? -1 : 0;
}
static int address(const char *host, int port, int passive, struct addrinfo **out) {
    char p[8]; snprintf(p, sizeof p, "%d", port);
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_DGRAM,
                             .ai_flags = passive ? AI_PASSIVE : 0};
    return getaddrinfo(host[0] ? host : NULL, p, &hints, out);
}
static int options(SRTSOCKET sock, int listener) {
    int yes = 1, timeout = 500, connect_timeout = 1000;
    if (srt_setsockflag(sock, SRTO_TRANSTYPE, &(int){SRTT_LIVE}, sizeof(int)) ||
        srt_setsockflag(sock, SRTO_LATENCY, &cfg.latency, sizeof cfg.latency) ||
        srt_setsockflag(sock, SRTO_RCVTIMEO, &timeout, sizeof timeout) ||
        srt_setsockflag(sock, SRTO_CONNTIMEO, &connect_timeout, sizeof connect_timeout) ||
        srt_setsockflag(sock, SRTO_ENFORCEDENCRYPTION, &yes, sizeof yes)) return -1;
    if (!listener && cfg.outgoing[0] && srt_setsockflag(sock, SRTO_STREAMID, cfg.outgoing, (int)strlen(cfg.outgoing))) return -1;
    if (cfg.encryption) {
        char pass[82] = {0}; FILE *f = fopen(cfg.secret_file, "rb");
        if (!f) return -1;
        size_t n = fread(pass, 1, sizeof pass, f);
        int too_long = !feof(f);
        fclose(f);
        if (n && pass[n - 1] == '\n') --n;
        if (n && pass[n - 1] == '\r') --n;
        int result = too_long || n < 10 || n > 79 || memchr(pass, 0, n) != NULL;
        if (!result) result = srt_setsockflag(sock, SRTO_PASSPHRASE, pass, (int)n);
        memset(pass, 0, sizeof pass);
        if (result) return -1;
    }
    return 0;
}

/* One producer and one writer share a fixed-size queue. A distribution overflow
 * drops the new message and records a discontinuity; it never stops ingest. */
static void notify_status(int fd, char code) {
    if (write(fd, &code, 1) != 1) _exit(6);
}
/* Returns 0 if `needed` more bytes fit and still leave the configured reserve
 * free on the file's own filesystem, counting whole blocks; otherwise the writer
 * exit code. Other writers can take space between this check and the write:
 * this is not a quota. */
static int space_refusal(int fd, uint64_t needed) {
    struct statvfs fs;
    if (fstatvfs(fd, &fs)) return EXIT_OUTPUT_RESERVE; /* Unreadable: do not write. */
    uint64_t block = fs.f_frsize ? (uint64_t)fs.f_frsize : 1;
    uint64_t available = (uint64_t)fs.f_bavail * block;
    needed = (needed + block - 1) / block * block;
    if (available < needed) return EXIT_OUTPUT_SPACE;
    return available - needed < cfg.min_free_bytes ? EXIT_OUTPUT_RESERVE : 0;
}
static void output_child(int status_fd, pid_t parent_pid) {
    signal(SIGTERM, SIG_DFL);
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent_pid) _exit(3);
    int fd = open(cfg.output, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW | O_CLOEXEC, 0600);
    struct stat st;
    if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size < 0) {
        notify_status(status_fd, 'E'); _exit(3);
    }
    uint64_t used = (uint64_t)st.st_size;
    if (used > cfg.max_output_bytes) { notify_status(status_fd, 'L'); _exit(EXIT_OUTPUT_LIMIT); }
    if (space_refusal(fd, 0)) { notify_status(status_fd, 'S'); _exit(EXIT_OUTPUT_RESERVE); }
    notify_status(status_fd, 'R');
    unsigned char buf[1456];
    for (;;) {
        queue_lock();
        test_stop_here("/output/fault-stop-file");
        if (!output_queue->size) {
            int stop = atomic_load(&output_queue->stop);
            queue_unlock();
            if (stop) break;
            writer_wait(output_wake_fd, 100);
            continue;
        }
        size_t n = output_queue->size < sizeof buf ? output_queue->size : sizeof buf;
        queue_unlock();
        /* Decide before taking the block, so a refused block stays queued and
         * is counted by the parent. The producer only ever adds to the ring. */
        if ((uint64_t)n > cfg.max_output_bytes - used) _exit(EXIT_OUTPUT_LIMIT);
        int refusal = space_refusal(fd, n);
        if (refusal) _exit(refusal);
        queue_lock();
        size_t first = output_queue->cap - output_queue->head;
        if (first > n) first = n;
        memcpy(buf, output_queue->data + output_queue->head, first);
        memcpy(buf + first, output_queue->data, n - first);
        output_queue->head = (output_queue->head + n) % output_queue->cap;
        output_queue->size -= n;
        output_queue->in_flight = n;
        queue_unlock();
        test_stop_here("/output/fault-stop-file-inflight");
        for (size_t off = 0; off < n;) {
            size_t amount = n - off;
            if (amount > (size_t)cfg.test_write_chunk_bytes) amount = (size_t)cfg.test_write_chunk_bytes;
            ssize_t written = write(fd, buf + off, amount);
            if (written < 0 && errno == EINTR) continue;
            if (written <= 0)
                _exit(written < 0 && (errno == ENOSPC || errno == EDQUOT) ?
                      EXIT_OUTPUT_SPACE : EXIT_OUTPUT_WRITE);
            off += (size_t)written; used += (uint64_t)written;
            queue_lock();
            output_queue->written_bytes += (uint64_t)written;
            output_queue->in_flight -= (uint64_t)written;
            output_queue->last_progress_ms = mono_ms();
            queue_unlock();
        }
        if (cfg.test_output_delay_ms) {
            struct timespec delay = {cfg.test_output_delay_ms / 1000,
                                     (cfg.test_output_delay_ms % 1000) * 1000000L};
            nanosleep(&delay, NULL);
        }
    }
    close(fd); _exit(0);
}
static int output_start(void) {
    size_t bytes = sizeof *output_queue + (size_t)cfg.output_queue_bytes;
    output_queue = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (output_queue == MAP_FAILED) { output_queue = NULL; return -1; }
    memset(output_queue, 0, sizeof *output_queue);
    output_queue->cap = (size_t)cfg.output_queue_bytes;
    output_queue->last_progress_ms = mono_ms();
    pthread_mutexattr_t ma;
    pthread_mutexattr_init(&ma); pthread_mutexattr_setpshared(&ma, PTHREAD_PROCESS_SHARED);
    pthread_mutexattr_setrobust(&ma, PTHREAD_MUTEX_ROBUST);
    pthread_mutex_init(&output_queue->lock, &ma); pthread_mutexattr_destroy(&ma);
    output_view.cap = output_queue->cap;
    output_view.last_progress_ms = output_queue->last_progress_ms;
    output_wake_fd = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
    if (output_wake_fd < 0) return -1;
    int status[2];
    if (pipe(status)) return -1;
    pid_t parent_pid = getpid();
    output_pid = fork();
    if (output_pid < 0) return -1;
    if (output_pid == 0) {
        close(status[0]); output_child(status[1], parent_pid);
    }
    close(status[1]);
    char ready = 0;
    ssize_t got = read(status[0], &ready, 1);
    if (got == 1 && (ready == 'L' || ready == 'S')) {
        /* No room for the test file: keep ingest and distribution running. */
        close(status[0]); waitpid(output_pid, NULL, 0); output_pid = -1;
        output_failed = 1;
        output_reason = ready == 'L' ? "output_limit" : "output_reserve";
        log_event("file_sink_stopped", output_reason);
        return 0;
    }
    if (got != 1 || ready != 'R') {
        close(status[0]); waitpid(output_pid, NULL, 0); output_pid = -1; return -1;
    }
    writer_alive = 1;
    output_status = status[0];
    fcntl(output_status, F_SETFL, fcntl(output_status, F_GETFL) | O_NONBLOCK);
    return 0;
}
static void log_output_loss(const char *reason) {
    if (mono_ms() - last_output_log_ms >= 5000) {
        log_event("output_discontinuity", reason);
        last_output_log_ms = mono_ms();
    }
}
static int output_enqueue(const unsigned char *data, size_t n) {
    if (!producer_lock()) {
        if (lock_drop(&output_guard, n)) log_output_loss("lock_timeout");
        return 1;
    }
    output_guard.dropping = 0;
    if (output_failed || n > output_queue->cap - output_queue->size) {
        output_queue->dropped_bytes += n;
        output_queue->dropped_packets++;
        if (!output_dropping) output_queue->discontinuities++;
        queue_unlock();
        if (!output_dropping) log_output_loss("queue_overflow");
        output_dropping = 1;
        return 1;
    }
    int wake = output_queue->size == 0;
    size_t first = output_queue->cap - output_queue->tail;
    if (first > n) first = n;
    memcpy(output_queue->data + output_queue->tail, data, first);
    memcpy(output_queue->data, data + first, n - first);
    output_queue->tail = (output_queue->tail + n) % output_queue->cap;
    output_queue->size += n;
    if (output_queue->size > output_queue->high_water) output_queue->high_water = output_queue->size;
    int recovered = output_dropping && output_queue->size < output_queue->cap / 2;
    queue_unlock();
    if (wake) writer_wake(output_wake_fd);
    if (recovered) {
        if (mono_ms() - last_output_log_ms >= 5000) {
            log_event("output_recovered", "queue_draining");
            last_output_log_ms = mono_ms();
        }
        output_dropping = 0;
    }
    return 0;
}
/* Returns a reason once, when the writer is first found to have exited. */
static const char *output_check(void) {
    int status = 0;
    if (output_pid <= 0 || waitpid(output_pid, &status, WNOHANG) != output_pid) return NULL;
    output_pid = -1; writer_alive = 0; output_failed = 1;
    int code = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
    output_reason = code == EXIT_OUTPUT_LIMIT ? "output_limit" :
                    code == EXIT_OUTPUT_SPACE ? "output_no_space" :
                    code == EXIT_OUTPUT_RESERVE ? "output_reserve" :
                    code == EXIT_OUTPUT_WRITE ? "output_write_failed" : "output_process_exited";
    /* A writer that exited by itself left an exact in-flight count. */
    output_settle(!WIFEXITED(status), "writer_exited_unwritten_bytes");
    return output_reason;
}
/* Returns an error only when the whole gateway has to stop. Running out of the
 * configured capacity stops the File Sink alone, even when it is required. */
static const char *active_output_check(void) {
    const char *file_error = cfg.file_sink_enabled ? output_check() : NULL;
    if (media_sink && media_sink_check(media_sink)) log_event("media_sink_failed", "writer_exited");
    if (dvr_sink && dvr_sink_check(dvr_sink)) log_event("dvr_sink_failed", "writer_exited");
    if (!file_error) return NULL;
    log_event("file_sink_stopped", file_error);
    int capacity = !strcmp(file_error, "output_limit") || !strcmp(file_error, "output_no_space") ||
                   !strcmp(file_error, "output_reserve");
    if (capacity || !cfg.file_sink_required) return NULL;
    output_fatal = 1;
    return file_error;
}
static int output_stop(void) {
    if (output_status >= 0) close(output_status);
    if (output_queue) {
        atomic_store(&output_queue->stop, 1);
        writer_wake(output_wake_fd);
    }
    int killed = 0;
    if (output_pid > 0) {
        int exited = 0, status = 0;
        for (int i = 0; i < 60; ++i) {
            pid_t result = waitpid(output_pid, &status, WNOHANG);
            if (result == output_pid) {
                exited = 1;
                if (!WIFEXITED(status) || WEXITSTATUS(status)) output_failed = 1;
                killed = !WIFEXITED(status);
                break;
            }
            if (result < 0 && errno == ECHILD) { exited = killed = 1; output_failed = 1; break; }
            struct timespec t = {0, 50000000}; nanosleep(&t, NULL);
        }
        if (!exited) {
            kill(output_pid, SIGKILL);
            waitpid(output_pid, NULL, 0);
            killed = output_failed = 1;
            log_event("output_discontinuity", "writer_shutdown_timeout");
        }
    }
    writer_alive = 0;
    output_settle(killed, "shutdown_unwritten_bytes");
    if (output_failed) set_state("Error", "output_incomplete");
    health_write(SRT_INVALID_SOCK);
    if (output_queue) munmap(output_queue, sizeof *output_queue + (size_t)cfg.output_queue_bytes);
    output_queue = NULL;
    return output_failed ? -1 : 0;
}
static int receive_stream(SRTSOCKET sock) {
    char buf[1456];
    output_dropping = 0;
    if (media_sink) media_sink_source_boundary(media_sink);
    dvr_sink_source_boundary(dvr_sink);
    source_connection_index++;
    memset(&last_srt_stats, 0, sizeof last_srt_stats);
    last_srt_valid = 0;
    last_srt_complete = 1;
    connected_at = time(NULL);
    set_state("Connected", "accepted");
    while (!stopping) {
        lock_budget.deadline_us = 0;
        if (mono_ms() - last_output_check_ms >= 500) {
            last_output_check_ms = mono_ms();
            const char *output_error = active_output_check();
            if (output_error) { set_state("Error", output_error); break; }
        }
        int n = srt_recvmsg2(sock, buf, sizeof buf, NULL);
        if (n < 0) {
            if (srt_getsockstate(sock) == SRTS_CONNECTED) { health_write(sock); continue; }
            break;
        }
        if (!n) continue;
        lock_budget.deadline_us = 0;
        received_bytes += (uint64_t)n; last_packet = time(NULL);
        if (cfg.file_sink_enabled) output_enqueue((const unsigned char *)buf, (size_t)n);
        if (media_sink) {
            int queued = media_sink_enqueue(media_sink, (const unsigned char *)buf, (size_t)n);
            if (queued > 0 && mono_ms() - last_media_log_ms >= 5000) {
                log_event(queued == 2 ? "media_recovered" : "media_discontinuity",
                          queued == 2 ? "queue_draining" :
                          queued == 3 ? "lock_timeout" : "queue_overflow");
                last_media_log_ms = mono_ms();
            }
        }
        if (dvr_sink) dvr_sink_enqueue(dvr_sink, (const unsigned char *)buf, (size_t)n);
        health_write(sock);
    }
    SRT_TRACEBSTATS final_stats = {0};
    int complete = srt_bstats(sock, &final_stats, 0) == 0;
    if (!complete && last_srt_valid) final_stats = last_srt_stats;
    last_srt_complete = complete;
    if (complete || last_srt_valid) {
        session_recv_packets += (uint64_t)final_stats.pktRecvTotal;
        session_recv_wire_bytes += final_stats.byteRecvTotal;
        session_loss_events += (uint64_t)final_stats.pktRcvLossTotal;
        session_dropped_packets += (uint64_t)final_stats.pktRcvDropTotal;
        session_retrans_packets += (uint64_t)final_stats.pktRcvRetrans;
    }
    connected_at = 0;
    log_event("disconnected", stopping ? "shutdown" : "source_lost");
    return output_fatal ? -1 : 0;
}
static int run_listener(void) {
    struct addrinfo *bind_addr = NULL;
    if (address(cfg.bind_host, cfg.bind_port, 1, &bind_addr)) return -1;
    SRTSOCKET listener = srt_create_socket();
    if (listener == SRT_INVALID_SOCK || options(listener, 1) ||
        srt_listen_callback(listener, on_listen, NULL) ||
        srt_bind(listener, bind_addr->ai_addr, (int)bind_addr->ai_addrlen) || srt_listen(listener, 2)) {
        freeaddrinfo(bind_addr); if (listener != SRT_INVALID_SOCK) srt_close(listener); return -1;
    }
    freeaddrinfo(bind_addr);
    /* Nonblocking accept lets SIGTERM stop the process without a synthetic connection. */
    int no = 0; srt_setsockflag(listener, SRTO_RCVSYN, &no, sizeof no);
    set_state("Listening", "bound"); health_write(SRT_INVALID_SOCK);
    unsigned reported_rejections = 0;
    int options_fatal = 0;
    while (!stopping) {
        lock_budget.deadline_us = 0;
        const char *output_error = active_output_check();
        if (output_error) { set_state("Error", output_error); health_write(SRT_INVALID_SOCK); break; }
        reservation_expire();
        pthread_mutex_lock(&owner_lock);
        unsigned current_rejections = rejected;
        const char *reason = last_reject;
        pthread_mutex_unlock(&owner_lock);
        if (current_rejections != reported_rejections) {
            reported_rejections = current_rejections;
            log_event("rejected", reason);
        }
        health_write(SRT_INVALID_SOCK);
        SRTSOCKET peer = srt_accept(listener, NULL, NULL);
        if (peer == SRT_INVALID_SOCK) { struct timespec t = {0, 100000000}; nanosleep(&t, NULL); continue; }
        pthread_mutex_lock(&owner_lock);
        int owned = owner_phase == RESERVED && owner_socket == peer;
        if (owned) owner_phase = CONNECTED;
        pthread_mutex_unlock(&owner_lock);
        if (!owned) { srt_close(peer); log_event("rejected", "stale_accept"); continue; }
        int yes = 1, timeout = 500;
#ifdef KLIPER_TEST_HOOKS
        /* Widens the window between accept and option setup so a test can break the peer in it. */
        static int accept_delay_spent; /* only the first accepted client is held */
        if (cfg.test_accept_delay_ms && !accept_delay_spent) {
            accept_delay_spent = 1;
            struct timespec pause = {cfg.test_accept_delay_ms / 1000, (cfg.test_accept_delay_ms % 1000) * 1000000L};
            nanosleep(&pause, NULL);
        }
        int forced_option_fault = cfg.test_accept_option_fault;
#else
        int forced_option_fault = 0;
#endif
        if (forced_option_fault || srt_setsockflag(peer, SRTO_RCVSYN, &yes, sizeof yes) ||
            srt_setsockflag(peer, SRTO_RCVTIMEO, &timeout, sizeof timeout)) {
            /* Read the error first: later calls overwrite it. A client that vanished between accept and
             * option setup leaves a broken socket (SRT_ECONNLOST); that is the same event as a stale
             * accept and must not stop the listener. Any other failure on a live socket is fatal and
             * is reported as an error, not as a clean stop. */
            int option_error = forced_option_fault ? SRT_EINVPARAM : srt_getlasterror(NULL);
            SRT_SOCKSTATUS peer_state = srt_getsockstate(peer);
            int peer_gone = !forced_option_fault &&
                            (option_error == SRT_ECONNLOST || peer_state == SRTS_BROKEN ||
                             peer_state == SRTS_CLOSING || peer_state == SRTS_CLOSED ||
                             peer_state == SRTS_NONEXIST);
            srt_close(peer); owner_release(peer);
            if (peer_gone) { log_event("rejected", "peer_gone"); continue; }
            set_state("Error", "socket_options_failed"); options_fatal = 1; break;
        }
        int stream_result = receive_stream(peer);
        srt_close(peer);
        owner_release(peer);
        if (stream_result) break;
        if (!stopping) { set_state("Listening", "source_lost"); health_write(SRT_INVALID_SOCK); }
    }
    srt_close(listener); return (output_fatal || options_fatal) ? -1 : 0;
}
/* The attempt limit is spent. Dial nothing more, keep the local UDP port bound so the slot stays
 * one verifiable invocation, and wait for SIGTERM. The bind may lag the close of the last socket. */
static int hold_exhausted(void) {
    SRTSOCKET idle = SRT_INVALID_SOCK; struct addrinfo *bind_addr = NULL;
    if (!address(cfg.bind_host, cfg.bind_port, 1, &bind_addr)) {
        for (int waited = 0; waited < 5000 && !stopping; waited += 100) {
            idle = srt_create_socket();
            if (idle != SRT_INVALID_SOCK && !options(idle, 0) &&
                !srt_bind(idle, bind_addr->ai_addr, (int)bind_addr->ai_addrlen)) break;
            if (idle != SRT_INVALID_SOCK) srt_close(idle);
            idle = SRT_INVALID_SOCK;
            struct timespec t = {0, 100000000}; nanosleep(&t, NULL);
        }
        freeaddrinfo(bind_addr);
    }
    if (idle == SRT_INVALID_SOCK && !stopping) {
        /* The port could not be held again within the 5 s window: say so, never present it as Exhausted. */
        bind_failures++;
        set_state("BindFailed", "bind_failed");
        health_write(SRT_INVALID_SOCK);
        return -1;
    }
    set_state("Exhausted", "attempt_limit");
    health_write(SRT_INVALID_SOCK);
    while (!stopping) {
        lock_budget.deadline_us = 0;
        const char *output_error = active_output_check();
        if (output_error) { set_state("Error", output_error); health_write(SRT_INVALID_SOCK); break; }
        health_write(SRT_INVALID_SOCK);
        struct timespec t = {0, 100000000}; nanosleep(&t, NULL);
    }
    if (idle != SRT_INVALID_SOCK) srt_close(idle);
    return output_fatal ? -1 : 0;
}
static int run_caller(void) {
    int delay = cfg.retry_initial;
    while (!stopping) {
        lock_budget.deadline_us = 0;
        const char *output_error = active_output_check();
        if (output_error) { set_state("Error", output_error); health_write(SRT_INVALID_SOCK); break; }
        SRTSOCKET sock = srt_create_socket(); struct addrinfo *remote = NULL, *bind_addr = NULL;
        if (sock == SRT_INVALID_SOCK || options(sock, 0)) { if (sock != SRT_INVALID_SOCK) srt_close(sock); return -1; }
        int resolve_error = address(cfg.remote_host, cfg.remote_port, 0, &remote) ||
                            address(cfg.bind_host, cfg.bind_port, 1, &bind_addr);
        if (!resolve_error && srt_bind(sock, bind_addr->ai_addr, (int)bind_addr->ai_addrlen)) resolve_error = 1;
        if (bind_addr) freeaddrinfo(bind_addr);
        dial_passes++;
        int result = -1;
        if (resolve_error) {
            /* No srt_connect() is made, so this is not a connection attempt. */
            bind_failures++;
            if (remote) freeaddrinfo(remote);
            srt_close(sock);
            set_state("BindFailed", "bind_failed");
            health_write(SRT_INVALID_SOCK);
            /* A bounded profile must never look like a successful dial: stop here, exit nonzero. */
            if (cfg.retry_attempts && dial_passes >= (uint64_t)cfg.retry_attempts) return -1;
        } else {
            set_state(reconnect_attempts ? "Reconnecting" : "Connecting", "dial"); health_write(SRT_INVALID_SOCK);
            connect_attempts++;
            result = srt_connect(sock, remote->ai_addr, (int)remote->ai_addrlen);
            freeaddrinfo(remote);
            if (!result) { delay = cfg.retry_initial; if (receive_stream(sock)) { srt_close(sock); break; } }
            else log_event("disconnected", "connect_failed");
            srt_close(sock);
        }
        if (stopping) break;
        if (cfg.retry_attempts && dial_passes >= (uint64_t)cfg.retry_attempts) return hold_exhausted();
        reconnect_attempts++;
        set_state("Reconnecting", "retry_wait"); health_write(SRT_INVALID_SOCK);
        for (int elapsed = 0; elapsed < delay && !stopping; elapsed += 100) {
            struct timespec t = {0, 100000000}; nanosleep(&t, NULL);
            lock_budget.deadline_us = 0;
            output_error = active_output_check();
            if (output_error) { set_state("Error", output_error); stopping = 1; }
            health_write(SRT_INVALID_SOCK);
        }
        if (delay < cfg.retry_max / 2) delay *= 2; else delay = cfg.retry_max;
    }
    return output_fatal ? -1 : 0;
}
int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "--check-health")) {
        json_error_t err; json_t *h = json_load_file(argv[2], 0, &err);
        const char *s = h ? str(h, "state") : NULL;
        json_t *beat = h ? json_object_get(h, "heartbeat_epoch") : NULL;
        json_int_t when = json_is_integer(beat) ? json_integer_value(beat) : 0;
        time_t now = time(NULL);
        json_t *ready = h ? json_object_get(h, "overall_ready") : NULL;
        int ok = s && when <= now && now - when <= 3 &&
                 (!strcmp(s, "Listening") || !strcmp(s, "Connected") || !strcmp(s, "Reconnecting")) &&
                 json_is_true(ready);
        if (h) json_decref(h);
        return ok ? 0 : 1;
    }
    if (argc != 3 || strcmp(argv[1], "--config")) return 2;
    if (load_config(argv[2])) { fputs("invalid gateway configuration\n", stderr); return 2; }
    if (!cfg.enabled) { set_state("Disabled", "configured"); health_write(SRT_INVALID_SOCK); return 0; }
    signal(SIGINT, on_signal); signal(SIGTERM, on_signal);
    signal(SIGPIPE, SIG_IGN);
    if (cfg.file_sink_enabled && output_start()) {
        fputs("gateway file output unavailable\n", stderr); return 3;
    }
    if (cfg.media_sink_enabled && media_sink_start(&media_sink, &cfg.media, &lock_budget)) {
        fputs("gateway media output unavailable\n", stderr);
        if (cfg.file_sink_enabled) output_stop();
        return 3;
    }
    if (cfg.dvr_sink_enabled && dvr_sink_start(&dvr_sink, &cfg.dvr, &lock_budget))
        fputs("gateway DVR output unavailable\n", stderr); /* Ingest continues. */
    if (srt_startup()) return 3;
    srt_setloglevel(LOG_CRIT);
    int rc = !strcmp(cfg.mode, "listener") ? run_listener() : run_caller();
    set_state(rc ? "Error" : "Stopping", rc ? "runtime_failed" : "shutdown");
    process_alive = 0;
    srt_cleanup();
    if (media_sink) {
        if (media_sink_stop(media_sink, &media_final_stats) && cfg.media_sink_required) rc = -1;
        media_sink = NULL;
    }
    if (dvr_sink) {
        dvr_sink_stop(dvr_sink, &dvr_final_stats);
        dvr_sink = NULL;
    }
    if (output_stop() && cfg.file_sink_required) rc = -1;
    return rc ? 3 : 0;
}
