/* Prints the version and file of the libsrt this process actually loaded (not the package version). */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <srt/srt.h>
#include <stdio.h>

int main(void) {
    unsigned version = srt_getversion();
    Dl_info info;
    const char *file = dladdr((void *)srt_getversion, &info) && info.dli_fname ? info.dli_fname : "unknown";
    printf("{\"version\":\"%u.%u.%u\",\"library\":\"%s\"}\n", version >> 16, (version >> 8) & 255, version & 255, file);
    return 0;
}
