#define _POSIX_C_SOURCE 200809L
#include "media_sink.h"

#include <arpa/inet.h>
#include <errno.h>
#include <netdb.h>
#include <pthread.h>
#include <signal.h>
#include <srt/srt.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    uint64_t sent_packets, sent_wire_bytes, lost_packets, retransmitted_packets;
    uint64_t drop_events, drop_bytes;
} Transport;

struct MediaSink {
    pthread_mutex_t lock;
    int wake_fd;
    atomic_int stop; /* Set without the mutex so shutdown cannot block on it. */
    /* Main process only: lock guard, deferred source boundary, last snapshot. */
    LockGuard guard;
    int boundary_pending;
    MediaSinkStats cache;
    MediaSinkConfig config;
    pid_t pid;
    size_t head, tail, size, high_water;
    uint64_t offered, enqueued, sent, dropped, dropped_packets, discontinuities, reconnects, errors;
    uint64_t source_generation;
    /* Taken from the ring but not yet handed to libsrt; unknown: the writer was
     * killed with them in flight. */
    uint64_t in_flight, unknown_bytes;
    int connected, alive, overflow_active, writer_failed;
    int64_t last_progress_ms;
    /* Statistics of closed publish connections and of the current one. */
    Transport closed, current;
    int transport_active;
    uint64_t send_buffer_packets, send_buffer_bytes;
    uint64_t confirmed_closes, incomplete_closes, unconfirmed_packets;
    unsigned char data[];
};

static int64_t clock_ms(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

/* The previous owner can die midway through a ring mutation. Treat every
 * queued byte as lost and reset indices before making the mutex consistent. */
static void recover_queue(MediaSink *sink, int result) {
    if (result == EOWNERDEAD) {
        size_t recoverable = sink->size <= (size_t)sink->config.queue_bytes ? sink->size :
                             (size_t)sink->config.queue_bytes;
        sink->dropped += recoverable;
        sink->discontinuities++;
        sink->errors++;
        sink->head = sink->tail = sink->size = 0;
        pthread_mutex_consistent(&sink->lock);
    } else if (result) {
        _exit(6);
    }
}
static void lock_queue(MediaSink *sink) { /* Writer process only. */
    recover_queue(sink, pthread_mutex_lock(&sink->lock));
}
static void unlock_queue(MediaSink *sink) { pthread_mutex_unlock(&sink->lock); }

/* Main process only. Returns 1 with the mutex held, 0 if the writer kept it. */
static int producer_lock(MediaSink *sink) {
    int result = bounded_lock(&sink->lock, &sink->guard);
    if (result == ETIMEDOUT) return 0;
    recover_queue(sink, result);
    if (sink->boundary_pending) {
        /* Everything still queued belongs to the previous source. */
        if (sink->size) {
            sink->dropped += sink->size;
            sink->dropped_packets++;
            sink->discontinuities++;
            sink->head = sink->tail = sink->size = 0;
        }
        sink->source_generation++;
        sink->connected = 0;
        sink->boundary_pending = 0;
        writer_wake(sink->wake_fd);
    }
    return 1;
}

static void sleep_ms(int ms) {
    struct timespec delay = {ms / 1000, (ms % 1000) * 1000000L};
    while (nanosleep(&delay, &delay) && errno == EINTR) {}
}

static int read_password(const char *path, char *password, size_t capacity) {
    FILE *file = fopen(path, "rb");
    if (!file) return -1;
    size_t size = fread(password, 1, capacity, file);
    int extra = !feof(file);
    fclose(file);
    if (extra) return -1;
    while (size && (password[size - 1] == '\r' || password[size - 1] == '\n')) --size;
    if (size < 10 || size > 79) return -1;
    for (size_t i = 0; i < size; ++i)
        if (!((password[i] >= 'A' && password[i] <= 'Z') ||
              (password[i] >= 'a' && password[i] <= 'z') ||
              (password[i] >= '0' && password[i] <= '9'))) return -1;
    password[size] = 0;
    return 0;
}

static SRTSOCKET connect_publisher(MediaSink *sink) {
    char password[82] = {0}, stream_id[512] = {0};
    if (read_password(sink->config.password_file, password, sizeof password - 1)) return SRT_INVALID_SOCK;
    int length = snprintf(stream_id, sizeof stream_id, "publish:%s:%s:%s",
                          sink->config.path, sink->config.user, password);
    memset(password, 0, sizeof password);
    if (length < 0 || length >= (int)sizeof stream_id) return SRT_INVALID_SOCK;
    SRTSOCKET socket = srt_create_socket();
    int live = SRTT_LIVE, timeout = 1000, send_timeout = 500, idle_timeout = 3000;
    if (socket == SRT_INVALID_SOCK ||
        srt_setsockflag(socket, SRTO_TRANSTYPE, &live, sizeof live) ||
        srt_setsockflag(socket, SRTO_LATENCY, &sink->config.latency_ms, sizeof sink->config.latency_ms) ||
        srt_setsockflag(socket, SRTO_CONNTIMEO, &timeout, sizeof timeout) ||
        srt_setsockflag(socket, SRTO_SNDTIMEO, &send_timeout, sizeof send_timeout) ||
        srt_setsockflag(socket, SRTO_PEERIDLETIMEO, &idle_timeout, sizeof idle_timeout) ||
        srt_setsockflag(socket, SRTO_STREAMID, stream_id, length)) {
        memset(stream_id, 0, sizeof stream_id);
        if (socket != SRT_INVALID_SOCK) srt_close(socket);
        return SRT_INVALID_SOCK;
    }
    memset(stream_id, 0, sizeof stream_id);
    char port[8];
    snprintf(port, sizeof port, "%d", sink->config.port);
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_DGRAM};
    struct addrinfo *address = NULL;
    if (getaddrinfo(sink->config.host, port, &hints, &address)) {
        srt_close(socket);
        return SRT_INVALID_SOCK;
    }
    int result = srt_connect(socket, address->ai_addr, (int)address->ai_addrlen);
    freeaddrinfo(address);
    if (result) { srt_close(socket); return SRT_INVALID_SOCK; }
    return socket;
}

