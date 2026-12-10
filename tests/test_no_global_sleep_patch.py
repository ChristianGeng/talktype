"""No test replaces time.sleep or time.monotonic itself (#108).

`t.time` is the time module, so patching its sleep takes the sleeps of
every thread in the process: session threads, clipboard restores, wait
loops; a scripted monotonic is read by them as well. Tests skip a wait
through the constant that names it instead (READY_PAUSE_S,
CLIPBOARD_RESTORE_S, EMACS_END_RETRY_S, START_PAUSE_S), and give
talktype.app a clock of its own (test_final_paste, test_stream_output).
"""

import ast
from pathlib import Path

TESTS = Path(__file__).parent
NAMES = ("sleep", "monotonic")
PATCHERS = ("setattr", "delattr", "patch", "object", "multiple")  # monkeypatch, mock.patch.*


def is_time(node) -> bool:
    """time, t.time, talktype.app.time, or "time" as a string: the module."""
    return (
        (isinstance(node, ast.Name) and node.id == "time")
        or (isinstance(node, ast.Attribute) and node.attr == "time")
        or (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.rsplit(".", 1)[-1] == "time"
        )
    )


def is_clock(node) -> bool:
    """<...>time.sleep or <...>time.monotonic."""
    return isinstance(node, ast.Attribute) and node.attr in NAMES and is_time(node.value)


def names_clock(node) -> bool:
    """A string target such as "time.sleep" or "talktype.app.time.monotonic"."""
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.rsplit(".", 2)[-2:] in [["time", name] for name in NAMES]
    )


def assigned(target):
    """Every expression an assignment target writes, tuples unpacked."""
    if isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            yield from assigned(element)
    elif isinstance(target, ast.Starred):
        yield from assigned(target.value)
    else:
        yield target


def global_sleep_patches(source: str) -> list[int]:
    """Line numbers where source replaces time.sleep or time.monotonic.

    setattr / delattr / patch / patch.object of time and "sleep", or of a
    string target ending in time.sleep, keyword arguments too; and any
    assignment to <...>time.sleep. Reads (getattr, sleep=time.sleep,
    a string in an assertion) pass.
    """
    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name not in PATCHERS:
                continue
            # The target (first, or target=) and, for setattr / delattr /
            # patch.object of an object, the attribute (second, or name= /
            # attribute=); never the value, nor patch's or patch.object's
            # name=, which labels the mock.
            keywords = {k.arg: k.value for k in node.keywords}
            first = node.args[0] if node.args else keywords.get("target")
            second = None
            if name in ("setattr", "delattr", "object") and not isinstance(first, ast.Constant):
                second = node.args[1] if len(node.args) > 1 else keywords.get(
                    "attribute" if name == "object" else "name"
                )
            if name == "multiple" and is_time(first) and set(keywords) & set(NAMES):
                lines.append(node.lineno)  # patch.multiple(time, sleep=...)
            elif names_clock(first) or (
                is_time(first)
                and isinstance(second, ast.Constant)
                and second.value in NAMES
            ):
                lines.append(node.lineno)
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
            if any(is_clock(t) for target in targets for t in assigned(target)):
                lines.append(node.lineno)
    return sorted(lines)


