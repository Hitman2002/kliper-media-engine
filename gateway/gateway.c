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
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/mman.h>
#include <syslog.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

/* One process owns one channel. The callback executes before srt_accept. */
typedef struct { struct in_addr network; int prefix; } Cidr;
typedef struct {
    char channel[80], mode[16], bind_host[256], remote_host[256];
    char policy[16], expected[513], outgoing[513], secret_file[512];
    char output[512], health[512];
    int enabled, bind_port, remote_port, latency, encryption, revision;
    int retry_initial, retry_max, cidr_count;
    int test_output_delay_ms, test_write_chunk_bytes, output_queue_bytes;
    uint64_t max_output_bytes;
    Cidr cidrs[32];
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
static uint64_t received_bytes, reconnect_attempts;
static time_t connected_at, last_packet;
static char state[24] = "Starting";
typedef struct {
    pthread_mutex_t lock;
    pthread_cond_t available;
    size_t cap, head, tail, size, high_water;
    uint64_t written_bytes, dropped_bytes, dropped_packets, discontinuities;
    int stop;
    unsigned char data[];
} OutputQueue;
static OutputQueue *output_queue;
static int output_status = -1, writer_alive;
static pid_t output_pid = -1;
static int output_failed, process_alive = 1;
static int output_dropping;
static int64_t last_output_check_ms;

static int64_t mono_ms(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}
static void queue_lock(void) {
    int rc = pthread_mutex_lock(&output_queue->lock);
    if (rc == EOWNERDEAD) pthread_mutex_consistent(&output_queue->lock);
    else if (rc) _exit(5);
}
static void queue_unlock(void) { pthread_mutex_unlock(&output_queue->lock); }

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
static void health_write(SRTSOCKET sock) {
    if (!cfg.health[0]) return;
    static time_t last_written;
    time_t now = time(NULL);
    if (now == last_written && process_alive && !stopping && strcmp(state, "Error")) return;
    last_written = now;
    char tmp[550];
    if (snprintf(tmp, sizeof tmp, "%s.tmp", cfg.health) >= (int)sizeof tmp) return;
    SRT_TRACEBSTATS stats = {0};
    int valid = sock != SRT_INVALID_SOCK && srt_bstats(sock, &stats, 0) == 0;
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
    uint64_t dropped = 0;
    if (output_queue) {
        queue_lock();
        dropped = output_queue->dropped_bytes;
        json_object_set_new(h, "queue_capacity_bytes", json_integer((json_int_t)output_queue->cap));
        json_object_set_new(h, "queue_occupancy_bytes", json_integer((json_int_t)output_queue->size));
        json_object_set_new(h, "queue_high_water_bytes", json_integer((json_int_t)output_queue->high_water));
        json_object_set_new(h, "output_written_bytes", json_integer((json_int_t)output_queue->written_bytes));
        json_object_set_new(h, "output_dropped_bytes", json_integer((json_int_t)output_queue->dropped_bytes));
        json_object_set_new(h, "output_dropped_packets", json_integer((json_int_t)output_queue->dropped_packets));
        json_object_set_new(h, "output_discontinuities", json_integer((json_int_t)output_queue->discontinuities));
        queue_unlock();
    }
    json_object_set_new(h, "process_alive", json_boolean(process_alive));
    json_object_set_new(h, "writer_alive", json_boolean(writer_alive));
    json_object_set_new(h, "sink_health", json_string(output_failed ? "Error" : dropped ? "Degraded" : "Healthy"));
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
    json_t *retry = json_object_get(root, "reconnect_policy");
    cfg.retry_initial = integer(retry, "initial_ms", -1);
    cfg.retry_max = integer(retry, "max_ms", -1);
    cfg.test_output_delay_ms = integer(root, "test_output_delay_ms", 0);
    cfg.test_write_chunk_bytes = integer(root, "test_write_chunk_bytes", 1456);
    cfg.output_queue_bytes = integer(root, "output_queue_bytes", 4194304);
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
    if (cfg.enabled < 0 || cfg.encryption < 0 || !json_is_object(retry) ||
        cfg.latency < 20 || cfg.latency > 8000 ||
        cfg.revision < 1 || cfg.retry_initial < 100 || cfg.retry_max < cfg.retry_initial || cfg.retry_max > 60000 ||
        cfg.bind_port < 0 || cfg.bind_port > 65535 || cfg.max_output_bytes < 188 || cfg.max_output_bytes > 2147483648ULL ||
        cfg.test_output_delay_ms < 0 || cfg.test_output_delay_ms > 1000 ||
        cfg.test_write_chunk_bytes < 1 || cfg.test_write_chunk_bytes > 1456 ||
        (cfg.output_queue_bytes != 1048576 && cfg.output_queue_bytes != 4194304 &&
         cfg.output_queue_bytes != 8388608)) bad = 1;
    json_t *delay_value = json_object_get(root, "test_output_delay_ms");
    json_t *chunk_value = json_object_get(root, "test_write_chunk_bytes");
#ifndef KLIPER_TEST_HOOKS
    if (delay_value || chunk_value) bad = 1;
#endif
    json_t *queue_value = json_object_get(root, "output_queue_bytes");
    if ((delay_value && !json_is_integer(delay_value)) ||
        (chunk_value && !json_is_integer(chunk_value)) ||
        (queue_value && !json_is_integer(queue_value))) bad = 1;
    if (!strcmp(cfg.mode, "listener")) {
        if (cfg.bind_port == 0 || cfg.remote_host[0] || cfg.remote_port != -1 || cfg.outgoing[0] ||
            (!strcmp(cfg.policy, "disabled") && cfg.expected[0]) ||
            (strcmp(cfg.policy, "disabled") && !cfg.expected[0])) bad = 1;
    } else if (!cfg.remote_host[0] || cfg.remote_port < 1 || cfg.remote_port > 65535 ||
               strcmp(cfg.policy, "disabled") || cfg.expected[0] || cfg.cidr_count) bad = 1;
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
        "output_queue_bytes", "test_output_delay_ms", "test_write_chunk_bytes"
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
            if (strcmp(key, "initial_ms") && strcmp(key, "max_ms")) bad = 1;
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
static void output_child(int status_fd) {
    signal(SIGTERM, SIG_DFL);
    int fd = open(cfg.output, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW | O_CLOEXEC, 0600);
    struct stat st;
    if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) ||
        st.st_size < 0 || (uint64_t)st.st_size > cfg.max_output_bytes) {
        notify_status(status_fd, 'E'); _exit(3);
    }
    uint64_t used = (uint64_t)st.st_size;
    notify_status(status_fd, 'R');
    unsigned char buf[1456];
    for (;;) {
        queue_lock();
        while (!output_queue->size && !output_queue->stop)
            pthread_cond_wait(&output_queue->available, &output_queue->lock);
        if (!output_queue->size && output_queue->stop) { queue_unlock(); break; }
        size_t n = output_queue->size < sizeof buf ? output_queue->size : sizeof buf;
        size_t first = output_queue->cap - output_queue->head;
        if (first > n) first = n;
        memcpy(buf, output_queue->data + output_queue->head, first);
        memcpy(buf + first, output_queue->data, n - first);
        output_queue->head = (output_queue->head + n) % output_queue->cap;
        output_queue->size -= n;
        queue_unlock();
        if (used + (uint64_t)n > cfg.max_output_bytes) {
            notify_status(status_fd, 'L'); _exit(4);
        }
        for (size_t off = 0; off < n;) {
            size_t amount = n - off;
            if (amount > (size_t)cfg.test_write_chunk_bytes) amount = (size_t)cfg.test_write_chunk_bytes;
            ssize_t written = write(fd, buf + off, amount);
            if (written < 0 && errno == EINTR) continue;
            if (written <= 0) { notify_status(status_fd, 'E'); _exit(5); }
            off += (size_t)written; used += (uint64_t)written;
            queue_lock(); output_queue->written_bytes += (uint64_t)written; queue_unlock();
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
    pthread_mutexattr_t ma; pthread_condattr_t ca;
    pthread_mutexattr_init(&ma); pthread_mutexattr_setpshared(&ma, PTHREAD_PROCESS_SHARED);
    pthread_mutexattr_setrobust(&ma, PTHREAD_MUTEX_ROBUST);
    pthread_mutex_init(&output_queue->lock, &ma); pthread_mutexattr_destroy(&ma);
    pthread_condattr_init(&ca); pthread_condattr_setpshared(&ca, PTHREAD_PROCESS_SHARED);
    pthread_cond_init(&output_queue->available, &ca); pthread_condattr_destroy(&ca);
    int status[2];
    if (pipe(status)) return -1;
    output_pid = fork();
    if (output_pid < 0) return -1;
    if (output_pid == 0) {
        close(status[0]); output_child(status[1]);
    }
    close(status[1]);
    char ready = 0;
    if (read(status[0], &ready, 1) != 1 || ready != 'R') {
        close(status[0]); waitpid(output_pid, NULL, 0); output_pid = -1; return -1;
    }
    writer_alive = 1;
    output_status = status[0];
    fcntl(output_status, F_SETFL, fcntl(output_status, F_GETFL) | O_NONBLOCK);
    return 0;
}
static int output_enqueue(const unsigned char *data, size_t n) {
    queue_lock();
    if (n > output_queue->cap - output_queue->size) {
        output_queue->dropped_bytes += n;
        output_queue->dropped_packets++;
        if (!output_dropping) output_queue->discontinuities++;
        queue_unlock();
        if (!output_dropping) log_event("output_discontinuity", "queue_overflow");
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
    if (wake) pthread_cond_signal(&output_queue->available);
    queue_unlock();
    if (output_dropping) log_event("output_recovered", "queue_draining");
    output_dropping = 0;
    return 0;
}
static const char *output_check(void) {
    if (output_failed) return "output_failed";
    char code = 0;
    if (read(output_status, &code, 1) == 1) {
        output_failed = 1; writer_alive = 0;
        return code == 'L' ? "output_limit" : "output_write_failed";
    }
    if (output_pid > 0 && waitpid(output_pid, NULL, WNOHANG) == output_pid) {
        output_pid = -1; writer_alive = 0; output_failed = 1;
        return "output_process_exited";
    }
    return NULL;
}
static int output_stop(void) {
    if (output_status >= 0) close(output_status);
    if (output_queue) {
        queue_lock(); output_queue->stop = 1;
        pthread_cond_signal(&output_queue->available); queue_unlock();
    }
    if (output_pid > 0) {
        int exited = 0, status = 0;
        for (int i = 0; i < 60; ++i) {
            pid_t result = waitpid(output_pid, &status, WNOHANG);
            if (result == output_pid) {
                exited = 1;
                if (!WIFEXITED(status) || WEXITSTATUS(status)) output_failed = 1;
                break;
            }
            if (result < 0 && errno == ECHILD) { exited = 1; output_failed = 1; break; }
            struct timespec t = {0, 50000000}; nanosleep(&t, NULL);
        }
        if (!exited) {
            kill(output_pid, SIGKILL);
            waitpid(output_pid, NULL, 0);
            output_failed = 1;
            log_event("output_discontinuity", "writer_shutdown_timeout");
        }
    }
    writer_alive = 0;
    if (output_queue) {
        queue_lock();
        uint64_t accepted = received_bytes - output_queue->dropped_bytes;
        uint64_t missing = accepted > output_queue->written_bytes ?
                           accepted - output_queue->written_bytes : 0;
        if (missing) {
            output_queue->dropped_bytes += missing;
            output_queue->discontinuities++;
            output_queue->size = 0;
            output_failed = 1;
        }
        queue_unlock();
        if (missing) log_event("output_discontinuity", "shutdown_unwritten_bytes");
    }
    if (output_failed) set_state("Error", "output_incomplete");
    health_write(SRT_INVALID_SOCK);
    if (output_queue) munmap(output_queue, sizeof *output_queue + (size_t)cfg.output_queue_bytes);
    output_queue = NULL;
    return output_failed ? -1 : 0;
}
static int receive_stream(SRTSOCKET sock) {
    char buf[1456];
    output_dropping = 0;
    connected_at = time(NULL);
    set_state("Connected", "accepted");
    while (!stopping) {
        if (mono_ms() - last_output_check_ms >= 500) {
            last_output_check_ms = mono_ms();
            const char *output_error = output_check();
            if (output_error) { set_state("Error", output_error); break; }
        }
        int n = srt_recvmsg2(sock, buf, sizeof buf, NULL);
        if (n < 0) {
            if (srt_getsockstate(sock) == SRTS_CONNECTED) { health_write(sock); continue; }
            break;
        }
        if (!n) continue;
        received_bytes += (uint64_t)n; last_packet = time(NULL);
        output_enqueue((const unsigned char *)buf, (size_t)n);
        health_write(sock);
    }
    connected_at = 0;
    log_event("disconnected", stopping ? "shutdown" : "source_lost");
    return output_failed ? -1 : 0;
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
    while (!stopping) {
        const char *output_error = output_check();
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
        if (srt_setsockflag(peer, SRTO_RCVSYN, &yes, sizeof yes) ||
            srt_setsockflag(peer, SRTO_RCVTIMEO, &timeout, sizeof timeout)) {
            srt_close(peer); owner_release(peer); set_state("Error", "socket_options_failed"); break;
        }
        int stream_result = receive_stream(peer);
        srt_close(peer);
        owner_release(peer);
        if (stream_result) break;
        if (!stopping) { set_state("Listening", "source_lost"); health_write(SRT_INVALID_SOCK); }
    }
    srt_close(listener); return output_failed ? -1 : 0;
}
static int run_caller(void) {
    int delay = cfg.retry_initial;
    while (!stopping) {
        const char *output_error = output_check();
        if (output_error) { set_state("Error", output_error); health_write(SRT_INVALID_SOCK); break; }
        SRTSOCKET sock = srt_create_socket(); struct addrinfo *remote = NULL, *bind_addr = NULL;
        if (sock == SRT_INVALID_SOCK || options(sock, 0)) { if (sock != SRT_INVALID_SOCK) srt_close(sock); return -1; }
        int resolve_error = address(cfg.remote_host, cfg.remote_port, 0, &remote) ||
                            address(cfg.bind_host, cfg.bind_port, 1, &bind_addr);
        if (!resolve_error && srt_bind(sock, bind_addr->ai_addr, (int)bind_addr->ai_addrlen)) resolve_error = 1;
        if (bind_addr) freeaddrinfo(bind_addr);
        set_state(reconnect_attempts ? "Reconnecting" : "Connecting", "dial"); health_write(SRT_INVALID_SOCK);
        int result = resolve_error ? -1 : srt_connect(sock, remote->ai_addr, (int)remote->ai_addrlen);
        if (remote) freeaddrinfo(remote);
        if (!result) { delay = cfg.retry_initial; if (receive_stream(sock)) { srt_close(sock); break; } }
        else log_event("disconnected", "connect_failed");
        srt_close(sock);
        if (stopping) break;
        reconnect_attempts++;
        set_state("Reconnecting", "retry_wait"); health_write(SRT_INVALID_SOCK);
        for (int elapsed = 0; elapsed < delay && !stopping; elapsed += 100) {
            struct timespec t = {0, 100000000}; nanosleep(&t, NULL);
            output_error = output_check();
            if (output_error) { set_state("Error", output_error); stopping = 1; }
            health_write(SRT_INVALID_SOCK);
        }
        if (delay < cfg.retry_max / 2) delay *= 2; else delay = cfg.retry_max;
    }
    return output_failed ? -1 : 0;
}
int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "--check-health")) {
        json_error_t err; json_t *h = json_load_file(argv[2], 0, &err);
        const char *s = h ? str(h, "state") : NULL;
        json_t *beat = h ? json_object_get(h, "heartbeat_epoch") : NULL;
        json_int_t when = json_is_integer(beat) ? json_integer_value(beat) : 0;
        time_t now = time(NULL);
        int ok = s && when <= now && now - when <= 3 &&
                 (!strcmp(s, "Listening") || !strcmp(s, "Connected") || !strcmp(s, "Reconnecting"));
        if (h) json_decref(h);
        return ok ? 0 : 1;
    }
    if (argc != 3 || strcmp(argv[1], "--config")) return 2;
    if (load_config(argv[2])) { fputs("invalid gateway configuration\n", stderr); return 2; }
    if (!cfg.enabled) { set_state("Disabled", "configured"); health_write(SRT_INVALID_SOCK); return 0; }
    signal(SIGINT, on_signal); signal(SIGTERM, on_signal);
    signal(SIGPIPE, SIG_IGN);
    if (output_start()) { fputs("gateway output unavailable\n", stderr); return 3; }
    if (srt_startup()) return 3;
    srt_setloglevel(LOG_CRIT);
    int rc = !strcmp(cfg.mode, "listener") ? run_listener() : run_caller();
    set_state(rc ? "Error" : "Stopping", rc ? "runtime_failed" : "shutdown");
    process_alive = 0;
    srt_cleanup(); if (output_stop()) rc = -1;
    return rc ? 3 : 0;
}
