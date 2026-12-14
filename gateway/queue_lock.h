#ifndef KLIPER_QUEUE_LOCK_H
#define KLIPER_QUEUE_LOCK_H

/* Shared between each queue's producer (the main process) and its writer.
 *
 * The producer never waits for a writer without a bound: a writer can be stopped
 * or starved while it owns the queue mutex. pthread_mutex_timedlock follows the
 * realtime clock, so the wait is a trylock loop on the monotonic clock. The
 * writer is woken through an eventfd because signalling a process-shared
 * condition variable may itself wait for a stopped or killed waiter. */
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <sys/eventfd.h>
#include <time.h>
#include <unistd.h>

#define QUEUE_LOCK_TIMEOUT_US 20000
/* Throttling can freeze the whole container past the deadline; also require the
 * producer to have yielded this many times so the writer could run. */
#define QUEUE_LOCK_MIN_ATTEMPTS 20
/* A queue that stays locked this long is reported as stalled. */
#define QUEUE_LOCK_STALL_MS 3800

/* Producer-private state of one queue; the writer never touches it. */
typedef struct {
    int blocked;    /* The last wait expired; try once, without waiting. */
    int dropping;   /* Inside one run of packets lost to the lock. */
    int64_t blocked_since_ms;
    uint64_t timeouts, max_wait_us;
    uint64_t dropped_bytes, dropped_packets, discontinuities;
} LockGuard;

static inline int64_t lock_clock_us(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (int64_t)now.tv_sec * 1000000 + now.tv_nsec / 1000;
}

/* Returns 0 or EOWNERDEAD with the mutex held, ETIMEDOUT without it, or another
 * pthread error. */
static inline int bounded_lock(pthread_mutex_t *mutex, LockGuard *guard) {
    int result = pthread_mutex_trylock(mutex);
    if (result == EBUSY && !guard->blocked) {
        int64_t start = lock_clock_us(), waited = 0;
        for (int attempts = 0; result == EBUSY &&
             (attempts < QUEUE_LOCK_MIN_ATTEMPTS || waited < QUEUE_LOCK_TIMEOUT_US); ++attempts) {
            struct timespec pause = {0, 200000};
            nanosleep(&pause, NULL);
            result = pthread_mutex_trylock(mutex);
            waited = lock_clock_us() - start;
        }
        if ((uint64_t)waited > guard->max_wait_us) guard->max_wait_us = (uint64_t)waited;
    }
    if (result == EBUSY) {
        if (!guard->blocked) {
            guard->blocked = 1;
            guard->blocked_since_ms = lock_clock_us() / 1000;
            guard->timeouts++;
        }
        return ETIMEDOUT;
    }
    guard->blocked = 0;
    return result;
}

/* Returns 1 for the first packet of a run lost to the lock. */
static inline int lock_drop(LockGuard *guard, size_t bytes) {
    int first = !guard->dropping;
    guard->dropped_bytes += bytes;
    guard->dropped_packets++;
    if (first) guard->discontinuities++;
    guard->dropping = 1;
    return first;
}

static inline void writer_wake(int fd) {
    uint64_t one = 1;
    /* Nonblocking: a full counter already means a wake is pending. */
    if (write(fd, &one, sizeof one) < 0) return;
}

static inline void writer_wait(int fd, int timeout_ms) {
    struct pollfd item = {.fd = fd, .events = POLLIN};
    if (poll(&item, 1, timeout_ms) > 0) {
        uint64_t count;
        if (read(fd, &count, sizeof count) < 0) return;
    }
}

/* Test-only fault injection, called by a writer while it owns its queue mutex:
 * the writer stops itself if the trigger file exists. */
static inline void test_stop_while_locked(const char *trigger) {
#ifdef KLIPER_TEST_HOOKS
    if (!unlink(trigger)) raise(SIGSTOP);
#else
    (void)trigger;
#endif
}

#endif
