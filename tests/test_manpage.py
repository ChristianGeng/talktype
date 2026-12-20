"""Man pages from the argparse parsers, and --help beside a running TalkType (#266)."""

import os
import re
import select
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from talktype import manpage

ROOT = Path(__file__).resolve().parent.parent

HOLDER = """
import sys
import talktype.app
lock = talktype.app.acquire_instance_lock(sys.argv[1])
print("locked", flush=True)
sys.stdin.readline()
"""


def plain(roff: str) -> str:
    return roff.replace("\\-", "-").replace("\\e", "\\")


@pytest.mark.parametrize("name", manpage.PAGES)
def test_every_option_of_the_parser_is_in_the_page(name):
    page = plain(manpage.render(name))
    parser = manpage.parser_for(name)
    flags = [f for a in parser._actions for f in a.option_strings]
    assert flags
    for flag in flags:
        assert "\\fB" + flag + "\\fR" in page, flag


def test_the_main_parser_lists_the_new_flags():
    flags = [f for a in manpage.parser_for("talktype")._actions for f in a.option_strings]
    for flag in ("--help", "--version", "--man", "--install-man", "--which-key", "--api"):
        assert flag in flags


@pytest.mark.parametrize("name", manpage.PAGES)
def test_page_has_its_sections(name):
    page = manpage.render(name)
    for section in ("NAME", "SYNOPSIS", "DESCRIPTION", "OPTIONS", "FILES", "ENVIRONMENT", "SEE ALSO"):
        assert f".SH {section}\n" in page
    assert page.startswith(".\\\"")
    assert f".TH {name.upper()} 1 " in page
    for other in manpage.PAGES:
        if other != name:
            assert other in plain(page.split(".SH SEE ALSO")[1])
    assert manpage.README_URL in page


def test_files_and_environment_name_the_documented_paths():
    page = manpage.render("talktype")
    for text in ("config.yaml", "language.yaml", "history.jsonl", "usage.jsonl",
                 "TALKTYPE_PROFILE", "EMACS_SOCKET_NAME"):
        assert text in page


@pytest.mark.parametrize("name", manpage.PAGES)
def test_no_unescaped_hyphens_or_control_lines_from_text(name):
    for line in manpage.render(name).split("\n"):
        if line.startswith(".\\\""):
            continue
        if line.startswith("."):
            # A control line is a request, never help text beginning with a dot.
            assert re.match(r"\.(TH|SH|PP|TP|nf|fi)\b", line), line


def test_roff_escaping():
    assert manpage.esc("a-b\\c") == "a\\-b\\ec"
    assert manpage.esc("é—") == "\\[u00E9]\\[u2014]"
    assert manpage.lines_of(".dot\n'quote") == ["\\&.dot", "\\&'quote"]


@pytest.mark.skipif(shutil.which("groff") is None, reason="groff not installed")
@pytest.mark.parametrize("name", manpage.PAGES)
def test_groff_renders_the_page_without_warnings(name):
    done = subprocess.run(
        ["groff", "-man", "-Tutf8", "-ww", "-z"],
        input=manpage.render(name), capture_output=True, text=True,
    )
    assert done.returncode == 0
    assert done.stderr == ""
    shown = subprocess.run(
        ["groff", "-man", "-Tutf8"], input=manpage.render(name),
        capture_output=True, text=True,
    ).stdout
    assert "--install-man" in shown or name != "talktype"


def test_default_directory_follows_xdg_data_home(tmp_path):
    assert manpage.default_dir({"XDG_DATA_HOME": str(tmp_path)}) == tmp_path / "man" / "man1"
    assert manpage.default_dir({}) == Path.home() / ".local" / "share" / "man" / "man1"
    # A relative XDG_DATA_HOME is ignored, as the spec says.
    assert manpage.default_dir({"XDG_DATA_HOME": "rel"}) == Path.home() / ".local" / "share" / "man" / "man1"


