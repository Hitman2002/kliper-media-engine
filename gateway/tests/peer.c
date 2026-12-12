#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <srt/srt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static const char *expected;
static int callback(void *opaque, SRTSOCKET ns, int version, const struct sockaddr *addr, const char *id) {
    (void)opaque; (void)ns; (void)version; (void)addr;
    const char *actual = id ? id : "";
    if (strcmp(actual, expected)) { fputs("caller Stream ID rejected\n", stderr); return -1; }
    return 0;
}
int main(int argc, char **argv) {
    if (argc != 4) return 2;
    int port = atoi(argv[1]); expected = strcmp(argv[2], "-") ? argv[2] : "";
    FILE *input = fopen(argv[3], "rb"); if (!input) return 2;
    if (srt_startup()) return 3;
    SRTSOCKET listener = srt_create_socket();
    int live = SRTT_LIVE;
    struct sockaddr_in addr = {.sin_family = AF_INET, .sin_port = htons((unsigned short)port)};
    inet_pton(AF_INET, "127.0.0.1", &addr.sin_addr);
    if (listener == SRT_INVALID_SOCK ||
        srt_setsockflag(listener, SRTO_TRANSTYPE, &live, sizeof live) ||
        srt_listen_callback(listener, callback, NULL) ||
        srt_bind(listener, (struct sockaddr *)&addr, sizeof addr) || srt_listen(listener, 1)) return 3;
    puts("peer listening"); fflush(stdout);
    SRTSOCKET peer = srt_accept(listener, NULL, NULL);
    if (peer == SRT_INVALID_SOCK) return 4;
    char buf[1316]; size_t count;
    while ((count = fread(buf, 1, sizeof buf, input)) > 0) {
        if (srt_sendmsg2(peer, buf, (int)count, NULL) < 0) return 5;
        struct timespec pace = {0, 2000000}; nanosleep(&pace, NULL);
    }
    struct timespec drain = {1, 0}; nanosleep(&drain, NULL);
    fclose(input); srt_close(peer); srt_close(listener); srt_cleanup();
    puts("peer sent MPEG-TS"); return 0;
}
