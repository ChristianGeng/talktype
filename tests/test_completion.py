"""Shell completion (#267): the candidates, the scripts, bash itself."""

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from talktype import cli, completion, profile_cli, usage

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def config(tmp_path):
    """A config directory with profiles, some in folders."""
    base = tmp_path / "config"
    for name in (
        "local",
        "api/openai-live",
        "api/soniox-live",
        "api/sub/deep",
        "work/office",
    ):
        path = base / "profiles" / f"{name}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("transcription:\n  mode: local\n")
    return base


def got(command, words, config):
    return completion.candidates(command, words, config).splitlines()


def profile(words, config):
    return got("talktype-profile", words, config)


def test_empty_word_offers_commands_and_top_level_names(config):
    out = profile([""], config)
    for expected in ("list", "use", "language", "none", "off", "local", "api/", "work/"):
        assert expected in out
    assert "api/openai-live" not in out


def test_partial_command(config):
    assert profile(["u"], config) == ["use"]
    assert profile(["lan"], config) == ["language"]
    assert profile(["lo"], config) == ["local"]


def test_use_offers_names_and_none(config):
    out = profile(["use", ""], config)
    assert "local" in out and "api/" in out and "none" in out
    assert "use" not in out and "language" not in out


def test_folder_prefix_lists_its_names(config):
    expected = ["api/openai-live", "api/soniox-live", "api/sub/"]
    assert profile(["use", "api/"], config) == expected
    assert profile(["api/"], config) == expected


def test_partial_name_in_a_folder(config):
    assert profile(["use", "api/s"], config) == ["api/soniox-live", "api/sub/"]
    assert profile(["use", "api/so"], config) == ["api/soniox-live"]


def test_nested_folder(config):
    assert profile(["api/sub/"], config) == ["api/sub/deep"]
    assert profile(["api/su"], config) == ["api/sub/"]


def test_language_codes(config):
    out = profile(["language", "d"], config)
    assert "de" in out and "auto" not in out
    everything = profile(["language", ""], config)
    assert {"auto", "none", "de", "en"} <= set(everything)


def test_nothing_after_a_name(config):
    assert profile(["use", "local", ""], config) == []
    assert profile(["language", "de", ""], config) == []


def test_flags(config):
    assert profile(["--"], config) == sorted(
        ["--json", "--no-restart", "--completion", "--install-completions"]
        + ["--help", "--pretty", "--compact"]
    )
    assert "--help" in profile(["--h"], config)
    assert "--complete" not in profile(["--c"], config)


def test_broken_profiles_dir_prints_nothing(tmp_path):
    (tmp_path / "profiles").write_text("not a directory")
    assert profile(["use", "api/"], tmp_path) == []
    assert profile(["use", "x"], tmp_path / "nowhere") == []


