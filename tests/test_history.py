"""TranscriptionHistory with real files in a temporary home (#102).

Every other test uses a fake history; these write history.jsonl and
pending.wav under a temporary HOME, never the user's ~/.cache/talktype.
"""

import io
import json
import os
import stat
import time

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A temporary HOME; Path.home() follows it."""
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def cache(home):
    return home / ".cache" / "talktype"


def lines(home):
    return (cache(home) / "history.jsonl").read_text(encoding="utf-8").splitlines()


def entries(home):
    return [json.loads(line) for line in lines(home)]


def wav(data=b"RIFF....WAVEfmt fake audio"):
    return io.BytesIO(data)


# --- entries -----------------------------------------------------------------


def test_entry_is_written_with_raw(home):
    t.TranscriptionHistory().add("GPT-4 works", raw="gpt 4 works")
    (entry,) = entries(home)
    assert entry["text"] == "GPT-4 works"
    assert entry["raw"] == "gpt 4 works"
    assert entry["timestamp"]


@pytest.mark.parametrize("raw", [None, "same text"])
def test_raw_is_left_out_when_it_adds_nothing(home, raw):
    t.TranscriptionHistory().add("same text", raw=raw)
    (entry,) = entries(home)
    assert entry["text"] == "same text"
    assert "raw" not in entry


def test_non_ascii_text_is_kept(home):
    t.TranscriptionHistory().add("Grüße, Straße")
    assert t.TranscriptionHistory().get_last() == "Grüße, Straße"


# --- get_last ----------------------------------------------------------------


def test_get_last_is_the_newest_entry(home):
    history = t.TranscriptionHistory()
    history.add("first")
    history.add("second")
    assert history.get_last() == "second"


def test_get_last_reads_the_file_in_a_new_instance(home):
    """The recovery key after a restart: nothing in memory, the file has it."""
    t.TranscriptionHistory().add("before the restart")
    assert t.TranscriptionHistory().get_last() == "before the restart"


def test_get_last_without_a_history_is_none(home):
    assert t.TranscriptionHistory().get_last() is None


def test_get_last_with_an_empty_file_is_none(home):
    history = t.TranscriptionHistory()
    history.history_file.write_text("")
    assert history.get_last() is None


# --- trimming ----------------------------------------------------------------


def test_trimmed_to_the_limit_once_half_over(home):
    """Trimming rewrites the file, so it waits until it is 50% over the limit."""
    history = t.TranscriptionHistory(max_entries=4)
    for i in range(6):
        history.add(f"entry {i}")
    assert len(lines(home)) == 6  # 1.5 x the limit: not yet
    history.add("entry 6")
    assert [e["text"] for e in entries(home)] == [
        "entry 3",
        "entry 4",
        "entry 5",
        "entry 6",
    ]
    assert t.TranscriptionHistory().get_last() == "entry 6"


@pytest.mark.parametrize("limit", [0, -1])
def test_limit_zero_is_no_limit(home, limit):
    """`history.limit: 0` keeps every entry, as `max_s: 0` means no maximum."""
    history = t.TranscriptionHistory(max_entries=limit)
    for i in range(5):
        history.add(f"entry {i}")
    assert [e["text"] for e in entries(home)] == [f"entry {i}" for i in range(5)]


# --- broken lines ------------------------------------------------------------


def write_history(home, text):
    cache(home).mkdir(parents=True, exist_ok=True)
    (cache(home) / "history.jsonl").write_text(text, encoding="utf-8")


def line(text):
    return json.dumps({"timestamp": "2026-01-01T00:00:00", "text": text}) + "\n"


def test_get_last_skips_a_broken_last_line(home):
    write_history(home, line("good") + "not json at all\n")
    assert t.TranscriptionHistory().get_last() == "good"


def test_get_last_skips_a_partial_last_line(home):
    """A crash in the middle of a write leaves half a line without a newline."""
    write_history(home, line("good") + '{"timestamp": "2026-01-01T00:0')
    assert t.TranscriptionHistory().get_last() == "good"


@pytest.mark.parametrize(
    "entry", [{"timestamp": "x"}, {"text": None}, {"text": 4}, ["text"]]
)
def test_get_last_skips_a_line_without_text(home, entry):
    write_history(home, line("good") + json.dumps(entry) + "\n")
    assert t.TranscriptionHistory().get_last() == "good"


def test_entry_after_a_partial_line_is_readable(home):
    """A new entry starts on its own line, not glued to the broken one."""
    write_history(home, line("good") + '{"timestamp": "2026-01-01T00:0')
    t.TranscriptionHistory().add("after the crash")
    assert t.TranscriptionHistory().get_last() == "after the crash"
    assert json.loads(lines(home)[-1])["text"] == "after the crash"


def test_broken_line_in_the_middle_is_left_alone(home):
    write_history(home, line("one") + "garbage\n" + line("two"))
    history = t.TranscriptionHistory()
    assert history.get_last() == "two"
    history.add("three")
    assert lines(home)[1] == "garbage"
    assert history.get_last() == "three"


# --- the directory -----------------------------------------------------------


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_directory_is_created_for_this_user_only(home):
    t.TranscriptionHistory()
    assert mode(cache(home)) == 0o700


def test_existing_directory_is_tightened(home):
    cache(home).mkdir(parents=True)
    cache(home).chmod(0o755)
    t.TranscriptionHistory()
    assert mode(cache(home)) == 0o700


# --- pending audio -----------------------------------------------------------


def test_pending_audio_survives_a_new_instance(home):
    buffer = wav(b"recorded audio")
    t.TranscriptionHistory().save_pending_audio(buffer)
    assert buffer.tell() == 0  # rewound for the transcription that follows
    assert t.TranscriptionHistory().get_pending_audio() == b"recorded audio"


def test_pending_audio_is_gone_after_a_clear(home):
    t.TranscriptionHistory().save_pending_audio(wav())
    history = t.TranscriptionHistory()
    history.clear_pending_audio()
    assert history.get_pending_audio() is None
    assert not (cache(home) / "pending.wav").exists()
    assert t.TranscriptionHistory().get_pending_audio() is None


def test_clear_without_pending_audio_is_fine(home):
    t.TranscriptionHistory().clear_pending_audio()


def test_new_recording_replaces_the_pending_one(home):
    history = t.TranscriptionHistory()
    history.save_pending_audio(wav(b"older and longer"))
    history.save_pending_audio(wav(b"newer"))
    assert history.get_pending_audio() == b"newer"


def test_pending_audio_older_than_an_hour_is_dropped(home):
    history = t.TranscriptionHistory()
    history.save_pending_audio(wav())
    old = time.time() - 3601
    os.utime(history.pending_audio, (old, old))
    assert history.get_pending_audio() is None
    assert not history.pending_audio.exists()


# --- a cache directory that can't be written ---------------------------------


def blocked(home):
    """~/.cache/talktype is a file, so the directory can't be made (even as root)."""
    (home / ".cache").mkdir()
    cache(home).write_text("in the way")


