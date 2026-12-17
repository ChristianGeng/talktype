"""`talktype-profile` lists and switches profiles (#125); no display needed."""

import inspect
import json
import os
import subprocess
import sys

import pytest

from talktype import profile_cli, profiles
from talktype import language as languages


class Systemctl:
    """A fake subprocess.run for systemctl: records calls, answers is-active."""

    def __init__(
        self, running=True, restart_code=0, missing=False, state=None, hang=None
    ):
        self.state = state or ("active" if running else "inactive")
        self.restart_code = restart_code
        self.missing = missing
        self.hang = hang  # the subcommand that times out
        self.calls = []
        self.timeouts = []

    def __call__(self, cmd, **kwargs):
        if self.missing:
            raise FileNotFoundError("systemctl")
        self.calls.append(cmd)
        self.timeouts.append(kwargs.get("timeout"))
        if self.hang in cmd:
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))
        if "is-active" in cmd:
            if self.state == "no bus":
                return subprocess.CompletedProcess(
                    cmd, 1, "", "Failed to connect to bus: No medium found\n"
                )
            code = 0 if self.state == "active" else 3
            return subprocess.CompletedProcess(cmd, code, self.state + "\n", "")
        code = self.restart_code
        return subprocess.CompletedProcess(cmd, code, "", "unit failed" if code else "")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    directory = tmp_path / ".config" / "talktype"
    (directory / "profiles").mkdir(parents=True)
    (directory / "profiles" / "api.yaml").write_text("transcription:\n  mode: api\n")
    (directory / "profiles" / "local.yaml").write_text(
        "transcription:\n  mode: local\n"
    )
    return directory


@pytest.fixture(autouse=True)
def every_extra_installed(monkeypatch):
    """The configured engines run, whatever extras this venv has (#139)."""
    monkeypatch.setattr(languages, "installed", lambda extra: True)


def link(home):
    return home / "profile.yaml"


def without_language(listed):
    """A listing without the language (#139), which tests of their own check."""
    if isinstance(listed, dict):
        return {k: v for k, v in listed.items() if k != "language"}
    return "".join(
        line
        for line in listed.splitlines(keepends=True)
        if not line.startswith("language: ")
    )


def test_list_marks_the_active_profile(home, capsys):
    os.symlink("profiles/api.yaml", link(home))
    assert profile_cli.main([], run=Systemctl()) == 0
    assert without_language(capsys.readouterr().out) == "active: api\n* api\n  local\n"


def test_list_without_a_link_says_none(home, capsys):
    assert profile_cli.main(["list"], run=Systemctl()) == 0
    assert without_language(capsys.readouterr().out) == "active: none\n  api\n  local\n"


def test_list_as_json(home, capsys):
    os.symlink("profiles/local.yaml", link(home))
    (home / "profiles" / "notes.txt").write_text("not a profile")
    assert profile_cli.main(["--json"], run=Systemctl()) == 0
    assert without_language(json.loads(capsys.readouterr().out)) == {
        "active": "local",
        "state": "link",
        "profiles": ["api", "local"],
        "groups": {"": ["api", "local"]},
    }


def test_list_names_a_dangling_link_and_a_plain_file(home):
    os.symlink("profiles/gone.yaml", link(home))
    assert profile_cli.listing(home)["active"] == "gone"
    assert profile_cli.listing(home)["state"] == "missing"
    link(home).unlink()
    link(home).write_text("ui: {}\n")
    assert without_language(profile_cli.listing(home)) == {
        "active": None,
        "state": "file",
        "profiles": ["api", "local"],
        "groups": {"": ["api", "local"]},
    }