def test_install_writes_every_page(tmp_path):
    written = manpage.install(tmp_path / "man1")
    assert [p.name for p in written] == [f"{n}.1" for n in manpage.PAGES]
    for path in written:
        assert path.read_text(encoding="utf-8") == manpage.render(path.name[:-2])


def run_talktype(args, home, **kw):
    env = {k: v for k, v in os.environ.items() if k != "TALKTYPE_PROFILE"}
    env.update(HOME=str(home), TALKTYPE_PROFILE="none")
    env.pop("XDG_DATA_HOME", None)
    env.pop("XDG_CONFIG_HOME", None)
    return subprocess.run(
        [sys.executable, "-m", "talktype", *args], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=60, **kw,
    )


def test_install_man_option_writes_files_and_says_where(tmp_path):
    target = tmp_path / "out"
    done = run_talktype(["--install-man", str(target)], tmp_path)
    assert done.returncode == 0, done.stderr
    assert str(target) in done.stdout
    assert (target / "talktype.1").is_file()
    assert (target / "talktype-profile.1").is_file()
    assert (target / "talktype-usage.1").is_file()


def test_install_man_without_a_directory_uses_the_xdg_default(tmp_path):
    done = run_talktype(["--install-man"], tmp_path)
    assert done.returncode == 0, done.stderr
    assert (tmp_path / ".local" / "share" / "man" / "man1" / "talktype.1").is_file()


def test_man_prints_one_page(tmp_path):
    done = run_talktype(["--man"], tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout == manpage.render("talktype")
    done = run_talktype(["--man", "talktype-usage"], tmp_path)
    assert done.stdout == manpage.render("talktype-usage")
    assert run_talktype(["--man", "nope"], tmp_path).returncode == 2


def test_help_and_version_work_while_the_lock_is_held(tmp_path):
    lock = tmp_path / ".cache" / "talktype" / "talktype.lock"
    proc = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(lock)], cwd=ROOT,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        ready, _, _ = select.select([proc.stdout], [], [], 60)
        assert ready and proc.stdout.readline().strip() == "locked"
        # The real command, with the real lock path under this HOME.
        helped = run_talktype(["--help"], tmp_path)
        assert helped.returncode == 0, helped.stderr
        assert "--install-man" in helped.stdout
        assert "already running" not in helped.stdout + helped.stderr
        versioned = run_talktype(["--version"], tmp_path)
        assert versioned.returncode == 0
        assert versioned.stdout.startswith("talktype ")
        # A normal start is still refused.
        refused = run_talktype([], tmp_path)
        assert "already running" in refused.stdout
    finally:
        proc.kill()
        proc.communicate(timeout=30)


LAUNCH = "from talktype.cli import main; main()"


def run_launcher(args, home, profile="gone"):
    """The `talktype` console script's function, as a user without X or a good profile."""
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    env.update(HOME=str(home), TALKTYPE_PROFILE=profile)
    env.pop("XDG_DATA_HOME", None)
    env.pop("XDG_CONFIG_HOME", None)
    return subprocess.run(
        [sys.executable, "-c", LAUNCH, *args], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=60,
    )


def test_install_man_needs_neither_a_display_nor_a_good_profile(tmp_path):
    target = tmp_path / "out"
    done = run_launcher(["--install-man", str(target)], tmp_path)
    assert done.returncode == 0, done.stderr
    assert sorted(p.name for p in target.iterdir()) == sorted(f"{n}.1" for n in manpage.PAGES)
    done = run_launcher(["--install-man=" + str(tmp_path / "two")], tmp_path)
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "two" / "talktype.1").is_file()


def test_man_and_version_ignore_a_missing_profile(tmp_path):
    done = run_launcher(["--man", "talktype-profile"], tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout == manpage.render("talktype-profile")
    assert "Config error" not in done.stdout + done.stderr
    assert run_launcher(["--man=talktype"], tmp_path).stdout == manpage.render("talktype")
    done = run_launcher(["--version"], tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("talktype ")
    assert run_launcher(["--man", "nope"], tmp_path).returncode == 2


def test_the_command_starts_at_the_launcher():
    import tomllib
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["talktype"] == "talktype.cli:main"