/* Read SRTO_SNDDATA first: when it is zero, the totals read afterwards include
 * every sender drop that can happen for the data handed over so far. */
static int sample_transport(MediaSink *sink, SRTSOCKET socket, int *dirty) {
    int pending = 0, length = sizeof pending;
    SRT_TRACEBSTATS stats;
    if (srt_getsockflag(socket, SRTO_SNDDATA, &pending, &length) || srt_bstats(socket, &stats, 0))
        return -1;
    lock_queue(sink);
    sink->current.sent_packets = (uint64_t)stats.pktSentTotal;
    sink->current.sent_wire_bytes = stats.byteSentTotal;
    sink->current.lost_packets = (uint64_t)stats.pktSndLossTotal;
    sink->current.retransmitted_packets = (uint64_t)stats.pktRetransTotal;
    sink->current.drop_events = (uint64_t)stats.pktSndDropTotal;
    sink->current.drop_bytes = stats.byteSndDropTotal;
    sink->send_buffer_packets = pending > 0 ? (uint64_t)pending : 0;
    sink->send_buffer_bytes = stats.byteSndBuf > 0 ? (uint64_t)stats.byteSndBuf : 0;
    sink->transport_active = 1;
    unlock_queue(sink);
    if (pending == 0) *dirty = 0;
    return 0;
}

/* Caller holds the lock. A connection whose last sample still had data in the
 * send buffer is incomplete: that data and later drops are unknown. */
