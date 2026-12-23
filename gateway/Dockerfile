# libsrt 1.5.7 is built from the pinned upstream commit (libsrt/pin.env): no Alpine release ships
# a libsrt that closes GHSA-m96h-3rc9-xx6h, CVE-2026-55868 and CVE-2026-55869 (3.20/3.21: 1.5.3-r0,
# 3.22/3.23: 1.5.3-r1, edge: 1.5.5-r0). Alpine 3.24 is supported until 2028-06-01 (3.20 and 3.21 are already out of support).
FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS libsrt
RUN apk add --no-cache build-base=0.5-r4 cmake=4.2.3-r0 git=2.54.1-r0 linux-headers=7.0.0-r1 openssl-dev=3.5.10-r0
COPY libsrt/ /libsrt/
RUN /libsrt/build-libsrt.sh /opt/libsrt && \
    install -d /opt/runtime/lib /opt/runtime/share/kliper && \
    cp -a /opt/libsrt/lib/libsrt.so.1* /opt/runtime/lib/ && \
    cp /opt/libsrt/share/kliper/libsrt-build.txt /opt/runtime/share/kliper/

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS build
RUN apk add --no-cache build-base=0.5-r4 jansson-dev=2.15.0-r0
COPY --from=libsrt /opt/libsrt/include /usr/local/include
COPY --from=libsrt /opt/libsrt/lib /usr/local/lib
COPY gateway.c /src/gateway.c
COPY media_sink.c media_sink.h dvr_sink.c dvr_sink.h queue_lock.h /src/
ARG ENABLE_TEST_HOOKS=0
RUN case "$ENABLE_TEST_HOOKS" in 0) FLAGS=;; 1) FLAGS=-DKLIPER_TEST_HOOKS;; *) exit 2;; esac && \
    cc -std=c11 -O2 -Wall -Wextra -Werror -pthread $FLAGS -o /gateway /src/gateway.c /src/media_sink.c /src/dvr_sink.c -lsrt -ljansson

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
ARG GATEWAY_SOURCE_SHA=local-test
ARG ENABLE_TEST_HOOKS=0
LABEL org.opencontainers.image.source="https://github.com/Hitman2002/kliper-media-engine" \
      io.kliper.component="native-srt-gateway" \
      io.kliper.source-sha="${GATEWAY_SOURCE_SHA}" \
      io.kliper.test-hooks="${ENABLE_TEST_HOOKS}" \
      io.kliper.libsrt-version="1.5.7"
RUN apk add --no-cache libstdc++=15.2.0-r5 libgcc=15.2.0-r5 libcrypto3=3.5.10-r0 jansson=2.15.0-r0 && \
    addgroup -g 20051 kliper && adduser -D -u 20051 -G kliper kliper
COPY --from=libsrt /opt/runtime/ /usr/local/
COPY --from=build /gateway /usr/local/bin/kliper-gateway
USER 20051:20051
ENTRYPOINT ["/usr/local/bin/kliper-gateway"]
CMD ["--config", "/config/channel.json"]
HEALTHCHECK --interval=10s --timeout=3s --retries=3 CMD ["/usr/local/bin/kliper-gateway", "--check-health", "/run/kliper/health.json"]
