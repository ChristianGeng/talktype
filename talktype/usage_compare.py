"""What the providers say was used, next to TalkType's own records (#227).

TalkType's usage file counts only what this machine sent. A provider that
reports usage per day (the same key used elsewhere, another program, a
leaked key) shows the rest. Docs read 2026-12-14:

- Soniox: `GET https://api.soniox.com/v1/usage/summary?start_time=&end_time=`,
  a project key as Bearer, cost in USD per UTC day.
  https://docs.soniox.com/api-reference/other/get_usage_summary
- Deepgram: `GET /v1/projects/{id}/usage/breakdown?start=&end=&endpoint=listen`,
  `Authorization: Token`, audio `hours` per day.
  https://developers.deepgram.com/reference/manage/usage/breakdown/get
- ElevenLabs: `/v1/usage/character-stats` is deprecated, and its successor
  (`/v1/workspace/analytics/query/usage-by-product-over-time`) documents
  neither the key it needs nor that it counts speech-to-text, so it is
  listed as having no usage API rather than guessed at.
  https://elevenlabs.io/docs/api-reference/analytics/workspace/usage

Days are UTC, the providers' days; the records are converted. Each query
returns {day: Billed} or raises `balance.BalanceError`, whose message
never contains the key. Requests only: tested with a fake `get`.
"""

import datetime as dt
from collections.abc import Iterable
from typing import NamedTuple

import requests

from talktype import balance
from talktype.balance import BalanceError, Get

SONIOX_URL = "https://api.soniox.com/v1"
MAX_DAYS = 366  # Soniox's longest window
USD_TOLERANCE = 0.005
SECONDS_TOLERANCE = 1.0
# Providers whose usage this module reads, and the labels of every provider
# it names.
LABELS = {**balance.LABELS, "soniox": "Soniox"}
# Used providers without a usage API TalkType can read, and why.
NO_API = {
    "elevenlabs": "no usage API (its endpoints are deprecated or undocumented for keys)",
    "openai": "no usage API (needs an organisation admin key; see the console)",
    "mistral": "no usage API (see the console)",
}


class Billed(NamedTuple):
    value: float
    unit: str  # "USD" or "seconds"


class Own(NamedTuple):
    usd: float
    seconds: float


def _days(first: dt.date, last: dt.date) -> None:
    if (last - first).days + 1 > MAX_DAYS:
        raise BalanceError(f"usage: at most {MAX_DAYS} days can be compared")


def _number(value) -> float | None:
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    value = balance._number(value)
    return value if value is not None and value >= 0 else None