static void settle_transport(MediaSink *sink, int confirmed) {
    sink->closed.sent_packets += sink->current.sent_packets;
    sink->closed.sent_wire_bytes += sink->current.sent_wire_bytes;
    sink->closed.lost_packets += sink->current.lost_packets;
    sink->closed.retransmitted_packets += sink->current.retransmitted_packets;
    sink->closed.drop_events += sink->current.drop_events;
    sink->closed.drop_bytes += sink->current.drop_bytes;
    if (confirmed) sink->confirmed_closes++;
    else {
        sink->incomplete_closes++;
        sink->unconfirmed_packets += sink->send_buffer_packets;
    }
    memset(&sink->current, 0, sizeof sink->current);
    sink->send_buffer_packets = sink->send_buffer_bytes = 0;
    sink->transport_active = 0;
}

/* With flush set, wait a bounded time for the peer to acknowledge the send
 * buffer (or for libsrt to drop it, which the statistics then show). */
static void close_publisher(MediaSink *sink, SRTSOCKET *socket, int flush, int *dirty) {
    if (*socket == SRT_INVALID_SOCK) return;
    if (flush) {
        int64_t deadline = clock_ms() + 1000;
        while (!sample_transport(sink, *socket, dirty) && *dirty && clock_ms() < deadline)
            sleep_ms(10);
    }
    lock_queue(sink);
    settle_transport(sink, !*dirty);
    unlock_queue(sink);
    srt_close(*socket);
    *socket = SRT_INVALID_SOCK;
    *dirty = 0;
}

static void drop_buffer(MediaSink *sink, uint64_t generation) {
    lock_queue(sink);
    size_t queued = sink->source_generation == generation ? sink->size : 0;
    size_t lost = queued + (size_t)sink->in_flight;
    sink->in_flight = 0;
    if (lost) {
        sink->dropped += lost;
        sink->dropped_packets++;
        sink->discontinuities++;
    }
    if (queued) sink->head = sink->tail = sink->size = 0;
    sink->connected = 0;
    sink->errors++;
    unlock_queue(sink);
}

