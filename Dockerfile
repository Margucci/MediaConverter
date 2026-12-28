# MediaConverter image.
# Two ffmpeg builds are installed:
#   jellyfin-ffmpeg  encoding and probing. Bundles the NVIDIA, Intel and AMD driver stacks.
#   BtbN static      quality measurement only (libvmaf), runs on the CPU.
# MKVToolNix (mkvpropedit) clears a subtitle default mark in place for the one-time list of vc/submark.py;
# it goes again with that module if nothing else uses it by then.
FROM python:3.12-slim-bookworm

ARG JELLYFIN_FFMPEG_PACKAGE=jellyfin-ffmpeg8
ARG VMAF_FFMPEG_URL=https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl gnupg xz-utils; \
    install -d /etc/apt/keyrings; \
    curl -fsSL https://repo.jellyfin.org/jellyfin_team.gpg.key | gpg --dearmor --yes --output /etc/apt/keyrings/jellyfin.gpg; \
    printf 'Types: deb\nURIs: https://repo.jellyfin.org/debian\nSuites: bookworm\nComponents: main\nArchitectures: amd64\nSigned-By: /etc/apt/keyrings/jellyfin.gpg\n' > /etc/apt/sources.list.d/jellyfin.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends "${JELLYFIN_FFMPEG_PACKAGE}" mkvtoolnix; \
    mkvpropedit --version; \
    mkdir -p /opt/vmaf /tmp/ff; \
    curl -fsSL "${VMAF_FFMPEG_URL}" -o /tmp/ff/ffmpeg.tar.xz; \
    tar -xJf /tmp/ff/ffmpeg.tar.xz -C /tmp/ff --strip-components=1; \
    install -m 0755 /tmp/ff/bin/ffmpeg /opt/vmaf/ffmpeg; \
    /opt/vmaf/ffmpeg -hide_banner -filters | grep -q libvmaf; \
    /usr/lib/jellyfin-ffmpeg/ffmpeg -hide_banner -version | head -n 1; \
    rm -rf /tmp/ff; \
    apt-get purge -y gnupg xz-utils; apt-get autoremove -y; \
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
