"""Providers' own usage figures next to TalkType's records (#227), through
fake HTTP: nothing reaches the network."""

import argparse
import datetime as dt

import pytest
import requests

from talktype import balance, usage, usage_compare
from talktype.balance import BalanceError
from talktype.usage_compare import Billed

KEY = "soniox-test-key-0123456789"
DAY = dt.date(2026, 12, 14)
FIRST = dt.date(2026, 12, 13)
PROJECT = "11111111-2222-3333-4444-555555555555"


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


def fake(answers):
    calls = []

    def get(url, auth, timeout, allow_redirects):
        assert allow_redirects is False
        request = argparse.Namespace(headers={})
        auth(request)
        calls.append((url, request.headers, timeout))
        answer = answers[url]
        if isinstance(answer, Exception):
            raise answer
        return answer

    get.calls = calls
    return get


SONIOX = (
    f"{usage_compare.SONIOX_URL}/usage/summary"
    "?start_time=2026-12-13T00:00:00Z&end_time=2026-12-15T00:00:00Z"
)
DEEPGRAM_PROJECTS = f"{balance.DEEPGRAM_URL}/projects"
DEEPGRAM_USAGE = (
    f"{balance.DEEPGRAM_URL}/projects/{PROJECT}/usage/breakdown"
    "?start=2026-12-13&end=2026-12-15&endpoint=listen"
)


def soniox_answer(days, costs):
    return Response({"total": {"model": None, "days": days, "cost_usd": costs}})


def test_soniox_reads_the_cost_per_utc_day_with_the_bearer_key():
    get = fake({SONIOX: soniox_answer(["2026-12-13", "2026-12-14"], ["0.0500000000", "0.1200000000"])})
    billed = usage_compare.soniox(KEY, FIRST, DAY, get=get, timeout=3)
    assert billed == {
        "2026-12-13": Billed(0.05, "USD"),
        "2026-12-14": Billed(0.12, "USD"),
    }
    url, headers, timeout = get.calls[0]
    assert headers == {"Authorization": f"Bearer {KEY}"}
    assert timeout == 3
    assert KEY not in url


def test_soniox_without_usage_is_empty():
    get = fake({SONIOX: soniox_answer([], [])})
    assert usage_compare.soniox(KEY, FIRST, DAY, get=get) == {}


@pytest.mark.parametrize(
    "answer",
    [
        Response([]),
        Response({"total": {"days": ["2026-12-13"], "cost_usd": []}}),
        Response({"total": {"days": ["2026-12-13"], "cost_usd": ["lots"]}}),
        Response({"total": {"days": ["yesterday"], "cost_usd": ["0.1"]}}),
        Response({"total": {"days": ["2026-12-13"], "cost_usd": ["nan"]}}),
    ],
)
def test_soniox_refuses_an_answer_it_cannot_read(answer):
    with pytest.raises(BalanceError, match="Soniox usage"):
        usage_compare.soniox(KEY, FIRST, DAY, get=fake({SONIOX: answer}))


def test_soniox_error_statuses_are_named_without_the_key():
    with pytest.raises(BalanceError, match="refused") as e:
        usage_compare.soniox(KEY, FIRST, DAY, get=fake({SONIOX: Response({}, 401)}))
    assert KEY not in str(e.value)
    with pytest.raises(BalanceError, match="request failed"):
        usage_compare.soniox(
            KEY, FIRST, DAY, get=fake({SONIOX: requests.ConnectionError(KEY)})
        )


def test_soniox_window_is_at_most_366_days():
    with pytest.raises(BalanceError, match="366"):
        usage_compare.soniox(KEY, DAY - dt.timedelta(days=366), DAY, get=fake({}))


def deepgram_answers(results):
    return {
        DEEPGRAM_PROJECTS: Response({"projects": [{"project_id": PROJECT}]}),
        DEEPGRAM_USAGE: Response({"results": results}),
    }