def test_the_check_finds_every_way_of_patching():
    assert global_sleep_patches('monkeypatch.setattr(t.time, "sleep", lambda s: None)')
    assert global_sleep_patches('monkeypatch.setattr(\n    t.time,\n    "sleep",\n    f,\n)')
    assert global_sleep_patches("x = 1\nt.time.sleep = lambda s: None") == [2]
    assert global_sleep_patches("t.time.sleep, sleep = (lambda s: None), t.time.sleep")
    assert global_sleep_patches("(time.sleep, saved) = fake, time.sleep")
    assert global_sleep_patches('monkeypatch.setattr(t.time, "monotonic", f)')
    assert global_sleep_patches('mock.patch("time.sleep")')
    assert global_sleep_patches('mock.patch(target="time.sleep")')
    assert global_sleep_patches('monkeypatch.setattr("talktype.app.time.monotonic", f)')
    assert global_sleep_patches('mock.patch.object(time, "sleep")')
    assert global_sleep_patches('monkeypatch.delattr(time, "sleep")')
    assert global_sleep_patches("del t.time.sleep")
    assert global_sleep_patches('mock.patch.object(target=time, attribute="sleep", new=f)')
    assert global_sleep_patches('monkeypatch.setattr(target=t.time, name="sleep", value=f)')
    assert not global_sleep_patches("time.sleep(0.01)")
    assert not global_sleep_patches("deadline = time.monotonic() + 5")
    assert not global_sleep_patches("sleep = t.time.sleep")
    assert not global_sleep_patches('monkeypatch.setattr(t, "READY_PAUSE_S", 0)')
    assert not global_sleep_patches('monkeypatch.setattr(t, "time", Clock())')
    assert not global_sleep_patches('real = getattr(t.time, "sleep")')
    assert not global_sleep_patches("clock = SimpleNamespace(monotonic=time.monotonic, sleep=time.sleep)")
    assert not global_sleep_patches('assert "time.monotonic" in source')
    assert not global_sleep_patches('monkeypatch.setattr(settings, "label", "time.sleep")')
    assert global_sleep_patches("mock.patch.multiple(time, sleep=lambda _: None)")
    assert not global_sleep_patches("mock.patch.multiple(settings, sleep=1)")
    assert global_sleep_patches('mock.patch.multiple("time", sleep=f)')
    assert global_sleep_patches('mock.patch.multiple("talktype.app.time", monotonic=f)')
    assert not global_sleep_patches('mock.patch.multiple("timer", sleep=f)')
    # talktype.app's own reference to the module, not the module
    assert not global_sleep_patches('mock.patch("talktype.app.time", name="sleep")')
    assert not global_sleep_patches('mock.patch("talktype.app.time", "sleep")')
    assert not global_sleep_patches("mock.patch.multiple(time, strftime=f)")
    assert global_sleep_patches('mock.patch.object(target=time, attribute="sleep", name="fake")')
    assert not global_sleep_patches(
        'mock.patch.object(target=time, attribute="strftime", name="sleep")'
    )


def test_no_test_patches_time_sleep():
    found = {
        path.name: lines
        for path in sorted(TESTS.glob("*.py"))
        if path.name != Path(__file__).name
        if (lines := global_sleep_patches(path.read_text()))
    }
    assert found == {}


def test_conftest_waits_for_the_thread_the_app_names():
    from conftest import CLIPBOARD_RESTORE_THREAD

    app = (TESTS.parent / "talktype" / "app.py").read_text()
    assert f'CLIPBOARD_RESTORE_THREAD = "{CLIPBOARD_RESTORE_THREAD}"' in app
    # schedule_restore() starts every restore: paste_now's and the sessions' (#119)
    assert app.count("target=restore, daemon=True, name=CLIPBOARD_RESTORE_THREAD") == 1
    assert app.count("target=restore") == 1


INNER = '''
import threading
import time

import pytest

calls = []


class Clipboard:
    @staticmethod
    def copy(text):
        calls.append(("real", text))


ended = threading.Event()


@pytest.fixture
def test_ended():
    """Torn down first: before the conftest's join and monkeypatch's undo."""
    yield
    ended.set()


def test_a_restore_still_waiting_at_the_end(monkeypatch, test_ended):
    monkeypatch.setattr(Clipboard, "copy", lambda text: calls.append(("fake", text)))

    def restore():
        ended.wait(5)  # runs only after the test, however it is scheduled
        time.sleep(0.05)
        Clipboard.copy("before")

    threading.Thread(target=restore, daemon=True, name=NAME).start()


def test_it_wrote_into_its_own_tests_fake():
    time.sleep(0.1)  # a restore left running is done by now
    assert calls == [("fake", "before")]
'''


def test_a_clipboard_restore_finishes_before_its_fakes_go(pytester):
    """conftest's clipboard_restores_finish joins the restore thread before
    monkeypatch undoes the test's fakes; without it the restore writes
    into whatever pyperclip is by then."""
    from conftest import CLIPBOARD_RESTORE_THREAD

    pytester.makeconftest((TESTS / "conftest.py").read_text())
    pytester.makepyfile(f"NAME = {CLIPBOARD_RESTORE_THREAD!r}\n" + INNER)
    pytester.runpytest_inprocess("-p", "no:cacheprovider").assert_outcomes(passed=2)
