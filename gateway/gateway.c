#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <jansson.h>
#include <netdb.h>
#include <signal.h>
#include <srt/srt.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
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
    uint64_t max_output_bytes;
    Cidr cidrs[32];
} Config;
static Config cfg;
static volatile sig_atomic_t stopping;
static volatile sig_atomic_t active;
static volatile sig_atomic_t rejected;
static uint64_t received_bytes, output_bytes, reconnect_attempts;
static time_t connected_at, last_packet;
static char state[24] = "Starting";

static void on_signal(int sig) { (void)sig; stopping = 1; }
static void log_event(const char *event, const char *reason) {
    /* Event/reason are fixed literals only. IDs, addresses and secrets never log. */
    printf("{\"channel\":\"%s\",\"state\":\"%s\",\"event\":\"%s\",\"reason\":\"%s\"}\n",
           cfg.channel, state, event, reason);
    fflush(stdout);
}
static void set_state(const char *value, const char *reason) {
    snprintf(state, sizeof state, "%s", value);
    log_event("state", reason);
}
static void health_write(SRTSOCKET sock) {
    if (!cfg.health[0]) return;
    char tmp[550];
    if (snprintf(tmp, sizeof tmp, "%s.tmp", cfg.health) >= (int)sizeof tmp) return;
    FILE *f = fopen(tmp, "w");
    if (!f) return;
    SRT_TRACEBSTATS stats = {0};
    int valid = sock != SRT_INVALID_SOCK && srt_bstats(sock, &stats, 0) == 0;
    fprintf(f, "{\"state\":\"%s\",\"last_packet_epoch\":%lld,\"received_bytes\":%llu,\"connected_seconds\":%lld,\"reconnect_attempts\":%llu,\"rtt_ms\":%.3f,\"packet_loss\":%d,\"bitrate_mbps\":%.3f,\"rejected\":%d}\n",
            state, (long long)last_packet, (unsigned long long)received_bytes,
            connected_at ? (long long)(time(NULL) - connected_at) : 0,
            (unsigned long long)reconnect_attempts, valid ? stats.msRTT : 0.0,
            valid ? stats.pktRcvLossTotal : 0, valid ? stats.mbpsRecvRate : 0.0, (int)rejected);
    if (fclose(f) == 0) rename(tmp, cfg.health);
}
static const char *str(json_t *o, const char *key) {
    json_t *v = json_object_get(o, key);
    return json_is_string(v) ? json_string_value(v) : NULL;
}
static int integer(json_t *o, const char *key, int def) {
    json_t *v = json_object_get(o, key);
    return json_is_integer(v) ? (int)json_integer_value(v) : def;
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
static int parse_cidr(const char *text, Cidr *out) {
    char ip[64]; const char *slash = strchr(text, '/');
    if (!slash || (size_t)(slash - text) >= sizeof ip) return -1;
    memcpy(ip, text, (size_t)(slash - text)); ip[slash - text] = 0;
    char *end = NULL; long bits = strtol(slash + 1, &end, 10);
    if (!end || *end || bits < 0 || bits > 32 || inet_pton(AF_INET, ip, &out->network) != 1) return -1;
    out->prefix = (int)bits;
    return 0;
}
static int load_config(const char *path) {
    json_error_t err; json_t *root = json_load_file(path, JSON_REJECT_DUPLICATES, &err);
    if (!json_is_object(root)) return -1;
    const char *channel = str(root, "channel_id"), *mode = str(root, "mode");
    const char *policy = str(root, "stream_id_policy"), *bind = str(root, "bind_host");
    const char *remote = str(root, "remote_host"), *expected = str(root, "expected_stream_id");
    const char *outgoing = str(root, "outgoing_stream_id"), *output = str(root, "test_output_path");
    const char *health = str(root, "health_path"), *secret = str(root, "passphrase_file");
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
    cfg.enabled = boolean(root, "enabled", -1);
    cfg.encryption = boolean(root, "encryption", -1);
    cfg.bind_port = integer(root, "bind_port", -1);
    cfg.remote_port = integer(root, "remote_port", -1);
    cfg.latency = integer(root, "latency_ms", -1);
    cfg.revision = integer(root, "configuration_revision", -1);
    cfg.max_output_bytes = (uint64_t)json_integer_value(json_object_get(root, "max_output_bytes"));
    json_t *retry = json_object_get(root, "reconnect_policy");
    cfg.retry_initial = integer(retry, "initial_ms", -1);
    cfg.retry_max = integer(retry, "max_ms", -1);
    json_t *cidrs = json_object_get(root, "allowed_cidrs");
    if (!json_is_array(cidrs) || json_array_size(cidrs) > 32) bad = 1;
    else for (size_t i = 0; i < json_array_size(cidrs); ++i) {
        json_t *entry = json_array_get(cidrs, i);
        if (!json_is_string(entry) || parse_cidr(json_string_value(entry), &cfg.cidrs[cfg.cidr_count])) bad = 1;
        else ++cfg.cidr_count;
    }
    if (cfg.enabled < 0 || cfg.encryption < 0 || cfg.latency < 20 || cfg.latency > 8000 ||
        cfg.revision < 1 || cfg.retry_initial < 100 || cfg.retry_max < cfg.retry_initial || cfg.retry_max > 60000 ||
        cfg.bind_port < 0 || cfg.bind_port > 65535 || cfg.max_output_bytes < 188 || cfg.max_output_bytes > 1073741824ULL) bad = 1;
    if (!strcmp(cfg.mode, "listener")) {
        if (cfg.bind_port == 0 || cfg.remote_host[0] || cfg.remote_port != -1 || cfg.outgoing[0] ||
            (!strcmp(cfg.policy, "disabled") && cfg.expected[0]) ||
            (strcmp(cfg.policy, "disabled") && !cfg.expected[0])) bad = 1;
    } else if (!cfg.remote_host[0] || cfg.remote_port < 1 || cfg.remote_port > 65535 ||
               strcmp(cfg.policy, "disabled") || cfg.expected[0] || cfg.cidr_count) bad = 1;
    if (cfg.encryption != !!cfg.secret_file[0]) bad = 1;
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
    (void)opaque; (void)ns; (void)version;
    const char *reason = NULL;
    size_t len = id ? strnlen(id, 513) : 0;
    if (!allowed(peer)) reason = "cidr_denied";
    else if (active) reason = "source_busy";
    else if (len > 512) reason = "id_too_long";
    else if ((!strcmp(cfg.policy, "disabled") && len) ||
             (!strcmp(cfg.policy, "optional") && len && strcmp(id, cfg.expected)) ||
             (!strcmp(cfg.policy, "required") && (!len || strcmp(id, cfg.expected)))) reason = "stream_id_denied";
    if (reason) {
        rejected++;
        log_event("rejected", reason);
        health_write(SRT_INVALID_SOCK);
        return -1;
    }
    return 0;
}
static int address(const char *host, int port, int passive, struct addrinfo **out) {
    char p[8]; snprintf(p, sizeof p, "%d", port);
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_DGRAM,
                             .ai_flags = passive ? AI_PASSIVE : 0};
    return getaddrinfo(host[0] ? host : NULL, p, &hints, out);
}
static int options(SRTSOCKET sock, int listener) {
    int yes = 1, timeout = 500;
    if (srt_setsockflag(sock, SRTO_TRANSTYPE, &(int){SRTT_LIVE}, sizeof(int)) ||
        srt_setsockflag(sock, SRTO_LATENCY, &cfg.latency, sizeof cfg.latency) ||
        srt_setsockflag(sock, SRTO_RCVTIMEO, &timeout, sizeof timeout) ||
        srt_setsockflag(sock, SRTO_ENFORCEDENCRYPTION, &yes, sizeof yes)) return -1;
    if (!listener && cfg.outgoing[0] && srt_setsockflag(sock, SRTO_STREAMID, cfg.outgoing, (int)strlen(cfg.outgoing))) return -1;
    if (cfg.encryption) {
        char pass[80] = {0}; FILE *f = fopen(cfg.secret_file, "r");
        if (!f || !fgets(pass, sizeof pass, f)) { if (f) fclose(f); return -1; }
        fclose(f); pass[strcspn(pass, "\r\n")] = 0;
        size_t n = strlen(pass);
        int result = n < 10 || n > 79 || srt_setsockflag(sock, SRTO_PASSPHRASE, pass, (int)n);
        memset(pass, 0, sizeof pass);
        if (result) return -1;
    }
    return 0;
}
static void receive_stream(SRTSOCKET sock) {
    char buf[1456];
    int fd = open(cfg.output, O_WRONLY | O_CREAT | O_APPEND | O_NONBLOCK | O_CLOEXEC, 0600);
    if (fd < 0) { set_state("Error", "output_open_failed"); return; }
    connected_at = time(NULL);
    set_state("Connected", "accepted");
    while (!stopping) {
        int n = srt_recvmsg2(sock, buf, sizeof buf, NULL);
        if (n < 0) {
            if (srt_getsockstate(sock) == SRTS_CONNECTED) { health_write(sock); continue; }
            break;
        }
        if (!n) continue;
        received_bytes += (uint64_t)n; last_packet = time(NULL);
        if (output_bytes + (uint64_t)n <= cfg.max_output_bytes) {
            ssize_t written = write(fd, buf, (size_t)n);
            if (written > 0) output_bytes += (uint64_t)written;
            else if (written < 0 && errno != EAGAIN) { set_state("Error", "output_write_failed"); break; }
        }
        health_write(sock);
    }
    close(fd); connected_at = 0;
    log_event("disconnected", stopping ? "shutdown" : "source_lost");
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
    while (!stopping) {
        SRTSOCKET peer = srt_accept(listener, NULL, NULL);
        if (peer == SRT_INVALID_SOCK) { struct timespec t = {0, 100000000}; nanosleep(&t, NULL); continue; }
        active = 1;
        receive_stream(peer); srt_close(peer); active = 0;
        if (!stopping) { set_state("Listening", "source_lost"); health_write(SRT_INVALID_SOCK); }
    }
    srt_close(listener); return 0;
}
static int run_caller(void) {
    int delay = cfg.retry_initial;
    while (!stopping) {
        SRTSOCKET sock = srt_create_socket(); struct addrinfo *remote = NULL, *bind_addr = NULL;
        if (sock == SRT_INVALID_SOCK || options(sock, 0) || address(cfg.remote_host, cfg.remote_port, 0, &remote) ||
            address(cfg.bind_host, cfg.bind_port, 1, &bind_addr)) { if (sock != SRT_INVALID_SOCK) srt_close(sock); return -1; }
        if (cfg.bind_port && srt_bind(sock, bind_addr->ai_addr, (int)bind_addr->ai_addrlen)) { freeaddrinfo(remote); freeaddrinfo(bind_addr); srt_close(sock); return -1; }
        freeaddrinfo(bind_addr);
        set_state(reconnect_attempts ? "Reconnecting" : "Connecting", "dial"); health_write(SRT_INVALID_SOCK);
        int result = srt_connect(sock, remote->ai_addr, (int)remote->ai_addrlen);
        freeaddrinfo(remote);
        if (!result) { delay = cfg.retry_initial; receive_stream(sock); }
        else log_event("disconnected", "connect_failed");
        srt_close(sock);
        if (stopping) break;
        reconnect_attempts++;
        set_state("Reconnecting", "retry_wait"); health_write(SRT_INVALID_SOCK);
        for (int elapsed = 0; elapsed < delay && !stopping; elapsed += 100) {
            struct timespec t = {0, 100000000}; nanosleep(&t, NULL);
        }
        if (delay < cfg.retry_max / 2) delay *= 2; else delay = cfg.retry_max;
    }
    return 0;
}
int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "--check-health")) {
        json_error_t err; json_t *h = json_load_file(argv[2], 0, &err);
        const char *s = h ? str(h, "state") : NULL;
        int ok = s && (!strcmp(s, "Listening") || !strcmp(s, "Connected") || !strcmp(s, "Reconnecting"));
        if (h) json_decref(h);
        return ok ? 0 : 1;
    }
    if (argc != 3 || strcmp(argv[1], "--config")) return 2;
    if (load_config(argv[2])) { fputs("invalid gateway configuration\n", stderr); return 2; }
    if (!cfg.enabled) { set_state("Disabled", "configured"); health_write(SRT_INVALID_SOCK); return 0; }
    signal(SIGINT, on_signal); signal(SIGTERM, on_signal);
    if (srt_startup()) return 3;
    int rc = !strcmp(cfg.mode, "listener") ? run_listener() : run_caller();
    set_state(rc ? "Error" : "Stopping", rc ? "runtime_failed" : "shutdown");
    health_write(SRT_INVALID_SOCK); srt_cleanup();
    return rc ? 3 : 0;
}