def test_deepgram_sums_the_audio_hours_per_day_in_seconds_with_the_token():
    get = fake(
        deepgram_answers(
            [
                {"hours": 0.5, "grouping": {"start": "2026-12-14"}},
                {"hours": 0.25, "grouping": {"start": "2026-12-14"}},
                {"hours": 1.0, "grouping": {"start": "2026-12-13"}},
                {"hours": 9.0, "grouping": {"start": "2026-12-15"}},  # out of range
            ]
        )
    )
    billed = usage_compare.deepgram(KEY, FIRST, DAY, get=get)
    assert billed == {
        "2026-12-13": Billed(3600.0, "seconds"),
        "2026-12-14": Billed(2700.0, "seconds"),
    }
    assert {h["Authorization"] for _, h, _ in get.calls} == {f"Token {KEY}"}


def test_deepgram_uses_the_configured_project_without_listing():
    answers = deepgram_answers([])
    del answers[DEEPGRAM_PROJECTS]
    get = fake(answers)
    assert usage_compare.deepgram(KEY, FIRST, DAY, project=PROJECT, get=get) == {}
    assert [url for url, _, _ in get.calls] == [DEEPGRAM_USAGE]


def test_deepgram_missing_scope_says_so():
    answers = deepgram_answers([])
    answers[DEEPGRAM_USAGE] = Response({}, 403)
    with pytest.raises(BalanceError, match="usage scope") as e:
        usage_compare.deepgram(KEY, FIRST, DAY, get=fake(answers))
    assert KEY not in str(e.value)


@pytest.mark.parametrize(
    "results",
    [
        "none",
        [{"hours": "many", "grouping": {"start": "2026-12-14"}}],
        [{"hours": 1, "grouping": {}}],
        [{"hours": float("inf"), "grouping": {"start": "2026-12-14"}}],
    ],
)
def test_deepgram_refuses_an_answer_it_cannot_read(results):
    with pytest.raises(BalanceError, match="Deepgram usage"):
        usage_compare.deepgram(KEY, FIRST, DAY, get=fake(deepgram_answers(results)))


def test_deepgram_without_a_project():
    get = fake({DEEPGRAM_PROJECTS: Response({"projects": []})})
    with pytest.raises(BalanceError, match="no project"):
        usage_compare.deepgram(KEY, FIRST, DAY, get=get)


def record(provider, when, seconds, usd_per_min):
    return {
        "time": when,
        "provider": provider,
        "seconds": seconds,
        "usd_per_min": usd_per_min,
    }


def test_own_counts_the_providers_records_per_utc_day():
    records = [
        record("soniox", "2026-12-14T10:00:00+00:00", 60, 0.12),
        record("soniox", "2026-12-14T10:05:00+00:00", 30, 0.12),
        # 00:30 at +02:00 is 22:30 UTC the day before
        record("soniox", "2026-12-14T00:30:00+02:00", 60, 0.12),
        record("deepgram", "2026-12-14T10:00:00+00:00", 600, 0.01),
        record("soniox", "2026-12-14T10:00:00+00:00", 60, None),  # unpriced
        record("soniox", "2026-12-20T10:00:00+00:00", 60, 0.12),  # out of range
    ]
    own = usage_compare.own(records, "soniox", FIRST, DAY)
    assert own["2026-12-14"].seconds == 150  # the unpriced record's seconds too
    assert own["2026-12-14"].usd == pytest.approx(0.06 + 0.12)  # 30 s + 60 s
    assert own["2026-12-13"].seconds == 60
    assert own["2026-12-13"].usd == pytest.approx(0.12)
    assert "2026-12-20" not in own


def test_own_usd_leaves_unpriced_records_out_but_counts_their_seconds():
    own = usage_compare.own(
        [record("soniox", "2026-12-14T10:00:00+00:00", 60, None)], "soniox", FIRST, DAY
    )
    assert own["2026-12-14"].usd == 0
    assert own["2026-12-14"].seconds == 60


def test_lines_in_dollars_do_not_blame_another_machine():
    # TalkType's dollars are an estimate at the recorded price (a low
    # cost_per_min override gives less than billed for this machine's audio).
    own = {"2026-12-14": usage_compare.Own(usd=0.05, seconds=25)}
    lines = usage_compare.lines(
        "Soniox", {"2026-12-14": Billed(0.12, "USD")}, own, FIRST, DAY
    )
    assert lines == [
        "Soniox 2026-12-14: $0.12 billed, $0.05 from TalkType here (an estimate), "
        "$0.07 billed above that estimate"
    ]
    assert "machine" not in lines[0]


