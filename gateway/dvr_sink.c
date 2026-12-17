#define _GNU_SOURCE
#include "dvr_sink.h"

#include <errno.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>

#define BATCH_BYTES 65536

struct DvrSink {
    pthread_mutex_t lock;
    atomic_int stop;
    int wake_fd;
    pid_t pid;
    DvrSinkConfig config;
    /* Producer only. */
    LockGuard guard;
    uint32_t generation;
    uint64_t sequence, offered, offered_messages;
    DvrSinkStats cache;
    /* Shared, under the lock. Byte counts include record headers for the ring
     * and exclude them in the payload totals. */
    size_t head, tail, size, high_water;
    uint64_t queued, in_flight, sent, dropped, dropped_messages, connections, errors;
    int connected, alive;
    unsigned char data[];
};

static void put32(unsigned char *out, uint32_t value) {
    for (int i = 0; i < 4; ++i) out[i] = (unsigned char)(value >> (8 * i));
}
static void put64(unsigned char *out, uint64_t value) {
    for (int i = 0; i < 8; ++i) out[i] = (unsigned char)(value >> (8 * i));
}
static uint32_t get32(const unsigned char *in) {
    return (uint32_t)in[0] | (uint32_t)in[1] << 8 | (uint32_t)in[2] << 16 | (uint32_t)in[3] << 24;
}

/* A dead owner may have left the ring half updated: everything queued is lost. */
static void recover(DvrSink *sink, int result) {
    if (result == EOWNERDEAD) {
        sink->dropped += sink->queued;
        sink->queued = 0;
        sink->head = sink->tail = sink->size = 0;
        sink->errors++;
        pthread_mutex_consistent(&sink->lock);
    } else if (result) {
        _exit(6);
    }
}
static void lock_ring(DvrSink *sink) { recover(sink, pthread_mutex_lock(&sink->lock)); }
static void unlock_ring(DvrSink *sink) { pthread_mutex_unlock(&sink->lock); }
static int producer_lock(DvrSink *sink) {
    int result = bounded_lock(&sink->lock, &sink->guard);
    if (result == ETIMEDOUT) return 0;
    recover(sink, result);
    return 1;
}

static void ring_put(DvrSink *sink, const unsigned char *data, size_t len) {
    size_t capacity = (size_t)sink->config.queue_bytes, first = capacity - sink->tail;
    if (first > len) first = len;
    memcpy(sink->data + sink->tail, data, first);
    memcpy(sink->data, data + first, len - first);
    sink->tail = (sink->tail + len) % capacity;
    sink->size += len;
}
static void ring_peek(const DvrSink *sink, unsigned char *out, size_t len) {
    size_t capacity = (size_t)sink->config.queue_bytes, first = capacity - sink->head;
    if (first > len) first = len;
    memcpy(out, sink->data + sink->head, first);
    memcpy(out + first, sink->data, len - first);
}

static int connect_recorder(const DvrSink *sink) {
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    memcpy(address.sun_path, sink->config.socket_path, strlen(sink->config.socket_path) + 1);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    /* Bounds connect() and send() so that stop is always noticed. */
    struct timeval timeout = {0, 200000};
    if (setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout) ||
        connect(fd, (struct sockaddr *)&address, sizeof address)) {
        close(fd);
        return -1;
    }
    return fd;
}

/* Returns 0 when the whole batch was written. A recorder that stalls holds the
 * writer here while the bounded queue fills behind it. */
static int send_all(DvrSink *sink, int fd, const unsigned char *data, size_t len) {
    int stopping_waits = 0;
    while (len) {
        ssize_t sent = send(fd, data, len, MSG_NOSIGNAL);
        if (sent > 0) { data += sent; len -= (size_t)sent; continue; }
        if (sent < 0 && errno != EINTR && errno != EAGAIN) return -1;
        if (atomic_load(&sink->stop) && ++stopping_waits > 5) return -1;
    }
    return 0;
}

