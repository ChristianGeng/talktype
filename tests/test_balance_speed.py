"""Parallel balance queries and their caches (#226): fake providers, no network."""

import json
import stat
import threading

import pytest

from talktype import balance, usage
from talktype.balance import BalanceError, Credit

from tests.test_balance import (
    BALANCES,
    KEY,
    PROJECT,
    PROJECTS,
    Response,
    SUBSCRIPTION,
    deepgram_answers,
    fake,
)

SECRET = "billing-secret-0123456789"
BOTH = {
    "deepgram_billing_key_env": "TT_DG",
    "elevenlabs_key_env": "TT_XI",
}


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setenv("TT_DG", SECRET)
    monkeypatch.setenv("TT_XI", SECRET + "-xi")


def cache_file():
    return balance.cache_dir() / usage.BALANCE_CACHE_NAME


# === In parallel ===


def test_providers_are_asked_at_the_same_time_and_shown_in_fixed_order():
    # Each query waits for the other: only concurrent queries pass.
    both_running = threading.Barrier(2, timeout=5)
    done = threading.Event()

    def deepgram(key, timeout, project=None):
        both_running.wait()
        done.wait(5)  # answers after ElevenLabs: the order is not the answer order
        return Credit(1, "USD")

    def elevenlabs(key, timeout):
        both_running.wait()
        done.set()
        return Credit(2, "credits")

    shown = usage.balances(
        BOTH, [], {"deepgram": deepgram, "elevenlabs": elevenlabs}, refresh=True
    )
    assert shown == [("Deepgram", "$1.00"), ("ElevenLabs", "2 credits")]


def test_a_failing_provider_does_not_change_the_others_lines():
    def deepgram(key, timeout, project=None):
        raise BalanceError("Deepgram balance: request failed (Timeout)")

    def elevenlabs(key, timeout):
        return Credit(2, "credits")

    shown = usage.balances(
        BOTH, [], {"deepgram": deepgram, "elevenlabs": elevenlabs}, refresh=True
    )
    assert shown == [
        ("Deepgram", "not read: Deepgram balance: request failed (Timeout)"),
        ("ElevenLabs", "2 credits"),
    ]


def test_the_low_balance_check_asks_in_parallel_and_warns_in_order():
    both_running = threading.Barrier(2, timeout=5)

    def deepgram(key, timeout, project=None):
        both_running.wait()
        return Credit(1, "USD")

    def elevenlabs(key, timeout):
        both_running.wait()
        return Credit(2, "credits")

    warnings = usage.low_balances(
        {**BOTH, "low_balance": {"deepgram": 20, "elevenlabs": 10}},
        {"deepgram": deepgram, "elevenlabs": elevenlabs},
    )
    assert [w.split(" balance")[0] for w in warnings] == ["Deepgram", "ElevenLabs"]


def test_the_key_command_runs_in_the_providers_thread(tmp_path):
    both_running = threading.Barrier(2, timeout=5)
    for name in ("a", "b"):
        script = tmp_path / f"{name}.sh"
        script.write_text(f"#!/bin/sh\necho {SECRET}{name}\n")
        script.chmod(0o755)

    def wait(key, timeout, project=None):
        both_running.wait()
        return Credit(1, "USD")

    shown = usage.balances(
        {
            "deepgram_billing_key_command": str(tmp_path / "a.sh"),
            "elevenlabs_key_command": str(tmp_path / "b.sh"),
        },
        [],
        {"deepgram": wait, "elevenlabs": lambda key, timeout: wait(key, timeout)},
        refresh=True,
    )
    assert len(shown) == 2


# === One connection per provider ===