def test_lines_with_a_low_price_override_make_no_claim_about_other_machines():
    # One hour from this machine at an override of $0.001/min is $0.06.
    own = usage_compare.own(
        [record("soniox", "2026-12-14T10:00:00+00:00", 3600, 0.001)],
        "soniox",
        FIRST,
        DAY,
    )
    lines = usage_compare.lines(
        "Soniox", {"2026-12-14": Billed(0.12, "USD")}, own, FIRST, DAY
    )
    assert "not from this machine" not in lines[0]
    assert "billed above that estimate" in lines[0]


def test_lines_in_seconds_still_name_the_part_not_from_this_machine():
    own = {"2026-12-14": usage_compare.Own(usd=0.0, seconds=600)}
    lines = usage_compare.lines(
        "Deepgram", {"2026-12-14": Billed(1200.0, "seconds")}, own, FIRST, DAY
    )
    assert "10.0 min not from this machine" in lines[0]


def test_lines_scoped_to_a_project_claim_no_match():
    # TalkType's records name no project: 20 min billed in project A against
    # 20 min recorded across A and B is not "matches".
    own = {"2026-12-14": usage_compare.Own(usd=0.0, seconds=1200)}
    lines = usage_compare.lines(
        "Deepgram",
        {"2026-12-14": Billed(1200.0, "seconds")},
        own,
        FIRST,
        DAY,
        scoped=True,
    )
    assert "matches" not in lines[0]
    assert "not from this machine" not in lines[0]
    assert lines[0].startswith("Deepgram 2026-12-14: 20.0 min billed, 20.0 min from")
    assert "records name none" in lines[0]


def test_compare_with_a_deepgram_project_is_scoped(monkeypatch):
    monkeypatch.setenv("DG_KEY", KEY)
    records = [record("deepgram", "2026-12-14T10:00:00+00:00", 1200, None)]
    lines = usage.compare(
        checked(deepgram_billing_key_env="DG_KEY", deepgram_project=PROJECT),
        {"deepgram"},
        records,
        FIRST,
        DAY,
        queries={"deepgram": lambda key, f, l, timeout, project: {
            "2026-12-14": Billed(1200.0, "seconds")
        }},
    )
    assert "matches" not in lines[0]
    assert "records name none" in lines[0]


def test_main_window_ends_on_the_utc_day(monkeypatch, tmp_path):
    # Los Angeles on Sunday evening: UTC is already Monday.
    class FakeDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is dt.timezone.utc  # the window is asked for in UTC
            return cls(2026, 12, 14, 3, 0, tzinfo=tz)

    class FakeDt:
        def __getattr__(self, name):
            return getattr(dt, name)

        datetime = FakeDateTime

    monkeypatch.setattr(usage, "usage_file", lambda: tmp_path / "usage.jsonl")
    monkeypatch.setattr(usage, "config_dir", lambda: tmp_path)
    (tmp_path / "config.yaml").write_text("usage:\n  soniox_usage_key_env: SONIOX_KEY\n")
    monkeypatch.setenv("SONIOX_KEY", KEY)
    monkeypatch.setenv("TALKTYPE_PROFILE", "none")
    monkeypatch.setattr(usage, "dt", FakeDt())
    seen = []
    monkeypatch.setattr(
        usage, "compare", lambda checked, used, records, first, last: seen.append((first, last)) or []
    )
    assert usage.main(["--compare", "--no-balance", "--days", "2"]) == 0
    assert seen == [(dt.date(2026, 12, 13), dt.date(2026, 12, 14))]


def test_lines_in_seconds_are_shown_as_minutes():
    own = {"2026-12-14": usage_compare.Own(usd=0.0, seconds=600)}
    lines = usage_compare.lines(
        "Deepgram", {"2026-12-14": Billed(2700.0, "seconds")}, own, FIRST, DAY
    )
    assert lines == [
        "Deepgram 2026-12-14: 45.0 min billed, 10.0 min from TalkType here, "
        "35.0 min not from this machine"
    ]