static void writer(DvrSink *sink, pid_t parent_pid) {
    static unsigned char batch[BATCH_BYTES];
    signal(SIGTERM, SIG_DFL);
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent_pid) _exit(4);
    int fd = -1;
    for (;;) {
        int stopping = atomic_load(&sink->stop);
        if (fd < 0) {
            fd = connect_recorder(sink);
            if (fd < 0) {
                if (stopping) break;
                writer_wait(sink->wake_fd, 0);
                struct timespec pause = {0, 100000000L};
                nanosleep(&pause, NULL);
                continue;
            }
            lock_ring(sink); sink->connected = 1; sink->connections++; unlock_ring(sink);
        }
        size_t length = 0;
        uint64_t payload = 0, messages = 0;
        lock_ring(sink);
        test_stop_here("/output/fault-stop-dvr");
        while (sink->size) {
            unsigned char header[DVR_SINK_HEADER];
            ring_peek(sink, header, sizeof header);
            size_t record = DVR_SINK_HEADER + get32(header + 4);
            if (length + record > sizeof batch) break;
            ring_peek(sink, batch + length, record);
            sink->head = (sink->head + record) % (size_t)sink->config.queue_bytes;
            sink->size -= record;
            length += record;
            payload += record - DVR_SINK_HEADER;
            messages++;
        }
        sink->queued -= payload;
        sink->in_flight = payload;
        unlock_ring(sink);
        if (!length) {
            if (stopping) break;
            /* An idle peer that went away is noticed before the next data. */
            char byte;
            ssize_t got = recv(fd, &byte, 1, MSG_DONTWAIT);
            if (got == 0 || (got < 0 && errno != EAGAIN && errno != EINTR)) {
                close(fd); fd = -1;
                lock_ring(sink); sink->connected = 0; sink->errors++; unlock_ring(sink);
                continue;
            }
            writer_wait(sink->wake_fd, 100);
            continue;
        }
        int failed = send_all(sink, fd, batch, length);
        lock_ring(sink);
        sink->in_flight = 0;
        if (failed) {
            sink->dropped += payload;
            sink->dropped_messages += messages;
            sink->errors++;
            sink->connected = 0;
        } else {
            sink->sent += payload;
        }
        unlock_ring(sink);
        if (failed) { close(fd); fd = -1; if (stopping) break; }
    }
    if (fd >= 0) close(fd);
    lock_ring(sink); sink->connected = 0; sink->alive = 0; unlock_ring(sink);
    _exit(0);
}

int dvr_sink_start(DvrSink **out, const DvrSinkConfig *config, LockBudget *budget) {
    size_t bytes = sizeof(DvrSink) + (size_t)config->queue_bytes;
    DvrSink *sink = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (sink == MAP_FAILED) return -1;
    memset(sink, 0, sizeof *sink);
    sink->config = *config;
    sink->guard.budget = budget;
    sink->alive = 1;
    pthread_mutexattr_t attributes;
    pthread_mutexattr_init(&attributes);
    pthread_mutexattr_setpshared(&attributes, PTHREAD_PROCESS_SHARED);
    pthread_mutexattr_setrobust(&attributes, PTHREAD_MUTEX_ROBUST);
    pthread_mutex_init(&sink->lock, &attributes);
    pthread_mutexattr_destroy(&attributes);
    sink->wake_fd = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
    if (sink->wake_fd < 0) { munmap(sink, bytes); return -1; }
    pid_t parent_pid = getpid(), child = fork();
    if (child < 0) { close(sink->wake_fd); munmap(sink, bytes); return -1; }
    if (!child) writer(sink, parent_pid);
    sink->pid = child;
    *out = sink;
    return 0;
}

