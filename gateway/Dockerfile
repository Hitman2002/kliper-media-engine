FROM alpine:3.20.3@sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a AS build
RUN apk add --no-cache build-base=0.5-r3 libsrt-dev=1.5.3-r0 jansson-dev=2.14-r4
COPY gateway.c /src/gateway.c
COPY media_sink.c media_sink.h dvr_sink.c dvr_sink.h queue_lock.h /src/
ARG ENABLE_TEST_HOOKS=0
RUN case "$ENABLE_TEST_HOOKS" in 0) FLAGS=;; 1) FLAGS=-DKLIPER_TEST_HOOKS;; *) exit 2;; esac && \
    cc -std=c11 -O2 -Wall -Wextra -Werror -pthread $FLAGS -o /gateway /src/gateway.c /src/media_sink.c /src/dvr_sink.c -lsrt -ljansson

FROM alpine:3.20.3@sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a
ARG GATEWAY_SOURCE_SHA=local-test
ARG ENABLE_TEST_HOOKS=0
LABEL org.opencontainers.image.source="https://github.com/Hitman2002/kliper-media-engine" \
      io.kliper.component="native-srt-gateway" \
      io.kliper.source-sha="${GATEWAY_SOURCE_SHA}" \
      io.kliper.test-hooks="${ENABLE_TEST_HOOKS}"
RUN apk add --no-cache libsrt=1.5.3-r0 jansson=2.14-r4 && \
    addgroup -g 20051 kliper && adduser -D -u 20051 -G kliper kliper
COPY --from=build /gateway /usr/local/bin/kliper-gateway
USER 20051:20051
ENTRYPOINT ["/usr/local/bin/kliper-gateway"]
CMD ["--config", "/config/channel.json"]
HEALTHCHECK --interval=10s --timeout=3s --retries=3 CMD ["/usr/local/bin/kliper-gateway", "--check-health", "/run/kliper/health.json"]