def test_errors_print_nothing(config, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("broken")

    monkeypatch.setattr(profile_cli, "available", boom)
    assert completion.candidates("talktype-profile", ["use", ""], config) == ""


def test_stray_output_is_not_a_candidate(config, monkeypatch, capsys):
    def noisy(directory):
        print("warning: something")
        return ["a"]

    monkeypatch.setattr(profile_cli, "available", noisy)
    assert completion.candidates("talktype-profile", ["use", ""], config) == (
        "none\noff\na\n"
    )
    assert capsys.readouterr().out == ""


def test_hidden_command_prints_and_exits_zero(config, monkeypatch, capsys):
    monkeypatch.setattr(profile_cli, "config_dir", lambda: config)
    assert profile_cli.main(["--complete", "--", "use", "api/s"]) == 0
    assert capsys.readouterr().out == "api/soniox-live\napi/sub/\n"
    assert profile_cli.main(["--complete", "--command", "talktype-profile", "--", "u"]) == 0
    assert capsys.readouterr().out == "use\n"


def test_hidden_command_is_not_in_help(capsys):
    with pytest.raises(SystemExit):
        profile_cli.main(["--help"])
    assert "--complete " not in capsys.readouterr().out


# --- the other commands: their parsers' options ----------------------------


def parser_options(parser):
    return {s for a in parser._actions for s in a.option_strings if s.startswith("--")}


@pytest.mark.parametrize(
    "command, parser",
    [
        ("talktype", lambda: cli.build_parser({})),
        ("talktype-usage", usage.parser),
        ("talktype-profile", profile_cli.parser),
    ],
)
def test_flag_completion_matches_the_parser(command, parser, config):
    offered = set(got(command, ["--"], config))
    assert offered == parser_options(parser())


def test_talktype_choices(config):
    assert got("talktype", ["--record-mode", ""], config) == ["auto", "hold", "toggle"]
    assert "paste" in got("talktype", ["--stream-output", ""], config)
    assert "nemotron" in got("talktype", ["--stream-engine", ""], config)
    assert got("talktype", ["--record-mode", "h"], config) == ["hold"]


def test_choices_after_equals_as_bash_splits_it(config):
    assert got("talktype", ["--record-mode", "=", "h"], config) == ["hold"]
    assert got("talktype", ["--record-mode", "="], config) == ["auto", "hold", "toggle"]
    assert got("talktype", ["--record-mode=h"], config) == ["--record-mode=hold"]


def test_profile_flag_completes_usable_paths(config):
    """--profile opens its argument as a file, so it gets file paths."""
    base = config / "profiles"
    for command in ("talktype", "talktype-usage"):
        out = got(command, ["--profile", ""], config)
        assert "none" in out
        assert str(base / "api/openai-live.yaml") in out
        assert all(Path(c).is_file() for c in out if c not in profile_cli.NONE)
        assert got(command, ["--profile", str(base / "api/s")], config) == [
            str(base / "api/soniox-live.yaml"),
            str(base / "api/sub/deep.yaml"),
        ]
        assert got(command, ["--profile", "no"], config) == ["none"]


def test_profile_flag_keeps_a_tilde(config, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: config.parent))
    out = got("talktype", ["--profile", "~/config/profiles/wo"], config)
    assert out == ["~/config/profiles/work/office.yaml"]


def test_use_still_offers_bare_names(config):
    assert profile(["use", "api/s"], config) == ["api/soniox-live", "api/sub/"]


def test_free_value_offers_nothing(config):
    assert got("talktype", ["--model", ""], config) == []
    assert got("talktype-usage", ["--days", ""], config) == []


def test_unknown_command(config):
    assert got("rm", [""], config) == []


# --- the scripts -----------------------------------------------------------


@pytest.mark.parametrize("command", completion.COMMANDS)
def test_script_syntax(command, tmp_path):
    path = tmp_path / command
    path.write_text(completion.script(command))
    assert subprocess.run(["bash", "-n", str(path)]).returncode == 0
    assert path.read_text().rstrip().endswith(f"complete -F {completion.function(command)} {command}")


