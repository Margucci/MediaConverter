"""Counting the pictures an MPEG-4 Part 2 video stream really holds (the codec ffmpeg calls "mpeg4": DivX, Xvid).

Such a stream may store an entry that says "not coded": show the picture before this one again. It is a
packet like any other, but it holds no picture and a decoder gives none for it. A count of the packets is
then larger than the number of pictures a conversion can and should write. Some files also store two
pictures in one packet, followed by such an empty entry ("packed"). So the pictures are counted from the
stream itself: every picture header (VOP) whose "coded" bit is set is one picture.

Everything here returns None when the stream cannot be read with certainty (no layer header, a shape other
than rectangular, sizes that do not add up). The caller then keeps the plain count of packets, which can only
keep an original that could have been converted, never the other way round.
"""
from __future__ import annotations

import subprocess

from .tools import FFMPEG, FFPROBE, run, spawn

VOP = b"\x00\x00\x01\xb6"
_PREFIX = b"\x00\x00\x01"


class _Bits:
    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def take(self, count: int) -> int:
        value = 0
        for _ in range(count):
            byte = self.data[self.at >> 3]   # IndexError when the header is cut off: the caller gives up
            value = (value << 1) | ((byte >> (7 - (self.at & 7))) & 1)
            self.at += 1
        return value


def time_bits(data: bytes) -> int | None:
    """The number of bits a picture header uses for its time, read from the first layer header (VOL) in `data`."""
    at = 0
    while True:
        at = data.find(_PREFIX, at)
        if at < 0 or at + 4 > len(data):
            return None
        if 0x20 <= data[at + 3] <= 0x2F:
            break
        at += 3
    try:
        bits = _Bits(data[at + 4:at + 64])
        bits.take(1)                      # random_accessible_vol
        bits.take(8)                      # video_object_type_indication
        version = 1
        if bits.take(1):                  # is_object_layer_identifier
            version = bits.take(4)
            bits.take(3)
        if bits.take(4) == 15:            # aspect_ratio_info: extended
            bits.take(16)
        if bits.take(1):                  # vol_control_parameters
            bits.take(3)                  # chroma_format, low_delay
            if bits.take(1):              # vbv_parameters
                bits.take(79)
        shape = bits.take(2)
        if shape != 0:                    # only rectangular video is read; the header differs for the others
            return None
        del version
        if not bits.take(1):              # marker
            return None
        resolution = bits.take(16)
        if not bits.take(1) or resolution < 1:
            return None
        return max(1, (resolution - 1).bit_length())
    except IndexError:
        return None


def coded_in(packet: bytes, bits_for_time: int) -> int | None:
    """How many coded pictures a packet holds: 0 for a "not coded" entry, 2 for a packed pair.

    None when that cannot be said for certain: a picture header that is cut off or malformed, or a packet with
    no picture header at all. Such a packet is not called empty: it may be a picture whose header was damaged.
    """
    count, at, seen = 0, 0, False
    while True:
        at = packet.find(VOP, at)
        if at < 0:
            return count if seen else None
        seen = True
        try:
            bits = _Bits(packet[at + 4:at + 4 + 24])
            bits.take(2)                  # vop_coding_type
            while bits.take(1):           # modulo_time_base
                pass
            if not bits.take(1):          # marker
                return None
            bits.take(bits_for_time)      # vop_time_increment
            if not bits.take(1):          # marker
                return None
            count += bits.take(1)         # vop_coded
        except IndexError:
            return None
        at += 4


def _extradata(path: str, v_index: int) -> bytes:
    """The stream's own header data as the container stores it; empty when there is none."""
    try:
        out = run([FFPROBE, "-v", "error", "-select_streams", str(v_index), "-show_entries", "stream=extradata", "-show_data",
                   "-of", "default=nw=1:nk=1", path], timeout=120).stdout
    except Exception:
        return b""
    data = bytearray()
    for line in out.splitlines():   # "00000000: 0000 01b0 f500 0001  ........"
        head, sep, rest = line.partition(": ")
        if not sep or len(head.strip()) != 8:
            continue
        for group in rest.split("  ")[0].split():
            try:
                data += bytes.fromhex(group)
            except ValueError:
                break
    return bytes(data)


def coded_pictures(path: str, v_index: int, sizes: list[int], cancel=None) -> list[int] | None:
    """For each video packet of `path`, in the order stored, how many coded pictures it holds.

    `sizes` are the packets' sizes in that order (the listing a conversion already has). The stream is
    copied out as it is stored and walked packet by packet. None when it cannot be read with certainty.
    """
    if not sizes:
        return None
    bits_for_time = time_bits(_extradata(path, v_index))
    counts: list[int] = []
    proc = spawn([FFMPEG, "-v", "error", "-nostdin", "-i", path, "-map", f"0:{v_index}", "-c", "copy", "-f", "m4v", "pipe:1"],
                 cancel=cancel, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=1 << 20)
    try:
        for size in sizes:
            if cancel is not None and cancel.is_set():
                return None
            packet = proc.stdout.read(size)
            if len(packet) != size:
                return None           # the copy is not the packets one after the other: not this file's listing
            if bits_for_time is None or _has_layer(packet):
                found = time_bits(packet)
                bits_for_time = found or bits_for_time
            if bits_for_time is None:
                return None
            held = coded_in(packet, bits_for_time)
            if held is None:
                return None
            counts.append(held)
        if proc.stdout.read(1):
            return None               # more data than the listing has packets for
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()
    return counts


def _has_layer(packet: bytes) -> bool:
    """Whether a layer header (start codes 0x120 to 0x12F) opens within the first bytes of a packet, where a keyframe carries one."""
    at = packet.find(_PREFIX, 0, 96)
    while 0 <= at < 96 and at + 3 < len(packet):
        if 0x20 <= packet[at + 3] <= 0x2F:
            return True
        at = packet.find(_PREFIX, at + 3, 96)
    return False


def pictures(path: str, v_index: int, cancel=None) -> dict | None:
    """{"packets", "pictures", "empty"} for a whole file, read from its own listing of packet sizes. None when it cannot be read."""
    try:
        out = run([FFPROBE, "-v", "error", "-select_streams", str(v_index), "-show_entries", "packet=size", "-of", "csv=p=0", path],
                  timeout=3600).stdout
    except Exception:
        return None
    sizes = []
    for line in out.splitlines():
        try:
            sizes.append(int(line.strip().strip(",")))
        except ValueError:
            return None
    counts = coded_pictures(path, v_index, sizes, cancel)
    if counts is None:
        return None
    return {"packets": len(counts), "pictures": sum(counts), "empty": counts.count(0)}
