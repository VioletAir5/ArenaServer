# syntax=docker/dockerfile:1.7.1

ARG UBUNTU_SNAPSHOT=20261123T000000Z
FROM ubuntu:26.04@sha256:d66b366dac61b575bee2aef07e9c26e8070096fbe84a3d4d3eb0da069b5d76db AS base

FROM scratch AS bootstrap-ca
ADD --chmod=0444 --checksum=sha256:427c064216761a1e72a8b30f0d954d08cb6e4435a82091fb865afd20c8497285 \
    https://curl.se/ca/cacert-2026-11-05.pem /arena-ca.pem

FROM base AS builder
ARG UBUNTU_SNAPSHOT
ARG BUILD_JOBS=2
RUN --mount=from=bootstrap-ca,source=/arena-ca.pem,target=/tmp/arena-ca.pem \
    apt-get -o Acquire::https::CAInfo=/tmp/arena-ca.pem -S "$UBUNTU_SNAPSHOT" update \
    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::https::CAInfo=/tmp/arena-ca.pem \
        -S "$UBUNTU_SNAPSHOT" install -y --no-install-recommends \
        ca-certificates cmake g++-15 gcc-15 libboost-dev libprotobuf-dev libspdlog-dev \
        libssl-dev ninja-build protobuf-compiler python3 python3-pip \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
COPY CMakeLists.txt ./
COPY domain domain
COPY shared shared
COPY services services
COPY tools/runtime/RunServices.py tools/runtime/
COPY deploy/container/Container.py deploy/container/requirements.lock deploy/container/
RUN cmake -S . -B /build -G Ninja \
        -DCMAKE_C_COMPILER=gcc-15 -DCMAKE_CXX_COMPILER=g++-15 \
        -DCMAKE_BUILD_TYPE=Release -DARENA_ENABLE_UBSAN=OFF -DBUILD_TESTING=OFF \
    && cmake --build /build --parallel "$BUILD_JOBS" \
        --target ArenaAuth ArenaLobby ArenaRoom ArenaServer \
    && install -Ds /build/services/auth/ArenaAuth /runtime/build/services/auth/ArenaAuth \
    && install -Ds /build/services/lobby/ArenaLobby /runtime/build/services/lobby/ArenaLobby \
    && install -Ds /build/services/room/worker/ArenaRoom /runtime/build/services/room/worker/ArenaRoom \
    && install -Ds /build/services/gateway/app/ArenaServer /runtime/build/services/gateway/app/ArenaServer \
    && install -Dm644 /build/shared/generated/rpc.desc /runtime/build/shared/generated/rpc.desc
RUN python3 -m pip --isolated install --disable-pip-version-check \
        --target /python --no-cache-dir --only-binary=:all: --require-hashes \
        -r deploy/container/requirements.lock \
    && mkdir -p /runtime/services/storage /runtime/shared/runtime /runtime/tools/runtime /migrations \
    && cp services/storage/*.py /runtime/services/storage/ \
    && cp shared/runtime/*.py /runtime/shared/runtime/ \
    && cp tools/runtime/RunServices.py deploy/container/Container.py /runtime/tools/runtime/ \
    && cp services/storage/migrations/*.sql /migrations/ \
    && python3 -m compileall -qb -f --invalidation-mode checked-hash \
        -s /runtime -p /opt/arena /runtime \
    && find /runtime -type f -name '*.py' -delete

FROM base AS runtime-base
ARG UBUNTU_SNAPSHOT
RUN --mount=from=bootstrap-ca,source=/arena-ca.pem,target=/tmp/arena-ca.pem \
    apt-get -o Acquire::https::CAInfo=/tmp/arena-ca.pem -S "$UBUNTU_SNAPSHOT" update \
    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::https::CAInfo=/tmp/arena-ca.pem \
        -S "$UBUNTU_SNAPSHOT" install -y --no-install-recommends \
        ca-certificates libprotobuf32t64 libspdlog1.15 libssl3t64 libstdc++6 python3 tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m0700 -o 10001 -g 10001 /var/lib/arena/state /var/lib/arena/log
WORKDIR /opt/arena
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=builder /runtime/ /opt/arena/
# Storage starts in the supervisor's clean environment and uses the system Python.
COPY --from=builder /python/ /usr/local/lib/python3.14/dist-packages/
RUN python3 -c 'from services.storage.deadlines import require_bounded_cancel; import services.storage.server; require_bounded_cancel()' \
    && for binary in build/services/auth/ArenaAuth build/services/lobby/ArenaLobby \
        build/services/room/worker/ArenaRoom build/services/gateway/app/ArenaServer; do \
        dependencies="$(ldd "$binary")" || exit 1; \
        case "$dependencies" in *"not found"*) printf '%s\n' "$dependencies"; exit 1 ;; esac; \
    done

FROM runtime-base AS migrations
ARG UBUNTU_SNAPSHOT
RUN apt-get -S "$UBUNTU_SNAPSHOT" update \
    && DEBIAN_FRONTEND=noninteractive apt-get -S "$UBUNTU_SNAPSHOT" install -y \
       --no-install-recommends postgresql-client-18 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /migrations/ /opt/arena/services/storage/migrations/
USER 10001:10001
ENTRYPOINT ["/usr/bin/python3", "-m", "services.storage.migrate"]
CMD ["status"]

FROM runtime-base AS runtime
ENV ARENA_GATEWAY_LOOPBACK_ONLY=0
USER 10001:10001
EXPOSE 8888 8889
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=5s --timeout=2s --start-period=60s --retries=3 \
    CMD ["/usr/bin/python3", "-m", "tools.runtime.Container", "--healthcheck"]
# Set ARENA_GATEWAY_HEALTH_PORT to customize the private readiness port.
ENTRYPOINT ["/usr/bin/python3", "-m", "tools.runtime.Container"]
