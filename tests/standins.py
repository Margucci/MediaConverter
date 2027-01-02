"""Made-up media files that several tests build, each with ffmpeg alone. Not a test: nothing here is collected.

Every figure and name is invented. A test says in its own text what it needs the file for.
"""
import subprocess

from vc.tools import FFMPEG, FFPROBE


def with_empty_packets(path, seconds=24, every=40):
    """HEVC at 24 pictures a second in which every 40th picture that nothing else is built on keeps its packet but
    holds no picture: its data is relabelled as a kind decoders pass over without a word. Returns their times in ms.

    This is the quiet case of a picture that cannot be decoded: the packet is in the file, has its time and
    its size, the decoder gives nothing for it and says nothing.
    """
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=24:d={seconds}", "-f", "lavfi", "-i", f"sine=d={seconds}",
                    "-pix_fmt", "yuv420p10le", "-c:v", "libx265", "-preset", "ultrafast",
                    "-x265-params", "log-level=error:bframes=3:b-pyramid=0:keyint=48:min-keyint=48:scenecut=0",
                    "-c:a", "aac", str(path)], check=True)
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts,size,pos", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    emptied, seen = [], 0
    with open(path, "r+b") as fh:
        for line in out.split():
            pts, size, pos = (int(x) for x in line.split(",")[:3])
            start = pos + 4   # a Matroska block: track number (1 byte), time (2), flags (1), then the picture's units
            fh.seek(start)
            data = fh.read(size)
            at, units = 0, []
            while at + 4 <= len(data):   # each unit sits behind its 4-byte length; its kind is in the next byte
                units.append((at + 4, data[at + 4] >> 1 & 0x3F))
                at += 4 + int.from_bytes(data[at:at + 4], "big")
            assert at == len(data), "the packet is not where ffprobe said"
            kinds = [kind for _, kind in units]
            if 0 in kinds and all(kind == 0 or kind >= 32 for kind in kinds):   # kind 0: a picture no other is built on
                seen += 1
                if seen % every == 0:
                    for offset, kind in units:
                        if kind == 0:
                            fh.seek(start + offset)
                            fh.write(bytes([62 << 1]))   # kind 62: left to the user by the standard, skipped by decoders
                    emptied.append(pts)
    return emptied


def false_keyframe_marks(path, seconds=48, keyint=96, every=24, first=18):
    """HEVC at 24 pictures a second, a real keyframe every `keyint` pictures, in which every `every`th ordinary
    picture from the `first` on is marked as a keyframe in its Matroska block, and the file's seek index is hidden.

    A stream copy that starts at such a mark opens on a picture that needs earlier ones: the decoder gives
    nothing until the next real keyframe and reports no failure. The whole file still decodes in full.
    Returns how many marks were set.
    """
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=24:d={seconds},noise=alls=8:allf=t",
                    "-pix_fmt", "yuv420p", "-c:v", "libx265", "-preset", "ultrafast", "-crf", "20",
                    "-x265-params", f"log-level=error:bframes=0:keyint={keyint}:min-keyint={keyint}:scenecut=0", str(path)], check=True)
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts,size,pos,flags", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    marked = 0
    with open(path, "r+b") as fh:
        for number, line in enumerate(out.split()):
            pos, flags = line.split(",")[2:4]
            if "K" not in flags and number % every == first % every:
                fh.seek(int(pos) + 3)   # a Matroska block: track number (1 byte), time (2), then the flags
                byte = fh.read(1)[0]
                fh.seek(int(pos) + 3)
                fh.write(bytes([byte | 0x80]))   # the keyframe bit
                marked += 1
        fh.seek(0)
        data = fh.read()
        fh.seek(0)
        fh.write(data.replace(b"\x1c\x53\xbb\x6b", b"\x1c\x53\xbb\x6c"))   # the index's own name, made one no reader knows
    return marked