def test_a_query_without_a_get_uses_one_session(monkeypatch):
    sessions = []

    class Session:
        def __init__(self):
            sessions.append(self)
            self.closed = False
            self.inner = fake(deepgram_answers([{"amount": 5, "units": "usd"}]))

        def get(self, *args, **kwargs):
            return self.inner(*args, **kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.closed = True

    monkeypatch.setattr(balance.requests, "Session", Session)
    assert balance.deepgram(KEY).amount == 5
    (session,) = sessions
    assert [url for url, _, _ in session.inner.calls] == [PROJECTS, BALANCES]
    assert session.closed


# === Deepgram's project id ===


def test_the_project_is_cached_without_the_key_and_skips_the_listing():
    answers = deepgram_answers([{"amount": 5, "units": "usd"}])
    balance.deepgram(KEY, get=fake(answers))
    path = balance.cache_dir() / "deepgram_projects.json"
    assert KEY not in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700

    get = fake(answers)
    assert balance.deepgram(KEY, get=get).amount == 5
    assert [url for url, _, _ in get.calls] == [BALANCES]


@pytest.mark.parametrize("status", [403, 404])
def test_a_cached_project_that_is_gone_is_listed_again(status):
    balance.deepgram(KEY, get=fake(deepgram_answers([{"amount": 5, "units": "usd"}])))
    other = "99999999-2222-3333-4444-555555555555"
    answers = {
        f"{balance.DEEPGRAM_URL}/projects/{PROJECT}/balances": Response({}, status),
        PROJECTS: Response({"projects": [{"project_id": other, "name": "New"}]}),
        f"{balance.DEEPGRAM_URL}/projects/{other}/balances": Response(
            {"balances": [{"amount": 7, "units": "usd"}]}
        ),
    }
    get = fake(answers)
    assert balance.deepgram(KEY, get=get).amount == 7
    assert [url for url, _, _ in get.calls] == [
        f"{balance.DEEPGRAM_URL}/projects/{PROJECT}/balances",
        PROJECTS,
        f"{balance.DEEPGRAM_URL}/projects/{other}/balances",
    ]
    # and the new one is remembered
    again = fake(answers)
    balance.deepgram(KEY, get=again)
    assert [url for url, _, _ in again.calls] == [
        f"{balance.DEEPGRAM_URL}/projects/{other}/balances"
    ]


def test_another_error_for_the_cached_project_is_not_a_reason_to_list():
    balance.deepgram(KEY, get=fake(deepgram_answers([{"amount": 5, "units": "usd"}])))
    get = fake({BALANCES: Response({}, 500)})
    with pytest.raises(BalanceError, match="HTTP 500"):
        balance.deepgram(KEY, get=get)
    assert [url for url, _, _ in get.calls] == [BALANCES]


def test_a_broken_project_cache_is_ignored():
    path = balance.cache_dir() / "deepgram_projects.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    get = fake(deepgram_answers([{"amount": 5, "units": "usd"}]))
    assert balance.deepgram(KEY, get=get).amount == 5
    assert [url for url, _, _ in get.calls] == [PROJECTS, BALANCES]


def test_the_configured_project_is_not_cached():
    balance.deepgram(
        KEY, project=PROJECT, get=fake(deepgram_answers([{"amount": 1, "units": "usd"}]))
    )
    assert not (balance.cache_dir() / "deepgram_projects.json").exists()


# === The balance cache ===


def counting(amount=10):
    asked = []

    def deepgram(key, timeout, project=None):
        asked.append("deepgram")
        return Credit(amount, "USD")

    def elevenlabs(key, timeout):
        asked.append("elevenlabs")
        return Credit(500, "credits", "of 10,000")

    return {"deepgram": deepgram, "elevenlabs": elevenlabs}, asked


def test_a_young_balance_comes_from_the_cache_with_its_age():
    queries, asked = counting()
    usage.balances(BOTH, [], queries, now=1000)
    assert asked == ["deepgram", "elevenlabs"]
    shown = usage.balances(BOTH, [], queries, now=1000 + 150)
    assert asked == ["deepgram", "elevenlabs"]  # nothing asked again
    assert shown == [
        ("Deepgram", "$10.00 (cached, 2 min ago)"),
        ("ElevenLabs", "500 credits (of 10,000) (cached, 2 min ago)"),
    ]


def test_an_old_balance_is_asked_again():
    queries, asked = counting()
    usage.balances(BOTH, [], queries, now=1000)
    shown = usage.balances(BOTH, [], queries, now=1000 + 300)
    assert len(asked) == 4
    assert shown[0] == ("Deepgram", "$10.00")


def test_the_cache_age_is_a_setting():
    queries, asked = counting()
    config = {**BOTH, "balance_cache_s": 10}
    usage.balances(config, [], queries, now=1000)
    usage.balances(config, [], queries, now=1005)
    assert len(asked) == 2
    usage.balances(config, [], queries, now=1010)
    assert len(asked) == 4
    usage.balances({**BOTH, "balance_cache_s": 0}, [], queries, now=1010)
    assert len(asked) == 6


def test_refresh_asks_even_a_young_balance():
    queries, asked = counting()
    usage.balances(BOTH, [], queries, now=1000)
    usage.balances(BOTH, [], queries, now=1001, refresh=True)
    assert len(asked) == 4


def test_only_the_stale_provider_is_asked():
    queries, asked = counting()
    usage.balances({"deepgram_billing_key_env": "TT_DG"}, [], queries, now=1000)
    usage.balances(BOTH, [], queries, now=1010)
    assert asked == ["deepgram", "elevenlabs"]


def test_a_failed_query_keeps_the_good_value_and_says_it_failed():
    queries, _ = counting(amount=10)
    usage.balances(BOTH, [], queries, now=1000)

    def failing(key, timeout, project=None):
        raise BalanceError("Deepgram balance: HTTP 500")

    shown = usage.balances(
        BOTH, [], {**queries, "deepgram": failing}, now=1000, refresh=True
    )
    assert shown[0] == (
        "Deepgram",
        "not read: Deepgram balance: HTTP 500 (last known $10.00, just now)",
    )
    stored = json.loads(cache_file().read_text())
    assert stored["deepgram"]["amount"] == 10
    # a failure alone never creates an entry
    assert "not read" not in cache_file().read_text()


def test_the_cache_holds_no_key_and_is_private():
    queries, _ = counting()
    usage.balances(BOTH, [], queries, now=1000)
    text = cache_file().read_text()
    assert SECRET not in text
    assert stat.S_IMODE(cache_file().stat().st_mode) == 0o600
    assert stat.S_IMODE(cache_file().parent.stat().st_mode) == 0o700


def test_a_broken_or_odd_cache_file_is_ignored():
    queries, asked = counting()
    cache_file().parent.mkdir(parents=True)
    for text in ("{nope", "[]", json.dumps({"deepgram": {"amount": "x", "time": 1}})):
        cache_file().write_text(text)
        asked.clear()
        usage.balances(BOTH, [], queries, now=1000)
        assert asked == ["deepgram", "elevenlabs"]


def test_a_cache_from_the_future_is_not_used():
    queries, asked = counting()
    usage.balances(BOTH, [], queries, now=5000)
    usage.balances(BOTH, [], queries, now=1000)
    assert len(asked) == 4


def test_an_unwritable_cache_does_not_fail_the_report(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("read-only")

    monkeypatch.setattr(balance, "write_private", boom)
    queries, _ = counting()
    assert usage.balances(BOTH, [], queries, now=1000)[0] == ("Deepgram", "$10.00")


def test_the_low_balance_check_asks_the_provider_and_refreshes_the_cache():
    queries, asked = counting(amount=10)
    usage.balances(BOTH, [], queries, now=1000)
    asked.clear()
    usage.low_balances({**BOTH, "low_balance": {"deepgram": 20}}, queries)
    assert asked == ["deepgram"]  # at start the value is current, not cached


@pytest.mark.parametrize("value", [-1, True, "5", float("inf")])
def test_a_bad_cache_age_is_a_config_error(value):
    with pytest.raises(ValueError, match="balance_cache_s"):
        usage.settings({"usage": {"balance_cache_s": value}})


def test_the_cache_age_setting_is_read():
    assert usage.settings({"usage": {"balance_cache_s": 60}}) == {"balance_cache_s": 60}


# === talktype-usage ===


def test_the_command_uses_the_cache_and_refresh_skips_it(capsys, monkeypatch):
    queries, asked = counting()
    monkeypatch.setattr(usage, "load_config", lambda profile=None: {"usage": BOTH})
    assert usage.main([], queries=queries) == 0
    assert len(asked) == 2
    usage.main([], queries=queries)
    assert len(asked) == 2
    assert "(cached," in capsys.readouterr().out
    usage.main(["--refresh"], queries=queries)
    assert len(asked) == 4


def test_no_key_in_any_output_or_cache_file(capsys):
    queries, _ = counting()
    usage.balances(BOTH, [], queries, now=1000)
    shown = usage.balances(BOTH, [], queries, now=1010)
    assert SECRET not in str(shown)
    for path in balance.cache_dir().iterdir():
        assert SECRET not in path.read_text()


def test_elevenlabs_uses_a_session_too(monkeypatch):
    used = []

    class Session:
        def __enter__(self):
            used.append("in")
            return self

        def __exit__(self, *exc):
            used.append("out")

        def get(self, *args, **kwargs):
            return fake({SUBSCRIPTION: Response({"character_count": 1, "character_limit": 5})})(
                *args, **kwargs
            )

    monkeypatch.setattr(balance.requests, "Session", Session)
    assert balance.elevenlabs(KEY).amount == 4
    assert used == ["in", "out"]
