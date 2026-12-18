# syntax=docker/dockerfile:1.7
#
# Server Clock — a small monitor that renders 240x240 dashboard screen and pushes
# them to a SmallTV Ultra clock.
#
#   docker build -t server-clock .
#   docker run -d --name server-clock --read-only --tmpfs /tmp \
#     --security-opt no-new-privileges:true \
#     -v /:/host:ro -v /var/run/docker.sock:/var/run/docker.sock:ro \
#     -e CLOCK_URL=http://clock.local \
#     -e KUMA_URL=http://host.docker.internal:3001 \
#     -e TZ=America/New_York \
#     server-clock
#
# Compose users: see docker-compose.yml and .env.example.
#
# The app needs no compiler or build stage: it is four Python files, four fonts,
# a small set of Heroicons micro icon PNGs and Pillow. The image stays on the default root
# user on purpose — it reads
# the host's mounted process/sysfs trees and the Docker socket, which a
# non-root user typically cannot open — and stays read-only apart from /tmp.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOST_ROOT=/host \
    DOCKER_SOCK=/var/run/docker.sock \
    TZ=UTC \
    TIME_FORMAT=12h

# Pillow publishes manylinux wheels for both amd64 and arm64, so this installs
# without a compiler or libjpeg/libfreetype build dependencies.
# tzdata supplies the IANA timezone database used by the TZ env var (e.g.
# TZ=America/New_York); Pillow ships wheels for both target architectures.
RUN pip install --no-cache-dir "pillow>=11,<13" tzdata

WORKDIR /app
COPY app.py collector.py render.py device.py ./
COPY fonts/ ./fonts/
COPY icons/ ./icons/

# ---------------------------------------------------------------------------
# Image metadata (OCI)
# ---------------------------------------------------------------------------
#
# Version, revision and source are build arguments so the published GHCR image
# carries the same values as its tag and `docker inspect` can answer which
# release is running. Defaults keep a local `docker build .` honest rather than
# inventing a plausible-looking release.
ARG VERSION=dev
ARG REVISION=local
ARG CREATED
ARG SOURCE_URL=https://github.com/ksmarty/server-clock
LABEL org.opencontainers.image.title="Server Clock" \
      org.opencontainers.image.description="Server monitoring dashboard for a SmallTV Ultra clock: Uptime Kuma, Docker, disk and system diagnostics." \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.source="${SOURCE_URL}" \
      org.opencontainers.image.url="${SOURCE_URL}" \
      org.opencontainers.image.documentation="${SOURCE_URL}#readme" \
      org.opencontainers.image.licenses="MIT"

CMD ["python", "app.py"]