def not_coded_avi(path, seconds=20, step=25, lose=None):
    """An MPEG-4 Part 2 .avi, as old DivX and Xvid files are, in which every `step`th entry from the sixth says "not
    coded": show the last picture again. Such an entry is a packet with a time and no picture. Returns how many.

    With `lose`, the picture headers of those ordinary entries are also changed to a kind the decoder can give no
    picture for (a B-picture with nothing to refer to): pictures the stream says it holds and that are lost.
    """
    import re
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=30000/1001:d={seconds}",
                    "-c:v", "mpeg4", "-b:v", "600k", "-bf", "0", "-g", "250", str(path)], check=True)
    data = bytearray(open(path, "rb").read())
    headers = [m.start() for m in re.finditer(b"\x00\x00\x01\xb6", data)]
    emptied = headers[5::step]
    for at in emptied:
        bits = "".join(f"{x:08b}" for x in data[at + 4:at + 12])
        i = 2                           # after the kind of picture
        while bits[i] == "1":           # whole seconds passed
            i += 1
        i += 1 + 1 + 15 + 1             # a marker, the time within the second (15 bits at 30000 ticks a second), a marker
        assert bits[i] == "1", "the entry is coded as written"
        data[at + 4 + i // 8] &= ~(0x80 >> (i % 8))
    for entry in lose or ():
        at = headers[entry]
        assert at not in emptied
        data[at + 4] = (data[at + 4] & 0x3F) | 0x80
    with open(path, "wb") as fh:
        fh.write(data)
    return len(emptied)


def counts(path):
    """Video packets stored and pictures decoded."""
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-count_packets", "-count_frames",
                          "-show_entries", "stream=nb_read_packets,nb_read_frames", "-of", "default=nw=1", str(path)],
                         capture_output=True, text=True, check=True).stdout
    found = dict(line.split("=") for line in out.split())
    return int(found["nb_read_packets"]), int(found["nb_read_frames"])


def video_md5(path):
    """Checksum over every video packet of the file, as stored."""
    return subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v:0", "-c", "copy", "-f", "md5", "-"],
                          capture_output=True, text=True, check=True).stdout.strip()


def hard_video_light_audio(path, opening=False):
    """30 s of noisy HEVC squeezed hard (an encode to the quality target comes out larger) beside 5.1 PCM that packs to a fraction.

    With `opening`, the file is cut so that it opens with a keyframe stored ahead of two pictures shown
    before it: ffmpeg's plain copy moves one of those by a frame (see test_frame_times_opening_pictures).
    """
    whole = path.parent / "whole.mkv" if opening else path
    length = 32 if opening else 30
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=24:d={length},noise=alls=12:allf=t",
                    "-f", "lavfi", "-i", f"sine=f=440:d={length}:r=48000", "-pix_fmt", "yuv420p10le", "-c:v", "libx265", "-preset", "medium", "-crf", "38",
                    "-x265-params", "log-level=error:bframes=3:b-pyramid=1:keyint=48:min-keyint=48:open-gop=0:radl=2:scenecut=0",
                    "-ac", "6", "-c:a", "pcm_s16le", str(whole)], check=True)
    if opening:
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(whole), "-ss", "1.9", "-map", "0", "-c", "copy",
                        "-bsf:v", "setts=pts=PTS-1975:dts=DTS-1975", str(path)], check=True)
        whole.unlink()


def convert(src, out, **settings):
    """Run one whole conversion with the CPU encoder and return the finished job."""
    import os
    import threading

    from vc import pipeline
    from vc.db import Database
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "vmaf_floor": 60.0, "output_dir": str(out), **settings})
    job_id = db.add_job(str(src), root=os.path.dirname(os.path.dirname(str(src))), force=True)
    pipeline.Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    return db.get_job(job_id)


def held_picture(path, seconds=150, hold=(40, 102)):
    """A variable frame rate MP4 that shows one picture from `hold[0]` to `hold[1]` and stores nothing meanwhile.

    MP4 stores how long each picture is shown, so the held picture's packet carries the whole hold; a sample
    cut inside the hold has no picture of its own. Returns the seconds the hold lasts.
    """
    begin, end = hold
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=24:d={seconds}",
                    "-vf", f"select='lt(t,{begin})+gte(t,{end})'", "-fps_mode", "vfr", "-pix_fmt", "yuv420p", "-c:v", "libx264",
                    "-preset", "veryfast", "-g", "48", str(path)], check=True)
    return end - begin


def starts_after_stored_pictures(path, seconds=12, start=4.0, keyint=90, rate=30):
    """A .mov whose edit list starts the film after pictures that are stored in it: what a clip trimmed on a phone looks like.

    A stream copy cut at `start` keeps every picture from the keyframe before the cut and writes an
    edit list that begins at the cut. The file's reader marks the pictures before it "discard": they
    are stored, every decoder drops them, no player shows them. Returns (packets stored, pictures shown).
    """
    whole = str(path) + ".whole.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x240:r={rate}:d={seconds}", "-f", "lavfi", "-i", f"sine=d={seconds}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-g", str(keyint), "-keyint_min", str(keyint), "-sc_threshold", "0", "-bf", "2",
                    "-c:a", "aac", "-shortest", whole], check=True)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", str(start), "-i", whole, "-c", "copy", str(path)], check=True)
    import os
    os.remove(whole)
    return counts(path)