def test_lines_say_when_the_figures_match():
    own = {"2026-12-14": usage_compare.Own(usd=0.121, seconds=0)}
    lines = usage_compare.lines(
        "Soniox", {"2026-12-14": Billed(0.12, "USD")}, own, FIRST, DAY
    )
    assert lines == ["Soniox 2026-12-14: $0.12 billed, matches TalkType's $0.12"]


def test_lines_say_when_talktype_counted_more():
    own = {"2026-12-14": usage_compare.Own(usd=0.20, seconds=0)}
    lines = usage_compare.lines(
        "Soniox", {"2026-12-14": Billed(0.12, "USD")}, own, FIRST, DAY
    )
    assert lines == [
        "Soniox 2026-12-14: $0.12 billed, $0.20 from TalkType here, "
        "$0.08 more than billed (an estimate at list prices)"
    ]


def test_lines_include_a_day_only_the_records_have_and_sort_by_day():
    own = {
        "2026-12-13": usage_compare.Own(usd=0.0, seconds=60),
        "2026-12-14": usage_compare.Own(usd=0.0, seconds=0),
    }
    lines = usage_compare.lines(
        "Deepgram", {"2026-12-14": Billed(0.0, "seconds")}, own, FIRST, DAY
    )
    assert lines[0].startswith("Deepgram 2026-12-13: 0.0 min billed, 1.0 min from")
    assert len(lines) == 1  # 12-14 has nothing on either side


def test_lines_without_any_usage():
    assert usage_compare.lines("Soniox", {}, {}, FIRST, DAY) == [
        "Soniox: no usage in this period, nor from TalkType"
    ]


# === The command side: keys, failures, no API ===


def checked(**given):
    return usage.settings({"usage": given})


def test_compare_runs_each_provider_with_its_key(monkeypatch):
    monkeypatch.setenv("SONIOX_KEY", KEY)
    seen = []

    def soniox(key, first, last, timeout):
        seen.append((key, first, last, timeout))
        return {"2026-12-14": Billed(0.12, "USD")}

    records = [record("soniox", "2026-12-14T10:00:00+00:00", 25, 0.12)]
    lines = usage.compare(
        checked(soniox_usage_key_env="SONIOX_KEY"),
        {"soniox"},
        records,
        FIRST,
        DAY,
        queries={"soniox": soniox},
        timeout=4,
    )
    assert seen == [(KEY, FIRST, DAY, 4)]
    # One key covers one project, the records none: no match, no gap.
    assert lines == [
        "Soniox 2026-12-14: $0.12 billed, $0.05 from TalkType here, in every "
        "project (its records name none, so no match is claimed)"
    ]


def test_compare_never_claims_a_soniox_match_across_projects(monkeypatch):
    # Project A billed $0.12; this machine's records (A and B) sum to it too.
    monkeypatch.setenv("SONIOX_KEY", KEY)
    records = [
        record("soniox", "2026-12-14T10:00:00+00:00", 25, 0.12),
        record("soniox", "2026-12-14T11:00:00+00:00", 35, 0.12),
    ]
    lines = usage.compare(
        checked(soniox_usage_key_env="SONIOX_KEY"),
        {"soniox"},
        records,
        FIRST,
        DAY,
        queries={"soniox": lambda *a, **k: {"2026-12-14": Billed(0.12, "USD")}},
    )
    assert "matches" not in lines[0]
    assert "records name none" in lines[0]


def test_compare_api_error_is_one_line_without_the_key(monkeypatch):
    monkeypatch.setenv("SONIOX_KEY", KEY)

    def soniox(key, first, last, timeout):
        raise BalanceError(f"Soniox usage: HTTP 500 for {key}")

    lines = usage.compare(
        checked(soniox_usage_key_env="SONIOX_KEY"),
        {"soniox"},
        [],
        FIRST,
        DAY,
        queries={"soniox": soniox},
    )
    assert lines == ["Soniox: not read: Soniox usage: HTTP 500 for [redacted]"]


def test_compare_a_bug_is_one_line_not_a_traceback(monkeypatch):
    monkeypatch.setenv("SONIOX_KEY", KEY)

    def soniox(key, first, last, timeout):
        raise KeyError(KEY)

    lines = usage.compare(
        checked(soniox_usage_key_env="SONIOX_KEY"),
        set(),
        [],
        FIRST,
        DAY,
        queries={"soniox": soniox},
    )
    assert lines == ["Soniox: not read: KeyError"]
    assert KEY not in "".join(lines)


