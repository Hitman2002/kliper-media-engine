# A disposable double of the installed lab guest for rehearsing the upgrade. Build context:
# the extracted KLIPER_DEPS medium, from which PostgreSQL 18.7 is taken. The rest is the same
# noble userland as the guest (systemd 255, Python 3.12).
FROM ubuntu:24.04@sha256:b70dd3c4c01054b2d52f59986b17a9b070612a0a8eee1bc8a8dde885bd120e18
ENV DEBIAN_FRONTEND=noninteractive
COPY debs /debs
RUN printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d && chmod +x /usr/sbin/policy-rc.d \
 && echo 'create_main_cluster = false' > /tmp/createcluster.conf \
 && mkdir -p /etc/postgresql-common && cp /tmp/createcluster.conf /etc/postgresql-common/ \
 && apt-get update \
 && apt-get install -y --no-install-recommends systemd systemd-sysv dbus iproute2 nftables \
      openssl sudo util-linux procps python3 python3-venv python3-gi gir1.2-glib-2.0 \
      /debs/postgresql-18_*.deb /debs/postgresql-client-18_*.deb /debs/postgresql-common_*.deb \
      /debs/postgresql-client-common_*.deb /debs/libpq5_*.deb \
 && rm -rf /debs /var/lib/apt/lists/*
STOPSIGNAL SIGRTMIN+3