def test_list_without_a_profiles_directory(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert profile_cli.main(["--json"], run=Systemctl()) == 0
    assert json.loads(capsys.readouterr().out)["profiles"] == []


@pytest.mark.parametrize("argv", [["use", "api"], ["api"]])
def test_use_links_and_restarts_a_running_service(home, capsys, argv):
    os.symlink("profiles/local.yaml", link(home))
    systemctl = Systemctl(running=True)
    assert profile_cli.main(argv, run=systemctl) == 0
    assert os.readlink(link(home)) == "profiles/api.yaml"
    assert systemctl.calls == [
        ["systemctl", "--user", "is-active", "talktype"],
        ["systemctl", "--user", "try-restart", "talktype"],
    ]
    assert capsys.readouterr().out == "Profile: api. TalkType restarted.\n"


def test_a_stopped_service_is_not_started(home, capsys):
    systemctl = Systemctl(running=False)
    assert profile_cli.main(["api"], run=systemctl) == 0
    assert os.readlink(link(home)) == "profiles/api.yaml"
    assert len(systemctl.calls) == 1
    assert "not running" in capsys.readouterr().out


def test_no_restart_skips_systemctl(home, capsys):
    systemctl = Systemctl()
    assert profile_cli.main(["--no-restart", "use", "local"], run=systemctl) == 0
    assert systemctl.calls == []
    assert os.readlink(link(home)) == "profiles/local.yaml"
    assert "Not restarted" in capsys.readouterr().out


def test_without_systemctl_the_switch_still_happens(home, capsys):
    assert profile_cli.main(["api"], run=Systemctl(missing=True)) == 0
    assert os.readlink(link(home)) == "profiles/api.yaml"
    assert "No systemd" in capsys.readouterr().out


def test_a_failed_restart_is_an_error(home, capsys):
    assert profile_cli.main(["api"], run=Systemctl(restart_code=1)) == 1
    assert os.readlink(link(home)) == "profiles/api.yaml"
    err = capsys.readouterr().err
    assert "restarting TalkType failed: unit failed" in err


def test_none_removes_the_link(home, capsys):
    os.symlink("profiles/api.yaml", link(home))
    assert profile_cli.main(["none"], run=Systemctl(running=False)) == 0
    assert not os.path.lexists(link(home))
    assert capsys.readouterr().out.startswith("Profile: none.")
    # Again, without a link: nothing to remove, still fine.
    assert profile_cli.main(["off", "--no-restart"], run=Systemctl()) == 0


def test_use_none_removes_the_link_too(home):
    # Emacs always calls `use NAME`, also for none.
    os.symlink("profiles/api.yaml", link(home))
    assert profile_cli.main(["use", "none", "--no-restart"], run=Systemctl()) == 0
    assert not os.path.lexists(link(home))


def test_a_missing_profile_is_refused_and_the_link_kept(home, capsys):
    os.symlink("profiles/api.yaml", link(home))
    systemctl = Systemctl()
    assert profile_cli.main(["nope"], run=systemctl) == 1
    assert os.readlink(link(home)) == "profiles/api.yaml"
    assert systemctl.calls == []
    assert "no profile 'nope'" in capsys.readouterr().err


def test_an_invalid_profile_is_refused_before_linking(home, capsys):
    (home / "profiles" / "broken.yaml").write_text("- a list\n")
    systemctl = Systemctl()
    assert profile_cli.main(["broken"], run=systemctl) == 1
    assert not os.path.lexists(link(home))
    assert systemctl.calls == []
    assert "must be a mapping" in capsys.readouterr().err


def test_a_scalar_log_section_is_refused_and_the_link_kept(home, capsys):
    # The app rejects `log: disabled` at start; the switch must not get there (#245).
    (home / "profiles" / "bad-log.yaml").write_text("log: disabled\n")
    os.symlink("profiles/api.yaml", link(home))
    systemctl = Systemctl()
    assert profile_cli.main(["bad-log"], run=systemctl) == 1
    assert os.readlink(link(home)) == "profiles/api.yaml"
    assert systemctl.calls == []
    assert "log must be a mapping" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["none"], ["api"]])
def test_a_profile_yaml_file_is_never_replaced(home, capsys, argv):
    link(home).write_text("ui: {}\n")
    assert profile_cli.main(argv, run=Systemctl()) == 1
    assert link(home).read_text() == "ui: {}\n"
    assert "is a file, not a link" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["../x", ".hidden", "", "a\\b", "esc\x1b[2J"])
def test_names_outside_the_profiles_directory_are_refused(home, capsys, name):
    assert profile_cli.main(["use", name], run=Systemctl()) == 1
    assert "not a profile name" in capsys.readouterr().err


def test_use_reaches_a_profile_named_like_a_command(home, capsys):
    (home / "profiles" / "list.yaml").write_text("{}\n")
    assert profile_cli.main(["use", "list", "--no-restart"], run=Systemctl()) == 0
    assert os.readlink(link(home)) == "profiles/list.yaml"


@pytest.mark.parametrize("argv", [["use"], ["use", "a", "b"], ["api", "local"]])
def test_malformed_commands_exit_with_usage(home, argv):
    with pytest.raises(SystemExit) as e:
        profile_cli.main(argv, run=Systemctl())
    assert e.value.code == 2


def test_the_switch_leaves_no_temporary_link(home):
    profile_cli.main(["api", "--no-restart"], run=Systemctl())
    profile_cli.main(["local", "--no-restart"], run=Systemctl())
    assert sorted(p.name for p in home.iterdir()) == ["profile.yaml", "profiles"]
    assert os.readlink(link(home)) == "profiles/local.yaml"