static void worker(MediaSink *sink, pid_t parent_pid) {
    signal(SIGTERM, SIG_DFL);
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent_pid) _exit(4);
    if (srt_startup()) _exit(4);
    srt_setloglevel(LOG_CRIT);
    SRTSOCKET socket = SRT_INVALID_SOCK;
    int retry_ms = 200, ever_connected = 0;
    int boundary_reconnect = 0, dirty = 0;
    int64_t sampled_ms = 0;
    uint64_t generation = 0;
    unsigned char buffer[1316];
    for (;;) {
        lock_queue(sink);
        test_stop_here("/output/fault-stop-media");
        /* Stop drains what is queued, as long as there is a connection. */
        int done = atomic_load(&sink->stop) && (!sink->size || socket == SRT_INVALID_SOCK);
        int changed = sink->source_generation != generation;
        if (changed) generation = sink->source_generation;
        unlock_queue(sink);
        if (done) break;
        if (changed) {
            close_publisher(sink, &socket, 1, &dirty);
            lock_queue(sink); sink->connected = 0; unlock_queue(sink);
            boundary_reconnect = 1;
        }
        if (socket == SRT_INVALID_SOCK) {
            socket = connect_publisher(sink);
            if (socket == SRT_INVALID_SOCK) {
                lock_queue(sink); sink->errors++; sink->reconnects++; sink->connected = 0; unlock_queue(sink);
                for (int waited = 0; waited < retry_ms; waited += 50) {
                    if (atomic_load(&sink->stop)) break;
                    sleep_ms(50);
                }
                if (retry_ms < 2000) retry_ms *= 2;
                continue;
            }
            lock_queue(sink);
            if (ever_connected && !boundary_reconnect && sink->size) {
                sink->dropped += sink->size;
                sink->dropped_packets++;
                sink->discontinuities++;
                sink->head = sink->tail = sink->size = 0;
            }
            sink->connected = 1;
            sink->reconnects += ever_connected != 0;
            unlock_queue(sink);
            ever_connected = 1;
            boundary_reconnect = 0;
            retry_ms = 200;
        }
        if (clock_ms() - sampled_ms >= 100) {
            sampled_ms = clock_ms();
            int failed = sample_transport(sink, socket, &dirty);
            if (failed || srt_getsockstate(socket) != SRTS_CONNECTED) {
                /* An idle peer may close a fully acknowledged connection; that
                 * is reopened quietly. Anything else is a failed connection. */
                if (dirty) {
                    lock_queue(sink); sink->errors++; sink->connected = 0; unlock_queue(sink);
                } else boundary_reconnect = 1;
                close_publisher(sink, &socket, 0, &dirty);
                continue;
            }
        }
        lock_queue(sink);
        if (generation != sink->source_generation || !sink->size) {
            int idle = generation == sink->source_generation && !atomic_load(&sink->stop);
            unlock_queue(sink);
            /* Wake at least every 100 ms so late sender drops are still sampled. */
            if (idle) writer_wait(sink->wake_fd, 100);
            continue;
        }
        size_t amount = sink->size < sizeof buffer ? sink->size : sizeof buffer;
        size_t first = (size_t)sink->config.queue_bytes - sink->head;
        if (first > amount) first = amount;
        memcpy(buffer, sink->data + sink->head, first);
        memcpy(buffer + first, sink->data, amount - first);
        sink->head = (sink->head + amount) % (size_t)sink->config.queue_bytes;
        sink->size -= amount;
        sink->in_flight = amount;
        unlock_queue(sink);
        test_stop_here("/output/fault-stop-media-inflight");
        int sent = srt_sendmsg2(socket, (const char *)buffer, (int)amount, NULL);
        if (sent != (int)amount) {
            drop_buffer(sink, generation);
            dirty = 1;
            close_publisher(sink, &socket, 0, &dirty);
            continue;
        }
        dirty = 1;
        lock_queue(sink);
        sink->sent += amount;
        sink->in_flight = 0;
        sink->last_progress_ms = clock_ms();
        unlock_queue(sink);
    }
    close_publisher(sink, &socket, 1, &dirty);
    lock_queue(sink); sink->connected = 0; sink->alive = 0; unlock_queue(sink);
    srt_cleanup();
    _exit(0);
}

int media_sink_start(MediaSink **out, const MediaSinkConfig *config, LockBudget *budget) {
    size_t bytes = sizeof(MediaSink) + (size_t)config->queue_bytes;
    MediaSink *sink = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (sink == MAP_FAILED) return -1;
    memset(sink, 0, sizeof *sink);
    sink->config = *config;
    sink->guard.budget = budget;
    sink->alive = 1;
    sink->last_progress_ms = clock_ms();
    sink->cache.process_alive = 1;
    sink->cache.capacity_bytes = (size_t)config->queue_bytes;
    pthread_mutexattr_t mutex_attrs;
    pthread_mutexattr_init(&mutex_attrs);
    pthread_mutexattr_setpshared(&mutex_attrs, PTHREAD_PROCESS_SHARED);
    pthread_mutexattr_setrobust(&mutex_attrs, PTHREAD_MUTEX_ROBUST);
    pthread_mutex_init(&sink->lock, &mutex_attrs);
    pthread_mutexattr_destroy(&mutex_attrs);
    sink->wake_fd = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
    if (sink->wake_fd < 0) { munmap(sink, bytes); return -1; }
    pid_t parent_pid = getpid();
    /* The struct is shared with the child: only the parent may store the PID. */
    pid_t child = fork();
    if (child < 0) { close(sink->wake_fd); munmap(sink, bytes); return -1; }
    if (!child) worker(sink, parent_pid);
    sink->pid = child;
    *out = sink;
    return 0;
}

