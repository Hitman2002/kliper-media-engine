#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <netdb.h>
#include <srt/srt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>

int main(int argc, char **argv) {
    if ((argc != 4 && argc != 5) || strlen(argv[2]) != 1) return 2;
    const char *mode = argc == 5 ? argv[4] : "send";
    if (strcmp(mode, "send") && strcmp(mode, "disconnect") && strcmp(mode, "abort")) return 2;
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_DGRAM};
    struct addrinfo *address = NULL;
    if (getaddrinfo("gateway", argv[1], &hints, &address)) return 2;
    if (srt_startup()) return 3;
    SRTSOCKET sock = srt_create_socket();
    int live = SRTT_LIVE;
    if (sock == SRT_INVALID_SOCK || srt_setsockflag(sock, SRTO_TRANSTYPE, &live, sizeof live)) return 3;
    if (!strcmp(mode, "abort")) {
        int no = 0;
        if (srt_setsockflag(sock, SRTO_SNDSYN, &no, sizeof no)) return 3;
    }
    puts("ready"); fflush(stdout);
    struct stat st;
    for (int i = 0; i < 10000 && stat(argv[3], &st); ++i) {
        struct timespec pause = {0, 1000000}; nanosleep(&pause, NULL);
    }
    if (stat(argv[3], &st)) return 4;
    int connected = srt_connect(sock, address->ai_addr, (int)address->ai_addrlen);
    freeaddrinfo(address);
    if (!strcmp(mode, "abort")) { srt_close(sock); srt_cleanup(); return 0; }
    if (connected) { srt_close(sock); srt_cleanup(); return 10; }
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