@pytest.mark.parametrize("state", ["activating", "reloading"])
def test_a_starting_service_is_restarted_too(home, state):
    # A switch during another switch's restart: the later profile must win.
    systemctl = Systemctl(state=state)
    assert profile_cli.main(["api"], run=systemctl) == 0
    assert systemctl.calls[-1] == ["systemctl", "--user", "try-restart", "talktype"]


@pytest.mark.parametrize("state", ["failed", "deactivating"])
def test_a_stopped_or_stopping_service_is_left_alone(home, state):
    systemctl = Systemctl(state=state)
    assert profile_cli.main(["api"], run=systemctl) == 0
    assert len(systemctl.calls) == 1


def test_no_answer_from_systemd_is_an_error_not_a_stopped_service(home, capsys):
    systemctl = Systemctl(state="no bus")
    assert profile_cli.main(["api"], run=systemctl) == 1
    assert os.readlink(link(home)) == "profiles/api.yaml"
    assert len(systemctl.calls) == 1
    err = capsys.readouterr().err
    assert "did not say whether TalkType runs: Failed to connect to bus" in err


@pytest.mark.parametrize("hang", ["is-active", "try-restart"])
def test_systemctl_calls_are_bounded(home, capsys, hang):
    systemctl = Systemctl(hang=hang)
    assert profile_cli.main(["api"], run=systemctl) == 1
    assert all(timeout for timeout in systemctl.timeouts)
    assert "the profile is switched, but" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["off", "none", ".hidden", "-x", "a\\b", "bell\x07"])
def test_names_use_refuses_are_not_listed(home, name):
    (home / "profiles" / f"{name}.yaml").write_text("{}\n")
    assert profile_cli.listing(home)["profiles"] == ["api", "local"]


def test_use_off_and_bare_off_never_load_an_off_profile(home):
    (home / "profiles" / "off.yaml").write_text("{}\n")
    os.symlink("profiles/api.yaml", link(home))
    assert profile_cli.main(["use", "off", "--no-restart"], run=Systemctl()) == 0
    assert not os.path.lexists(link(home))


def test_a_dash_name_is_refused_also_without_argparse(home):
    # argparse takes `use -x` for an option; use() refuses it on its own.
    (home / "profiles" / "-x.yaml").write_text("{}\n")
    with pytest.raises(profile_cli.SwitchError, match="not a profile name"):
        profile_cli.use(home, "-x")


def test_a_restart_that_cannot_run_is_an_error(home, capsys):
    def run(cmd, **kwargs):
        if "is-active" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "active\n", "")
        raise PermissionError(13, "Permission denied")

    assert profile_cli.main(["api"], run=run) == 1
    assert "restarting TalkType failed" in capsys.readouterr().err


def test_the_active_name_is_the_listed_entry_the_link_points_at(home):
    # Not the resolved file's: profiles/work.yaml -> api.yaml must not
    # mark (or default Emacs to) api, a different entry.
    os.symlink("api.yaml", home / "profiles" / "work.yaml")
    os.symlink("profiles/work.yaml", link(home))
    assert profile_cli.active(home) == ("work", "link")


def test_a_link_to_a_file_elsewhere_marks_no_listed_profile(home, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "api.yaml").write_text("{}\n")
    os.symlink(elsewhere / "api.yaml", link(home))
    name, state = profile_cli.active(home)
    assert (name, state) == (str(elsewhere / "api.yaml"), "link")
    assert "* api" not in profile_cli.show(home, as_json=False)


def test_use_without_a_name_says_so(home, capsys):
    with pytest.raises(SystemExit):
        profile_cli.main(["use"], run=Systemctl())
    assert "use needs a profile name" in capsys.readouterr().err


# Profiles in folders below profiles/ (#129)


@pytest.fixture
def grouped(home):
    for name in ("api/openai", "api/mistral", "local/nemotron", "a/b/deep"):
        path = home / "profiles" / f"{name}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("transcription:\n  mode: api\n")
    return home


GROUPED = [
    "api",
    "local",
    "a/b/deep",
    "api/mistral",
    "api/openai",
    "local/nemotron",
]


def test_list_shows_the_groups(grouped, capsys):
    os.symlink("profiles/api/openai.yaml", link(grouped))
    assert profile_cli.main([], run=Systemctl()) == 0
    assert without_language(capsys.readouterr().out) == (
        "active: api/openai\n"
        "  api\n"
        "  local\n"
        "a/b/\n"
        "  a/b/deep\n"
        "api/\n"
        "  api/mistral\n"
        "* api/openai\n"
        "local/\n"
        "  local/nemotron\n"
    )


