# MediaConverter image.
# Two ffmpeg builds are installed:
#   jellyfin-ffmpeg  encoding and probing. Bundles the NVIDIA, Intel and AMD driver stacks.
#   BtbN static      quality measurement only (libvmaf), runs on the CPU.
FROM python:3.12-slim-bookworm

# Both builds are fixed by version and checksum: the same two the checks run on (.github/workflows/build.yml).
# A test holds the two files together (tests/test_image_installs_the_ffmpeg_builds_the_checks_use.py), so a
# release never carries a build the tests did not see. To move to newer builds, change both files in one commit.
# The Jellyfin build is installed as its Debian package of that version, which brings the GPU driver stacks.
ARG JELLYFIN_FFMPEG_VERSION=8.1.3-2
ARG JELLYFIN_FFMPEG_SHA256=75558a2282c6f6f3ce88dd10e87c4b4d3af4736a1a1c812a57c1c57f849b58f6
ARG VMAF_FFMPEG_URL=https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-N-129410-g7deb6639f9-linux64-gpl.tar.xz
ARG VMAF_FFMPEG_SHA256=d6f0959892078e58b7e1c7f90c00a8385c69bbcbfbce7a26f53892523ab972d7

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl xz-utils; \
    mkdir -p /opt/vmaf /tmp/ff; \
    curl -fsSL "https://github.com/jellyfin/jellyfin-ffmpeg/releases/download/v${JELLYFIN_FFMPEG_VERSION}/jellyfin-ffmpeg8_${JELLYFIN_FFMPEG_VERSION}-bookworm_amd64.deb" -o /tmp/ff/jellyfin-ffmpeg.deb; \
    echo "${JELLYFIN_FFMPEG_SHA256}  /tmp/ff/jellyfin-ffmpeg.deb" | sha256sum -c -; \
    apt-get install -y --no-install-recommends /tmp/ff/jellyfin-ffmpeg.deb; \
    curl -fsSL "${VMAF_FFMPEG_URL}" -o /tmp/ff/ffmpeg.tar.xz; \
    echo "${VMAF_FFMPEG_SHA256}  /tmp/ff/ffmpeg.tar.xz" | sha256sum -c -; \
    tar -xJf /tmp/ff/ffmpeg.tar.xz -C /tmp/ff --strip-components=1; \
    install -m 0755 /tmp/ff/bin/ffmpeg /opt/vmaf/ffmpeg; \
    /opt/vmaf/ffmpeg -hide_banner -filters | grep -q libvmaf; \
    /usr/lib/jellyfin-ffmpeg/ffmpeg -hide_banner -version | head -n 1 | grep -F "version ${JELLYFIN_FFMPEG_VERSION%-*}-Jellyfin"; \
    /usr/lib/jellyfin-ffmpeg/ffprobe -hide_banner -version | head -n 1; \
    rm -rf /tmp/ff; \
    apt-get purge -y xz-utils; apt-get autoremove -y; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
# Exact versions with checksums (generated from requirements.in); pip refuses anything else.
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
COPY VERSION CHANGELOG.md LICENSE ./
COPY vc ./vc
COPY web ./web

ENV VC_FFMPEG=/usr/lib/jellyfin-ffmpeg/ffmpeg \
    VC_FFPROBE=/usr/lib/jellyfin-ffmpeg/ffprobe \
    VC_FFMPEG_VMAF=/opt/vmaf/ffmpeg \
    VC_DATA_DIR=/config \
    VC_MEDIA_ROOTS=/media \
    VC_CONTAINER=1 \
    VC_PORT=7645 \
    NVIDIA_VISIBLE_DEVICES=all \
    NVIDIA_DRIVER_CAPABILITIES=compute,video,utility \
    PYTHONUNBUFFERED=1

VOLUME ["/config"]
EXPOSE 7645
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD curl -fsS http://127.0.0.1:${VC_PORT:-7645}/api/health > /dev/null || exit 1
CMD ["sh", "-c", "exec uvicorn vc.api:app --host 0.0.0.0 --port ${VC_PORT}"]