void dvr_sink_enqueue(DvrSink *sink, const unsigned char *data, size_t len) {
    if (!len || len > DVR_SINK_PAYLOAD) return;
    uint64_t sequence = sink->sequence++;
    sink->offered += len;
    if (!producer_lock(sink)) { lock_drop(&sink->guard, len); return; }
    sink->guard.dropping = 0;
    size_t record = DVR_SINK_HEADER + len;
    if (!sink->alive || record > (size_t)sink->config.queue_bytes - sink->size) {
        sink->dropped += len;
        sink->dropped_messages++;
        unlock_ring(sink);
        return;
    }
    struct timespec now;
    clock_gettime(CLOCK_REALTIME, &now);
    unsigned char header[DVR_SINK_HEADER] = "KDV1";
    put32(header + 4, (uint32_t)len);
    put32(header + 8, sink->generation);
    put32(header + 12, 0);
    put64(header + 16, sequence);
    put64(header + 24, (uint64_t)now.tv_sec * 1000000 + (uint64_t)now.tv_nsec / 1000);
    int wake = sink->size == 0;
    ring_put(sink, header, sizeof header);
    ring_put(sink, data, len);
    sink->queued += len;
    if (sink->size > sink->high_water) sink->high_water = sink->size;
    unlock_ring(sink);
    if (wake) writer_wake(sink->wake_fd);
}

void dvr_sink_source_boundary(DvrSink *sink) {
    if (sink) sink->generation++;
}

void dvr_sink_snapshot(DvrSink *sink, DvrSinkStats *stats) {
    memset(stats, 0, sizeof *stats);
    if (!sink) return;
    if (producer_lock(sink)) {
        DvrSinkStats *view = &sink->cache;
        view->sent_bytes = sink->sent;
        view->dropped_bytes = sink->dropped;
        view->dropped_messages = sink->dropped_messages;
        view->connections = sink->connections;
        view->errors = sink->errors;
        view->queued_bytes = sink->queued;
        view->in_flight_bytes = sink->in_flight;
        view->occupancy_bytes = sink->size;
        view->high_water_bytes = sink->high_water;
        view->connected = sink->connected;
        view->process_alive = sink->alive;
        unlock_ring(sink);
    }
    *stats = sink->cache;
    stats->capacity_bytes = (size_t)sink->config.queue_bytes;
    stats->offered_bytes = sink->offered;
    stats->dropped_bytes += sink->guard.dropped_bytes;
    stats->dropped_messages += sink->guard.dropped_packets;
}

/* The writer is reaped: nothing queued or in flight will reach the recorder. */
static void settle(DvrSink *sink) {
    sink->guard.blocked = 0;
    if (!producer_lock(sink)) return;
    sink->dropped += sink->queued + sink->in_flight;
    sink->queued = sink->in_flight = 0;
    sink->head = sink->tail = sink->size = 0;
    sink->alive = sink->connected = 0;
    unlock_ring(sink);
}

int dvr_sink_check(DvrSink *sink) {
    if (!sink || sink->pid <= 0) return 0;
    pid_t result = waitpid(sink->pid, NULL, WNOHANG);
    if (!result || (result < 0 && errno != ECHILD)) return 0;
    sink->pid = -1;
    settle(sink);
    return 1;
}

void dvr_sink_stop(DvrSink *sink, DvrSinkStats *final_stats) {
    if (!sink) return;
    dvr_sink_check(sink);
    if (sink->pid > 0) {
        atomic_store(&sink->stop, 1);
        writer_wake(sink->wake_fd);
        int exited = 0;
        for (int i = 0; i < 40 && !exited; ++i) {
            exited = waitpid(sink->pid, NULL, WNOHANG) == sink->pid;
            if (!exited) { struct timespec t = {0, 50000000L}; nanosleep(&t, NULL); }
        }
        if (!exited) {
            kill(sink->pid, SIGKILL);
            waitpid(sink->pid, NULL, 0);
        }
        sink->pid = -1;
    }
    settle(sink);
    dvr_sink_snapshot(sink, final_stats);
    close(sink->wake_fd);
    munmap(sink, sizeof *sink + final_stats->capacity_bytes);
}
