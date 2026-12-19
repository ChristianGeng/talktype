"""What credit a provider has left, where its API says so (#138).

- Deepgram: `GET /v1/projects`, then `GET /v1/projects/{id}/balances`
  for each project (or the one configured), with a key that has the
  `billing:read` scope: a read-only key of its own, not the streaming one.
- ElevenLabs: `GET /v1/user/subscription`, the credits of the plan.
- Soniox: `GET /v1/organization/balance`, the prepaid USD left, with a key
  that has the organization permission (#221).
- OpenAI and Mistral have no such query (OpenAI's needs an organisation
  admin key); their consoles show it.

Each query takes the key and returns a `Credit`, or raises `BalanceError`,
whose message never contains the key. Requests only, no audio or X11, so
it is tested with a fake `get`.
"""

import json
import math
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import requests

from talktype import soniox as soniox_module  # the `soniox` query below takes the name

TIMEOUT_S = 10
PROJECTS_CACHE_NAME = "deepgram_projects.json"
# How long the listed projects are trusted: a key that gains a project is
# seen at the latest then (or at once with `refresh`).
PROJECTS_MAX_AGE_S = 3600
DEEPGRAM_URL = "https://api.deepgram.com/v1"
ELEVENLABS_URL = "https://api.elevenlabs.io/v1"
SONIOX_URL = "https://api.soniox.com/v1"
SONIOX_CONSOLE = "https://console.soniox.com"  # API keys and their permissions
# Providers whose balance only their web console shows.
CONSOLE_ONLY = {
    "openai": "https://platform.openai.com/settings/organization/billing",
    "mistral": "https://admin.mistral.ai/organization/billing",
}


