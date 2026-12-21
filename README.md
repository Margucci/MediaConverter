# VideoConverter

Quality-targeted video transcoding for a NAS library, with a web UI. Each file is analyzed, the encoder
settings are chosen by measurement rather than by preset, and the result is verified against the source
before it is kept.

- Default codec HEVC, AV1 optional. Output is 10-bit MKV.
- GPU encoding on NVIDIA (NVENC), Intel (Quick Sync) and AMD (VAAPI), CPU fallback.
- Audio, subtitles, fonts, chapters and metadata are carried over untouched by default.
- Current version: see `VERSION` and [CHANGELOG.md](CHANGELOG.md).

## How a file is processed

1. **Analyze.** ffprobe reads the streams. Unsupported sources (Dolby Vision, HDR10+, interlaced, 12-bit)
   and files this app already produced are skipped. Content is classified as animation or live action.
2. **Sample.** Short excerpts are cut from across the file. Each candidate encoder configuration is run at
   several quality levels and scored with VMAF. The search keeps the smallest setting whose mean VMAF and
   worst-1% VMAF both meet the target. If the predicted saving is below the threshold, the file is skipped.
3. **Encode.** The whole file is encoded with the chosen settings.
4. **Verify.** Structure (duration, resolution, frame rate, frame count, every track, attachments, chapters,
   HDR signalling) and whole-file VMAF are checked. A quality miss triggers a retry at higher quality.
5. **Finalize.** Only a fully verified, smaller output is moved into place. Otherwise the original is kept
   and the reason is recorded.

Default targets: mean VMAF 96, 1st-percentile VMAF 92. Both are settings.

"No loss in quality" cannot be literal for lossy re-encoding. The practical definition used here is
*visually transparent*, measured by VMAF against the source. VMAF was trained on live action and on SDR;
it is less reliable for animation and HDR, which is why the worst-1% floor is enforced in addition to the mean.

## Install on TrueNAS (25.10 or later)

1. **NVIDIA only:** Apps > Configuration > Settings > tick **Install NVIDIA Drivers**.
2. The image is private while the repository is private. Either make the package public on GitHub
   (Packages > videoconverter > Package settings), or on TrueNAS go to Apps > Configuration >
   **Sign-in to a Docker registry** > Add Registry > Other Registry, URI `https://ghcr.io`, your GitHub
   username, and a personal access token with the `read:packages` scope as the password.
3. Apps > Discover Apps > Custom App > three-dot menu > **Install via YAML**. Name it `videoconverter`
   and paste [docker-compose.yml](docker-compose.yml) after replacing the three `/mnt/POOL/...` paths.
4. Open `http://<truenas-ip>:7645`.
5. Settings > System lists every encoder and whether it works on this machine.

For an Intel or AMD GPU, remove the `deploy:` block from the compose file and uncomment the `devices:` lines.

### Volumes

| Container path | Purpose |
|---|---|
| `/config` | Database and temporary sample files |
| `/media` | The library. Needs write access for replace mode |
| `/output` | Destination while output handling is "Write to output folder" |

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `VC_PORT` | `7645` | Web UI and API port |
| `VC_MEDIA_ROOTS` | `/media` | Colon-separated folders the UI may browse and convert |
| `VC_DATA_DIR` | `/config` | Database location |
| `VC_TEMP_DIR` | `/config/tmp` | Sample and trial encodes |
| `TZ` | UTC | Time zone for the schedule window |

## Security

The UI has no login. It is intended for a trusted LAN only. Do not expose port 7645 to the internet.
The API refuses any path outside `VC_MEDIA_ROOTS`.

## Development

```
pip install -r requirements.txt pytest httpx
pytest -q                       # needs ffmpeg with libx265 and libvmaf on PATH
VC_DATA_DIR=./data VC_MEDIA_ROOTS=/path/to/videos uvicorn vc.api:app --port 7645
```

The image carries two ffmpeg builds: jellyfin-ffmpeg for encoding (it bundles the GPU driver stacks) and a
static BtbN build for VMAF measurement, because jellyfin-ffmpeg is built without libvmaf.

`tools/Scan-MediaLibrary.ps1` is a read-only Windows script that inventories a library with ffprobe.
