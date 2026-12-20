"""Every module of the talktype package is part of the installed tool.

autostop.py (#49) was missing from py-modules: the tests passed from the
checkout, but the installed `talktype` stopped at start-up with
ModuleNotFoundError. Since #100 the modules live in the talktype/ package,
which setuptools ships whole. What can still go wrong is a module added to
the repository root (importable from the checkout, missing from the wheel)
or a subpackage that `packages` does not list. Checking pyproject.toml and
git directly is reliable; a test that builds a wheel is not, because
setuptools reuses a stale build/ dir. No display needed, except for the
`python -m talktype` test.
"""

import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

tomllib = pytest.importorskip("tomllib")  # Python 3.11+; CI runs 3.13

ROOT = Path(__file__).resolve().parent.parent


def config() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def tracked_modules() -> list[str]:
    """The *.py files that git tracks, as paths relative to the root.

    Untracked files (a local config.local.py) are not meant for the wheel.
    """
    try:
        return subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "--", "*.py"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("needs a git checkout")


def test_no_module_is_left_in_the_repository_root():
    root = {name for name in tracked_modules() if "/" not in name}
    assert root == set(), "move these into talktype/; the wheel ships only the package"


def test_every_package_directory_is_listed():
    listed = set(config()["tool"]["setuptools"]["packages"])
    directories = {
        str(PurePosixPath(name).parent).replace("/", ".")
        for name in tracked_modules()
        if name.startswith("talktype/")
    }
    assert directories - listed == set(), "add these to [tool.setuptools] packages"
    assert listed - directories == set(), "packages lists directories git doesn't track"
    for package in listed:
        assert (ROOT / package.replace(".", "/") / "__init__.py").is_file(), package


def test_the_commands_run_the_app_the_profile_switch_and_the_usage():
    assert config()["project"]["scripts"] == {
        "talktype": "talktype.cli:console",
        "talktype-profile": "talktype.profile_cli:main",
        "talktype-usage": "talktype.usage:main",
        "talktype-ctl": "talktype.control:main",
    }


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="pynput needs an X display")
def test_python_m_talktype_runs_the_app(tmp_path):
    # Own HOME: the instance lock comes before --help, and a TalkType
    # running on this machine holds the real one.
    done = subprocess.run(
        [sys.executable, "-m", "talktype", "--help"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=dict(os.environ, HOME=str(tmp_path)),
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert "--stream-engine" in done.stdout