def _day(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return dt.date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def soniox(
    key: str,
    first: dt.date,
    last: dt.date,
    get: Get = requests.get,
    timeout: float = balance.TIMEOUT_S,
) -> dict[str, Billed]:
    """Soniox's cost in USD per UTC day from `first` to `last`, both included."""
    _days(first, last)
    end = last + dt.timedelta(days=1)  # exclusive
    url = (
        f"{SONIOX_URL}/usage/summary?start_time={first.isoformat()}T00:00:00Z"
        f"&end_time={end.isoformat()}T00:00:00Z"
    )
    data = balance._json(
        get, url, {"Authorization": f"Bearer {key}"}, timeout, "Soniox usage"
    )
    total = data.get("total") if isinstance(data, dict) else None
    days = total.get("days") if isinstance(total, dict) else None
    costs = total.get("cost_usd") if isinstance(total, dict) else None
    if (
        not isinstance(days, list)
        or not isinstance(costs, list)
        or len(days) != len(costs)
    ):
        raise BalanceError("Soniox usage: no days and cost_usd in the answer")
    billed: dict[str, Billed] = {}
    for day, cost in zip(days, costs):
        shown, value = _day(day), _number(cost)
        if shown is None or value is None:
            raise BalanceError("Soniox usage: a day or cost that can't be read")
        if first.isoformat() <= shown <= last.isoformat():
            billed[shown] = Billed(billed.get(shown, Billed(0.0, "USD")).value + value, "USD")
    return billed


def deepgram(
    key: str,
    first: dt.date,
    last: dt.date,
    project: str | None = None,
    get: Get = requests.get,
    timeout: float = balance.TIMEOUT_S,
) -> dict[str, Billed]:
    """Deepgram's audio seconds (its hours × 3600) per UTC day, listen
    requests of the projects the key sees (or of `project`) summed."""
    _days(first, last)
    headers = {"Authorization": f"Token {key}"}
    if project:
        ids = [project]
    else:
        data = balance._json(
            get,
            f"{balance.DEEPGRAM_URL}/projects",
            headers,
            timeout,
            "Deepgram projects",
        )
        projects = data.get("projects") if isinstance(data, dict) else None
        if not isinstance(projects, list) or not projects:
            raise BalanceError("Deepgram projects: the key sees no project")
        ids = [p.get("project_id") if isinstance(p, dict) else None for p in projects]
    end = last + dt.timedelta(days=1)  # whether `end` is inclusive isn't documented
    totals: dict[str, float] = {}
    for pid in ids:
        if not isinstance(pid, str) or not pid or "/" in pid or "?" in pid:
            raise BalanceError("Deepgram projects: a project without an id")
        url = (
            f"{balance.DEEPGRAM_URL}/projects/{pid}/usage/breakdown"
            f"?start={first.isoformat()}&end={end.isoformat()}&endpoint=listen"
        )
        try:
            data = balance._json(get, url, headers, timeout, "Deepgram usage")
        except BalanceError as e:
            if "refused" in str(e):
                raise BalanceError(f"{e}; the key may lack the usage scope") from None
            raise
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise BalanceError("Deepgram usage: no results in the answer")
        for item in results:
            grouping = item.get("grouping") if isinstance(item, dict) else None
            day = _day(grouping.get("start")) if isinstance(grouping, dict) else None
            hours = _number(item.get("hours")) if isinstance(item, dict) else None
            if day is None or hours is None:
                raise BalanceError("Deepgram usage: a day or hours that can't be read")
            if first.isoformat() <= day <= last.isoformat():
                totals[day] = totals.get(day, 0.0) + hours * 3600
    return {day: Billed(seconds, "seconds") for day, seconds in totals.items()}


# The queries by provider, as the config's `usage:` names them.
QUERIES = {"soniox": soniox, "deepgram": deepgram}


def own(
    records: Iterable[dict], name: str, first: dt.date, last: dt.date
) -> dict[str, Own]:
    """TalkType's records of provider `name` per UTC day, estimated USD at the
    price recorded (an unpriced record adds seconds only)."""
    totals: dict[str, list[float]] = {}
    for entry in records:
        if entry.get("provider") != name:
            continue
        when = dt.datetime.fromisoformat(entry["time"])
        if when.tzinfo is None:
            when = when.astimezone()  # the machine's zone, as the records are written
        day = when.astimezone(dt.timezone.utc).date()
        if not first <= day <= last:
            continue
        row = totals.setdefault(day.isoformat(), [0.0, 0.0])
        row[1] += entry["seconds"]
        if entry.get("usd_per_min") is not None:
            row[0] += entry["seconds"] / 60 * entry["usd_per_min"]
    return {day: Own(*row) for day, row in totals.items()}


def _show(value: float, unit: str) -> str:
    return f"${value:,.2f}" if unit == "USD" else f"{value / 60:,.1f} min"


def lines(
    label: str,
    billed: dict[str, Billed],
    mine: dict[str, Own],
    first: dt.date,
    last: dt.date,
    scoped: bool = False,
) -> list[str]:
    """One line per day with usage on either side, oldest first. `scoped`:
    the provider's figure covers one project, but TalkType's records name
    none, so the two can't be said to match or differ."""
    out = []
    for day in sorted(set(billed) | set(mine)):
        if not first.isoformat() <= day <= last.isoformat():
            continue
        # The unit as the provider gives it; none given means nothing billed.
        unit = next(iter(billed.values()), Billed(0.0, "seconds")).unit
        theirs = billed.get(day, Billed(0.0, unit)).value
        row = mine.get(day, Own(0.0, 0.0))
        ours = row.usd if unit == "USD" else row.seconds
        if not theirs and not ours:
            continue
        tolerance = USD_TOLERANCE if unit == "USD" else SECONDS_TOLERANCE
        gap = theirs - ours
        head = f"{label} {day}: {_show(theirs, unit)} billed, "
        if scoped:
            out.append(
                head + f"{_show(ours, unit)} from TalkType here, in every "
                "project (its records name none, so no match is claimed)"
            )
        elif abs(gap) <= tolerance:
            out.append(head + f"matches TalkType's {_show(ours, unit)}")
        elif gap > 0 and unit == "USD":
            # TalkType's dollars are minutes × the price recorded (a
            # cost_per_min override may be below the real rate): nothing is
            # said about where the difference came from.
            out.append(
                head + f"{_show(ours, unit)} from TalkType here (an estimate), "
                f"{_show(gap, unit)} billed above that estimate"
            )
        elif gap > 0:
            out.append(
                head + f"{_show(ours, unit)} from TalkType here, "
                f"{_show(gap, unit)} not from this machine"
            )
        else:
            out.append(
                head + f"{_show(ours, unit)} from TalkType here, "
                f"{_show(-gap, unit)} more than billed (an estimate at list prices)"
            )
    if not out:
        return [f"{label}: no usage in this period, nor from TalkType"]
    return out