COLOUR_HEADER = ["-color_range", "tv", "-colorspace", "bt709", "-color_trc", "bt709", "-color_primaries", "bt709"]
COLOUR_PICTURES = "colorprim=bt709:transfer=bt709:colormatrix="
# name: (what the pictures state, what the header states)
COLOUR_CLIPS = {"agree": (COLOUR_PICTURES + "bt709:fullrange=off", COLOUR_HEADER),
                "matrix": (COLOUR_PICTURES + "smpte170m:fullrange=off", COLOUR_HEADER),
                "range": (COLOUR_PICTURES + "bt709:fullrange=on", COLOUR_HEADER),
                "header_only": ("", COLOUR_HEADER),
                "picture_only": (COLOUR_PICTURES + "bt709:fullrange=off", [])}


def colour_labels(path, kind, seconds=24, size="320x240", crf=8):
    """An MP4 whose header and whose pictures each state their own colour labels (`kind` is a name of COLOUR_CLIPS).

    The pictures' labels are written by the encoder into the stream; the header's are written when the
    stream is copied into the MP4. "matrix": header bt709, pictures smpte170m. "range": header tv,
    pictures pc. "agree": both the same. "header_only", "picture_only": one side states nothing.
    """
    import os
    pictures, header = COLOUR_CLIPS[kind]
    raw = str(path) + ".h264"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d={seconds},noise=alls=5:allf=t", "-pix_fmt", "yuv420p",
                    "-c:v", "libx264", "-preset", "fast", "-crf", str(crf), *(["-x264-params", pictures] if pictures else []), raw], check=True)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-r", "30", "-i", raw, "-c", "copy", *header, str(path)], check=True)
    os.remove(raw)
    return str(path)


def turned(path, degrees, seconds=24, size="240x320", crf=10):
    """An MP4 whose pictures are stored upright in `size` and marked to be shown turned by `degrees` (0: no mark).

    This is how a phone stores a clip held sideways: the picture data is not turned, a display matrix in
    the header tells the player to do it. The picture has no symmetry, so a turn cannot be missed.
    """
    import os
    plain = str(path) + ".plain.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d={seconds}", "-pix_fmt", "yuv420p",
                    "-c:v", "libx264", "-preset", "fast", "-crf", str(crf), plain], check=True)
    if degrees:
        subprocess.run([FFMPEG, "-v", "error", "-y", "-display_rotation", str(degrees), "-i", plain, "-c", "copy", str(path)], check=True)
        os.remove(plain)
    else:
        os.replace(plain, str(path))
    return str(path)


def joined_recording(path, seconds=24, join=True):
    """A .mov whose picture times step back at one keyframe, as a recording joined from two takes can be.

    Variable frame rate H.264 with B-frames: 60 pictures a second for four seconds, then about two in
    three of them. From a keyframe in the middle on, ten pictures are stored one tick apart and timed
    0.1 s before the last picture stored ahead of them. The decode times run half a second ahead of the picture
    times throughout, so a picture timed by its decode time is seen to have moved. With `join` False the
    same clip has no such place. Returns the seconds, from the first picture, at which the times step back (None without a join).
    """
    import os
    whole = str(path) + ".whole.mov"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x240:r=60:d={seconds},noise=alls=5:allf=t,select='lt(t,4)+gt(random(1),0.3)'",
                    "-f", "lavfi", "-i", f"sine=d={seconds}", "-fps_mode", "vfr", "-enc_time_base", "1:15360", "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "14", "-g", "120", "-keyint_min", "120", "-sc_threshold", "0", "-bf", "2", "-video_track_timescale", "15360",
                    "-c:a", "aac", "-shortest", whole], check=True)
    listed = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts,flags", "-of", "csv=p=0", whole],
                            capture_output=True, text=True, check=True).stdout.split()
    rows = [(int(line.split(",")[0]), line.split(",")[1]) for line in listed]
    at = next(n for n, (_, flags) in enumerate(rows) if "K" in flags and n > len(rows) // 3)   # a keyframe in the variable part
    back_to = max(pts for pts, _ in rows[:at]) - 1536                                          # 0.1 s before the latest picture so far
    pts = f"if(between(N,{at},{at + 9}),{back_to}+N-{at},PTS)" if join else "PTS"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", whole, "-c", "copy", "-bsf:v", f"setts=pts='{pts}':dts='DTS-8000'",
                    "-video_track_timescale", "15360", str(path)], check=True)
    os.remove(whole)
    return round((back_to - min(pts for pts, _ in rows)) / 15360, 3) if join else None


