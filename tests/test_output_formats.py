"""`--json` is indented on a terminal, `--yaml` is the same data (#268)."""

import json

import pytest
import yaml

from talktype import profile_cli, usage
from talktype import language as languages

from tests.test_profile_cli import Systemctl, home  # noqa: F401
from tests.test_usage import TODAY, rec


@pytest.fixture(autouse=True)
def every_extra_installed(monkeypatch):
    monkeypatch.setattr(languages, "installed", lambda extra: True)


def terminal(monkeypatch, is_tty):
    monkeypatch.setattr(usage, "stdout_is_terminal", lambda: is_tty)


def profile_out(capsys, *argv):
    assert profile_cli.main(list(argv), run=Systemctl()) == 0
    return capsys.readouterr().out


def test_piped_json_is_one_compact_line(home, capsys, monkeypatch):
    terminal(monkeypatch, False)
    out = profile_out(capsys, "--json")
    assert out.count("\n") == 1
    data = json.loads(out)
    assert out == json.dumps(data) + "\n"  # byte for byte what it was


def test_terminal_json_is_indented_with_the_same_data(home, capsys, monkeypatch):
    terminal(monkeypatch, False)
    compact = json.loads(profile_out(capsys, "--json"))
    terminal(monkeypatch, True)
    out = profile_out(capsys, "--json")
    assert out.count("\n") > 5
    assert '\n  "active"' in out
    assert json.loads(out) == compact
    assert list(json.loads(out)) == list(compact)  # key order


def test_pretty_and_compact_force_either(home, capsys, monkeypatch):
    terminal(monkeypatch, False)
    assert profile_out(capsys, "--json", "--pretty").count("\n") > 5
    terminal(monkeypatch, True)
    assert profile_out(capsys, "--json", "--compact").count("\n") == 1


def test_json_is_not_ascii_escaped_when_indented(home, capsys, monkeypatch):
    terminal(monkeypatch, True)
    assert usage.formatter  # one formatter for both commands
    p = profile_cli.parser()
    dump = usage.formatter(p, p.parse_args(["--json"]))
    assert "é" in dump({"x": "é"})
    terminal(monkeypatch, False)
    dump = usage.formatter(p, p.parse_args(["--json"]))
    assert "\\u00e9" in dump({"x": "é"})  # piped: as before


def test_yaml_matches_json_for_the_listing(home, capsys, monkeypatch):
    terminal(monkeypatch, False)
    as_json = json.loads(profile_out(capsys, "--json"))
    out = profile_out(capsys, "--yaml")
    assert not out.startswith("{")
    assert yaml.safe_load(out) == as_json
    assert list(yaml.safe_load(out)) == list(as_json)


def test_yaml_is_the_same_on_a_terminal_and_piped(home, capsys, monkeypatch):
    terminal(monkeypatch, True)
    a = profile_out(capsys, "--yaml")
    terminal(monkeypatch, False)
    assert profile_out(capsys, "--yaml") == a


def test_yaml_matches_json_for_language(home, capsys, monkeypatch):
    terminal(monkeypatch, False)
    as_json = json.loads(profile_out(capsys, "language", "--json"))
    out = profile_out(capsys, "language", "--yaml")
    assert yaml.safe_load(out) == as_json


def test_yaml_after_a_switch_has_the_restart_note(home, capsys, monkeypatch):
    terminal(monkeypatch, False)
    code = profile_cli.main(["language", "de", "--yaml"], run=Systemctl())
    assert code == 0
    data = yaml.safe_load(capsys.readouterr().out)
    assert data["language"] == "de"
    assert "restart" in data


def test_json_after_a_switch_on_a_terminal_is_indented(home, capsys, monkeypatch):
    terminal(monkeypatch, True)
    profile_cli.main(["language", "de", "--json"], run=Systemctl())
    out = capsys.readouterr().out
    assert out.count("\n") > 3
    assert json.loads(out)["language"] == "de"


def test_json_and_yaml_together_are_a_usage_error(home, capsys):
    for main in (profile_cli.main, usage.main):
        with pytest.raises(SystemExit) as e:
            main(["--json", "--yaml"])
        assert e.value.code == 2
        assert "not allowed with" in capsys.readouterr().err


def test_pretty_and_compact_together_are_a_usage_error(home, capsys):
    with pytest.raises(SystemExit) as e:
        profile_cli.main(["--json", "--pretty", "--compact"])
    assert e.value.code == 2


def test_pretty_without_json_is_a_usage_error(home, capsys):
    for flags in (["--pretty"], ["--yaml", "--compact"]):
        with pytest.raises(SystemExit) as e:
            profile_cli.main(flags)
        assert e.value.code == 2
        assert "--json" in capsys.readouterr().err


def test_usage_piped_json_is_compact_and_terminal_json_indented(
    home, capsys, monkeypatch
):
    usage.append(rec())
    terminal(monkeypatch, False)
    usage.main(["--json", "--no-balance"], today=TODAY)
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    compact = json.loads(out)
    assert out == json.dumps(compact) + "\n"
    terminal(monkeypatch, True)
    usage.main(["--json", "--no-balance"], today=TODAY)
    out = capsys.readouterr().out
    assert out.count("\n") > 5
    assert json.loads(out) == compact


def test_usage_yaml_matches_json(home, capsys, monkeypatch):
    usage.append(rec())
    terminal(monkeypatch, False)
    usage.main(["--json", "--no-balance"], today=TODAY)
    as_json = json.loads(capsys.readouterr().out)
    usage.main(["--yaml", "--no-balance"], today=TODAY)
    assert yaml.safe_load(capsys.readouterr().out) == as_json
