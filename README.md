# MediaConverter

> [!WARNING]
> **Under active development. Do not install.**
> This is a pre-release (0.x). Most GPU paths have not yet been tested on real hardware, behaviour and
> settings will change without notice, and replace mode modifies or removes source files. Do not point it at a
> library you care about. This notice will be removed when a release is ready for use.

Quality-targeted video transcoding for a NAS library, with a web UI. Each file is analyzed, the encoder
settings are chosen by measurement rather than by preset, and the result is verified against the source
before it is kept.

- Default codec HEVC, AV1 optional. Output is 10-bit MKV.
- GPU encoding on NVIDIA (NVENC), Intel (Quick Sync) and AMD (VAAPI). CPU encoding when no GPU encoder works, and as an optional fallback.
- Audio, subtitles, fonts, chapters and metadata are carried over untouched by default. An optional automatic mode
  re-encodes a file's lossless audio only when the saving passes a threshold, and never touches Atmos, DTS:X or lossy tracks.
  Re-encoded audio is measured against the source and the original track is kept if it fails.
- Manual queue, watch folders and a schedule window, with selectable concurrency.
- Every analyzed file is recorded, so scans never analyze or re-encode the same file twice.
- Space saved is tracked per file, per library folder and per day.
- Dolby Vision (profile 8.1) and HDR10+ sources can be converted with the dynamic metadata carried across and
  compared with the source afterwards. Off by default.
- Test bench: picks a varied set of library files and measures them without changing anything.
- Live system utilization on the dashboard: a GPU, encoder and CPU timeline over 2 minutes to 24 hours with job stage markers, VRAM, and memory split into this app, ZFS cache and everything else.
- Source health: damaged sources are detected during conversion and left untouched; quick and thorough health checks from the Library; container faults repaired by a verified rebuild without re-encoding.
- Optional queue order by expected saving, and analysis of the next file while the current one encodes.
- Optional GPU decoding on NVIDIA, used only after a self-test shows it matches the CPU decoder bit for bit.
- Statistics: totals, space saved per day and breakdowns by codec, resolution, dynamic range, content and folder, with a reset.
- Learns from finished files: the quality search for a new file starts where similar earlier files ended, which saves trial encodes. The result is still measured per file.
- About page with version, license and changelog; settings export; log export, optionally with file and folder names redacted.
- Current version: see `VERSION` and [CHANGELOG.md](CHANGELOG.md).

## Status

| Area | State |
|---|---|
| Pipeline (analyze, sample, encode, verify, finalize) | Implemented, covered by automated tests on CPU encoders |
| NVIDIA, Intel and AMD GPU encoding | HEVC on NVIDIA (NVENC) verified on real hardware. Intel, AMD and AV1 not yet tested on real hardware |
| Dolby Vision profile 8.1 and HDR10+ | Experimental, off by default. Tested with generated metadata on the CPU encoder, not yet on real content or GPU encoders |
| Dolby Vision profiles 7 and 5, interlaced and 12-bit sources | Not supported. These files are skipped and left untouched |
| HDR10 static metadata passthrough | Checked per file during verification, not yet tested on real content |
| Test bench | Implemented, covered by automated tests on CPU encoders |
| Source health check and repair | Implemented, covered by automated tests on generated faults. Not yet run on real damaged files |
| Queue order by expected saving, look-ahead analysis | Implemented, covered by automated tests. Not yet run on a real library |
| GPU decoding (NVIDIA) | Off by default. Guarded by a self-test at run time. Not yet tested on real hardware |
| Quality measurement (VMAF) | Runs on the CPU. The bundled ffmpeg builds do not include the CUDA version of VMAF |
| Statistics and learned search start | Implemented, covered by automated tests. The learned start has not yet run on a real library |
| Audio re-encoding and verification | Implemented and tested on synthetic audio. Thresholds are not yet calibrated on real content |
| System utilization | CPU, RAM and NVIDIA readings tested. The ZFS cache figure and AMD readings are not yet tested on real hardware. Intel GPU load is not reported |
| Web UI login | None. Trusted LAN only |

## How a file is processed

1. **Analyze.** ffprobe reads the streams. Unsupported sources (interlaced, 12-bit, and Dolby Vision or HDR10+
   unless converting them is turned on) and files this app already produced are skipped. Content is classified as animation or live action.
2. **Sample.** Short excerpts are cut from across the file. Each candidate encoder configuration is run at
   several quality levels and scored with VMAF. The search keeps the smallest setting whose mean VMAF and
   worst-1% VMAF both meet the target. If the predicted saving is below the threshold, the file is skipped.
3. **Encode.** The whole file is encoded with the chosen settings.
4. **Verify.** Structure (duration, resolution, frame rate, frame count, every track, attachments, chapters,
   HDR signalling) and whole-file VMAF are checked. A quality miss triggers a retry at higher quality.
5. **Finalize.** Only a fully verified, smaller output is moved into place. Otherwise the original is kept
   and the reason is recorded.

A source whose picture or sound data is damaged is left untouched by default, because converting it would
make the damage permanent in the new file. A re-encode does not repair a file: the decoder conceals what it
cannot read and the encoder then encodes the concealment. The health check reports such files so they can be
replaced from another copy. Only faults in the container can be repaired, and that is done without re-encoding.

Default targets: mean VMAF 96, 1st-percentile VMAF 92. Both are settings.

"No loss in quality" cannot be literal for lossy re-encoding. The practical definition used here is
*visually transparent*, measured by VMAF against the source. VMAF was trained on live action and on SDR;
it is less reliable for animation and HDR, which is why the worst-1% floor is enforced in addition to the mean.

## Install on TrueNAS (25.10 or later)

These steps are documented for testing only. See the warning at the top of this page.

1. **NVIDIA only:** Apps > Configuration > Settings > tick **Install NVIDIA Drivers**.
2. Apps > Discover Apps > Custom App > three-dot menu > **Install via YAML**. Name it `mediaconverter`
   and paste [docker-compose.yml](docker-compose.yml) after replacing the three `/mnt/POOL/...` paths
   and setting `TZ` to your time zone.
3. Open `http://<truenas-ip>:7645`.
4. Settings > System lists every encoder and whether it works on this machine.

The image is published at `ghcr.io/margucci/mediaconverter` and needs no registry sign-in. While testing,
leave output handling on "Write to output folder" so that source files are never touched.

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

## License

MediaConverter is free software, licensed under the GNU General Public License v3.0 only
(SPDX: `GPL-3.0-only`). See [LICENSE](LICENSE). It comes with no warranty.

The bundled IBM Plex fonts are licensed under the SIL Open Font License 1.1, see
[web/fonts/LICENSE-IBM-Plex.txt](web/fonts/LICENSE-IBM-Plex.txt). The container image also includes
ffmpeg builds (jellyfin-ffmpeg and a BtbN static build) that are distributed under their own GPL licences.
