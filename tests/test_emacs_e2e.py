"""End to end: talktype's emacs route against a headless Emacs server.

A throwaway `emacs --fg-daemon` with talktype.el loaded stands in for the
desktop Emacs; nothing touches the desktop session. The server runs with
LC_ALL=C, so umlauts have to arrive through the ASCII escapes.
"""

import argparse
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

# CI sets TALKTYPE_REQUIRE_E2E=1: there a missing tool fails the run instead
# of skipping this module unnoticed.
REQUIRED = os.environ.get("TALKTYPE_REQUIRE_E2E") == "1"


def unavailable(reason):
    if REQUIRED:
        pytest.fail(f"{reason} (TALKTYPE_REQUIRE_E2E=1)", pytrace=False)
    pytest.skip(reason, allow_module_level=True)


if not os.environ.get("DISPLAY"):
    unavailable("talktype imports pynput, which needs an X display")
if not (shutil.which("emacs") and shutil.which("emacsclient")):
    unavailable("needs emacs and emacsclient")

import talktype.app as t  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
BUFFER = "dictation"


@pytest.fixture(autouse=True)
def no_emacs_of_the_developer(monkeypatch, tmp_path):
    """emacsclient without -s looks in $XDG_RUNTIME_DIR/emacs and
    $TMPDIR/emacs<uid>; here both are empty directories of the test, so
    no test reaches the Emacs of the desktop running it (#151)."""
    empty = tmp_path / "no-emacs"
    empty.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(empty))
    monkeypatch.setenv("TMPDIR", str(empty))


