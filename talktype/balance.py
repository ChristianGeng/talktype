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

import json
import math
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import requests

TIMEOUT_S = 10
PROJECTS_CACHE_NAME = "deepgram_projects.json"
DEEPGRAM_URL = "https://api.deepgram.com/v1"
ELEVENLABS_URL = "https://api.elevenlabs.io/v1"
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
    Never a key; a failed write is silent (the cache is an optimisation)."""

    def __init__(self, path: Path | None = None):
        self.path = path

    def _file(self) -> Path:
        return self.path or cache_dir() / PROJECTS_CACHE_NAME

    def read(self) -> list[dict]:
        return _project_entries(read_json(self._file()))

    def write(self, projects: list[dict]) -> None:
        try:
            write_private(self._file(), {"projects": _project_entries({"projects": projects})})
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
) -> Credit:
    """The USD balance of the key's Deepgram projects (or of `project`).

    The key needs the `billing:read` scope. Balances in other units are
    left out; more than one project is summed, each named in the detail.
    Without `get`, both requests share one connection (a `requests.Session`).
    The project ids are cached (`projects`, by default in the cache
    directory) so the listing is skipped; a cached id that Deepgram answers
    with 403 or 404 makes it list the projects again.
    """
    if get is None:
        with requests.Session() as session:
            return deepgram(key, project, session.get, timeout, projects)
    headers = {"Authorization": f"Token {key}"}
    if project:
        return _deepgram_total(
            get, headers, timeout, [{"project_id": project, "name": project}]
        )
    cache = projects or ProjectCache()
    cached = cache.read()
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


# The queries by provider, as the config's `usage:` names them.
QUERIES = {"deepgram": deepgram, "elevenlabs": elevenlabs}
LABELS = {
    "deepgram": "Deepgram",
    "elevenlabs": "ElevenLabs",
    "openai": "OpenAI",
    "mistral": "Mistral",
}