@pytest.mark.parametrize("command", completion.COMMANDS)
def test_script_passes_shellcheck(command, tmp_path):
    checker = shutil.which("shellcheck")
    if checker is None:
        if os.environ.get("TALKTYPE_REQUIRE_E2E"):
            pytest.fail("shellcheck is not installed")
        pytest.skip("shellcheck is not installed")
    path = tmp_path / command
    path.write_text(completion.script(command))
    done = subprocess.run([checker, "--shell=bash", str(path)], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout


def test_script_holds_no_names():
    text = completion.scripts("bash")
    assert "soniox" not in text and "record-mode" not in text
    assert "--complete" in text


def test_unknown_script_requests():
    with pytest.raises(ValueError):
        completion.script("ls")
    with pytest.raises(ValueError):
        completion.script("talktype", "fish")


def test_install_writes_one_file_per_command(tmp_path):
    target = tmp_path / "a" / "b"
    written = completion.install(target)
    assert [p.name for p in written] == list(completion.COMMANDS)
    for path in written:
        assert path.read_text() == completion.script(path.name)
    assert sorted(p.name for p in target.iterdir()) == sorted(completion.COMMANDS)


def test_default_directory_follows_xdg():
    where = Path("bash-completion/completions")
    assert completion.default_directory({"XDG_DATA_HOME": "/x/share"}) == Path("/x/share") / where
    home_default = Path.home() / ".local/share" / where
    assert completion.default_directory({"XDG_DATA_HOME": "relative"}) == home_default
    assert completion.default_directory({}) == home_default


def test_install_option(tmp_path, capsys):
    assert profile_cli.main(["--install-completions", str(tmp_path)]) == 0
    assert (tmp_path / "talktype-profile").is_file()
    assert "Wrote" in capsys.readouterr().out


def test_install_option_without_directory_uses_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert profile_cli.main(["--install-completions"]) == 0
    assert (tmp_path / "bash-completion/completions/talktype-usage").is_file()


def test_completion_option_prints_the_scripts(capsys):
    assert profile_cli.main(["--completion", "bash"]) == 0
    out = capsys.readouterr().out
    for command in completion.COMMANDS:
        assert f"complete -F {completion.function(command)} {command}" in out


def test_requested():
    assert completion.requested(["--api", "x"]) is None
    assert completion.requested(["--completion", "bash"]).completion == "bash"
    found = completion.requested(["--install-completions", "/tmp/x"])
    assert found.install_completions == "/tmp/x"
    assert completion.requested(["--completion", "tcsh"]) is None


def test_abbreviated_options_are_found():
    """The parsers accept `--comp`; so must the check before them."""
    found = completion.requested(["--compl", "bash"], "talktype-profile")
    assert found.completion == "bash"
    found = completion.requested(["--inst", "/tmp/x"], "talktype")
    assert found.install_completions == "/tmp/x"
    assert completion.requested(["--inst=/tmp/y"], "talktype").install_completions == "/tmp/y"
    assert completion.requested(["--api", "x"], "talktype") is None


def test_abbreviation_runs_the_command(capsys):
    assert profile_cli.main(["--compl", "bash"]) == 0
    assert "complete -F" in capsys.readouterr().out


def test_install_does_not_follow_a_planted_link(tmp_path):
    """The temporary file's name can't be guessed: a link planted at the
    old, predictable one leaves its target alone."""
    victim = tmp_path / "victim"
    victim.write_text("mine")
    target = tmp_path / "dir"
    target.mkdir()
    for command in completion.COMMANDS:
        (target / f".{command}.{os.getpid()}").symlink_to(victim)
    completion.install(target)
    assert victim.read_text() == "mine"
    assert (target / "talktype").read_text() == completion.script("talktype")
    assert (target / "talktype").stat().st_mode & 0o777 == 0o644


def test_install_replaces_a_link_at_the_target(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("mine")
    (tmp_path / "talktype").symlink_to(victim)
    completion.install(tmp_path)
    assert victim.read_text() == "mine"
    assert not (tmp_path / "talktype").is_symlink()


@pytest.mark.parametrize(
    "line, words",
    [
        ("use ", ["use", ""]),
        ("use api/s", ["use", "api/s"]),
        ("  use   x", ["use", "x"]),
        (r"use Team\ Prof", ["use", "Team Prof"]),
        ("use 'Team Prof", ["use", "Team Prof"]),
        ('use "Team Prof', ["use", "Team Prof"]),
        (r'use "a\"b', ["use", 'a"b']),
        ("--prompt= --rec", ["--prompt=", "--rec"]),
        ("--prompt=", ["--prompt="]),
        ("", [""]),
        ("a '' ", ["a", "", ""]),
    ],
)
def test_split_line(line, words):
    assert completion.split_line(line) == words


def test_line_with_an_empty_assignment_before_a_flag(config):
    """`--prompt= --rec`: bash's word array can't tell this from
    `--prompt=--rec`; the line can."""
    out = completion.candidates_for_line("talktype", "talktype --prompt= --rec", config)
    assert "--record-mode" in out.splitlines()
    assert "--record-mode=hold" not in out.splitlines()


def test_line_after_equals_gives_the_value_alone(config):
    """Readline replaces only what follows the `=`."""
    out = completion.candidates_for_line("talktype", "talktype --record-mode=ho", config)
    assert out.splitlines() == ["hold"]


def test_line_names_with_a_space(tmp_path):
    base = tmp_path / "c"
    path = base / "profiles/Team Profiles/daily.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("a: 1\n")
    line = r"talktype-profile use Team\ Profiles/"
    out = completion.candidates_for_line("talktype-profile", line, base)
    assert out.splitlines() == ["Team Profiles/daily"]
    quoted = completion.candidates_for_line("talktype-profile", "talktype-profile use 'Tea", base)
    assert quoted.splitlines() == ["Team Profiles/"]


def test_hidden_line(config, monkeypatch, capsys):
    monkeypatch.setattr(profile_cli, "config_dir", lambda: config)
    argv = ["--complete", "--command", "talktype-profile", "--line", "talktype-profile use api/so"]
    assert profile_cli.main(argv) == 0
    assert capsys.readouterr().out == "api/soniox-live\n"


def test_script_is_portable_bash():
    """No bash 4 builtins (macOS ships bash 3.2), and no zsh promise."""
    text = completion.scripts("bash")
    assert "mapfile" not in text and "readarray" not in text
    assert "zsh" not in text and "bashcompinit" not in text


def test_the_talktype_parser_offers_them():
    args = cli.build_parser({}).parse_args(["--completion", "bash"])
    assert args.completion == "bash"


# --- bash itself -------------------------------------------------------------


@pytest.fixture
def shell(config, tmp_path):
    """Run bash with the scripts sourced and `talktype-profile` on PATH,
    reading the temporary config directory."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "talktype-profile"
    stub.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m talktype.profile_cli "$@"\n')
    stub.chmod(0o755)
    home = tmp_path / "home"
    (home / ".config").mkdir(parents=True)
    (home / ".config" / "talktype").symlink_to(config)
    scripts = tmp_path / "completions"
    completion.install(scripts)

    def complete(command, *words, line=None):
        text = line if line is not None else command + " " + " ".join(words)
        body = (
            f'source "{scripts / command}"\n'
            f"COMP_LINE={shlex.quote(text)}\n"
            "COMP_POINT=${#COMP_LINE}\n"
            f"{completion.function(command)}\n"
            'printf "%s\\n" "${COMPREPLY[@]}"\n'
        )
        done = subprocess.run(
            ["bash", "-c", body],
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "HOME": str(home),
                "PYTHONPATH": str(ROOT),
            },
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.splitlines()

    return complete


def test_bash_completes_profile_names(shell):
    assert shell("talktype-profile", "api/") == [
        "api/openai-live",
        "api/soniox-live",
        "api/sub/",
    ]
    assert shell("talktype-profile", "use", "api/s") == ["api/soniox-live", "api/sub/"]


def test_bash_completes_options_and_values(shell):
    assert "--record-mode" in shell("talktype", "--rec")
    assert shell("talktype", "--record-mode", "h") == ["hold"]
    assert shell("talktype-usage", "--profile", "no") == ["none"]


def test_bash_after_an_empty_assignment(shell):
    assert "--record-mode" in shell("talktype", line="talktype --prompt= --rec")
    assert shell("talktype", line="talktype --record-mode=ho") == ["hold"]


def test_bash_quotes_a_name_with_a_space(shell, config):
    path = config / "profiles/Team Profiles/daily.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("a: 1\n")
    assert shell("talktype-profile", "use", "Tea") == [r"Team\ Profiles/"]
    assert shell("talktype-profile", line=r"talktype-profile use Team\ Profiles/") == [
        r"Team\ Profiles/daily"
    ]


def test_bash_without_the_program_completes_nothing(tmp_path):
    scripts = tmp_path / "completions"
    completion.install(scripts)
    body = (
        f'source "{scripts / "talktype-profile"}"\n'
        "COMP_LINE='talktype-profile u'\nCOMP_POINT=${#COMP_LINE}\n"
        f"{completion.function('talktype-profile')}\n"
        'echo "n=${#COMPREPLY[@]}"\n'
    )
    done = subprocess.run(
        [shutil.which("bash"), "-c", body],
        env={"PATH": "/nonexistent", "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert done.stdout.strip() == "n=0" and done.returncode == 0