@pytest.fixture
def server(tmp_path):
    socket = str(tmp_path / "server")
    env = {**os.environ, "LC_ALL": "C", "LANG": "C"}
    env.pop("DISPLAY", None)
    daemon = subprocess.Popen(
        ["emacs", "-Q", f"--fg-daemon={socket}", "-L", str(REPO), "-l", "talktype"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    try:
        for _ in range(100):
            if Path(socket).exists() and eval_in(socket, "t").returncode == 0:
                break
            time.sleep(0.1)
        else:
            pytest.fail("the Emacs server did not start")
        yield socket
    finally:
        daemon.terminate()
        daemon.wait(timeout=10)


def eval_in(socket, expr):
    return subprocess.run(
        ["emacsclient", "-s", socket, "--eval", expr],
        capture_output=True,
        timeout=10,
    )


def buffer_text(socket, tmp_path):
    out = tmp_path / "buffer.txt"
    done = eval_in(
        socket,
        f'(let ((coding-system-for-write (quote utf-8-unix))) '
        f'(with-current-buffer "{BUFFER}" '
        f'(write-region nil nil "{out}")))',
    )
    assert done.returncode == 0, done.stderr
    return out.read_text(encoding="utf-8")


def open_buffer(socket, content, read_only=False):
    done = eval_in(
        socket,
        f"(progn (switch-to-buffer (get-buffer-create \"{BUFFER}\")) "
        f"(buffer-enable-undo) (insert \"{content}\") (undo-boundary) "
        f"(setq buffer-read-only {'t' if read_only else 'nil'}))",
    )
    assert done.returncode == 0, done.stderr


def use(monkeypatch, socket, output="emacs"):
    config = argparse.Namespace(
        stream_output=output,
        language="en",
        kitten="kitten",
        kitty_socket="unix:@kitty",
        stream_interval=0.01,
        emacsclient=shutil.which("emacsclient"),
        emacs_socket=socket,
        minimal=True,
    )
    monkeypatch.setattr(t, "config", config, raising=False)
    monkeypatch.setattr(t, "audio_chunks", [])


def dictate(socket, chunks):
    session = t.StreamingSession()
    for chunk in chunks:
        session.write(chunk)
        # Commands and undo timers put boundaries between the server calls.
        eval_in(socket, f'(with-current-buffer "{BUFFER}" (undo-boundary))')
    session.stop()
    session.end()
    return session


CHUNKS = [
    " Er sagte \"Hallo\",",
    " C:\\Pfad\\ und \\\"",
    " \") (kill-emacs) (\"",
    " (delete-file \"x\")",
    "\nGrüße aus Köln, ß € 🎤",
]


def test_dictation_arrives_as_text_and_undoes_in_one_step(
    monkeypatch, server, tmp_path
):
    use(monkeypatch, server)
    open_buffer(server, "Diktat:")
    session = dictate(server, CHUNKS)
    assert session.route == "emacs"
    assert buffer_text(server, tmp_path) == "Diktat:" + "".join(CHUNKS)
    assert eval_in(server, "(emacs-pid)").returncode == 0  # still running
    assert eval_in(server, "talktype--overlay").stdout.strip() == b"nil"

    done = eval_in(
        server,
        f'(with-current-buffer "{BUFFER}" (undo-boundary) '
        f"(let ((l buffer-undo-list)) (when (null (car l)) (setq l (cdr l))) "
        f"(primitive-undo 1 l)))",
    )
    assert done.returncode == 0, done.stderr
    assert buffer_text(server, tmp_path) == "Diktat:"


def test_auto_picks_emacs_for_a_frame_of_the_server(monkeypatch, server):
    use(monkeypatch, server, output="auto")
    monkeypatch.setattr(t, "window_is_emacs", lambda w: True)
    monkeypatch.setattr(t, "window_pid", lambda w: int(eval_in(server, "(emacs-pid)").stdout))
    assert t.choose_route() == "emacs"
    # Another Emacs's frame: its server isn't found, so nothing goes
    # there, never keys (#151).
    monkeypatch.setattr(t, "window_pid", lambda w: 1)
    assert t.choose_route() == "none"


def test_read_only_buffer_gets_nothing(monkeypatch, server, tmp_path):
    use(monkeypatch, server)
    monkeypatch.setattr(t, "paste_text", lambda text, **kw: pytest.fail("pasted"))
    beeps = []
    monkeypatch.setattr(t, "beep_error", lambda: beeps.append(1))
    open_buffer(server, "nur lesen", read_only=True)
    session = dictate(server, [" eins"])
    assert session.route == "none"
    assert buffer_text(server, tmp_path) == "nur lesen"
    assert beeps == [1]
    done = eval_in(
        server,
        "(with-current-buffer (messages-buffer) "
        f'(and (search-backward "TalkType: {BUFFER} is read-only" nil t) t))',
    )
    assert done.stdout.strip() == b"t", done.stderr


def test_without_talktype_el_nothing_is_typed(monkeypatch, server, tmp_path):
    use(monkeypatch, server)
    monkeypatch.setattr(t, "paste_text", lambda text, **kw: pytest.fail("pasted"))
    open_buffer(server, "x")
    eval_in(server, "(fmakunbound (quote talktype-begin))")
    session = dictate(server, [" eins"])
    assert session.route == "none"
    assert buffer_text(server, tmp_path) == "x"


def test_replaced_words_arrive_in_emacs(monkeypatch, server, tmp_path):
    use(monkeypatch, server)
    monkeypatch.setattr(
        t, "replacer", t.replacements.Replacer({"onyx": "onnx", "cloud code": "Claude Code"})
    )
    open_buffer(server, "Diktat:")
    session = t.StreamingSession()
    session.type_words(["I", "use", "cloud"])
    session.type_words(["code", "on", "onyx."])
    session.flush()
    session.stop()
    session.end()
    assert session.route == "emacs"
    assert buffer_text(server, tmp_path) == "Diktat: I use Claude Code on onnx."


def press_undo():
    """What the undo key does, in the thread the key starts for it."""
    t.undo_last()


def test_the_undo_key_removes_the_dictation_in_emacs(monkeypatch, server, tmp_path, capsys):
    use(monkeypatch, server)
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "last_dictation", t.undo.LastDictation())
    monkeypatch.setattr(t, "beep_success", lambda: None)
    monkeypatch.setattr(t, "beep_error", lambda: None)
    open_buffer(server, "Diktat:")
    t.last_dictation.begin()
    dictate(server, [" Grüße", " aus Köln"])
    assert buffer_text(server, tmp_path) == "Diktat: Grüße aus Köln"
    press_undo()
    assert buffer_text(server, tmp_path) == "Diktat:"
    press_undo()
    out = capsys.readouterr().out
    assert "[undo] emacs: removed\n" in out
    assert out.endswith("[undo] nothing to undo\n")


def test_the_undo_key_reports_emacs_refusing(monkeypatch, server, tmp_path, capsys):
    use(monkeypatch, server)
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "last_dictation", t.undo.LastDictation())
    monkeypatch.setattr(t, "beep_error", lambda: None)
    open_buffer(server, "Diktat:")
    t.last_dictation.begin()
    dictate(server, [" eins"])
    eval_in(server, f'(with-current-buffer "{BUFFER}" (goto-char (point-max)) (insert "!"))')
    eval_in(server, f'(with-current-buffer "{BUFFER}" (goto-char (- (point-max) 2)) (insert "x"))')
    press_undo()
    assert buffer_text(server, tmp_path) == "Diktat: einxs!"
    assert "[undo] refused: the dictation was edited" in capsys.readouterr().out
    press_undo()  # one-shot: an Emacs refusal forgets it too
    assert capsys.readouterr().out.endswith("[undo] nothing to undo\n")


