"""The documented setup lists what the code and CI need."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Packages CI installs that the documented setup leaves out on purpose.
# pulseaudio: the runner has no sound server, which PortAudio 19.7 needs
# to initialise (#84); a desktop runs one already, and installing
# pulseaudio there would replace pipewire-pulse.
CI_ONLY = {"pulseaudio"}


def packages(line, command):
    words = re.split(r"\s+", line.split(command, 1)[1].strip())
    return {word for word in words if not word.startswith("-")}


def apt_packages(path, command):
    line = next(
        line for line in (ROOT / path).read_text().splitlines() if command in line
    )
    return packages(line, command)


def ci_packages():
    """Every package any `apt-get install` line of the workflow installs."""
    command = "apt-get install"
    lines = (ROOT / ".github/workflows/tests.yml").read_text().splitlines()
    return set().union(*(packages(line, command) for line in lines if command in line))


def test_ci_packages_finds_the_main_install_line():
    # Without it the check below would compare an empty set and pass.
    assert {"libportaudio2", "xvfb", "sakura"} <= ci_packages()


def test_claude_md_installs_what_ci_installs():
    ci = ci_packages() - CI_ONLY
    documented = apt_packages("CLAUDE.md", "sudo apt install")
    assert ci <= documented, ci - documented


def test_ci_still_installs_what_the_docs_leave_out():
    assert CI_ONLY <= ci_packages(), CI_ONLY - ci_packages()


def test_the_docs_leave_out_what_only_ci_installs():
    # Otherwise CI_ONLY could hide a package the docs need from the check.
    documented = apt_packages("CLAUDE.md", "sudo apt install")
    assert CI_ONLY.isdisjoint(documented), CI_ONLY & documented


def test_the_install_lines_have_what_terminal_paste_needs():
    for path in ("CLAUDE.md", "README.md"):
        assert {"xdotool", "xclip"} <= apt_packages(path, "sudo apt install"), path