def test_list_as_json_gives_the_groups(grouped, capsys):
    os.symlink("profiles/local/nemotron.yaml", link(grouped))
    assert profile_cli.main(["--json"], run=Systemctl()) == 0
    assert without_language(json.loads(capsys.readouterr().out)) == {
        "active": "local/nemotron",
        "state": "link",
        "profiles": GROUPED,
        "groups": {
            "": ["api", "local"],
            "a/b": ["a/b/deep"],
            "api": ["api/mistral", "api/openai"],
            "local": ["local/nemotron"],
        },
    }


@pytest.mark.parametrize("argv", [["use", "api/mistral"], ["api/mistral"]])
def test_use_links_a_profile_in_a_folder(grouped, capsys, argv):
    systemctl = Systemctl()
    assert profile_cli.main(argv, run=systemctl) == 0
    # The link points at the nested file, so TalkType names it api/mistral.
    assert os.readlink(link(grouped)) == "profiles/api/mistral.yaml"
    assert profiles.read(link(grouped), grouped / "profiles").name == "api/mistral"
    assert capsys.readouterr().out == "Profile: api/mistral. TalkType restarted.\n"
    assert systemctl.calls[-1] == ["systemctl", "--user", "try-restart", "talktype"]


def test_flat_and_grouped_profiles_switch_back_and_forth(grouped):
    assert profile_cli.main(["api/openai", "--no-restart"], run=Systemctl()) == 0
    assert profile_cli.active(grouped) == ("api/openai", "link")
    assert profile_cli.main(["a/b/deep", "--no-restart"], run=Systemctl()) == 0
    assert os.readlink(link(grouped)) == "profiles/a/b/deep.yaml"
    assert profile_cli.active(grouped) == ("a/b/deep", "link")
    assert profile_cli.main(["api", "--no-restart"], run=Systemctl()) == 0
    assert os.readlink(link(grouped)) == "profiles/api.yaml"
    assert profile_cli.active(grouped) == ("api", "link")


@pytest.mark.parametrize(
    "name",
    [
        "api/../local",
        "api/../../outside",
        "../outside",
        "api/./openai",
        "api//openai",
        "api/",
        "/api/openai",
        "api/.hidden",
        "api/-x",
        "api/esc\x1b[2J",
        "api\\openai",
    ],
)
def test_names_that_leave_profiles_or_hide_are_refused(grouped, name):
    # A valid profile where each escape would land, so only the name refuses.
    (grouped / "outside.yaml").write_text("{}\n")
    (grouped.parent / "outside.yaml").write_text("{}\n")
    (grouped / "profiles" / "api" / ".hidden.yaml").write_text("{}\n")
    (grouped / "profiles" / "api" / "-x.yaml").write_text("{}\n")
    os.symlink("profiles/local.yaml", link(grouped))
    with pytest.raises(profile_cli.SwitchError, match="not a profile name"):
        profile_cli.use(grouped, name)
    assert os.readlink(link(grouped)) == "profiles/local.yaml"


def test_an_absolute_path_is_refused_even_to_a_valid_profile(grouped, capsys):
    path = str(grouped / "profiles" / "api" / "openai.yaml")
    assert profile_cli.main(["use", path], run=Systemctl()) == 1
    assert "not a profile name" in capsys.readouterr().err
    assert not os.path.lexists(link(grouped))


def test_use_refuses_a_name_that_would_leave_profiles_whatever_its_parts(
    grouped, monkeypatch
):
    # The second guard: should a part ever pass that a join reads as a way
    # out (a drive on Windows), the lexical check still refuses it.
    monkeypatch.setattr(profile_cli, "selectable", lambda name: True)
    (grouped / "outside.yaml").write_text("{}\n")
    with pytest.raises(profile_cli.SwitchError, match="not a profile name"):
        profile_cli.use(grouped, "../outside")
    assert not os.path.lexists(link(grouped))


def test_hidden_and_dash_folders_are_not_listed(grouped):
    for folder in (".git", "-x", "esc\x1b"):
        (grouped / "profiles" / folder).mkdir()
        (grouped / "profiles" / folder / "p.yaml").write_text("{}\n")
    (grouped / "profiles" / "api" / ".hidden.yaml").write_text("{}\n")
    assert profile_cli.listing(grouped)["profiles"] == GROUPED


def test_only_the_whole_name_none_means_no_profile(grouped):
    (grouped / "profiles" / "api" / "none.yaml").write_text("{}\n")
    assert "api/none" in profile_cli.listing(grouped)["profiles"]
    assert profile_cli.main(["api/none", "--no-restart"], run=Systemctl()) == 0
    assert os.readlink(link(grouped)) == "profiles/api/none.yaml"


