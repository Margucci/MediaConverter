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
- HDR sources (HDR10, HLG, Dolby Vision, HDR10+) are skipped and left untouched: the quality measure is not proven for HDR.
- Sign-in with three roles (Admin, Operator, Viewer), a forced password change at first sign-in, and slowed retries after failed attempts.
- Test bench: scans the chosen folders, builds a test set that covers every combination of source traits, and measures it without changing anything.
- Live system utilization on the dashboard: a GPU, encoder and CPU timeline over 2 minutes to 24 hours with job stage markers, VRAM, and memory split into this app, ZFS cache and everything else.
- Source health: damaged sources are detected during conversion and left untouched; quick and thorough health checks from the Library; container faults repaired by a verified rebuild without re-encoding.
- Optional queue order by expected saving, and analysis of the next file while the current one encodes.
- GPU decoding on NVIDIA, used only after a self-test shows it matches the CPU decoder bit for bit.
- Statistics: totals, space saved per day and breakdowns by codec, resolution, dynamic range, content and folder, with a reset.
- Learns from finished files: the quality search for a new file starts where similar earlier files ended, which saves trial encodes. The result is still measured per file.
- About page with version, license and changelog; settings export and import; log export, optionally with file and folder names redacted.
- Log size and age limits, with the current size shown and a purge.
- Current version: see `VERSION` and [CHANGELOG.md](CHANGELOG.md).

## Status

| Area | State |
|---|---|
| Pipeline (analyze, sample, encode, verify, finalize) | Implemented, covered by automated tests on CPU encoders |
| NVIDIA, Intel and AMD GPU encoding | HEVC on NVIDIA (NVENC) verified on real hardware. Intel, AMD and AV1 not yet tested on real hardware |
| HDR10, HLG, Dolby Vision and HDR10+ sources | Not converted. These files are skipped and left untouched. The carry-over code is kept, unused, until an HDR quality measure exists |
| Interlaced and 12-bit sources | Not supported. These files are skipped and left untouched |
| Test bench | Implemented, covered by automated tests on CPU encoders |
| Source health check and repair | Implemented, covered by automated tests on generated faults. Not yet run on real damaged files |
| Queue order by expected saving, look-ahead analysis | Implemented, covered by automated tests. Not yet run on a real library |
| GPU decoding (NVIDIA) | On by default. Guarded by a self-test at run time. Not yet tested on real hardware |
| Quality measurement (VMAF) | Runs on the CPU. The bundled ffmpeg builds do not include the CUDA version of VMAF |
| Statistics and learned search start | Implemented, covered by automated tests. The learned start has not yet run on a real library |
| Audio re-encoding and verification | Implemented and tested on synthetic audio. Thresholds are not yet calibrated on real content |
| System utilization | CPU, RAM and NVIDIA readings tested. The ZFS cache figure and AMD readings are not yet tested on real hardware. Intel GPU load is not reported |
| Sign-in, roles and password reset | Implemented, covered by automated tests and a security review on a local copy. Not hardened for the open internet |
| Animation detector | Thresholds set from 64 labelled files of one library. The held-frame and grain limits are provisional |
| Faster quality search (0.5.0) | Same results in tests. The time saved on a GPU is not yet measured |

## How a file is processed

1. **Analyze.** ffprobe reads the streams. Unsupported sources (HDR of any kind, interlaced, 12-bit) and files
   this app already produced are skipped. Content is classified as animation or live action.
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
*visually transparent*, measured by VMAF against the source. VMAF was trained on live action and on SDR.
It is less reliable for animation, which is why the worst-1% floor is enforced in addition to the mean, and
it is not proven for HDR, which is why HDR sources are not converted.

## Install on TrueNAS (25.10 or later)

These steps are documented for testing only. See the warning at the top of this page.

1. **NVIDIA only:** Apps > Configuration > Settings > tick **Install NVIDIA Drivers**.
2. Apps > Discover Apps > Custom App > three-dot menu > **Install via YAML**. Name it `mediaconverter`
   and paste [docker-compose.yml](docker-compose.yml) after replacing the three `/mnt/POOL/...` paths
   and setting `TZ` to your time zone.
3. Open `http://<truenas-ip>:7645` and sign in with the user name `username` and the password `password`.
   A new password is asked for before anything else works.
4. Settings > System lists every encoder and whether it works on this machine. Settings > Users adds more accounts.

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
| `VC_RESET_ADMIN` | unset | Set to any new value (today's date works) to reset the admin account at the next start. See below |

## Accounts and security

Every page and API route needs a signed-in session. `/api/health` is the one exception, for container health checks.

| Role | May |
|---|---|
| Admin | Everything, including users, settings, watch folders, imports, log export and log purge |
| Operator | Add, run, cancel and clear jobs and tests; pause and resume |
| Viewer | Look only |

**Forgotten admin password.** Either of these resets the account `username` to the password `password`,
demands a new password at the next sign-in and signs that account out everywhere. Other accounts are not touched.

- Run a command in the container: `docker exec mediaconverter python -m vc.auth reset-admin`
  (on TrueNAS: Apps > the app > Shell, then `python -m vc.auth reset-admin`).
- Or add a line under `environment:` in the compose file and restart the app:
  `VC_RESET_ADMIN: "2026-12-22"`. It acts once for each new value, so it can stay there; change the
  value to reset again.

Passwords are stored as scrypt hashes. After five failed sign-ins further attempts are slowed down, counted per
client address. Behind a reverse proxy, set the environment variable `FORWARDED_ALLOW_IPS` to the proxy's address
so that the client address it reports is used. Set your own password right after installing.
The app is meant for a trusted network. Do not expose port 7645 to the internet; use a VPN, or a reverse
proxy that adds HTTPS, if you need to reach it from outside. The API refuses any path outside `VC_MEDIA_ROOTS`.

## Development

```
pip install -r requirements.txt pytest httpx
pytest -q                       # needs ffmpeg with libx265 and libvmaf on PATH
VC_DATA_DIR=./data VC_MEDIA_ROOTS=/path/to/videos uvicorn vc.api:app --port 7645
```

The image carries two ffmpeg builds: jellyfin-ffmpeg for encoding (it bundles the GPU driver stacks) and a
static BtbN build for VMAF measurement, because jellyfin-ffmpeg is built without libvmaf.

Notes for whoever continues development, human or AI coding agent, are in [AGENTS.md](AGENTS.md) and [docs/](docs/).

## License

MediaConverter is free software, licensed under the GNU General Public License v3.0 only
(SPDX: `GPL-3.0-only`). See [LICENSE](LICENSE). It comes with no warranty.

The bundled IBM Plex fonts are licensed under the SIL Open Font License 1.1, see
[web/fonts/LICENSE-IBM-Plex.txt](web/fonts/LICENSE-IBM-Plex.txt). The container image also includes
ffmpeg builds (jellyfin-ffmpeg and a BtbN static build) that are distributed under their own GPL licences.
