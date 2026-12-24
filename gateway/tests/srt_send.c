/* Test-only SRT sender relay (GATEWAY-SEC-1.2): reads a byte stream on stdin and sends it as SRT live datagrams.
 *
 * Why it exists: libsrt's receiver discards every packet that has not reached its TSBPD play time when the sender's
 * SHUTDOWN arrives. A sender that closes right after its last write therefore loses up to `latency` worth of data at
 * the end of the stream (measured with libsrt 1.5.3 and 1.5.7 alike, docs/gateway-sec-1-libsrt.md, F-SEC11-1).
 * FFmpeg's own srt:// output closes immediately, and `linger` does not help because it only waits for the sender
 * buffer, not for the receiver's play time. This relay drains its send buffer at end of input and then holds the
 * connection open for `hold_ms` (latency plus a margin) before closing.
 *
 *   srt_send HOST PORT LATENCY_MS HOLD_MS < stream
 */
#include <arpa/inet.h>
#include <netdb.h>
#include <srt/srt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum { PAYLOAD = 1316 };

static int fail(const char *what) {
    fprintf(stderr, "srt_send: %s: %s\n", what, srt_getlasterror_str());
    return 2;
}

int main(int argc, char **argv) {
    if (argc != 5) { fprintf(stderr, "usage: srt_send HOST PORT LATENCY_MS HOLD_MS < stream\n"); return 1; }
    int latency = atoi(argv[3]), hold_ms = atoi(argv[4]);
    if (latency < 20 || hold_ms < latency) { fprintf(stderr, "srt_send: HOLD_MS must be at least LATENCY_MS\n"); return 1; }
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_DGRAM}, *res = NULL;
    if (getaddrinfo(argv[1], argv[2], &hints, &res) || !res) { fprintf(stderr, "srt_send: cannot resolve %s\n", argv[1]); return 1; }
    if (srt_startup() == SRT_ERROR) return fail("startup");
    SRTSOCKET s = srt_create_socket();
    int live = SRTT_LIVE;
    if (srt_setsockflag(s, SRTO_TRANSTYPE, &live, sizeof live) || srt_setsockflag(s, SRTO_LATENCY, &latency, sizeof latency))
        return fail("options");
    if (srt_connect(s, res->ai_addr, (int)res->ai_addrlen) == SRT_ERROR) return fail("connect");
    freeaddrinfo(res);
    char buf[PAYLOAD];
    size_t have = 0;
    int eof = 0;
    while (!eof) {
        ssize_t n = read(STDIN_FILENO, buf + have, sizeof buf - have);
        if (n < 0) { perror("srt_send: read"); return 2; }
        if (n == 0) eof = 1;
        have += (size_t)n;
        if (have == sizeof buf || (eof && have)) {
            if (srt_sendmsg2(s, buf, (int)have, NULL) == SRT_ERROR) return fail("send");
            have = 0;
        }
    }
    SRT_TRACEBSTATS st;
    for (int i = 0; i < 5000 && !srt_bistats(s, &st, 0, 1) && st.pktSndBuf > 0; i++) usleep(1000);
    usleep((useconds_t)hold_ms * 1000);
    srt_close(s);
    srt_cleanup();
    return 0;
}