def test_a_linked_folder_elsewhere_is_listed_and_usable(grouped, tmp_path):
    # A link is the user's own choice, as a profile file linking elsewhere
    # is (#125); the name stays below profiles/, so it is no escape.
    shared = tmp_path / "dotfiles" / "cloud"
    shared.mkdir(parents=True)
    (shared / "openai-mini.yaml").write_text("transcription:\n  mode: api\n")
    os.symlink(shared, grouped / "profiles" / "cloud")
    assert "cloud/openai-mini" in profile_cli.listing(grouped)["profiles"]
    argv = ["cloud/openai-mini", "--no-restart"]
    assert profile_cli.main(argv, run=Systemctl()) == 0
    assert os.readlink(link(grouped)) == "profiles/cloud/openai-mini.yaml"
    assert profile_cli.active(grouped) == ("cloud/openai-mini", "link")
    profile = profiles.read(link(grouped), grouped / "profiles")
    assert profile.name == "cloud/openai-mini"


def test_a_folder_link_loop_ends(grouped):
    os.symlink("..", grouped / "profiles" / "api" / "up")
    os.symlink(".", grouped / "profiles" / "here")
    assert profile_cli.listing(grouped)["profiles"] == GROUPED


def test_a_dangling_nested_link_is_named_by_its_path(grouped):
    os.symlink("profiles/api/gone.yaml", link(grouped))
    assert profile_cli.active(grouped) == ("api/gone", "missing")


def test_a_missing_nested_profile_is_refused(grouped, capsys):
    assert profile_cli.main(["use", "api/gone"], run=Systemctl()) == 1
    assert "no profile 'api/gone'" in capsys.readouterr().err
    assert not os.path.lexists(link(grouped))


def test_yaml_is_matched_in_the_systems_case(grouped, monkeypatch):
    # Review on #131: on Windows (case-insensitive names) X.YAML is a
    # profile that `use X` reaches, so it is listed; elsewhere it is not.
    (grouped / "profiles" / "api" / "Upper.YAML").write_text("{}\n")
    assert "api/Upper" not in profile_cli.listing(grouped)["profiles"]
    monkeypatch.setattr(profile_cli.os.path, "normcase", str.lower)
    assert "api/Upper" in profile_cli.listing(grouped)["profiles"]


def test_a_tree_deeper_than_the_recursion_limit_still_lists(grouped):
    # Review on #131: the walk keeps its own stack, not Python's.
    folder = grouped / "profiles"
    for _ in range(80):
        folder = folder / "d"
    folder.mkdir(parents=True)
    (folder / "deep.yaml").write_text("{}\n")
    depth = len(inspect.stack())
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(depth + 40)
    try:
        names = profile_cli.listing(grouped)["profiles"]
    finally:
        sys.setrecursionlimit(limit)
    assert "d/" * 80 + "deep" in names


def test_dot_dot_after_a_linked_folder_marks_no_listed_profile(grouped, tmp_path):
    # Review on #131: work -> shared/, so profiles/work/../api.yaml is
    # shared/../api.yaml, not the listed profile api.
    shared = tmp_path / "elsewhere" / "shared"
    shared.mkdir(parents=True)
    (shared.parent / "api.yaml").write_text("{}\n")
    os.symlink(shared, grouped / "profiles" / "work")
    os.symlink("profiles/work/../api.yaml", link(grouped))
    name, state = profile_cli.active(grouped)
    # Shown as written, not collapsed to profiles/api.yaml (round 4).
    assert (name, state) == (str(grouped / "profiles/work/../api.yaml"), "link")
    assert "* api" not in profile_cli.show(grouped, as_json=False)


def test_links_to_folders_holding_profiles_are_not_walked(grouped, tmp_path):
    # Local review on #131: profiles/up -> .. would list config.yaml and
    # profile.yaml as up/config and up/profile; a link to home, all of it.
    (grouped / "config.yaml").write_text("{}\n")
    os.symlink("..", grouped / "profiles" / "up")
    os.symlink(tmp_path, grouped / "profiles" / "home")
    assert profile_cli.listing(grouped)["profiles"] == GROUPED


def test_a_dangling_folder_link_lists_nothing_and_use_says_so(grouped, capsys):
    os.symlink("gone", grouped / "profiles" / "lost")
    assert profile_cli.listing(grouped)["profiles"] == GROUPED
    assert profile_cli.main(["use", "lost/x"], run=Systemctl()) == 1
    assert "no profile 'lost/x'" in capsys.readouterr().err