def test_the_undo_key_leaves_a_later_emacs_dictation_alone(monkeypatch, server, tmp_path, capsys):
    use(monkeypatch, server)
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "last_dictation", t.undo.LastDictation())
    monkeypatch.setattr(t, "beep_error", lambda: None)
    open_buffer(server, "Diktat:")
    t.last_dictation.begin()
    dictate(server, [" hello"])
    # By hand, as README suggests for trying the region: Emacs remembers this one.
    eval_in(server, f'(with-current-buffer "{BUFFER}" (talktype-begin) (talktype-append " notes") (talktype-end))')
    press_undo()
    assert buffer_text(server, tmp_path) == "Diktat: hello notes"
    assert "[undo] refused: the last dictation is another one" in capsys.readouterr().out


class ScriptedPasses:
    """transcribe_partial returning the words the test gives it, one pass each."""

    def __init__(self):
        import queue

        self._words = queue.Queue()
        self.asked = self.given = 0

    def __call__(self, audio):
        self.asked += 1
        words = self._words.get(timeout=10)
        if words is None:
            raise RuntimeError("stopped")  # the session skips a failed pass
        return words.split(), None

    def run(self, words):
        """Run one pass; return once it is written (the next pass has begun)."""
        self.given += 1
        self._words.put(words)
        deadline = time.monotonic() + 10
        while self.asked <= self.given:
            assert time.monotonic() < deadline, "the pass did not finish"
            time.sleep(0.005)