class BalanceError(Exception):
    """The balance could not be read; the message never contains the key.

    `status` is the HTTP status of the answer, if there was one."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def cache_dir() -> Path:
    """Where the caches go (usage's file is there too); tests replace it."""
    return Path.home() / ".cache" / "talktype"


def read_json(path: Path):
    """A cache file's JSON, None if it is missing or broken."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_private(path: Path, data) -> None:
    """Write `data` as JSON, 0600 in a 0700 directory, replacing the file
    whole. OSError if it can't."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _project_entries(data) -> list[dict]:
    """The usable `{project_id, name}` entries of a cache file's content."""
    found = data.get("projects") if isinstance(data, dict) else None
    entries = []
    for entry in found if isinstance(found, list) else []:
        pid = entry.get("project_id") if isinstance(entry, dict) else None
        if isinstance(pid, str) and pid and "/" not in pid:
            name = entry.get("name")
            entries.append(
                {"project_id": pid, "name": name if isinstance(name, str) else ""}
            )
    return entries


class ProjectCache:
    """Deepgram's project ids (and names), so a balance skips `GET /projects`.
    Never a key; a failed write is silent (the cache is an optimisation).
    The list is trusted for `PROJECTS_MAX_AGE_S`: a project the key gained
    since can't be told from the balances of the cached ones."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock

    def _file(self) -> Path:
        return self.path or cache_dir() / PROJECTS_CACHE_NAME

    def read(self) -> list[dict]:
        data = read_json(self._file())
        when = data.get("time") if isinstance(data, dict) else None
        if isinstance(when, bool) or not isinstance(when, (int, float)):
            return []
        if not math.isfinite(when) or not 0 <= self.clock() - when < PROJECTS_MAX_AGE_S:
            return []
        return _project_entries(data)

    def write(self, projects: list[dict]) -> None:
        data = {"projects": _project_entries({"projects": projects}), "time": self.clock()}
        try:
            write_private(self._file(), data)
        except OSError:
            pass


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


def _json(
    get: Get,
    url: str,
    headers: dict,
    timeout: float,
    what: str,
    forbidden: str | None = None,
):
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
    if resp.status_code == 403 and forbidden:
        raise BalanceError(f"{what}: {forbidden}")
    if resp.status_code in (401, 403):
        raise BalanceError(
            f"{what}: the key was refused (HTTP {resp.status_code})", resp.status_code
        )
    if resp.status_code >= 300:
        raise BalanceError(f"{what}: HTTP {resp.status_code}", resp.status_code)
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
    get: Get | None = None,
    timeout: float = TIMEOUT_S,
    projects: ProjectCache | None = None,
    refresh: bool = False,
) -> Credit:
    """The USD balance of the key's Deepgram projects (or of `project`).

    The key needs the `billing:read` scope. Balances in other units are
    left out; more than one project is summed, each named in the detail.
    Without `get`, both requests share one connection (a `requests.Session`).
    The project ids are cached (`projects`, by default in the cache
    directory) so the listing is skipped; a cached id that Deepgram answers
    with 403 or 404 makes it list the projects again, as does a list older
    than `PROJECTS_MAX_AGE_S` or `refresh`.
    """
    if get is None:
        with requests.Session() as session:
            return deepgram(key, project, session.get, timeout, projects, refresh)
    headers = {"Authorization": f"Token {key}"}
    if project:
        return _deepgram_total(
            get, headers, timeout, [{"project_id": project, "name": project}]
        )
    cache = projects or ProjectCache()
    cached = [] if refresh else cache.read()
    if cached:
        try:
            return _deepgram_total(get, headers, timeout, cached)
        except BalanceError as e:
            if e.status not in (403, 404):
                raise
    data = _json(get, f"{DEEPGRAM_URL}/projects", headers, timeout, "Deepgram projects")
    listed = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(listed, list) or not listed:
        raise BalanceError("Deepgram projects: the key sees no project")
    credit = _deepgram_total(get, headers, timeout, listed)
    cache.write(listed)
    return credit


def _deepgram_total(get: Get, headers: dict, timeout: float, projects: list) -> Credit:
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


def elevenlabs(key: str, get: Get | None = None, timeout: float = TIMEOUT_S) -> Credit:
    """The credits left in the ElevenLabs plan: its limit less what is used."""
    if get is None:
        with requests.Session() as session:
            return elevenlabs(key, session.get, timeout)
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


def _usd(value) -> float | None:
    """Soniox's amounts are decimal strings ("42.50")."""
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    return _number(value)


def soniox(key: str, get: Get = requests.get, timeout: float = TIMEOUT_S) -> Credit:
    """The prepaid USD balance of the Soniox organization (#221).

    The key needs the organization permission; a key with only the
    speech-to-text one is answered 403, which is named as such. With
    invoice billing there is no prepaid balance to show.
    """
    wrong_type = soniox_module.balance_key_problem(key)
    data = _json(
        get,
        f"{SONIOX_URL}/organization/balance",
        {"Authorization": f"Bearer {key}"},
        timeout,
        "Soniox balance",
        forbidden=(
            f"{wrong_type} (HTTP 403); set usage.soniox_key_command or "
            f"soniox_key_env to one, from {SONIOX_CONSOLE}"
            if wrong_type
            else "the key lacks the organization permission (HTTP 403); "
            "use a key with it (usage.soniox_key_command or soniox_key_env) "
            f"from {SONIOX_CONSOLE}"
        ),
    )
    if not isinstance(data, dict):
        raise BalanceError("Soniox balance: no available_balance_usd in the answer")
    if data.get("invoice_billing_enabled") is True:
        raise BalanceError(
            "Soniox balance: invoice billing, there is no prepaid balance"
        )
    available = _usd(data.get("available_balance_usd"))
    if available is None:
        raise BalanceError("Soniox balance: no available_balance_usd in the answer")
    notes = []
    if data.get("balance_exhausted") is True:
        notes.append(
            "balance exhausted, autopay is on"
            if data.get("autopay_enabled") is True
            else "balance exhausted"
        )
    free = _usd(data.get("free_balance_usd"))
    if free:
        notes.append(f"${free:,.2f} of it free")
    return Credit(available, "USD", "; ".join(notes))


# The queries by provider, as the config's `usage:` names them.
QUERIES = {"deepgram": deepgram, "elevenlabs": elevenlabs, "soniox": soniox}
LABELS = {
    "deepgram": "Deepgram",
    "elevenlabs": "ElevenLabs",
    "soniox": "Soniox",
    "openai": "OpenAI",
    "mistral": "Mistral",
}
