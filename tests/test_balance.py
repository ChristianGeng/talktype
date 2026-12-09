"""Provider balances through fake HTTP (#138): nothing reaches the network."""

import argparse
import pytest
import requests

from talktype import balance
from talktype.balance import BalanceError, Credit

KEY = "dg-billing-test-0123456789"
PROJECT = "11111111-2222-3333-4444-555555555555"


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


def fake(answers):
    """A `requests.get` answering by URL; records (url, headers, timeout),
    the headers as the request's auth sets them. No header may go as
    `headers=` (netrc would replace it), and no redirect is followed."""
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


PROJECTS = f"{balance.DEEPGRAM_URL}/projects"
BALANCES = f"{balance.DEEPGRAM_URL}/projects/{PROJECT}/balances"
SUBSCRIPTION = f"{balance.ELEVENLABS_URL}/user/subscription"


def deepgram_answers(balances):
    return {
        PROJECTS: Response({"projects": [{"project_id": PROJECT, "name": "Mine"}]}),
        BALANCES: Response({"balances": balances}),
    }


def test_deepgram_lists_the_projects_and_reads_the_balance_with_the_token():
    get = fake(
        deepgram_answers([{"balance_id": "b", "amount": 172.53969924, "units": "usd"}])
    )
    credit = balance.deepgram(KEY, get=get, timeout=3)
    assert credit == Credit(172.53969924, "USD", "")
    assert str(credit) == "$172.54"
    assert [url for url, _, _ in get.calls] == [PROJECTS, BALANCES]
    assert all(
        h == {"Authorization": f"Token {KEY}"} and to == 3 for _, h, to in get.calls
    )


def test_deepgram_with_a_project_asks_only_for_its_balance():
    get = fake(deepgram_answers([{"amount": 5, "units": "usd"}]))
    assert balance.deepgram(KEY, project=PROJECT, get=get).amount == 5
    assert [url for url, _, _ in get.calls] == [BALANCES]


def test_deepgram_sums_usd_balances_and_skips_other_units():
    get = fake(
        deepgram_answers(
            [
                {"amount": 10, "units": "usd"},
                {"amount": 2.5, "units": "USD"},
                {"amount": 999, "units": "hour"},
            ]
        )
    )
    assert balance.deepgram(KEY, get=get).amount == 12.5


def test_deepgram_names_each_of_several_projects():
    other = "99999999-2222-3333-4444-555555555555"
    get = fake(
        {
            PROJECTS: Response(
                {
                    "projects": [
                        {"project_id": PROJECT, "name": "A"},
                        {"project_id": other, "name": "B"},
                    ]
                }
            ),
            BALANCES: Response({"balances": [{"amount": 1, "units": "usd"}]}),
            f"{balance.DEEPGRAM_URL}/projects/{other}/balances": Response(
                {"balances": [{"amount": 2, "units": "usd"}]}
            ),
        }
    )
    credit = balance.deepgram(KEY, get=get)
    assert credit.amount == 3
    assert credit.detail == "A $1.00; B $2.00"


@pytest.mark.parametrize(
    "answers, message",
    [
        ({PROJECTS: Response({}, 403)}, "the key was refused (HTTP 403)"),
        ({PROJECTS: Response({}, 500)}, "HTTP 500"),
        # A redirect would take the key elsewhere: refused, not followed.
        ({PROJECTS: Response({}, 302)}, "HTTP 302"),
        ({PROJECTS: Response(ValueError("no json"))}, "not JSON"),
        (
            {PROJECTS: requests.ConnectionError(f"to {KEY}")},
            "request failed (ConnectionError)",
        ),
        ({PROJECTS: Response({"projects": []})}, "sees no project"),
        ({PROJECTS: Response({"projects": [{"name": "x"}]})}, "without an id"),
        (
            {PROJECTS: Response({"projects": [{"project_id": "../keys"}]})},
            "without an id",
        ),
        (deepgram_answers("none"), "no balances"),
        (deepgram_answers([{"amount": "lots", "units": "usd"}]), "no number"),
        (deepgram_answers([{"amount": float("nan"), "units": "usd"}]), "no number"),
    ],
)
def test_deepgram_errors_say_what_failed_and_never_carry_the_key(answers, message):
    with pytest.raises(BalanceError) as e:
        balance.deepgram(KEY, get=fake(answers))
    assert message in str(e.value)
    assert KEY not in str(e.value)


def test_elevenlabs_reads_the_credits_left_with_its_header():
    get = fake(
        {SUBSCRIPTION: Response({"character_count": 1200, "character_limit": 10000})}
    )
    credit = balance.elevenlabs(KEY, get=get)
    assert credit == Credit(8800, "credits", "of 10,000")
    assert str(credit) == "8,800 credits (of 10,000)"
    assert get.calls[0][1] == {"xi-api-key": KEY}


def test_elevenlabs_without_the_counts_is_an_error():
    get = fake({SUBSCRIPTION: Response({"tier": "free"})})
    with pytest.raises(BalanceError, match="character_count"):
        balance.elevenlabs(KEY, get=get)


def test_openai_and_mistral_have_no_query_but_a_console():
    assert set(balance.QUERIES) == {"deepgram", "elevenlabs"}
    assert set(balance.CONSOLE_ONLY) == {"openai", "mistral"}
    assert all(url.startswith("https://") for url in balance.CONSOLE_ONLY.values())


def test_a_redirect_from_elevenlabs_is_refused():
    get = fake({SUBSCRIPTION: Response({}, 307)})
    with pytest.raises(BalanceError, match="HTTP 307"):
        balance.elevenlabs(KEY, get=get)


def test_the_real_requests_call_takes_auth_and_no_redirects(monkeypatch):
    seen = {}

    def get(url, **kwargs):
        seen.update(kwargs)
        return Response({"character_count": 1, "character_limit": 2})

    monkeypatch.setattr(balance.requests, "get", get)
    balance.elevenlabs(KEY, get=balance.requests.get)
    assert set(seen) == {"auth", "timeout", "allow_redirects"}
    assert seen["allow_redirects"] is False
