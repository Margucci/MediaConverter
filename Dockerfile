# MediaConverter image.
# Two ffmpeg builds are installed:
#   jellyfin-ffmpeg  encoding and probing. Bundles the NVIDIA, Intel and AMD driver stacks.
#   BtbN static      quality measurement only (libvmaf), runs on the CPU.
# Dolby Vision and HDR10+ metadata is carried across an encode with dovi_tool,
# hdr10plus_tool and MKVToolNix.
FROM python:3.12-slim-bookworm

ARG JELLYFIN_FFMPEG_PACKAGE=jellyfin-ffmpeg8
ARG VMAF_FFMPEG_URL=https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz
ARG DOVI_TOOL_VERSION=2.3.4
ARG HDR10PLUS_TOOL_VERSION=1.7.2
# sha256 of the release archives. Change them together with the versions.
ARG DOVI_TOOL_SHA256=1844258e13c26607b32224bf1fa82b595d3b35949f5467405fda560daad32b3f
ARG HDR10PLUS_TOOL_SHA256=06385f37a639d61ba21d4be3150c863846933bc3b58110e094d8fc8f1c2249f2

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl gnupg xz-utils; \
    install -d /etc/apt/keyrings; \
    curl -fsSL https://repo.jellyfin.org/jellyfin_team.gpg.key | gpg --dearmor --yes --output /etc/apt/keyrings/jellyfin.gpg; \
    printf 'Types: deb\nURIs: https://repo.jellyfin.org/debian\nSuites: bookworm\nComponents: main\nArchitectures: amd64\nSigned-By: /etc/apt/keyrings/jellyfin.gpg\n' > /etc/apt/sources.list.d/jellyfin.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends "${JELLYFIN_FFMPEG_PACKAGE}" mkvtoolnix; \
    mkdir -p /opt/vmaf /tmp/ff; \
    curl -fsSL "${VMAF_FFMPEG_URL}" -o /tmp/ff/ffmpeg.tar.xz; \
    tar -xJf /tmp/ff/ffmpeg.tar.xz -C /tmp/ff --strip-components=1; \
    install -m 0755 /tmp/ff/bin/ffmpeg /opt/vmaf/ffmpeg; \
    /opt/vmaf/ffmpeg -hide_banner -filters | grep -q libvmaf; \
    /usr/lib/jellyfin-ffmpeg/ffmpeg -hide_banner -version | head -n 1; \
    rm -rf /tmp/ff; \
    mkdir -p /tmp/dyn; \
    curl -fsSL "https://github.com/quietvoid/dovi_tool/releases/download/${DOVI_TOOL_VERSION}/dovi_tool-${DOVI_TOOL_VERSION}-x86_64-unknown-linux-musl.tar.gz" -o /tmp/dyn/dovi_tool.tar.gz; \
    curl -fsSL "https://github.com/quietvoid/hdr10plus_tool/releases/download/${HDR10PLUS_TOOL_VERSION}/hdr10plus_tool-${HDR10PLUS_TOOL_VERSION}-x86_64-unknown-linux-musl.tar.gz" -o /tmp/dyn/hdr10plus_tool.tar.gz; \
    printf '%s  %s\n' "${DOVI_TOOL_SHA256}" /tmp/dyn/dovi_tool.tar.gz "${HDR10PLUS_TOOL_SHA256}" /tmp/dyn/hdr10plus_tool.tar.gz | sha256sum -c -; \
    tar -xzf /tmp/dyn/dovi_tool.tar.gz -C /tmp/dyn; tar -xzf /tmp/dyn/hdr10plus_tool.tar.gz -C /tmp/dyn; \
    install -m 0755 "$(find /tmp/dyn -type f -name dovi_tool)" /usr/local/bin/dovi_tool; \
    install -m 0755 "$(find /tmp/dyn -type f -name hdr10plus_tool)" /usr/local/bin/hdr10plus_tool; \
    dovi_tool --version; hdr10plus_tool --version; mkvmerge --version; \
    for option in --color-range --default-track-flag --forced-display-flag; do \
        mkvmerge -o /tmp/dyn/x.mkv "$option" 0:1 /tmp/dyn/absent.mkv 2>&1 | grep -q "absent.mkv"; \
    done; \
    rm -rf /tmp/dyn; \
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
    VC_PORT=7645 \
    NVIDIA_VISIBLE_DEVICES=all \
    NVIDIA_DRIVER_CAPABILITIES=compute,video,utility \
    PYTHONUNBUFFERED=1

VOLUME ["/config"]
EXPOSE 7645
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD curl -fsS http://127.0.0.1:${VC_PORT:-7645}/api/health > /dev/null || exit 1
CMD ["sh", "-c", "exec uvicorn vc.api:app --host 0.0.0.0 --port ${VC_PORT}"]
