"""Usage records, the summary and the balances (#138), without the app.

The records go to the file conftest points usage.usage_file at; the
command reads a config from a temporary HOME. No network: the balance
queries are fakes.
"""

import datetime as dt
import json
import os
import stat
import sys

import pytest

from talktype import balance, capabilities, usage
from talktype.balance import BalanceError, Credit
from talktype.capabilities import ENTRIES

WHEN = dt.datetime(2026, 12, 9, 10, 11, 12, tzinfo=dt.timezone(dt.timedelta(hours=1)))
TODAY = dt.date(2026, 12, 9)
SECRET = "billing-secret-0123456789"


def rec(
    provider="deepgram",
    seconds=60.0,
    usd=0.0058,
    time="2026-12-09T10:00:00+01:00",
    price="2026-12",
    **extra,
):
    return {
        "time": time,
        "kind": "stream",
        "engine": f"{provider}-realtime",
        "provider": provider,
        "model": "nova-3",
        "language": None,
        "seconds": seconds,
        "usd_per_min": usd,
        "price": price,
        **extra,
    }


def local_rec(engine, seconds=60.0, time="2026-12-09T10:00:00+01:00", **extra):
    return {
        "time": time,
        "kind": "stream",
        "engine": engine,
        "provider": "local",
        "model": None,
        "language": None,
        "seconds": seconds,
        "usd_per_min": 0.0,
        "price": "local",
        **extra,
    }


# === Records ===


def test_a_record_holds_what_was_sent_and_its_price_but_no_key_or_text():
    line = usage.record(
        "stream", ENTRIES["deepgram-realtime"], 30.123, "nova-3", None, {}, WHEN
    )
    assert line == {
        "time": "2026-12-09T10:11:12+01:00",
        "kind": "stream",
        "engine": "deepgram-realtime",
        "provider": "deepgram",
        "model": "nova-3",
        "language": None,
        "seconds": 30.12,
        "usd_per_min": 0.0058,  # multi: no language set
        "price": capabilities.PRICE_DATE,
        "profile": "none",
    }


def test_a_record_names_the_profile_and_none_without_one():
    named = usage.record(
        "stream", ENTRIES["nemotron"], 5, None, None, {}, WHEN, profile="local/nemotron"
    )
    assert named["profile"] == "local/nemotron"
    plain = usage.record("stream", ENTRIES["nemotron"], 5, None, None, {}, WHEN)
    assert plain["profile"] == "none"


@pytest.mark.parametrize(
    "name", ["/etc/passwd", "../x", "a/../b", "", "a\nb", 5, None]
)
def test_a_profile_that_is_no_name_below_the_profiles_directory_is_none(name):
    line = usage.record(
        "stream", ENTRIES["nemotron"], 5, None, None, {}, WHEN, profile=name
    )
    assert line["profile"] == "none"


def test_local_engines_are_counted_one_line_each_by_day_and_month():
    records = [
        local_rec("nemotron", 120),
        local_rec("nemotron", 60),
        local_rec("parakeet", 30),
        local_rec("whisper", 6, kind="retry"),
        rec(),
    ]
    data = usage.summary(records, TODAY)
    day = data["days"]["2026-12-09"]
    assert set(day) == {"local nemotron", "local parakeet", "local whisper", "deepgram"}
    assert day["local nemotron"]["minutes"] == pytest.approx(3.0)
    assert data["months"]["2026-12"]["local whisper"]["minutes"] == pytest.approx(0.1)
    text = usage.render(data, None)
    assert "local nemotron" in text and "3.0 min  free" in text
    assert "local parakeet" in text and "local whisper" in text


def test_a_local_record_without_an_engine_stays_local():
    old = local_rec("nemotron")
    del old["engine"]
    assert set(usage.summary([old], TODAY)["days"]["2026-12-09"]) == {"local"}


def test_the_default_summary_is_by_provider():
    assert usage.summary([rec()], TODAY)["by"] == "provider"


def test_a_profile_named_unknown_is_not_the_old_records():
    records = [
        rec("deepgram", seconds=60, usd=0.0058),  # before profiles were recorded
        rec("deepgram", seconds=300, usd=0.0058, profile="unknown"),
    ]
    day = usage.summary(records, TODAY, by="profile")["days"]["2026-12-09"]
    assert day["unknown"]["minutes"] == pytest.approx(5.0)
    assert day[usage.UNKNOWN_PROFILE]["minutes"] == pytest.approx(1.0)


@pytest.mark.parametrize("name", ["work/meeting ", " lead", "x" * 150, "a b"])
def test_a_selectable_profile_name_is_kept_whole(name):
    assert usage.profile_name(name) == name


@pytest.mark.parametrize("name", ["", None, "/etc/x", "a/../b", "a\nb", "a\x07"])
def test_a_name_no_profile_has_is_none(name):
    assert usage.profile_name(name) == usage.NO_PROFILE


