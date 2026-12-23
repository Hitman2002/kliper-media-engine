#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <srt/srt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>

static int startup_error(const char *stage) {
    fprintf(stderr, "race: %s: %s\n", stage, srt_getlasterror_str());
    return 3;
}

int main(int argc, char **argv) {
    if ((argc != 5 && argc != 6) || strlen(argv[2]) != 1) return 2;
    const char *mode = argc == 6 ? argv[5] : "send";
    if (strcmp(mode, "send") && strcmp(mode, "disconnect") && strcmp(mode, "abort") && strcmp(mode, "linger")) return 2;
    char *end;
    long port = strtol(argv[1], &end, 10);
    struct sockaddr_in address = {.sin_family = AF_INET};
    if (*end || port < 1 || port > 65535 || inet_pton(AF_INET, argv[4], &address.sin_addr) != 1) {
        fprintf(stderr, "race: expected numeric IPv4 and port\n");
        return 2;
    }
    address.sin_port = htons((unsigned short)port);
    if (srt_startup()) return startup_error("srt_startup");
    SRTSOCKET sock = srt_create_socket();
    int live = SRTT_LIVE;
    if (sock == SRT_INVALID_SOCK) return startup_error("srt_create_socket");
    if (srt_setsockflag(sock, SRTO_TRANSTYPE, &live, sizeof live)) return startup_error("SRTO_TRANSTYPE");
    if (!strcmp(mode, "abort")) {
        int no = 0;
        if (srt_setsockflag(sock, SRTO_SNDSYN, &no, sizeof no)) return startup_error("SRTO_SNDSYN");
    }
    puts("ready"); fflush(stdout);
    struct stat st;
    for (int i = 0; i < 10000 && stat(argv[3], &st); ++i) {
        struct timespec pause = {0, 1000000}; nanosleep(&pause, NULL);
    }
    if (stat(argv[3], &st)) return 4;
    int connected = srt_connect(sock, (struct sockaddr *)&address, sizeof address);
    if (connected && strcmp(mode, "abort")) {
        int error = srt_getlasterror(NULL);
        fprintf(stderr, "race: srt_connect error=%d message=%s", error, srt_getlasterror_str());
        int reason = srt_getrejectreason(sock);
        fprintf(stderr, " reject=%d (%s)\n", reason, srt_rejectreason_str(reason));
    }
    if (!strcmp(mode, "abort")) { srt_close(sock); srt_cleanup(); return 0; }
    if (connected) { srt_close(sock); srt_cleanup(); return 10; }
    if (!strcmp(mode, "linger")) { /* Stay connected long enough to be accepted, then vanish. */
        struct timespec hold = {0, 250000000}; nanosleep(&hold, NULL);
        srt_close(sock); srt_cleanup(); return 0;
    }
    if (!strcmp(mode, "disconnect")) { srt_close(sock); srt_cleanup(); return 0; }
    char packet[1316];
    for (int i = 0; i < 7; ++i) {
        memset(packet + i * 188, argv[2][0], 188);
        packet[i * 188] = 0x47;
    }
    for (int i = 0; i < 30; ++i) {
        if (srt_sendmsg2(sock, packet, sizeof packet, NULL) < 0) return 11;
        struct timespec pace = {0, 10000000}; nanosleep(&pace, NULL);
    }
    struct timespec drain = {1, 0}; nanosleep(&drain, NULL);
    srt_close(sock); srt_cleanup();
    return 0;
}