def open_groups_at_sixty(path, seconds=20):
    """A 60 fps HEVC file in MP4 whose keyframes, one a second, are each followed by pictures shown before them.

    Three pictures stored after every keyframe are shown before it (an open group of pictures), as cameras
    and screen recorders write them. A stream copy that is asked to start one to three pictures before a
    keyframe's own time opens with that keyframe, and the excerpt then states a start time a few pictures above
    zero. Returns the times of those keyframes.
    """
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=60:d={seconds}", "-pix_fmt", "yuv420p",
                    "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error:open-gop=1:keyint=60:min-keyint=30:scenecut=0:bframes=3",
                    "-tag:v", "hvc1", str(path)], check=True)
    return [float(second) for second in range(1, seconds)]


def two_pictures_one_time(path, pair=15, seconds=30):
    """A variable frame rate MP4 without B-frames in which two pictures stored next to each other carry one time.

    Half a minute that changes between 24 and 6 pictures a second, every second. Picture `pair` (counted
    from 0) is given the time of the picture before it; the decode times run about a picture behind the
    picture times, as they do in such a recording. With `pair` None the same clip has no such place.
    Returns the seconds, from the first picture, of the picture that shares its time with the one before ([] without).
    """
    import os
    whole = str(path) + ".whole.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=120:d={seconds}",
                    "-vf", "select='if(lt(mod(t,2),1),not(mod(n,5)),not(mod(n,20)))',format=yuv420p", "-fps_mode", "passthrough",
                    "-enc_time_base", "1/120", "-c:v", "libx264", "-preset", "ultrafast", "-bf", "0", "-video_track_timescale", "30000", whole], check=True)
    same = f"eq(N,{pair})" if pair is not None else "0"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", whole, "-c", "copy",
                    "-bsf:v", f"setts=pts='if({same},PREV_OUTPTS,PTS)':dts='if(eq(N,0),DTS-250,PREV_INDTS+1)'", "-video_track_timescale", "30000", str(path)], check=True)
    os.remove(whole)
    if pair is None:
        return []
    listed = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)],
                            capture_output=True, text=True, check=True).stdout.split()
    times = [float(line.strip(",")) for line in listed]
    return [round(times[pair] - times[0], 3)]


def odd_sized(path, size="321x181", seconds=24, rate=24):
    """A video whose picture has an odd width and/or height, which the encoders the app uses cannot store.

    MPEG-4 Part 2 keeps any size. The picture is cut out of a larger one with `exact=1`: without it
    ffmpeg's crop filter rounds an odd size down by itself, and the clip would be even after all.
    """
    width, height = (int(n) for n in size.split("x"))
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi",
                    "-i", f"testsrc2=s={width + 3 + width % 2}x{height + 3 + height % 2}:r={rate}:d={seconds},noise=alls=6:allf=t,crop={width}:{height}:0:0:exact=1",
                    "-c:v", "mpeg4", "-q:v", "3", "-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


def plain_video(path, size="320x180", seconds=24, rate=24, matrix="smpte170m", crf=10):
    """Ordinary video (H.264, brightness and two colour planes) that states its colour matrix."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d={seconds},format=yuv420p,noise=alls=6:allf=t",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-g", str(2 * rate), "-colorspace", matrix, str(path)], check=True)
    return str(path)


def called_rgb(src, path):
    """A copy of `src` whose video stream calls its colours RGB (matrix "gbr"). Only the label is rewritten: every picture is the same."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-c", "copy", "-bsf:v", "h264_metadata=matrix_coefficients=0", str(path)], check=True)
    return str(path)


def range_flag(src, path, full: bool):
    """A copy of `src` (H.264) whose video stream says that its values use the full range (0 to 255), or the limited one.

    Only the flag in the stream's header is rewritten: every stored picture value is the same. A decoder
    hands the full-range copy over as "yuvj420p".
    """
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-c", "copy", "-bsf:v", f"h264_metadata=video_full_range_flag={int(full)}", str(path)], check=True)
    return str(path)


def real_rgb(path, size="320x180", seconds=24, rate=24):
    """A video whose pictures really are stored as red, green and blue planes."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d={seconds},noise=alls=6:allf=t",
                    "-c:v", "libx264rgb", "-preset", "veryfast", "-crf", "16", str(path)], check=True)
    return str(path)