def test_unwritable_cache_does_not_stop_the_start(home, capsys):
    blocked(home)
    history = t.TranscriptionHistory()
    assert str(cache(home)) in capsys.readouterr().out
    history.add("still recoverable", raw="still recoverable")
    assert history.get_last() == "still recoverable"  # from memory
    buffer = wav(b"audio")
    history.save_pending_audio(buffer)
    assert buffer.tell() == 0
    assert history.get_pending_audio() is None
    history.clear_pending_audio()
    assert cache(home).read_text() == "in the way"


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_read_only_cache_parent_does_not_stop_the_start(home):
    (home / ".cache").mkdir(mode=0o500)
    try:
        history = t.TranscriptionHistory()
        history.add("kept in memory")
        assert history.get_last() == "kept in memory"
        assert not cache(home).exists()
    finally:
        (home / ".cache").chmod(0o700)


# --- a history written before this start -------------------------------------


def test_limit_zero_keeps_an_old_history_at_start(home):
    """0 is no limit: the start-up trim must not wipe the history."""
    write_history(home, line("one") + line("two"))
    assert t.TranscriptionHistory(max_entries=0).get_last() == "two"
    assert [e["text"] for e in entries(home)] == ["one", "two"]


def test_lowered_limit_trims_at_start(home):
    write_history(home, "".join(line(f"entry {i}") for i in range(7)))
    t.TranscriptionHistory(max_entries=4)
    assert [e["text"] for e in entries(home)] == [
        "entry 3", "entry 4", "entry 5", "entry 6",
    ]


