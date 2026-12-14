/* Deterministic checks of the bounded queue lock (R01). clock_gettime and
 * nanosleep are wrapped, so time only moves when the code under test sleeps.
 * Build: cc -pthread -Wl,--wrap=nanosleep,--wrap=clock_gettime */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/wait.h>

#include "queue_lock.h"

#define CHECK(condition) do { if (!(condition)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); exit(1); } } while (0)

static int64_t now_us = 1000000;
static int sleeps;
static int64_t first_sleep_us; /* Non-zero: the first wake-up comes this late. */
static pthread_mutex_t *release_on_sleep;

int __wrap_clock_gettime(clockid_t clock, struct timespec *out);
int __wrap_clock_gettime(clockid_t clock, struct timespec *out) {
    (void)clock;
    out->tv_sec = now_us / 1000000;
    out->tv_nsec = now_us % 1000000 * 1000;
    return 0;
}
int __wrap_nanosleep(const struct timespec *request, struct timespec *left);
int __wrap_nanosleep(const struct timespec *request, struct timespec *left) {
    (void)left;
    int64_t slept = request->tv_sec * 1000000 + request->tv_nsec / 1000;
    if (!sleeps++ && first_sleep_us) slept = first_sleep_us;
    now_us += slept;
    if (release_on_sleep) pthread_mutex_unlock(release_on_sleep);
    return 0;
}

static void reset(int64_t late) {
    sleeps = 0;
    first_sleep_us = late;
    release_on_sleep = NULL;
}

int main(void) {
    pthread_mutex_t *mutex = mmap(NULL, 3 * sizeof *mutex, PROT_READ | PROT_WRITE,
                                  MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    CHECK(mutex != MAP_FAILED);
    pthread_mutexattr_t attrs;
    pthread_mutexattr_init(&attrs);
    pthread_mutexattr_setpshared(&attrs, PTHREAD_PROCESS_SHARED);
    pthread_mutexattr_setrobust(&attrs, PTHREAD_MUTEX_ROBUST);
    for (int i = 0; i < 3; ++i) CHECK(!pthread_mutex_init(mutex + i, &attrs));
    CHECK(!pthread_mutex_lock(mutex));
    CHECK(!pthread_mutex_lock(mutex + 1));

    /* Wake-ups on time: the wait ends exactly at the deadline. */
    LockGuard guard = {0};
    reset(0);
    int64_t start = now_us;
    CHECK(bounded_lock(mutex, &guard) == ETIMEDOUT);
    CHECK(now_us - start == QUEUE_LOCK_TIMEOUT_US && sleeps == 100);
    CHECK(guard.max_wait_us == QUEUE_LOCK_TIMEOUT_US && !guard.max_overrun_us);

    /* An already blocked queue gets one try and no sleep. */
    reset(0);
    CHECK(bounded_lock(mutex, &guard) == ETIMEDOUT && !sleeps && guard.timeouts == 1);

    /* First wake-up after the deadline: no second sleep; the delay is reported
     * as overrun and is not part of the programmed wait. */
    LockGuard late = {0};
    reset(78000);
    CHECK(bounded_lock(mutex, &late) == ETIMEDOUT);
    CHECK(sleeps == 1 && late.max_wait_us == 78000 && late.max_overrun_us == 58000);

    /* The try that follows a late wake-up still takes a released mutex. */
    LockGuard released = {0};
    reset(30000);
    release_on_sleep = mutex;
    CHECK(!bounded_lock(mutex, &released) && sleeps == 1 && !released.timeouts);

    /* Two stuck queues share one budget; the second only gets the floor. */
    LockBudget budget = {0};
    LockGuard first = {.budget = &budget}, second = {.budget = &budget};
    reset(0);
    start = now_us;
    CHECK(bounded_lock(mutex, &first) == ETIMEDOUT);
    CHECK(bounded_lock(mutex + 1, &second) == ETIMEDOUT);
    CHECK(now_us - start == QUEUE_LOCK_TIMEOUT_US + QUEUE_LOCK_FLOOR_US);
    CHECK(second.max_wait_us == QUEUE_LOCK_FLOOR_US);

    /* A new step starts a new budget; an unused remainder is not carried over. */
    budget.deadline_us = 0;
    LockGuard next = {.budget = &budget};
    reset(0);
    start = now_us;
    CHECK(bounded_lock(mutex + 1, &next) == ETIMEDOUT && now_us - start == QUEUE_LOCK_TIMEOUT_US);

    /* Robust recovery is unchanged. */
    pid_t child = fork();
    CHECK(child >= 0);
    if (!child) { _exit(pthread_mutex_lock(mutex + 2) ? 1 : 0); }
    int status = 0;
    CHECK(waitpid(child, &status, 0) == child && WIFEXITED(status) && !WEXITSTATUS(status));
    LockGuard dead = {0};
    CHECK(bounded_lock(mutex + 2, &dead) == EOWNERDEAD);
    CHECK(!pthread_mutex_consistent(mutex + 2) && !pthread_mutex_unlock(mutex + 2));
    CHECK(!bounded_lock(mutex + 2, &dead));

    puts("lock deadline checks passed");
    return 0;
}