def test_compare_missing_key_for_a_used_provider_says_where_to_set_it():
    lines = usage.compare({}, {"soniox", "deepgram"}, [], FIRST, DAY)
    assert lines == [
        "Deepgram: set usage.deepgram_billing_key_command to compare",
        "Soniox: set usage.soniox_usage_key_command to compare",
    ]


def test_compare_lists_used_providers_without_a_usage_api():
    lines = usage.compare(
        {}, {"openai", "mistral", "elevenlabs", "local"}, [], FIRST, DAY, queries={}
    )
    assert [l.split(":")[0] for l in lines] == ["ElevenLabs", "Mistral", "OpenAI"]
    assert all("no usage API" in l for l in lines)


def test_compare_leaves_out_an_unused_provider_without_a_key():
    assert usage.compare({}, set(), [], FIRST, DAY, queries={}) == []


def test_compare_asks_the_providers_in_parallel(monkeypatch):
    import threading

    monkeypatch.setenv("SONIOX_KEY", KEY)
    monkeypatch.setenv("DG_KEY", KEY)
    barrier = threading.Barrier(2, timeout=5)

    def meet(key, first, last, timeout, **_):
        barrier.wait()  # both must be running at once
        return {}

    lines = usage.compare(
        checked(soniox_usage_key_env="SONIOX_KEY", deepgram_billing_key_env="DG_KEY"),
        set(),
        [],
        FIRST,
        DAY,
        queries={"soniox": meet, "deepgram": meet},
    )
    assert len(lines) == 2


def test_main_compare_prints_the_lines_and_json(monkeypatch, tmp_path, capsys):
    import json

    monkeypatch.setattr(usage, "usage_file", lambda: tmp_path / "usage.jsonl")
    monkeypatch.setattr(usage, "config_dir", lambda: tmp_path)
    (tmp_path / "config.yaml").write_text("usage:\n  soniox_usage_key_env: SONIOX_KEY\n")
    monkeypatch.setenv("SONIOX_KEY", KEY)
    monkeypatch.setenv("TALKTYPE_PROFILE", "none")
    monkeypatch.setattr(
        usage_compare,
        "QUERIES",
        {"soniox": lambda key, first, last, timeout: {"2026-12-14": Billed(0.12, "USD")}},
    )
    assert usage.main(["--compare", "--no-balance"], today=DAY) == 0
    out = capsys.readouterr().out
    assert "Compared with the providers' own figures" in out
    assert "Soniox 2026-12-14: $0.12 billed, $0.00 from TalkType here" in out
    assert KEY not in out
    assert usage.main(["--compare", "--no-balance", "--json"], today=DAY) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["compare"][0].startswith("Soniox 2026-12-14")


def test_main_compare_json_is_pretty_on_a_terminal_and_compact_piped(
    monkeypatch, tmp_path, capsys
):
    """#270's layout applies to --compare's `compare` too."""
    import json

    monkeypatch.setattr(usage, "usage_file", lambda: tmp_path / "usage.jsonl")
    monkeypatch.setattr(usage, "config_dir", lambda: tmp_path)
    (tmp_path / "config.yaml").write_text("usage:\n  soniox_usage_key_env: SONIOX_KEY\n")
    monkeypatch.setenv("SONIOX_KEY", KEY)
    monkeypatch.setenv("TALKTYPE_PROFILE", "none")
    monkeypatch.setattr(
        usage_compare,
        "QUERIES",
        {"soniox": lambda key, first, last, timeout: {"2026-12-14": Billed(0.12, "USD")}},
    )
    for tty, flag, multiline in (
        (True, [], True),
        (False, [], False),
        (False, ["--pretty"], True),
        (True, ["--compact"], False),
    ):
        monkeypatch.setattr(usage, "stdout_is_terminal", lambda tty=tty: tty)
        argv = ["--compare", "--no-balance", "--json", *flag]
        assert usage.main(argv, today=DAY) == 0
        out = capsys.readouterr().out
        assert json.loads(out)["compare"][0].startswith("Soniox 2026-12-14")
        assert (out.count("\n") > 1) is multiline
