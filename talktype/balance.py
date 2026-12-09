"""What credit a provider has left, where its API says so (#138).

- Deepgram: `GET /v1/projects`, then `GET /v1/projects/{id}/balances`
  for each project (or the one configured), with a key that has the
  `billing:read` scope: a read-only key of its own, not the streaming one.
- ElevenLabs: `GET /v1/user/subscription`, the credits of the plan.
- OpenAI and Mistral have no such query (OpenAI's needs an organisation
  admin key); their consoles show it.

Each query takes the key and returns a `Credit`, or raises `BalanceError`,
whose message never contains the key. Requests only, no audio or X11, so
it is tested with a fake `get`.
"""

import math
from collections.abc import Callable
from typing import NamedTuple

import requests

TIMEOUT_S = 10
DEEPGRAM_URL = "https://api.deepgram.com/v1"
ELEVENLABS_URL = "https://api.elevenlabs.io/v1"
# Providers whose balance only their web console shows.
CONSOLE_ONLY = {
    "openai": "https://platform.openai.com/settings/organization/billing",
    "mistral": "https://admin.mistral.ai/organization/billing",
}


class BalanceError(Exception):
    """The balance could not be read; the message never contains the key."""


class Credit(NamedTuple):
    amount: float
    unit: str  # "USD" or "credits"
    detail: str = ""  # e.g. the project, or "of 100000 this month"

    def __str__(self) -> str:
        shown = (
            f"${self.amount:,.2f}"
            if self.unit == "USD"
            else f"{self.amount:,.0f} {self.unit}"
        )
        return shown + (f" ({self.detail})" if self.detail else "")


Get = Callable[..., requests.Response]


def _json(get: Get, url: str, headers: dict, timeout: float, what: str):
    # The key as auth, not a header: requests would replace an Authorization
    # header with matching ~/.netrc credentials. No redirects: requests
    # would carry a custom header such as xi-api-key to any host.
    def auth(request):
        request.headers.update(headers)
        return request

    try:
        resp = get(url, auth=auth, timeout=timeout, allow_redirects=False)
    except requests.RequestException as e:
        raise BalanceError(f"{what}: request failed ({type(e).__name__})") from None
    if resp.status_code in (401, 403):
        raise BalanceError(f"{what}: the key was refused (HTTP {resp.status_code})")
    if resp.status_code >= 300:
        raise BalanceError(f"{what}: HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError:
        raise BalanceError(f"{what}: the answer is not JSON") from None


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def deepgram(
    key: str,
    project: str | None = None,
    get: Get = requests.get,
    timeout: float = TIMEOUT_S,
) -> Credit:
    """The USD balance of the key's Deepgram projects (or of `project`).

    The key needs the `billing:read` scope. Balances in other units are
    left out; more than one project is summed, each named in the detail.
    """
    headers = {"Authorization": f"Token {key}"}
    if project:
        projects = [{"project_id": project, "name": project}]
    else:
        data = _json(
            get, f"{DEEPGRAM_URL}/projects", headers, timeout, "Deepgram projects"
        )
        projects = data.get("projects") if isinstance(data, dict) else None
        if not isinstance(projects, list) or not projects:
            raise BalanceError("Deepgram projects: the key sees no project")
    total, named = 0.0, []
    for entry in projects:
        pid = entry.get("project_id") if isinstance(entry, dict) else None
        if not isinstance(pid, str) or not pid or "/" in pid:
            raise BalanceError("Deepgram projects: a project without an id")
        data = _json(
            get,
            f"{DEEPGRAM_URL}/projects/{pid}/balances",
            headers,
            timeout,
            "Deepgram balance",
        )
        balances = data.get("balances") if isinstance(data, dict) else None
        if not isinstance(balances, list):
            raise BalanceError("Deepgram balance: no balances in the answer")
        amount = 0.0
        for item in balances:
            if (
                not isinstance(item, dict)
                or str(item.get("units", "")).lower() != "usd"
            ):
                continue
            value = _number(item.get("amount"))
            if value is None:
                raise BalanceError("Deepgram balance: an amount that is no number")
            amount += value
        total += amount
        name = entry.get("name")
        named.append(
            f"{name if isinstance(name, str) and name else 'project'} ${amount:,.2f}"
        )
    return Credit(total, "USD", "; ".join(named) if len(named) > 1 else "")


def elevenlabs(key: str, get: Get = requests.get, timeout: float = TIMEOUT_S) -> Credit:
    """The credits left in the ElevenLabs plan: its limit less what is used."""
    data = _json(
        get,
        f"{ELEVENLABS_URL}/user/subscription",
        {"xi-api-key": key},
        timeout,
        "ElevenLabs subscription",
    )
    used = _number(data.get("character_count")) if isinstance(data, dict) else None
    limit = _number(data.get("character_limit")) if isinstance(data, dict) else None
    if used is None or limit is None:
        raise BalanceError(
            "ElevenLabs subscription: no character_count and character_limit"
        )
    return Credit(limit - used, "credits", f"of {limit:,.0f}")


# The queries by provider, as the config's `usage:` names them.
QUERIES = {"deepgram": deepgram, "elevenlabs": elevenlabs}
LABELS = {
    "deepgram": "Deepgram",
    "elevenlabs": "ElevenLabs",
    "openai": "OpenAI",
    "mistral": "Mistral",
}