def test_by_profile_adds_a_profiles_engines_up_and_old_records_are_unknown():
    records = [
        local_rec("nemotron", 120, profile="mixed/nemotron-openai"),
        rec("openai", seconds=60, usd=0.003, profile="mixed/nemotron-openai"),
        local_rec("nemotron", 60, profile="local/nemotron"),
        rec("deepgram", seconds=60, usd=0.0058, profile="none"),
        rec("deepgram", seconds=60, usd=0.0058),  # before profiles were recorded
        rec("deepgram", seconds=60, usd=0.0058, profile=7),  # not a name
    ]
    data = usage.summary(records, TODAY, by="profile")
    day = data["days"]["2026-12-09"]
    mixed = day["mixed/nemotron-openai"]
    assert mixed["minutes"] == pytest.approx(3.0)
    assert mixed["usd"] == pytest.approx(0.003)
    assert day["local/nemotron"]["usd"] == 0
    assert day["none"]["minutes"] == pytest.approx(1.0)
    assert day[usage.UNKNOWN_PROFILE]["minutes"] == pytest.approx(2.0)
    month = data["months"]["2026-12"]["mixed/nemotron-openai"]
    assert month["minutes"] == pytest.approx(3.0)
    assert data["by"] == "profile"
    text = usage.render(data, None)
    assert "By profile" in text and "mixed/nemotron-openai" in text
    assert "$0.00" in text and "local/nemotron" in text and "free" in text


def test_the_price_follows_the_language_and_the_model():
    entry = ENTRIES["deepgram-realtime"]
    assert (
        usage.record("stream", entry, 1, "nova-3", "de", {}, WHEN)["usd_per_min"]
        == 0.0048
    )
    openai = ENTRIES["openai-api"]
    assert (
        usage.record("final", openai, 1, "gpt-4o-mini-transcribe", None, {}, WHEN)[
            "usd_per_min"
        ]
        == 0.003
    )


def test_the_config_price_wins_and_says_so():
    line = usage.record(
        "final", ENTRIES["openai-api"], 1, "whisper-1", None, {"openai-api": 0.01}, WHEN
    )
    assert (line["usd_per_min"], line["price"]) == (0.01, "config")


def test_a_model_without_a_price_is_unpriced():
    line = usage.record("final", ENTRIES["mistral-api"], 1, "whisper-1", None, {}, WHEN)
    assert line["usd_per_min"] is None


def test_local_engines_are_free_and_carry_no_model():
    for name in ("whisper", "parakeet", "nemotron"):
        line = usage.record("stream", ENTRIES[name], 5, "ignored", None, {}, WHEN)
        assert (
            line["provider"],
            line["model"],
            line["usd_per_min"],
            line["price"],
        ) == (
            "local",
            None,
            0.0,
            "local",
        )
    here = capabilities.for_api("http://localhost:8002/transcribe")
    assert usage.record("final", here, 5, None, None, {}, WHEN)["provider"] == "local"


def test_providers_group_streaming_and_the_api():
    assert (
        usage.provider(ENTRIES["deepgram-realtime"])
        == usage.provider(ENTRIES["deepgram-api"])
        == "deepgram"
    )
    assert usage.provider(ENTRIES["openai-realtime"]) == "openai"
    assert usage.provider(ENTRIES["mistral-api"]) == "mistral"


def test_an_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        usage.record("other", ENTRIES["whisper"], 1, None, None, {}, WHEN)