int media_sink_enqueue(MediaSink *sink, const unsigned char *data, size_t len) {
    if (!producer_lock(sink)) return lock_drop(&sink->guard, len) ? 3 : -1;
    sink->guard.dropping = 0;
    sink->offered += len;
    if (!sink->alive || len > (size_t)sink->config.queue_bytes - sink->size) {
        sink->dropped += len;
        sink->dropped_packets++;
        int first_drop = !sink->overflow_active;
        if (first_drop) sink->discontinuities++;
        sink->overflow_active = 1;
        unlock_queue(sink);
        return first_drop ? 1 : -1;
    }
    int wake = sink->size == 0;
    size_t first = (size_t)sink->config.queue_bytes - sink->tail;
    if (first > len) first = len;
    memcpy(sink->data + sink->tail, data, first);
    memcpy(sink->data, data + first, len - first);
    sink->tail = (sink->tail + len) % (size_t)sink->config.queue_bytes;
    sink->size += len;
    sink->enqueued += len;
    if (sink->size > sink->high_water) sink->high_water = sink->size;
    int recovered = sink->overflow_active && sink->size < (size_t)sink->config.queue_bytes / 2;
    if (recovered) sink->overflow_active = 0;
    unlock_queue(sink);
    if (wake) writer_wake(sink->wake_fd);
    return recovered ? 2 : 0;
}

void media_sink_source_boundary(MediaSink *sink) {
    if (!sink) return;
    /* Applied now, or by the next lock the main process gets. */
    sink->boundary_pending = 1;
    if (producer_lock(sink)) unlock_queue(sink);
}

/* Caller holds the lock. */
static void read_stats(const MediaSink *sink, MediaSinkStats *stats) {
    memset(stats, 0, sizeof *stats);
    stats->offered_bytes = sink->offered;
    stats->enqueued_bytes = sink->enqueued;
    stats->sent_bytes = sink->sent;
    stats->dropped_bytes = sink->dropped;
    stats->dropped_packets = sink->dropped_packets;
    stats->discontinuities = sink->discontinuities;
    stats->reconnects = sink->reconnects;
    stats->errors = sink->errors;
    stats->capacity_bytes = (size_t)sink->config.queue_bytes;
    stats->occupancy_bytes = sink->size;
    stats->high_water_bytes = sink->high_water;
    stats->connected = sink->connected;
    stats->process_alive = sink->alive;
    stats->last_progress_ms = sink->last_progress_ms;
    stats->writer_failed = sink->writer_failed;
    stats->in_flight_bytes = sink->in_flight;
    stats->unknown_bytes = sink->unknown_bytes;
    stats->transport_active = sink->transport_active;
    stats->sent_packets = sink->closed.sent_packets + sink->current.sent_packets;
    stats->sent_wire_bytes = sink->closed.sent_wire_bytes + sink->current.sent_wire_bytes;
    stats->lost_packets = sink->closed.lost_packets + sink->current.lost_packets;
    stats->retransmitted_packets = sink->closed.retransmitted_packets + sink->current.retransmitted_packets;
    stats->sender_drop_events = sink->closed.drop_events + sink->current.drop_events;
    stats->sender_dropped_bytes = sink->closed.drop_bytes + sink->current.drop_bytes;
    stats->send_buffer_packets = sink->send_buffer_packets;
    stats->send_buffer_bytes = sink->send_buffer_bytes;
    stats->confirmed_closes = sink->confirmed_closes;
    stats->incomplete_closes = sink->incomplete_closes;
    stats->unconfirmed_packets = sink->unconfirmed_packets;
}

