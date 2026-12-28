"""A film's list of video packets is read in a moment, and an answer that took long is written to the log.

What is tested: after every full encode, and twice when a copied video is verified, the app reads one line
for each video packet of the file, inside the process that also answers the pages. Both readings used to
copy their list of times for every packet, so their time grew by the square of the film's length: about a
minute for a feature film. For that long every page waited, because a request that reads many rows
gets the interpreter back only every few milliseconds, and it holds the database while it reads. Both lists
are now grown in place. The tests read a made-up film of 200,000 packets under a time limit that the old
reading misses by far, and check what the readings return. A request that took over two seconds now
leaves a line in the log, named by its route and never by the address as sent. What each test checks is
stated in its first line.
"""
import logging
import re
import time
from pathlib import Path

from vc import api, pipeline

PACKETS = 200_000   # a film of 2 h 19 min at 24 pictures a second
LIMIT = 10.0        # seconds; in place the reading takes a fraction of a second, copied per packet over a minute


def listing(path, packets=PACKETS, untimed=None):
    """A framecrc listing as ffmpeg writes it, of made-up packets 42 ms apart."""
    with open(path, "w") as fh:
        fh.write("#software: made up for this test\n#tb 0: 1/1000\n#media_type 0: video\n")
        for n in range(packets):
            pts = "NOPTS" if n == untimed else n * 42
            fh.write(f"0, {n * 42:10d}, {pts:>10}, {42:8d}, {20000 + n % 9000:8d}, 0x{n:08x}\n")
    return str(path)


def test_the_listing_of_a_copied_film_is_read_within_the_limit(tmp_path):
    """What it tests: 200,000 packets are read in under ten seconds, every packet by size and checksum, with its time in seconds."""
    path = listing(tmp_path / "packets.txt")
    began = time.perf_counter()
    packets, times = pipeline.packet_listing(path)
    took = time.perf_counter() - began
    assert took < LIMIT, f"reading took {took:.1f} s"
    assert len(packets) == PACKETS and packets[0] == (20000, "0x00000000") and packets[-1] == (20000 + (PACKETS - 1) % 9000, f"0x{PACKETS - 1:08x}")
    assert len(times) == PACKETS and times[0] == 0.0 and abs(times[-1] - (PACKETS - 1) * 0.042) < 1e-6


def test_the_listing_of_an_encoded_films_source_is_read_within_the_limit(tmp_path):
    """What it tests: 200,000 packets are read in under ten seconds, with the bytes in all, every size, every time in the stream's unit and that unit."""
    path = listing(tmp_path / "source_packets.txt")
    began = time.perf_counter()
    total, sizes, times, base = pipeline.source_listing(path)
    took = time.perf_counter() - began
    assert took < LIMIT, f"reading took {took:.1f} s"
    assert len(sizes) == PACKETS and total == sum(sizes) and sizes[1] == 20001
    assert times == [n * 42 for n in range(PACKETS)] and base == 0.001


def test_one_packet_without_a_time_leaves_no_times_and_every_packet(tmp_path):
    """What it tests: a listing with one packet that has no time gives no times at all, in both readings, and still every packet."""
    path = listing(tmp_path / "packets.txt", packets=500, untimed=250)
    packets, times = pipeline.packet_listing(path)
    assert len(packets) == 500 and times is None
    total, sizes, source_times, base = pipeline.source_listing(path)
    assert len(sizes) == 500 and total == sum(sizes) and source_times is None and base == 0.001


def test_no_list_is_copied_for_every_item_anywhere_in_the_program():
    """What it tests: no line of the program builds a list anew from itself plus one item ("x = [*x, item]"), the pattern both readings had."""
    found = []
    for source in sorted((Path(pipeline.__file__).parent).glob("*.py")):
        for number, line in enumerate(source.read_text().splitlines(), 1):
            code = line.split("#", 1)[0]
            if re.search(r"\b(\w+)\s*=\s*[^=\n]*\[\*\1\s*,", code):
                found.append(f"{source.name}:{number}: {line.strip()}")
    assert not found, found


def test_a_slow_answer_is_written_once_a_minute_and_the_others_counted(caplog):
    """What it tests: an answer over two seconds is logged; the same route within a minute is only counted, and the next line states the count; a quick answer and a log export are not logged."""
    api._slow_seen.clear()
    with caplog.at_level(logging.WARNING, logger="mediaconverter"):
        assert api.note_slow("GET", "/api/statistics", 41.26, now=1000.0) is True
        assert api.note_slow("GET", "/api/statistics", 30.0, now=1010.0) is False
        assert api.note_slow("GET", "/api/statistics", 31.0, now=1020.0) is False
        assert api.note_slow("GET", "/api/statistics", 3.2, now=1061.0) is True
        assert api.note_slow("GET", "/api/status", 1.9, now=1061.0) is False
        assert api.note_slow("POST", "/api/export/logs", 40.0, now=1061.0) is False
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Slow answer")]
    assert lines == ["Slow answer: GET /api/statistics took 41.3 s",
                     "Slow answer: GET /api/statistics took 3.2 s (2 more slow answer(s) of this route since the last line)"], lines


def test_a_slow_request_is_named_by_its_route_and_not_by_the_address_sent(client, monkeypatch, caplog):
    """What it tests: with the limit at nothing, a request for one job's details is logged as "/api/jobs/{job_id}"; the number and the query sent are not in the line."""
    c, media = client
    api._slow_seen.clear()
    monkeypatch.setattr(api, "SLOW_SECONDS", 0.0)
    with caplog.at_level(logging.WARNING, logger="mediaconverter"):
        assert c.get("/api/jobs/987654?note=Harbour+Lights").status_code == 404
        assert c.get("/api/no/such/route/Harbour%0ALights").status_code == 404
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Slow answer")]
    assert any(line.startswith("Slow answer: GET /api/jobs/{job_id} took ") for line in lines), lines
    assert any(line.startswith("Slow answer: GET /api/... took ") for line in lines), lines
    assert not any("987654" in line or "Harbour" in line or "\n" in line for line in lines), lines