def tail_in(socket):
    """The dictation's tail as Emacs shows it, and the face of its first character."""
    done = eval_in(
        socket,
        f'(with-current-buffer "{BUFFER}" '
        "(if (overlayp talktype--tail) "
        "(list (buffer-substring-no-properties "
        "(overlay-start talktype--tail) (overlay-end talktype--tail)) "
        "(get-char-property (overlay-start talktype--tail) (quote face))) "
        "(quote none)))",
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.decode().strip()


def test_the_tail_is_shown_rewritten_and_dropped_in_emacs(monkeypatch, server, tmp_path):
    use(monkeypatch, server)
    t.config.stream_tail = True
    t.audio_chunks.append(t.np.full((int(t.SAMPLE_RATE * 1.5), 1), 0.1, t.np.float32))
    passes = ScriptedPasses()
    monkeypatch.setattr(t, "transcribe_partial", passes)
    open_buffer(server, "Diktat:")
    session = t.StreamingSession()

    passes.run("Guten Morgen")
    assert buffer_text(server, tmp_path) == "Diktat: Guten Morgen"
    assert tail_in(server) == '(" Guten Morgen" talktype-tentative)'

    passes.run("Guten Morgen, liebe")
    assert buffer_text(server, tmp_path) == "Diktat: Guten Morgen, liebe"
    assert tail_in(server) == '(" liebe" talktype-tentative)'

    passes.run("Guten Morgen, liebe Leute")
    assert buffer_text(server, tmp_path) == "Diktat: Guten Morgen, liebe Leute"
    assert tail_in(server) == '(" Leute" talktype-tentative)'

    passes._words.put(None)
    session.stop()
    # As transcribe_and_paste: the final words, then the end.
    session.type_words(t.streaming.remainder(session.typed, "Guten Morgen, liebe Leute!".split()))
    session.flush()
    assert tail_in(server) == "none"
    session.end()
    assert session.route == "emacs"
    assert buffer_text(server, tmp_path) == "Diktat: Guten Morgen, liebe Leute!"
    assert eval_in(server, "talktype--overlay").stdout.strip() == b"nil"

    done = eval_in(server, '(with-current-buffer "dictation" (talktype-undo-last))')
    assert done.returncode == 0, done.stderr
    assert buffer_text(server, tmp_path) == "Diktat:"


def test_a_tail_left_at_the_end_is_dropped_in_emacs(monkeypatch, server, tmp_path):
    use(monkeypatch, server)
    t.config.stream_tail = True
    t.audio_chunks.append(t.np.full((int(t.SAMPLE_RATE * 1.5), 1), 0.1, t.np.float32))
    passes = ScriptedPasses()
    monkeypatch.setattr(t, "transcribe_partial", passes)
    open_buffer(server, "Diktat:")
    session = t.StreamingSession()
    passes.run("eins zwei")
    passes.run("eins zwei drei")
    passes._words.put(None)
    session.stop()
    session.flush()
    session.end()
    assert buffer_text(server, tmp_path) == "Diktat: eins zwei"
    assert eval_in(server, "talktype--overlay").stdout.strip() == b"nil"


def test_emacs_reports_a_tail_it_did_not_take(monkeypatch, server, tmp_path):
    use(monkeypatch, server)
    open_buffer(server, "x")
    assert t.emacs_call("talktype-begin")
    assert t.stream_write(" eins", "emacs", tail=" zwei") is True
    eval_in(server, "(fmakunbound (quote talktype-set-tail))")
    started = time.monotonic()
    assert t.stream_write(" drei", "emacs", tail=" vier") is None
    assert time.monotonic() - started < 1  # caught in Emacs, not signalled
    assert t.emacs_call("talktype-end")
    assert buffer_text(server, tmp_path) == "x eins drei"


# An Emacs started as --fg-daemon=NAME, as the user's Doom (#151): its
# socket is NAME in $XDG_RUNTIME_DIR/emacs, and TalkType's config names
# none. A runtime directory of the test's own, with a short path: a Unix
# socket path has at most 107 bytes.
@pytest.fixture
def runtime():
    path = tempfile.mkdtemp(prefix="tt-run-", dir="/tmp")
    os.chmod(path, 0o700)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def start_daemon(runtime, name):
    """emacs --fg-daemon=name with XDG_RUNTIME_DIR=runtime; (process, socket path)."""
    env = {**os.environ, "LC_ALL": "C", "LANG": "C", "XDG_RUNTIME_DIR": runtime}
    env.pop("DISPLAY", None)
    env.pop("EMACS_SOCKET_NAME", None)
    socket = os.path.join(runtime, "emacs", name)
    daemon = subprocess.Popen(
        ["emacs", "-Q", f"--fg-daemon={name}", "-L", str(REPO), "-l", "talktype"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    for _ in range(100):
        if Path(socket).exists() and eval_in(socket, "t").returncode == 0:
            return daemon, socket
        time.sleep(0.1)
    daemon.terminate()
    pytest.fail(f"the Emacs daemon {name} did not start")


@pytest.fixture
def doom(runtime):
    """A daemon on the socket "doom", and a second one on "server" beside
    it: emacsclient's default reaches the second, an Emacs of its own."""
    daemons = []
    try:
        for name in ("doom", "server"):
            daemons.append(start_daemon(runtime, name))
        yield daemons[0][1]
    finally:
        for daemon, _ in daemons:
            daemon.terminate()
            daemon.wait(timeout=10)


def frame_of(monkeypatch, socket):
    """target_window is a GUI frame of the Emacs on socket."""
    pid = int(eval_in(socket, "(emacs-pid)").stdout)
    monkeypatch.setattr(t, "target_window", b"0x1")
    monkeypatch.setattr(t, "window_is_emacs", lambda w: True)
    monkeypatch.setattr(t, "window_pid", lambda w: pid)


def no_keys(monkeypatch):
    for name in ("paste_text", "type_text", "paste_into_terminal"):
        monkeypatch.setattr(t, name, lambda *a, **kw: pytest.fail("keys sent into Emacs"))


def runtime_dirs(monkeypatch, runtime):
    """The socket directories as a service with XDG_RUNTIME_DIR=runtime sees them."""
    monkeypatch.setattr(
        t, "emacs_socket_dirs",
        lambda: t.emacssocket.socket_dirs({"XDG_RUNTIME_DIR": runtime}, os.getuid()),
    )


def test_a_named_socket_is_found_through_emacs_socket_name(
    monkeypatch, doom, runtime, tmp_path
):
    use(monkeypatch, None, output="auto")
    monkeypatch.setenv("XDG_RUNTIME_DIR", runtime)  # emacsclient finds "doom" there
    monkeypatch.setenv("EMACS_SOCKET_NAME", "doom")
    frame_of(monkeypatch, doom)
    no_keys(monkeypatch)
    open_buffer(doom, "Diktat:")
    session = dictate(doom, [" eins", " zwei"])
    assert session.route == "emacs"
    assert t.emacs_socket_used == "doom"
    assert buffer_text(doom, tmp_path) == "Diktat: eins zwei"


def test_a_named_socket_is_found_in_the_runtime_directory(
    monkeypatch, doom, runtime, tmp_path
):
    use(monkeypatch, None, output="auto")
    runtime_dirs(monkeypatch, runtime)
    frame_of(monkeypatch, doom)
    no_keys(monkeypatch)
    open_buffer(doom, "Diktat:")
    session = dictate(doom, [" eins", " zwei"])
    assert session.route == "emacs"
    # "server" is tried first and answers, but it is another Emacs.
    assert t.emacs_socket_used == doom
    assert buffer_text(doom, tmp_path) == "Diktat: eins zwei"


def test_the_final_text_goes_to_the_named_socket_not_by_keys(
    monkeypatch, doom, runtime, tmp_path
):
    use(monkeypatch, None, output="auto")
    runtime_dirs(monkeypatch, runtime)
    frame_of(monkeypatch, doom)
    no_keys(monkeypatch)
    open_buffer(doom, "Diktat:")
    assert t.write_text(" eins zwei") == "emacs"
    assert buffer_text(doom, tmp_path) == "Diktat: eins zwei"


def test_without_the_named_socket_the_frame_gets_nothing(
    monkeypatch, doom, runtime, tmp_path, capsys
):
    # The incident: the service knows neither the name nor the directory.
    use(monkeypatch, None, output="auto")
    frame_of(monkeypatch, doom)
    no_keys(monkeypatch)
    open_buffer(doom, "Diktat:")
    session = dictate(doom, [" eins"])
    assert session.route == "none"
    with pytest.raises(t.EmacsNotWritten):
        t.write_text(" eins")
    assert buffer_text(doom, tmp_path) == "Diktat:"
    assert "set transcription.emacs_socket" in capsys.readouterr().out


def test_the_dictation_opens_in_the_frame_with_the_recordings_window(
    monkeypatch, doom, runtime, tmp_path
):
    # A frame whose outer-window-id is the recorded window: talktype-begin
    # runs there (Devin Review); a daemon has no GUI frame, so the test
    # gives its frame the id.
    use(monkeypatch, None, output="auto")
    runtime_dirs(monkeypatch, runtime)
    frame_of(monkeypatch, doom)
    no_keys(monkeypatch)
    open_buffer(doom, "Diktat:")
    done = eval_in(doom, "(set-frame-parameter (selected-frame) 'outer-window-id \"0x1\")")
    assert done.returncode == 0, done.stderr
    assert t.write_text(" eins") == "emacs"
    assert t.emacs_frame == "0x1"
    assert buffer_text(doom, tmp_path) == "Diktat: eins"


def test_the_text_is_not_in_emacsclients_arguments(monkeypatch, server, tmp_path):
    """#158: the text, the tail and the undo's text go through private
    files, which Emacs reads and deletes; no argv holds a word of it."""
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    open_buffer(server, "")
    use(monkeypatch, server)
    argvs = []
    real = subprocess.run

    def spy(cmd, **kw):
        argvs.append(cmd)
        return real(cmd, **kw)

    monkeypatch.setattr(t.subprocess, "run", spy)
    secret = "Geheimnis Grüße 🎤"
    assert t.emacs_call("talktype-begin")
    assert t.emacs_tail(secret, "Schwanz")
    assert t.emacs_call("talktype-end")
    assert t.emacs_undo_last(secret) is None
    assert argvs and not [a for a in argvs if "Geheimnis" in " ".join(a) or "Schwanz" in " ".join(a)]
    assert not list((runtime / "talktype").iterdir())
    assert buffer_text(server, tmp_path) == ""


def test_an_older_talktype_el_opens_nothing_and_the_text_stays_in_history(monkeypatch, server, tmp_path, capsys):
    """#158, mixed versions: TalkType upgraded, Emacs still has the talktype.el
    without talktype-read-file. No region is opened and no text goes in argv."""
    use(monkeypatch, server)
    monkeypatch.setattr(t, "paste_text", lambda text, **kw: pytest.fail("pasted"))
    open_buffer(server, "x")
    eval_in(server, "(fmakunbound (quote talktype-read-file))")
    argvs = []
    real = subprocess.run
    monkeypatch.setattr(t.subprocess, "run", lambda cmd, **kw: argvs.append(cmd) or real(cmd, **kw))
    with pytest.raises(t.EmacsNotWritten, match="update talktype.el"):
        t.emacs_begin()
    session = dictate(server, [" eins"])
    assert session.route == "none"
    assert "update talktype.el" in capsys.readouterr().out
    assert buffer_text(server, tmp_path) == "x"
    assert not [a for a in argvs if "eins" in " ".join(a)]
    done = eval_in(server, "(and (boundp 'talktype--overlay) talktype--overlay t)")
    assert done.stdout.strip() in (b"t", b"nil"), done.stderr


@pytest.fixture(autouse=True)
def readable_emacs_text():
    """Here the real files are read, by a real Emacs (conftest.py's fixture
    of this name shows the text in the expression instead)."""