void media_sink_snapshot(MediaSink *sink, MediaSinkStats *stats) {
    memset(stats, 0, sizeof *stats);
    if (!sink) return;
    if (producer_lock(sink)) {
        read_stats(sink, &sink->cache);
        unlock_queue(sink);
    }
    *stats = sink->cache;
    const LockGuard *guard = &sink->guard;
    stats->lock_blocked = guard->blocked;
    stats->lock_stalled = guard->blocked &&
        lock_clock_us() / 1000 - guard->blocked_since_ms >= QUEUE_LOCK_STALL_MS;
    stats->lock_timeouts = guard->timeouts;
    stats->lock_wait_max_us = guard->max_wait_us;
    stats->lock_wait_overrun_max_us = guard->max_overrun_us;
    stats->lock_dropped_bytes = guard->dropped_bytes;
    stats->lock_dropped_packets = guard->dropped_packets;
    stats->offered_bytes += guard->dropped_bytes;
    stats->dropped_bytes += guard->dropped_bytes;
    stats->dropped_packets += guard->dropped_packets;
    stats->discontinuities += guard->discontinuities;
}

/* Caller holds the lock and the writer is reaped, so nothing queued or in flight
 * will be sent. Counting what is missing from the offered total is safe to repeat
 * and does not trust a ring that the writer may have left half updated. */
static void settle_bytes(MediaSink *sink, int killed) {
    uint64_t counted = sink->sent + sink->dropped + sink->unknown_bytes;
    uint64_t missing = sink->offered > counted ? sink->offered - counted : 0;
    if (missing) {
        uint64_t unknown = !killed ? 0 : sink->in_flight < missing ? sink->in_flight : missing;
        sink->unknown_bytes += unknown;
        sink->dropped += missing - unknown;
        sink->discontinuities++;
    }
    sink->head = sink->tail = sink->size = 0;
    sink->in_flight = 0;
}

/* The writer is gone without having been asked to stop. It is not restarted:
 * forking this process again after libsrt started its threads is unsafe. A dead
 * owner leaves the robust mutex available, so this lock succeeds. */
static void writer_lost(MediaSink *sink, int killed) {
    /* The mutex is now free or has a dead owner. */
    sink->guard.blocked = 0;
    if (!producer_lock(sink)) return;
    sink->alive = sink->connected = 0;
    sink->writer_failed = 1;
    sink->errors++;
    if (sink->transport_active) settle_transport(sink, 0);
    settle_bytes(sink, killed);
    unlock_queue(sink);
}

/* Returns 1 once, when the writer's death is first observed. */
int media_sink_check(MediaSink *sink) {
    if (!sink || sink->pid <= 0) return 0;
    int status = 0;
    pid_t result = waitpid(sink->pid, &status, WNOHANG);
    if (!result || (result < 0 && errno != ECHILD)) return 0;
    sink->pid = -1;
    writer_lost(sink, result < 0 || !WIFEXITED(status));
    return 1;
}

int media_sink_stop(MediaSink *sink, MediaSinkStats *final_stats) {
    if (!sink) return 0;
    media_sink_check(sink);
    if (sink->pid > 0) {
        atomic_store(&sink->stop, 1);
        writer_wake(sink->wake_fd);
        int exited = 0, status = 0;
        for (int i = 0; i < 60; ++i) {
            if (waitpid(sink->pid, &status, WNOHANG) == sink->pid) { exited = 1; break; }
            sleep_ms(50);
        }
        if (!exited) {
            kill(sink->pid, SIGKILL);
            waitpid(sink->pid, NULL, 0);
        }
        sink->pid = -1;
        if (!exited || !WIFEXITED(status) || WEXITSTATUS(status))
            writer_lost(sink, !exited || !WIFEXITED(status));
    }
    /* The writer is reaped, so the mutex is free or has a dead owner. */
    sink->guard.blocked = 0;
    if (producer_lock(sink)) {
        settle_bytes(sink, 0);
        sink->alive = sink->connected = 0;
        unlock_queue(sink);
    }
    media_sink_snapshot(sink, final_stats);
    int failed = final_stats->errors || final_stats->dropped_bytes || final_stats->unknown_bytes ||
                 final_stats->sender_drop_events || final_stats->incomplete_closes;
    close(sink->wake_fd);
    munmap(sink, sizeof *sink + (size_t)final_stats->capacity_bytes);
    return failed ? -1 : 0;
}
