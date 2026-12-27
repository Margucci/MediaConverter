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