def test_interrupted_trim_keeps_the_history(home, monkeypatch):
    """The trimmed lines replace the file only when they are all written."""
    write_history(home, "".join(line(f"entry {i}") for i in range(6)))
    history = t.TranscriptionHistory(max_entries=4)

    def killed(src, dst):
        raise OSError("killed during the trim")

    monkeypatch.setattr(t.os, "replace", killed)
    history.add("entry 6")
    assert [e["text"] for e in entries(home)] == [f"entry {i}" for i in range(7)]
    assert sorted(p.name for p in cache(home).iterdir()) == ["history.jsonl"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads anything")
def test_write_only_history_still_gets_entries(home):
    """Appending needs only write access, as before the partial-line check."""
    write_history(home, line("one"))
    path = cache(home) / "history.jsonl"
    path.chmod(0o200)
    try:
        t.TranscriptionHistory().add("two")
    finally:
        path.chmod(0o600)
    # Its end couldn't be read, so a blank line separates the entries.
    assert lines(home) == [line("one").rstrip("\n"), "", lines(home)[-1]]
    assert json.loads(lines(home)[-1])["text"] == "two"


def test_trim_keeps_the_entry_before_a_partial_one(home):
    """A half-written entry takes no place: limit 1 keeps the good one."""
    write_history(home, line("good") + '{"timestamp": "2026-01-01T00:0')
    t.TranscriptionHistory(max_entries=1)
    assert t.TranscriptionHistory(max_entries=1).get_last() == "good"
    assert lines(home) == [line("good").rstrip("\n")]


def test_trim_drops_broken_lines_and_keeps_every_good_one(home):
    """Fewer good entries than the limit: all of them stay."""
    write_history(
        home, line("a") + "x\n" + line("b") + "y\n" + "z\n" + line("c") + "w\n"
    )
    t.TranscriptionHistory(max_entries=4)
    assert [e["text"] for e in entries(home)] == ["a", "b", "c"]


def test_undecodable_bytes_cost_only_their_line(home):
    cache(home).mkdir(parents=True)
    path = cache(home) / "history.jsonl"
    path.write_bytes(line("good").encode() + b"\xff\xfe damaged\n")
    assert t.TranscriptionHistory().get_last() == "good"
    path.write_bytes(b"\xff\n" + b"".join(line(f"e{i}").encode() for i in range(6)))
    t.TranscriptionHistory(max_entries=4)
    assert [e["text"] for e in entries(home)] == ["e2", "e3", "e4", "e5"]


def test_blank_limit_is_the_default(home):
    """A blank `history.limit:` in the YAML arrives as None."""
    assert t.TranscriptionHistory(max_entries=None).max_entries == 100


def test_whole_float_limit_is_taken(home):
    """`limit: 500.0` is 500, not a reason to trim 200 entries to 100."""
    write_history(home, "".join(line(f"e{i}") for i in range(200)))
    assert t.TranscriptionHistory(max_entries=500.0).max_entries == 500
    assert len(lines(home)) == 200


@pytest.mark.parametrize("limit", [0.5, float("inf"), float("-inf"), True, [3]])
def test_limit_that_is_no_whole_number_trims_nothing(home, capsys, limit):
    """YAML values argparse doesn't convert; none of them may delete entries."""
    write_history(home, "".join(line(f"e{i}") for i in range(200)))
    history = t.TranscriptionHistory(max_entries=limit)
    assert history.max_entries == 0
    assert "history.limit" in capsys.readouterr().out
    history.add("kept")
    assert len(lines(home)) == 201
    assert history.get_last() == "kept"


def test_no_limit_does_not_read_the_file(home, monkeypatch):
    """Only the last byte is read (for a partial line), not the history."""
    write_history(home, line("one"))
    history = t.TranscriptionHistory(max_entries=0)
    reads = []
    real_open = open

    def watching_open(path, mode="r", *args, **kwargs):
        if "r" in mode or "+" in mode:
            reads.append(mode)
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", watching_open)
    history.add("two")
    assert reads == ["rb"]


def test_trimmed_file_is_private(home):
    write_history(home, "".join(line(f"e{i}") for i in range(7)))
    (cache(home) / "history.jsonl").chmod(0o644)
    t.TranscriptionHistory(max_entries=4)
    assert mode(cache(home) / "history.jsonl") == 0o600
    assert len(lines(home)) == 4


def test_trim_leaves_a_linked_target_and_its_neighbours_alone(home):
    """The trimmed file is written in the cache directory, never beside a target."""
    notes = home / "notes"
    notes.mkdir()
    target = notes / "dictation.jsonl"
    target.write_text("".join(line(f"e{i}") for i in range(7)))
    (notes / "dictation.jsonl.tmp").write_text("a backup")
    cache(home).mkdir(parents=True)
    (cache(home) / "history.jsonl").symlink_to(target)
    t.TranscriptionHistory(max_entries=4)
    assert [e["text"] for e in entries(home)] == ["e3", "e4", "e5", "e6"]
    assert len(target.read_text().splitlines()) == 7
    assert sorted(p.name for p in notes.iterdir()) == [
        "dictation.jsonl", "dictation.jsonl.tmp",
    ]
    assert (notes / "dictation.jsonl.tmp").read_text() == "a backup"


def test_trim_leaves_an_existing_tmp_file_alone(home):
    write_history(home, "".join(line(f"e{i}") for i in range(7)))
    (cache(home) / "history.jsonl.tmp").write_text("not ours")
    t.TranscriptionHistory(max_entries=4)
    assert (cache(home) / "history.jsonl.tmp").read_text() == "not ours"
    assert len(lines(home)) == 4


def test_trim_keeps_a_file_with_no_good_line(home):
    """Nothing readable: better left for a person than emptied."""
    write_history(home, "".join(f"garbage {i}\n" for i in range(7)))
    t.TranscriptionHistory(max_entries=4)
    assert len(lines(home)) == 7


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads anything")
def test_entry_after_a_partial_line_in_a_write_only_file(home):
    """The end can't be read: a new line is started anyway."""
    write_history(home, line("good") + '{"timestamp": "2026-01-01T00:0')
    path = cache(home) / "history.jsonl"
    path.chmod(0o200)
    try:
        t.TranscriptionHistory().add("after the crash")
    finally:
        path.chmod(0o600)
    assert t.TranscriptionHistory().get_last() == "after the crash"


def test_entry_that_is_no_json_does_not_raise(home):
    history = t.TranscriptionHistory()
    history.add(object())
    assert not (cache(home) / "history.jsonl").exists()


def test_entry_in_an_empty_file_starts_at_the_top(home):
    write_history(home, "")
    t.TranscriptionHistory().add("first")
    assert [e["text"] for e in entries(home)] == ["first"]