def test_append_makes_a_private_file_in_a_private_directory(tmp_path):
    path = tmp_path / "cache" / "talktype" / "usage.jsonl"
    usage.append(rec(), path)
    usage.append(rec(seconds=1), path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert [json.loads(line)["seconds"] for line in path.read_text().splitlines()] == [
        60.0,
        1,
    ]


def test_append_tightens_an_existing_file_and_directory(tmp_path):
    directory = tmp_path / "talktype"
    directory.mkdir(mode=0o755)
    path = directory / "usage.jsonl"
    path.write_text("")
    path.chmod(0o644)
    usage.append(rec(), path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_a_half_written_line_costs_only_itself(tmp_path):
    path = tmp_path / "usage.jsonl"
    path.write_text(json.dumps(rec(seconds=6)) + "\n" + '{"time": "2026-12-09T1')
    usage.append(rec(seconds=12), path)
    assert [r["seconds"] for r in usage.read(path)] == [6, 12]


@pytest.mark.parametrize(
    "line",
    [
        "not json",
        "[]",
        json.dumps({**rec(), "time": "yesterday"}),
        json.dumps({**rec(), "seconds": -1}),
        json.dumps({**rec(), "seconds": True}),
        json.dumps({**rec(), "usd_per_min": "cheap"}),
        json.dumps({**rec(), "provider": ""}),
    ],
)
def test_broken_records_are_skipped(tmp_path, line):
    path = tmp_path / "usage.jsonl"
    path.write_text(line + "\n" + json.dumps(rec()) + "\n")
    assert len(usage.read(path)) == 1


def test_no_file_is_no_records(tmp_path):
    assert usage.read(tmp_path / "none.jsonl") == []


def test_the_real_file_is_in_the_cache_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert usage.home_file() == tmp_path / ".cache" / "talktype" / "usage.jsonl"


def test_tests_never_write_the_real_file(usage_file_of_the_test):
    assert usage.usage_file() == usage_file_of_the_test
    assert usage.usage_file() != usage.home_file()


# === Summary ===


def test_the_summary_adds_minutes_and_cost_per_provider_by_day_and_month():
    records = [
        rec(seconds=120, usd=0.005),
        rec(seconds=60, usd=0.005, time="2026-12-08T23:59:00+01:00"),
        rec(provider="local", seconds=300, usd=0.0, price="local"),
        rec(seconds=600, usd=0.005, time="2026-11-30T12:00:00+01:00"),
        rec(provider="mistral", seconds=90, usd=None),
    ]
    data = usage.summary(records, TODAY, days=7)
    assert data["since"] == "2026-11-30"
    assert list(data["days"]) == ["2026-12-09", "2026-12-08"]
    assert data["days"]["2026-12-09"]["deepgram"] == pytest.approx(
        {"minutes": 2.0, "usd": 0.01, "unpriced_minutes": 0.0}
    )
    assert data["days"]["2026-12-09"]["mistral"]["unpriced_minutes"] == 1.5
    assert list(data["months"]) == ["2026-12", "2026-11"]
    assert data["months"]["2026-12"]["deepgram"]["minutes"] == 3.0
    assert data["total"]["deepgram"]["usd"] == pytest.approx(0.065)
    assert data["price_dates"] == ["2026-12"]
    assert data["overrides"] is False


def test_days_before_the_window_are_only_in_the_months():
    data = usage.summary([rec(time="2026-12-02T10:00:00+01:00")], TODAY, days=7)
    assert data["days"] == {}
    assert data["months"]["2026-12"]["deepgram"]["minutes"] == 1.0
    data = usage.summary([rec(time="2026-12-03T10:00:00+01:00")], TODAY, days=7)
    assert list(data["days"]) == ["2026-12-03"]


def test_the_text_says_estimated_the_price_date_and_what_is_not_counted():
    records = [
        rec(seconds=120, usd=0.005),
        rec(provider="local", seconds=60, usd=0.0, price="local"),
    ]
    text = usage.render(usage.summary(records, TODAY), [("Deepgram", "$172.54")])
    lines = text.splitlines()
    assert lines[0] == "TalkType usage, estimated at list prices of 2026-12"
    assert "dictations before usage tracking are not counted" in lines[1]
    assert "Counted since 2026-12-09" in lines[1]
    assert any(
        "2026-12-09" in line
        and "deepgram" in line
        and "2.0 min" in line
        and "$0.01" in line
        for line in lines
    )
    assert any("local" in line and "free" in line for line in lines)
    assert lines[-2:] == ["Balances", "  Deepgram     $172.54"]


def test_the_text_names_config_prices_and_unpriced_minutes():
    records = [
        rec(usd=0.01, price="config"),
        rec(provider="mistral", seconds=30, usd=None),
    ]
    text = usage.render(usage.summary(records, TODAY), None)
    assert text.splitlines()[0].endswith(
        "at list prices of 2026-12 and your cost_per_min"
    )
    assert "$0.00 + 0.5 min at an unknown price" in text
    assert "Balances" not in text


def test_no_records_yet():
    text = usage.render(usage.summary([], TODAY), [])
    assert "No dictations counted yet" in text
    assert "none: no provider used here tells its balance" in text


# === Settings ===


def test_settings_take_the_usage_section():
    config = {
        "usage": {
            "deepgram_billing_key_command": "gopass show -o x",
            "elevenlabs_key_env": "XI",
            "deepgram_project": "p",
            "low_balance": {"deepgram": 20, "elevenlabs": 1000},
        }
    }
    assert usage.settings(config) == {
        "deepgram_billing_key_command": "gopass show -o x",
        "elevenlabs_key_env": "XI",
        "deepgram_project": "p",
        "low_balance": {"deepgram": 20.0, "elevenlabs": 1000.0},
    }
    assert usage.settings({}) == {} == usage.settings({"usage": None})


@pytest.mark.parametrize(
    "section, message",
    [
        ("yes", "must be a mapping"),
        ({"deepgram_billing_key": "x"}, "unknown key"),
        ({"deepgram_billing_key_command": 3}, "must be text"),
        ({"elevenlabs_key_env": " "}, "must be text"),
        ({"low_balance": 20}, "mapping of provider"),
        ({"low_balance": {"openai": 5}}, "no balance query for 'openai'"),
        ({"low_balance": {"deepgram": -1}}, "finite number >= 0"),
        ({"low_balance": {"deepgram": True}}, "finite number >= 0"),
        ({"low_balance": {"deepgram": float("inf")}}, "finite number >= 0"),
    ],
)
def test_bad_settings_are_config_errors(section, message):
    with pytest.raises(ValueError, match=message):
        usage.settings({"usage": section})


# === Balances ===


def fake_queries(amount=172.54, error=None):
    asked = []

    def deepgram(key, timeout, project=None):
        asked.append(("deepgram", key, timeout, project))
        if error:
            raise BalanceError(f"{error} {key}")
        return Credit(amount, "USD")

    def elevenlabs(key, timeout):
        asked.append(("elevenlabs", key, timeout, None))
        return Credit(500, "credits", "of 10,000")

    def soniox(key, timeout):
        asked.append(("soniox", key, timeout, None))
        if error:
            raise BalanceError(f"{error} {key}")
        return Credit(42.5, "USD")

    return {"deepgram": deepgram, "elevenlabs": elevenlabs, "soniox": soniox}, asked


@pytest.fixture
def billing_key(monkeypatch):
    monkeypatch.setenv("TT_BILLING", SECRET)
    return {"deepgram_billing_key_env": "TT_BILLING"}


def test_the_billing_key_reads_the_deepgram_balance(billing_key):
    queries, asked = fake_queries()
    shown = usage.balances({**billing_key, "deepgram_project": "p"}, [], queries)
    assert shown == [("Deepgram", "$172.54")]
    assert asked == [("deepgram", SECRET, balance.TIMEOUT_S, "p")]


def test_the_billing_key_comes_from_its_command(tmp_path):
    script = tmp_path / "key.sh"
    script.write_text(f"#!/bin/sh\necho {SECRET}\n")
    script.chmod(0o700)
    queries, asked = fake_queries()
    usage.balances({"deepgram_billing_key_command": str(script)}, [], queries)
    assert asked[0][1] == SECRET


def test_a_failed_query_is_shown_without_the_key(billing_key):
    queries, _ = fake_queries(error="refused for")
    ((_, shown),) = usage.balances(billing_key, [], queries)
    assert shown.startswith("not read: refused for")
    assert SECRET not in shown


def test_a_short_key_does_not_garble_the_message(monkeypatch):
    # Local Devin review on #143: "a" replaced in every word.
    monkeypatch.setenv("TT_SHORT", "a")
    queries, _ = fake_queries(error="request failed")
    ((_, shown),) = usage.balances(
        {"deepgram_billing_key_env": "TT_SHORT"}, [], queries
    )
    assert shown.startswith("not read: request failed")


def test_a_bug_in_a_query_is_one_line(billing_key):
    def broken(key, timeout, project=None):
        raise KeyError("projects")

    assert usage.balances(billing_key, [], {"deepgram": broken}) == [
        ("Deepgram", "not read: KeyError")
    ]


def test_a_failing_key_command_is_shown(tmp_path):
    queries, asked = fake_queries()
    shown = usage.balances(
        {"deepgram_billing_key_command": str(tmp_path / "missing")}, [], queries
    )
    assert shown[0][1].startswith("not read: key: ")
    assert asked == []


def test_a_key_command_failing_with_the_key_on_stderr_does_not_show_it(tmp_path):
    # Claude's cloud review on #143: ApiKey drops only stderr lines that hold
    # the first stdout line; a quoted key on stderr would pass that filter.
    script = tmp_path / "key.sh"
    script.write_text(f"#!/bin/sh\necho 'bad key \"{SECRET}\"' >&2\nexit 2\n")
    script.chmod(0o700)
    queries, asked = fake_queries()
    ((label, shown),) = usage.balances(
        {"deepgram_billing_key_command": str(script)}, [], queries
    )
    assert shown == "not read: key: api_key_command failed (exit 2)"
    assert SECRET not in shown and asked == []


def test_without_keys_used_providers_say_how_or_console_only():
    queries, asked = fake_queries()
    shown = dict(
        usage.balances({}, ["deepgram", "openai", "mistral", "local"], queries)
    )
    assert shown == {
        "Deepgram": "set usage.deepgram_billing_key_command to see it",
        "OpenAI": f"console only: {balance.CONSOLE_ONLY['openai']}",
        "Mistral": f"console only: {balance.CONSOLE_ONLY['mistral']}",
    }
    assert asked == []
    assert usage.balances({}, ["local"], queries) == []


def test_elevenlabs_is_read_with_its_key(monkeypatch):
    monkeypatch.setenv("XI", SECRET)
    queries, _ = fake_queries()
    assert usage.balances({"elevenlabs_key_env": "XI"}, [], queries) == [
        ("ElevenLabs", "500 credits (of 10,000)")
    ]


def test_low_balance_warns_below_the_threshold_only(billing_key):
    queries, asked = fake_queries(amount=12.5)
    low = {**billing_key, "low_balance": {"deepgram": 20}}
    assert usage.low_balances(low, queries) == [
        "Deepgram balance is low: $12.50, below usage.low_balance.deepgram ($20.00)"
    ]
    assert asked[0][2] == usage.START_TIMEOUT_S  # a short wait at start
    queries, _ = fake_queries(amount=20)
    assert usage.low_balances(low, queries) == []
    assert usage.low_balances(billing_key, queries) == []  # off by default


def test_low_balance_says_when_the_balance_cannot_be_read(billing_key):
    queries, _ = fake_queries(error="HTTP 500 for")
    (warning,) = usage.low_balances(
        {**billing_key, "low_balance": {"deepgram": 20}}, queries
    )
    assert warning.startswith("Deepgram balance not read: HTTP 500")
    assert SECRET not in warning


def test_the_start_check_runs_in_a_thread_and_only_when_configured(
    monkeypatch, billing_key
):
    assert usage.warn_at_start(billing_key, print) is None
    reported = []
    monkeypatch.setattr(usage, "low_balances", lambda checked: ["low"])
    thread = usage.warn_at_start({"low_balance": {"deepgram": 1}}, reported.append)
    thread.join(5)
    assert thread.daemon and reported == ["low"]


def test_a_bug_in_the_start_check_is_one_line(monkeypatch):
    def broken(checked):
        raise KeyError("x")

    monkeypatch.setattr(usage, "low_balances", broken)
    reported = []
    usage.warn_at_start({"low_balance": {"deepgram": 1}}, reported.append).join(5)
    assert reported == ["balance check failed: KeyError"]


# === The command ===


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    directory = tmp_path / ".config" / "talktype"
    directory.mkdir(parents=True)
    return directory


def write_config(directory, text):
    (directory / "config.yaml").write_text(text)


def test_the_command_prints_the_summary_and_the_balance(
    home, usage_file_of_the_test, capsys, monkeypatch
):
    monkeypatch.setenv("TT_BILLING", SECRET)
    write_config(home, "usage:\n  deepgram_billing_key_env: TT_BILLING\n")
    usage.append(rec(seconds=120, usd=0.005))
    queries, _ = fake_queries()
    assert usage.main([], today=TODAY, queries=queries) == 0
    out = capsys.readouterr().out
    assert "estimated at list prices of 2026-12" in out
    assert "deepgram" in out and "$0.01" in out
    assert "Deepgram     $172.54" in out
    assert SECRET not in out


def test_the_command_reads_the_profile_too(home, capsys, monkeypatch):
    monkeypatch.delenv("TALKTYPE_PROFILE")
    monkeypatch.setenv("TT_BILLING", SECRET)
    (home / "profiles").mkdir()
    (home / "profiles" / "dg.yaml").write_text(
        "usage:\n  deepgram_billing_key_env: TT_BILLING\n"
    )
    (home / "profile.yaml").symlink_to("profiles/dg.yaml")
    queries, asked = fake_queries()
    usage.main([], today=TODAY, queries=queries)
    assert asked and "$172.54" in capsys.readouterr().out


def test_the_command_lists_console_only_for_the_configured_api(home, capsys):
    write_config(
        home,
        "transcription:\n  mode: api\n  api_url: https://api.openai.com/v1/audio/transcriptions\n",
    )
    usage.main([], today=TODAY, queries={})
    assert "OpenAI       console only" in capsys.readouterr().out


def test_no_balance_asks_nobody(home, capsys, monkeypatch):
    monkeypatch.setenv("TT_BILLING", SECRET)
    write_config(home, "usage:\n  deepgram_billing_key_env: TT_BILLING\n")
    queries, asked = fake_queries()
    usage.main(["--no-balance"], today=TODAY, queries=queries)
    assert asked == [] and "Balances" not in capsys.readouterr().out


def test_json_output(home, capsys):
    usage.append(rec())
    usage.main(["--json", "--no-balance"], today=TODAY)
    data = json.loads(capsys.readouterr().out)
    assert data["months"]["2026-12"]["deepgram"]["minutes"] == 1.0
    assert data["balances"] is None


def test_json_splits_local_by_engine(home, usage_file_of_the_test, capsys):
    usage.append(local_rec("nemotron", 60))
    usage.append(local_rec("parakeet", 60))
    usage.main(["--json", "--no-balance"], today=TODAY)
    data = json.loads(capsys.readouterr().out)
    assert set(data["months"]["2026-12"]) == {"local nemotron", "local parakeet"}


def test_local_lines_are_not_named_unused_or_asked_a_balance(
    home, usage_file_of_the_test, capsys
):
    usage.append(local_rec("nemotron", 60))
    queries, asked = fake_queries()
    usage.main(["--json"], today=TODAY, queries=queries)
    data = json.loads(capsys.readouterr().out)
    assert asked == [] and data["unused"] == {}


def test_the_command_by_profile(home, usage_file_of_the_test, capsys):
    usage.append(local_rec("nemotron", 60, profile="local/nemotron"))
    usage.append(rec(profile="api/soniox-live"))
    assert usage.main(["--by-profile", "--no-balance"], today=TODAY) == 0
    out = capsys.readouterr().out
    assert "local/nemotron" in out and "api/soniox-live" in out
    assert "By profile" in out
    usage.main(["--by-profile", "--json", "--no-balance"], today=TODAY)
    data = json.loads(capsys.readouterr().out)
    assert data["by"] == "profile"
    assert set(data["months"]["2026-12"]) == {"local/nemotron", "api/soniox-live"}


def test_by_profile_keeps_the_balances(home, usage_file_of_the_test, capsys, monkeypatch):
    monkeypatch.setenv("TT_BILLING", SECRET)
    write_config(home, "usage:\n  deepgram_billing_key_env: TT_BILLING\n")
    usage.append(rec(profile="p"))
    queries, _ = fake_queries()
    usage.main(["--by-profile"], today=TODAY, queries=queries)
    out = capsys.readouterr().out
    assert "Deepgram     $172.54" in out and SECRET not in out


# === Providers the profiles use, unused in the period ===

MISTRAL = (
    "transcription:\n  mode: api\n"
    "  api_url: https://api.mistral.ai/v1/audio/transcriptions\n"
)
OPENAI = (
    "transcription:\n  mode: api\n"
    "  api_url: https://api.openai.com/v1/audio/transcriptions\n"
)


def write_profile(home, name, text):
    path = home / "profiles" / (name + ".yaml")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_unused_providers_are_named_with_their_sorted_profiles(
    home, usage_file_of_the_test, capsys
):
    write_profile(home, "api/mistral-live", MISTRAL)
    write_profile(home, "api/mistral-after-stop", MISTRAL)
    usage.main(["--no-balance"], today=TODAY)
    out = capsys.readouterr().out
    assert out.rstrip().endswith(
        "Not used in this period: mistral (api/mistral-after-stop, api/mistral-live)"
    )


def test_used_providers_are_not_named(home, usage_file_of_the_test, capsys):
    write_profile(home, "mistral", MISTRAL)
    write_profile(home, "openai", OPENAI)
    usage.append(rec(provider="mistral"))
    usage.main(["--no-balance"], today=TODAY)
    out = capsys.readouterr().out
    assert "Not used in this period: openai (openai)" in out
    assert out.rstrip().endswith("Not used in this period: openai (openai)")


def test_a_provider_with_a_balance_line_is_not_named(home, capsys):
    write_config(home, OPENAI)
    write_profile(home, "openai", OPENAI)
    usage.main([], today=TODAY, queries={})
    out = capsys.readouterr().out
    assert "OpenAI       console only" in out
    assert "Not used" not in out


def test_an_unparsable_profile_is_skipped(home, capsys):
    write_profile(home, "broken", "a: [unclosed\n")
    write_profile(home, "unknown", "transcription:\n  stream_engine: nonesuch\n")
    write_profile(home, "mistral", MISTRAL)
    assert usage.main(["--no-balance"], today=TODAY) == 0
    out = capsys.readouterr().out
    assert "Not used in this period: mistral (mistral)" in out
    assert "broken" not in out


def test_usage_before_the_listed_days_counts_as_unused(home, usage_file_of_the_test, capsys):
    write_profile(home, "mistral", MISTRAL)
    usage.append(rec(provider="mistral", time="2026-11-01T10:00:00+01:00"))
    usage.main(["--no-balance", "--days", "1"], today=TODAY)
    assert "Not used in this period: mistral (mistral)" in capsys.readouterr().out


def test_local_engines_are_never_named(home, capsys):
    # Free and always at hand: a local profile is no provider to remind of.
    write_profile(home, "local/nemotron", "transcription:\n  mode: local\n")
    usage.main(["--no-balance"], today=TODAY)
    assert "Not used" not in capsys.readouterr().out


def test_no_profiles_directory_is_no_line(home, capsys):
    usage.main(["--no-balance"], today=TODAY)
    assert "Not used" not in capsys.readouterr().out


def test_json_has_the_unused_providers(home, capsys):
    usage.main(["--json", "--no-balance"], today=TODAY)
    assert json.loads(capsys.readouterr().out)["unused"] == {}
    write_profile(home, "mistral", MISTRAL)
    usage.main(["--json", "--no-balance"], today=TODAY)
    assert json.loads(capsys.readouterr().out)["unused"] == {"mistral": ["mistral"]}


PROVIDER_DEFINITIONS = (
    "providers:\n"
    "  openai:\n    api_url: https://api.openai.com/v1/audio/transcriptions\n"
    "    api_key_env: OPENAI_API_KEY\n"
    "  mistral:\n    api_url: https://api.mistral.ai/v1/audio/transcriptions\n"
    "    api_key_env: MISTRAL_API_KEY\n"
)


def test_a_profile_reaching_its_provider_only_by_name_uses_it(home, capsys):
    write_config(home, PROVIDER_DEFINITIONS)
    write_profile(home, "m", "transcription:\n  mode: api\n  provider: mistral\n")
    usage.main(["--json", "--no-balance"], today=TODAY)
    assert json.loads(capsys.readouterr().out)["unused"] == {"mistral": ["m"]}


def test_a_profile_selecting_mistral_is_not_shown_as_the_config_providers(
    home, capsys
):
    # config.yaml selects openai; the profile's mistral must not inherit
    # openai's URL from the base.
    write_config(
        home,
        PROVIDER_DEFINITIONS + "transcription:\n  mode: api\n  provider: openai\n",
    )
    write_profile(home, "m", "transcription:\n  provider: mistral\n")
    usage.main(["--json", "--no-balance"], today=TODAY)
    assert json.loads(capsys.readouterr().out)["unused"] == {"mistral": ["m"]}
    usage.main(["--no-balance"], today=TODAY)
    out = capsys.readouterr().out
    assert "Not used in this period: mistral (m)" in out
    assert "openai" not in out


def test_a_bad_config_still_shows_the_usage_and_fails(home, capsys):
    write_config(home, "usage:\n  low_balance: lots\n")
    usage.append(rec())
    assert usage.main([], today=TODAY, queries={}) == 1
    out = capsys.readouterr().out
    assert "deepgram" in out
    assert "Balances not read: config: usage.low_balance" in out


def test_days_must_be_positive(home):
    with pytest.raises(SystemExit):
        usage.main(["--days", "0"])


def test_load_config_honours_talktype_profile_none(home):
    write_config(home, "usage:\n  deepgram_project: base\n")
    (home / "profile.yaml").write_text("usage:\n  deepgram_project: profile\n")
    assert (
        usage.load_config(environ={"TALKTYPE_PROFILE": "none"})["usage"][
            "deepgram_project"
        ]
        == "base"
    )
    assert usage.load_config(environ={})["usage"]["deepgram_project"] == "profile"


def test_load_config_refuses_a_broken_file(home):
    write_config(home, "usage: [\n")
    with pytest.raises(ValueError, match="can't be read"):
        usage.load_config(environ={})


def test_the_module_runs_as_a_script(home, usage_file_of_the_test):
    import subprocess

    done = subprocess.run(
        [sys.executable, "-m", "talktype.usage", "--no-balance"],
        capture_output=True,
        text=True,
        env={**os.environ, "HOME": str(home.parent.parent)},
    )
    assert done.returncode == 0
    assert "No dictations counted yet" in done.stdout


# === Review findings ===


def test_the_time_keeps_its_offset_whatever_the_machine_zone(monkeypatch):
    # CI runs in UTC: a given time must not be converted to it.
    import time

    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        line = usage.record("final", ENTRIES["whisper"], 1, None, None, {}, WHEN)
        assert line["time"] == "2026-12-09T10:11:12+01:00"
        now = usage.record("final", ENTRIES["whisper"], 1, None, None, {})
        assert now["time"].endswith("+00:00")
    finally:
        monkeypatch.undo()
        time.tzset()


def test_append_does_not_follow_a_link(tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text("")
    path = tmp_path / "cache" / "usage.jsonl"
    path.parent.mkdir()
    path.symlink_to(target)
    with pytest.raises(OSError):
        usage.append(rec(), path)
    assert target.read_text() == ""


def test_a_short_write_goes_on_with_the_rest(tmp_path, monkeypatch):
    real = os.write
    monkeypatch.setattr(usage.os, "write", lambda fd, data: real(fd, data[:5]))
    path = tmp_path / "usage.jsonl"
    usage.append(rec(seconds=7), path)
    monkeypatch.undo()
    assert [r["seconds"] for r in usage.read(path)] == [7]


@pytest.mark.parametrize(
    "change",
    [
        {"price": ["2026-12"]},
        {"price": {"a": 1}},
        {"seconds": 10**400},
        {"usd_per_min": 10**400},
    ],
)
def test_malformed_numbers_and_prices_are_skipped(tmp_path, change):
    path = tmp_path / "usage.jsonl"
    path.write_text(json.dumps({**rec(), **change}) + "\n" + json.dumps(rec()) + "\n")
    records = usage.read(path)
    assert len(records) == 1
    usage.summary(records, TODAY)  # no TypeError, no OverflowError


def test_the_command_takes_the_profile_talktype_runs_with(
    home, capsys, monkeypatch, tmp_path
):
    monkeypatch.setenv("TT_BILLING", SECRET)
    profile = tmp_path / "chosen.yaml"
    profile.write_text("usage:\n  deepgram_billing_key_env: TT_BILLING\n")
    queries, asked = fake_queries()
    usage.main(["--profile", str(profile)], today=TODAY, queries=queries)
    assert asked and "$172.54" in capsys.readouterr().out
    assert (
        usage.load_config(environ={"TALKTYPE_PROFILE": str(profile)}, profile="none")
        == {}
    )


def test_a_named_profile_that_is_missing_is_an_error(home, tmp_path, capsys):
    # Devin Review on #143: it showed the balances of config.yaml alone.
    missing = str(tmp_path / "gone.yaml")
    with pytest.raises(ValueError, match="does not exist"):
        usage.load_config(environ={}, profile=missing)
    with pytest.raises(ValueError, match="does not exist"):
        usage.load_config(environ={"TALKTYPE_PROFILE": missing})
    assert usage.load_config(environ={}) == {}  # profile.yaml is optional
    assert usage.main(["--profile", missing], today=TODAY, queries={}) == 1
    assert "Balances not read: config: profile" in capsys.readouterr().out


def test_an_unreadable_usage_file_is_one_line(home, usage_file_of_the_test, capsys):
    # Local Devin review on #143: a directory in its place gave a traceback.
    usage_file_of_the_test.mkdir(parents=True)
    assert usage.main(["--no-balance"], today=TODAY) == 1
    assert capsys.readouterr().err.startswith("talktype-usage: can't read ")


def test_settings_are_stripped():
    # Local Devin review on #143: " abc " went to Deepgram as is.
    assert usage.settings({"usage": {"deepgram_project": " abc "}}) == {
        "deepgram_project": "abc"
    }
    # Devin Review on #143: a command keeps an escaped trailing space.
    command = "cat /keys/deepgram\\ "
    assert usage.settings({"usage": {"deepgram_billing_key_command": command}}) == {
        "deepgram_billing_key_command": command
    }


# === Soniox (#221) ===


def test_soniox_is_read_with_its_own_key(monkeypatch):
    monkeypatch.setenv("SX_ORG", SECRET)
    queries, asked = fake_queries()
    assert usage.balances({"soniox_key_env": "SX_ORG"}, [], queries) == [
        ("Soniox", "$42.50")
    ]
    assert asked == [("soniox", SECRET, balance.TIMEOUT_S, None)]


def test_soniox_without_a_key_says_where_to_set_it_when_used():
    queries, asked = fake_queries()
    assert usage.balances({}, ["soniox"], queries) == [
        ("Soniox", "set usage.soniox_key_command to see it")
    ]
    assert usage.balances({}, ["local"], queries) == []
    assert asked == []


def test_soniox_settings_are_checked_and_low_balance_takes_it():
    assert usage.settings(
        {"usage": {"soniox_key_env": "SX", "low_balance": {"soniox": 5}}}
    ) == {"soniox_key_env": "SX", "low_balance": {"soniox": 5.0}}
    with pytest.raises(ValueError, match="must be text"):
        usage.settings({"usage": {"soniox_key_command": " "}})


def test_soniox_falls_back_to_the_stream_key():
    config = {
        "transcription": {"stream_engine": "soniox-realtime", "api_key_env": "SX_STREAM"}
    }
    assert usage.settings(config) == {
        "soniox_key_env": "SX_STREAM",
        "soniox_usage_key_env": "SX_STREAM",
    }
    command = {
        "transcription": {
            "stream_engine": "soniox-realtime",
            "api_key_command": "gopass show -o api/soniox",
        }
    }
    assert usage.settings(command) == {
        "soniox_key_command": "gopass show -o api/soniox",
        "soniox_usage_key_command": "gopass show -o api/soniox",
    }


def test_the_org_key_wins_over_the_stream_key():
    config = {
        "transcription": {"stream_engine": "soniox-realtime", "api_key_env": "SX_STREAM"},
        "usage": {"soniox_key_env": "SX_ORG"},
    }
    assert usage.settings(config) == {
        "soniox_key_env": "SX_ORG",
        "soniox_usage_key_env": "SX_STREAM",
    }


def test_another_engines_key_is_not_a_soniox_key():
    config = {"transcription": {"stream_engine": "deepgram-realtime", "api_key_env": "DG"}}
    assert usage.settings(config) == {}


def test_a_local_servers_stream_key_never_goes_to_soniox():
    config = {
        "transcription": {
            "stream_engine": "soniox-realtime",
            "soniox_realtime_url": "ws://localhost:9000/transcribe",
            "api_key_env": "LOCAL_KEY",
        }
    }
    assert usage.settings(config) == {}
    soniox_host = {
        "transcription": {
            **config["transcription"],
            "soniox_realtime_url": "wss://stt-rt.soniox.com/transcribe-websocket",
        }
    }
    assert usage.settings(soniox_host) == {
        "soniox_key_env": "LOCAL_KEY",
        "soniox_usage_key_env": "LOCAL_KEY",
    }


def test_the_stream_in_effect_decides_not_the_file():
    file_config = {
        "transcription": {"stream_engine": "soniox-realtime", "api_key_command": "pass soniox"}
    }
    flags = {"stream_engine": "soniox-realtime", "api_key_env": "SX_FLAG"}
    assert usage.settings(file_config, flags) == {
        "soniox_key_env": "SX_FLAG",
        "soniox_usage_key_env": "SX_FLAG",
    }
    other = {"stream_engine": "deepgram-realtime", "api_key_command": "pass soniox"}
    assert usage.settings(file_config, other) == {}


def test_soniox_low_balance_warns_and_never_shows_the_key(monkeypatch):
    monkeypatch.setenv("SX_ORG", SECRET)
    queries, _ = fake_queries()
    checked = {"soniox_key_env": "SX_ORG", "low_balance": {"soniox": 100}}
    assert usage.low_balances(checked, queries) == [
        "Soniox balance is low: $42.50, below usage.low_balance.soniox ($100.00)"
    ]
    queries, _ = fake_queries(error="down")
    (warning,) = usage.low_balances(checked, queries)
    assert warning.startswith("Soniox balance not read: down")
    assert SECRET not in warning


# #273: an api_url in config.yaml that no request goes to must not hide the
# Soniox stream's key from the balance.
BASE_URL = "transcription:\n  api_url: http://localhost:8002/transcribe\n"
PROVIDERS = (
    "providers:\n"
    "  openai:\n"
    "    api_url: https://api.openai.com/v1/audio/transcriptions\n"
    "    api_key_env: OPENAI_API_KEY\n"
)
SONIOX_PROFILE = (
    "transcription:\n"
    "  stream_engine: soniox-realtime\n"
    "  api_key_env: SONIOX_API_KEY\n"
)


def test_an_unused_api_url_keeps_the_soniox_stream_key(home):
    write_config(home, BASE_URL)
    (home / "profile.yaml").write_text(SONIOX_PROFILE + "  final_engine: whisper\n")
    config = usage.load_config(environ={})
    assert usage.settings(config) == {"soniox_key_env": "SONIOX_API_KEY"}


def test_an_unused_api_url_beside_a_provider_keeps_the_soniox_stream_key(home):
    write_config(home, BASE_URL + PROVIDERS)
    (home / "profile.yaml").write_text(
        SONIOX_PROFILE + "  provider: openai\n  final_engine: whisper\n"
    )
    config = usage.load_config(environ={})
    assert usage.settings(config) == {"soniox_key_env": "SONIOX_API_KEY"}


def test_an_api_url_that_is_called_still_keeps_its_key_from_soniox(home):
    write_config(home, BASE_URL + PROVIDERS)
    (home / "profile.yaml").write_text(
        SONIOX_PROFILE + "  provider: openai\n  final_engine: api\n"
    )
    config = usage.load_config(environ={})
    assert usage.settings(config) == {}


def test_final_engine_api_asked_for_gives_the_url_its_own_key(home):
    write_config(home, BASE_URL + "  api_key_env: BATCH_KEY\n  provider: openai\n" + PROVIDERS)
    (home / "profile.yaml").write_text(SONIOX_PROFILE + "  final_engine: whisper\n")
    config = usage.load_config(environ={}, final_engine="api")
    assert config["transcription"]["api_key_env"] == "BATCH_KEY"
