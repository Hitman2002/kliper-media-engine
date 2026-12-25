// Minimal reproduction of the final-packet question (GATEWAY-SEC-1.2). One program, two roles.
//   tail send HOST PORT PACKETS CLOSEMODE      CLOSEMODE: now | drain | sleep<ms>
//   tail recv PORT
// Sender: PACKETS numbered 1316-byte datagrams paced at ~8 Mb/s, then one final 188-byte datagram (seq = PACKETS),
// like the last TS packet of an FFmpeg stream, then closes as told. Receiver reports what arrived and why it ended.
#include <arpa/inet.h>
#include <srt/srt.h>
#include <stdint.h>
#include <sys/socket.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static void stats(const char *tag, SRTSOCKET s) {
    SRT_TRACEBSTATS t;
    if (srt_bistats(s, &t, 0, 1)) { printf("%s stats unavailable: %s\n", tag, srt_getlasterror_str()); return; }
    printf("%s pktSent=%lld pktRecv=%lld pktSndLoss=%d pktRetrans=%d pktSndDrop=%d pktRcvDrop=%d pktRcvLoss=%d "
           "pktSndBuf=%d byteSndBuf=%d pktRcvBuf=%d\n", tag, (long long)t.pktSent, (long long)t.pktRecv, t.pktSndLoss,
           t.pktRetrans, t.pktSndDrop, t.pktRcvDrop, t.pktRcvLoss, t.pktSndBuf, t.byteSndBuf, t.pktRcvBuf);
}

static int sender(const char *host, int port, int packets, const char *mode) {
    srt_startup();
    SRTSOCKET s = srt_create_socket();
    int live = SRTT_LIVE, latency = getenv("TAIL_LAT") ? atoi(getenv("TAIL_LAT")) : 120;
    srt_setsockflag(s, SRTO_TRANSTYPE, &live, sizeof live);
    srt_setsockflag(s, SRTO_LATENCY, &latency, sizeof latency);
    if (!strncmp(mode, "linger", 6)) {
        struct linger l = {1, atoi(mode + 6)};
        if (srt_setsockflag(s, SRTO_LINGER, &l, sizeof l)) { printf("linger: %s\n", srt_getlasterror_str()); return 2; }
    }
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(port)};
    inet_pton(AF_INET, host, &a.sin_addr);
    if (srt_connect(s, (struct sockaddr *)&a, sizeof a) == SRT_ERROR) { printf("connect: %s\n", srt_getlasterror_str()); return 2; }
    char buf[1316];
    memset(buf, 0x47, sizeof buf);
    for (int i = 0; i < packets; i++) {
        memcpy(buf, &i, 4);
        if (srt_sendmsg2(s, buf, sizeof buf, NULL) == SRT_ERROR) { printf("send %d: %s\n", i, srt_getlasterror_str()); return 3; }
        struct timespec d = {0, 1300000}; nanosleep(&d, NULL);
    }
    if (getenv("TAIL_GAP_MS")) usleep((useconds_t)atoi(getenv("TAIL_GAP_MS")) * 1000);  // idle time before the last write, like FFmpeg's trailer
    memcpy(buf, &packets, 4);
    if (srt_sendmsg2(s, buf, 188, NULL) == SRT_ERROR) { printf("final send: %s\n", srt_getlasterror_str()); return 3; }
    stats("sender before close", s);
    if (!strcmp(mode, "drain")) {
        int n = 0;
        SRT_TRACEBSTATS t;
        while (n++ < 5000 && !srt_bistats(s, &t, 0, 1) && t.pktSndBuf > 0) usleep(1000);
        stats("sender drained", s);
    } else if (!strncmp(mode, "sleep", 5)) {
        usleep((useconds_t)atoi(mode + 5) * 1000);
        stats("sender after sleep", s);
    }
    struct timespec c0, c1; clock_gettime(CLOCK_MONOTONIC, &c0);
    srt_close(s);
    clock_gettime(CLOCK_MONOTONIC, &c1);
    printf("sender closed (%s) srt_close took %ld ms\n", mode, (c1.tv_sec - c0.tv_sec) * 1000 + (c1.tv_nsec - c0.tv_nsec) / 1000000);
    srt_cleanup();
    return 0;
}

static int receiver(int port) {
    srt_startup();
    SRTSOCKET l = srt_create_socket();
    int live = SRTT_LIVE, latency = getenv("TAIL_LAT") ? atoi(getenv("TAIL_LAT")) : 120, timeout = 3000;
    srt_setsockflag(l, SRTO_TRANSTYPE, &live, sizeof live);
    srt_setsockflag(l, SRTO_LATENCY, &latency, sizeof latency);
    srt_setsockflag(l, SRTO_RCVTIMEO, &timeout, sizeof timeout);
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(port), .sin_addr.s_addr = INADDR_ANY};
    srt_bind(l, (struct sockaddr *)&a, sizeof a);
    srt_listen(l, 1);
    SRTSOCKET s = srt_accept(l, NULL, NULL);
    if (s == SRT_INVALID_SOCK) { printf("accept: %s\n", srt_getlasterror_str()); return 2; }
    char buf[1500];
    long count = 0, bytes = 0; int last = -1, short_seen = 0, first_err = 0; char err[200] = "";
    for (;;) {
        int n = srt_recvmsg(s, buf, sizeof buf);
        if (n == SRT_ERROR && getenv("TAIL_RETRY_MS") && srt_getlasterror(NULL) == SRT_ECONNLOST) {
            // diagnostic: does the receiver still have data that was not yet due when SHUTDOWN arrived?
            struct timespec t0, t1; clock_gettime(CLOCK_MONOTONIC, &t0); int got = 0;
            for (;;) {
                clock_gettime(CLOCK_MONOTONIC, &t1);
                if ((t1.tv_sec - t0.tv_sec) * 1000 + (t1.tv_nsec - t0.tv_nsec) / 1000000 > atoi(getenv("TAIL_RETRY_MS"))) break;
                int m = srt_recvmsg(s, buf, sizeof buf);
                if (m > 0) { count++; bytes += m; got++; if (m >= 4) memcpy(&last, buf, 4); if (m == 188) short_seen = 1; continue; }
                usleep(2000);
            }
            printf("retry after ECONNLOST recovered %d datagrams\n", got);
        }
        if (n == SRT_ERROR) { first_err = srt_getlasterror(NULL); snprintf(err, sizeof err, "%s", srt_getlasterror_str()); break; }
        if (n >= 4) memcpy(&last, buf, 4);
        if (n == 188) short_seen = 1;
        count++; bytes += n;
    }
    printf("receiver: datagrams=%ld bytes=%ld last_seq=%d final_188B_seen=%d ended_by=[%s] code=%d\n", count, bytes, last, short_seen, err, first_err);
    stats("receiver at end", s);
    srt_close(s); srt_close(l); srt_cleanup();
    return 0;
}

int main(int argc, char **argv) {
    if (argc >= 6 && !strcmp(argv[1], "send")) return sender(argv[2], atoi(argv[3]), atoi(argv[4]), argv[5]);
    if (argc >= 3 && !strcmp(argv[1], "recv")) return receiver(atoi(argv[2]));
    fprintf(stderr, "usage: tail send HOST PORT PACKETS now|drain|sleepMS | tail recv PORT\n");
    return 1;
}
