"""The files in work are sent to the Queue page with the last step first.

What is tested: the cards of the files in work stood in the order the files were started. One file encodes
and one is verified at a time, so the order asked for is by step, the file nearest its end on top:
Finalize, Verify, Encode, Sample, Analyze. A file that waits for a step comes after the one running it, and
within a step the file that started first comes first. "Channel N" on the page is the card's place in this
order. What each test checks is stated in its first line.
"""
from vc import api


def job(number, status, started, waiting=None):
    return {"id": number, "status": status, "started": started, "detail": {"waiting": waiting} if waiting else {}}


def test_the_last_step_comes_first():
    """What it tests: five files, one in each step and started in step order, come back as finalizing, verifying, encoding, sampling, analyzing."""
    jobs = [job(n, status, 100 + n) for n, status in enumerate(api.STEPS, start=1)]
    assert [j["status"] for j in api.by_step(jobs)] == ["finalizing", "verifying", "encoding", "sampling", "analyzing"]


def test_a_waiting_file_follows_the_one_at_work_and_the_earlier_start_wins():
    """What it tests: at the same step a file at work precedes one that waits, and of two at work the one started first precedes."""
    jobs = [job(1, "sampling", 500, waiting="encode"), job(2, "sampling", 400), job(3, "sampling", 300), job(4, "encoding", 900, waiting="verify"),
            job(5, "encoding", 950)]
    assert [j["id"] for j in api.by_step(jobs)] == [5, 4, 3, 2, 1]


def test_a_file_that_ended_meanwhile_is_left_out():
    """What it tests: an id whose job is gone (None) is dropped, and a job with another status goes last instead of breaking the order."""
    jobs = [None, job(7, "queued", 10), job(8, "verifying", 20)]
    assert [j["id"] for j in api.by_step(jobs)] == [8, 7]
