/* Staging-only libsrt sender. Reads publish secret from a mounted file, never argv. */
#include <arpa/inet.h>
#include <errno.h>
#include <netdb.h>
#include <srt/srt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    int deny = argc == 2 && strcmp(argv[1], "--deny") == 0;
    int no_id = argc == 2 && strcmp(argv[1], "--deny-no-id") == 0;
    if (!((argc == 1) || deny || no_id)) return 2;
    char password[64] = {0};
    if (deny || no_id) {
        strcpy(password, "invalid");
    } else {
        FILE *file = fopen("/run/secrets/publish_password", "r");
        if (!file || !fgets(password, sizeof password, file)) return 3;
        fclose(file);
        password[strcspn(password, "\r\n")] = 0;
        if (strlen(password) != 48) return 3;
    }
    char streamid[128];
    if (snprintf(streamid, sizeof streamid, "publish:pilot:gateway_publish:%s", password) >= (int)sizeof streamid) return 3;
    memset(password, 0, sizeof password);
    if (srt_startup() != 0) return 4;
    SRTSOCKET sock = srt_create_socket();
    if (sock == SRT_INVALID_SOCK) return 4;
    if (!no_id && srt_setsockflag(sock, SRTO_STREAMID, streamid, (int)strlen(streamid)) != 0) return 5;
    memset(streamid, 0, sizeof streamid);
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_DGRAM};
    struct addrinfo *address = NULL;
    if (getaddrinfo("mediamtx", "8890", &hints, &address) != 0) return 6;
    int connected = srt_connect(sock, address->ai_addr, (int)address->ai_addrlen);
    freeaddrinfo(address);
    if (deny || no_id) {
        if (connected == 0) {
            srt_close(sock);
            srt_cleanup();
            fprintf(stderr, "Unexpected authorization of invalid SRT publisher\n");
            return 7;
        }
        srt_close(sock);
        srt_cleanup();
        puts(no_id ? "SRT caller without Stream ID rejected." : "Invalid SRT publisher rejected.");
        return 0;
    }
    if (connected != 0) {
        fprintf(stderr, "Authorized SRT connection rejected\n");
        return 8;
    }
    char payload[1316];
    size_t total = 0;
    for (;;) {
        ssize_t n = read(STDIN_FILENO, payload, sizeof payload);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) return 9;
        if (n == 0) break;
        if (srt_sendmsg2(sock, payload, (int)n, NULL) < 0) return 10;
        total += (size_t)n;
    }
    srt_close(sock);
    srt_cleanup();
    if (total < 10000) return 11;
    printf("Authorized SRT publisher sent %zu bytes.\n", total);
    return 0;
}
