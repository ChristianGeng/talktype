"""What dictation costs, and what credit the providers have left (#138).

TalkType appends one record per use of an engine to
`~/.cache/talktype/usage.jsonl` (a 0600 file in the 0700 directory, like
the history): the time, the kind (`stream` while you speak, `final` after
you stop, `retry` from the retry key), the engine (an entry of
capabilities.py), its provider, the model, the language set, the seconds
of audio, and the price per minute it had then (the config's
`cost_per_min`, else the list price of capabilities.PRICE_DATE; 0 for a
local engine, null if unknown). No key and no text: the history keeps
the text.

`talktype-usage` sums the records per provider by day and by month, as
an estimate, and asks the providers that tell it for the balance:

    talktype-usage               the last 7 days, every month, balances
    talktype-usage --days 30     the last 30 days
    talktype-usage --no-balance  no network
    talktype-usage --refresh     ask even where a cached balance is young
    talktype-usage --json        the same as JSON (indented on a terminal)
    talktype-usage --by-profile  minutes and cost per profile, not per provider

Balances (balance.py) need keys of their own, in the config's `usage:`
section, which `settings()` checks; `low_balance` warns at start.

No app, pynput, sounddevice or X11 imports: it runs beside a running
TalkType and is tested without a display.
"""

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

import yaml

from talktype import apikey, balance, capabilities, profiles
from talktype import language as languages
from talktype import providers as provider_settings
from talktype import usage_compare

FILE_NAME = "usage.jsonl"
KINDS = ("stream", "final", "retry", "file")
SECTION = "usage"
DAYS = 7
# Balance queries at start: a short wait, in a thread of its own.
START_TIMEOUT_S = 5
# Balances shown again, with their age, instead of asked, for this long (#226).
DEFAULT_CACHE_S = 300
BALANCE_CACHE_NAME = "balances.json"
# usage: keys, by provider: the key's command and variable, and Deepgram's project.
KEY_SETTINGS = {
    "deepgram": ("deepgram_billing_key_command", "deepgram_billing_key_env"),
    "elevenlabs": ("elevenlabs_key_command", "elevenlabs_key_env"),
    "soniox": ("soniox_key_command", "soniox_key_env"),
}
# The keys the daily-usage comparison reads (#227). Soniox's usage summary
# takes a project key and its balance an organization key, so they are
# settings of their own; Deepgram's billing key serves both.
COMPARE_KEY_SETTINGS = dict(KEY_SETTINGS)
COMPARE_KEY_SETTINGS["soniox"] = ("soniox_usage_key_command", "soniox_usage_key_env")
TEXT_SETTINGS = (
    *(key for pair in KEY_SETTINGS.values() for key in pair),
    *COMPARE_KEY_SETTINGS["soniox"],
    "deepgram_project",
)


def home_file() -> Path:
    return Path.home() / ".cache" / "talktype" / FILE_NAME


def usage_file() -> Path:
    """Where the records go; tests point it at a temporary directory."""
    return home_file()


# === Records ===


def provider(entry: capabilities.Capability) -> str:
    """Who is paid: the entry name's first word (deepgram-realtime and
    deepgram-api are both deepgram); `local` for an engine on this machine."""
    if entry.location == "local":
        return "local"
    return entry.name.split("-")[0]


def price(
    entry: capabilities.Capability,
    overrides: Mapping[str, float],
    model: str | None,
    language: str | None,
) -> tuple[float | None, str]:
    """USD per minute and where it comes from: `config` (cost_per_min),
    `local` (free), or the price table's date."""
    usd = capabilities.cost_per_min(
        entry,
        {capabilities.CONFIG_KEY: dict(overrides)},
        language=language,
        model=model,
    )
    if entry.name in overrides:
        return usd, "config"
    if entry.location == "local":
        return usd, "local"
    return usd, capabilities.PRICE_DATE


NO_PROFILE = "none"  # recorded when no profile was active
# The two names below start with a dot, which `profile_cli.part` refuses, so
# no profile can be called either.
UNKNOWN_PROFILE = ".unknown"  # records made before profiles were recorded
EXTERNAL_PROFILE = ".external"  # a profile file outside profiles/ (--profile)


def profile_name(name) -> str:
    """`name` as a record keeps it: a profile name as `profiles.read` gives
    it (`local/nemotron`), else `none`. Never a path outside the profiles
    directory (absolute, or with `..`), never text with control
    characters."""
    if not isinstance(name, str) or not name:
        return NO_PROFILE
    parts = name.replace("\\", "/").split("/")
    if name.startswith(("/", "\\")) or ".." in parts:
        return NO_PROFILE
    if not name.isprintable():
        return NO_PROFILE
    return name


def record(
    kind: str,
    entry: capabilities.Capability,
    seconds: float,
    model: str | None,
    language: str | None,
    overrides: Mapping[str, float],
    now: dt.datetime | None = None,
    profile: str | None = None,
) -> dict:
    """One usage record; the model only for a cloud engine. `profile` is
    the active profile's name (#255), `none` without one."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}, got {kind!r}")
    if entry.location == "local":
        model = None
    usd, source = price(entry, overrides, model, language)
    when = (
        now
        if now is not None and now.tzinfo
        else (now or dt.datetime.now()).astimezone()
    )
    return {
        "time": when.isoformat(timespec="seconds"),
        "kind": kind,
        "engine": entry.name,
        "provider": provider(entry),
        "model": model,
        "language": language,
        "seconds": round(float(seconds), 2),
        "usd_per_min": usd,
        "price": source,
        "profile": profile_name(profile),
    }


def append(entry: dict, path: Path | None = None) -> None:
    """Append `entry` as one line; OSError if it can't be written.

    The directory is made 0700 and the file 0600, also when they existed
    with looser modes. One write per line, in append mode, starting on a
    new line if a crash left half of one, as the history does.
    """
    path = path or usage_file()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    data = (json.dumps(entry) + "\n").encode("utf-8")
    # Not through a link someone else may have placed there.
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        if hasattr(os, "fchmod"):  # not on Windows
            os.fchmod(fd, 0o600)
        if not _ends_a_line(fd):
            data = b"\n" + data
        while data:  # a short write goes on with the rest
            data = data[os.write(fd, data) :]
    finally:
        os.close(fd)


def _ends_a_line(fd: int) -> bool:
    """Whether the file open at `fd` is empty or ends with a newline; read
    through the descriptor, so it is the file that is written."""
    try:
        size = os.fstat(fd).st_size
        if size == 0:
            return True
        os.lseek(fd, size - 1, os.SEEK_SET)
        return os.read(fd, 1) == b"\n"
    except OSError:
        return False


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:  # an int too large for a float
        return None
    return value if math.isfinite(value) and value >= 0 else None


def valid(entry) -> dict | None:
    """`entry` if it reads as a record, else None (a broken line counts nothing)."""
    if not isinstance(entry, dict):
        return None
    try:
        dt.datetime.fromisoformat(entry["time"])
    except (KeyError, TypeError, ValueError):
        return None
    if _number(entry.get("seconds")) is None:
        return None
    if not isinstance(entry.get("provider"), str) or not entry["provider"]:
        return None
    usd = entry.get("usd_per_min")
    if usd is not None and _number(usd) is None:
        return None
    if not isinstance(entry.get("price", ""), (str, type(None))):
        return None
    # The numbers as floats, so the sums never meet an int too large for one.
    return {
        **entry,
        "seconds": _number(entry["seconds"]),
        "usd_per_min": None if usd is None else _number(usd),
    }


def read(path: Path | None = None) -> list[dict]:
    """The records that parse, oldest first; none if there is no file."""
    path = path or usage_file()
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return []
    records = []
    for line in lines:
        try:
            entry = valid(json.loads(line))
        except ValueError:
            continue
        if entry is not None:
            records.append(entry)
    return records


# === Summary ===


def line_name(entry: dict) -> str:
    """What a record is counted under: its provider, `local ENGINE` for an
    engine on this machine (#255), plain `local` if the record has none."""
    if entry["provider"] == "local":
        engine = entry.get("engine")
        if isinstance(engine, str) and engine.strip():
            return f"local {engine.strip()}"
    return entry["provider"]


def profile_of(entry: dict) -> str:
    """The profile a record was made under; `.unknown` for an old record or
    one whose profile is no text."""
    name = entry.get("profile")
    return name if isinstance(name, str) and name else UNKNOWN_PROFILE


def _add(totals: dict, entry: dict, by: str = "provider") -> None:
    row = totals.setdefault(
        profile_of(entry) if by == "profile" else line_name(entry),
        {"minutes": 0.0, "usd": 0.0, "unpriced_minutes": 0.0},
    )
    minutes = entry["seconds"] / 60
    row["minutes"] += minutes
    if entry.get("usd_per_min") is None:
        row["unpriced_minutes"] += minutes
    else:
        row["usd"] += minutes * entry["usd_per_min"]


def summary(
    records: Iterable[dict], today: dt.date, days: int = DAYS, by: str = "provider"
) -> dict:
    """Minutes and estimated USD per provider (local engines one each), or
    with `by="profile"` per profile (a profile's engines added up): for each
    of the last `days` days with records (today included), for each month,
    and in all."""
    first = today - dt.timedelta(days=max(days, 1) - 1)
    by_day: dict[str, dict] = {}
    by_month: dict[str, dict] = {}
    total: dict = {}
    since = None
    prices = set()
    for entry in records:
        day = entry["time"][:10]
        since = min(since, day) if since else day
        prices.add(entry.get("price"))
        _add(total, entry, by)
        _add(by_month.setdefault(day[:7], {}), entry, by)
        if first.isoformat() <= day <= today.isoformat():
            _add(by_day.setdefault(day, {}), entry, by)
    return {
        "by": by,
        "since": since,
        "price_dates": sorted(
            p for p in prices if isinstance(p, str) and p not in ("config", "local")
        ),
        "overrides": "config" in prices,
        "days": dict(sorted(by_day.items(), reverse=True)),
        "months": dict(sorted(by_month.items(), reverse=True)),
        "total": total,
    }


def _cost(row: dict) -> str:
    if row["minutes"] and not row["usd"] and not row["unpriced_minutes"]:
        return "free"
    shown = f"${row['usd']:,.2f}"
    if row["unpriced_minutes"]:
        shown += f" + {row['unpriced_minutes']:.1f} min at an unknown price"
    return shown


def _rows(label: str, totals: dict, width: int = 12) -> list[str]:
    lines = []
    for i, (name, row) in enumerate(sorted(totals.items())):
        lines.append(
            f"  {label if i == 0 else '':<10} {name:<{width}} {row['minutes']:>8.1f} min  {_cost(row)}"
        )
    return lines


def _width(data: dict) -> int:
    """The name column: wide enough for the longest name shown."""
    shown = (*data["days"].values(), *data["months"].values())
    return max([12, *(len(name) for totals in shown for name in totals)])


def render(data: dict, balances: list[tuple[str, str]] | None, days: int = DAYS) -> str:
    """The summary as text; `balances` as (provider label, what to show)."""
    head = "TalkType usage, estimated"
    dates = ", ".join(data["price_dates"])
    basis = [f"list prices of {dates}"] if dates else []
    if data["overrides"]:
        basis.append("your cost_per_min")
    if basis:
        head += " at " + " and ".join(basis)
    lines = [head]
    if data["since"] is None:
        lines.append(
            "No dictations counted yet; dictations before usage tracking are not counted."
        )
    else:
        lines.append(
            f"Counted since {data['since']}; dictations before usage tracking are not counted."
        )
        lines.append("")
        width = _width(data)
        if data.get("by") == "profile":
            lines.append("By profile: a profile's engines added up")
        lines.append(f"Last {days} days")
        if data["days"]:
            for day, totals in data["days"].items():
                lines.extend(_rows(day, totals, width))
        else:
            lines.append("  none")
        lines.append("By month")
        for month, totals in data["months"].items():
            lines.extend(_rows(month, totals, width))
    if balances is not None:
        lines.append("")
        lines.append("Balances")
        if not balances:
            lines.append("  none: no provider used here tells its balance")
        for label, shown in balances:
            lines.append(f"  {label:<12} {shown}")
    return "\n".join(lines)


# === Settings and balances ===


def settings(config: Mapping, stream: Mapping | None = None) -> dict:
    """The config's `usage:` section, checked; ValueError for a bad value.

    `stream` is the transcription settings in effect (the app passes the
    command line's over the file's); default: the config's own."""
    given = config.get(SECTION)
    if given is not None and not isinstance(given, Mapping):
        raise ValueError(f"{SECTION} must be a mapping, got {given!r}")
    checked = {}
    for key, value in (given or {}).items():
        if key in TEXT_SETTINGS:
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{SECTION}.{key} must be text, got {value!r}")
            # A command as written: shlex reads a trailing "\ " as a space.
            checked[key] = value if key.endswith("_command") else value.strip()
        elif key == "low_balance":
            checked[key] = _thresholds(value)
        elif key == "balance_cache_s":
            if value is None:
                continue
            number = _number(value)
            if number is None:
                raise ValueError(
                    f"{SECTION}.balance_cache_s must be a finite number >= 0, got {value!r}"
                )
            checked[key] = value
        else:
            known = ", ".join((*TEXT_SETTINGS, "low_balance", "balance_cache_s"))
            raise ValueError(f"{SECTION}: unknown key {key!r}; one of {known}")
    return _soniox_stream_key(
        config.get("transcription") if stream is None else stream, checked
    )


def _soniox_stream_key(transcription, checked: dict) -> dict:
    """The Soniox stream's key fills what `usage:` leaves open, for a stream
    on Soniox's own hosts only (the key of a local or other server never
    goes to Soniox): the balance's key (#221; it reads the balance only
    with the organization permission, else the balance line says so) and the
    comparison's (#227; the usage summary takes a project key, which is what
    the stream has). Each is filled only when neither of its two settings is
    given, and one never stands in for the other: an organization key can't
    read usage, a project key can't read the balance."""
    if (
        not isinstance(transcription, Mapping)
        or transcription.get("stream_engine") != "soniox-realtime"
    ):
        return checked
    if transcription.get("mode") == "api" or transcription.get("api_url"):
        # api_key_* then belongs to the API (maybe another vendor's key,
        # #227 review); only the explicit usage: settings may name Soniox's.
        return checked
    url = transcription.get("soniox_realtime_url")
    if url is not None and not (
        isinstance(url, str)
        and capabilities._host(url) in capabilities.vendor_hosts("soniox-realtime")
    ):
        return checked
    for command_key, env_key in (
        KEY_SETTINGS["soniox"],
        COMPARE_KEY_SETTINGS["soniox"],
    ):
        if command_key in checked or env_key in checked:
            continue
        for source, setting in (
            ("api_key_command", command_key),
            ("api_key_env", env_key),
        ):
            value = transcription.get(source)
            if isinstance(value, str) and value.strip():
                checked[setting] = (
                    value if source.endswith("command") else value.strip()
                )
    return checked


def _thresholds(value) -> dict[str, float]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(
            f"{SECTION}.low_balance must be a mapping of provider to amount, got {value!r}"
        )
    thresholds = {}
    for name, amount in value.items():
        if name not in balance.QUERIES:
            raise ValueError(
                f"{SECTION}.low_balance: no balance query for {name!r}; one of {', '.join(balance.QUERIES)}"
            )
        number = _number(amount)
        if number is None:
            raise ValueError(
                f"{SECTION}.low_balance.{name} must be a finite number >= 0, got {amount!r}"
            )
        thresholds[name] = number
    return thresholds


def key_for(
    name: str, checked: Mapping, compare: bool = False
) -> apikey.ApiKey | None:
    """The key that reads `name`'s balance (`compare`: its daily usage), None
    if none is configured."""
    command_key, env_key = (COMPARE_KEY_SETTINGS if compare else KEY_SETTINGS)[name]
    key = apikey.ApiKey(checked.get(env_key), checked.get(command_key))
    return key if key else None


def query(
    name: str,
    checked: Mapping,
    queries: Mapping[str, Callable] = balance.QUERIES,
    timeout: float = balance.TIMEOUT_S,
    refresh: bool = False,
) -> balance.Credit:
    """`name`'s balance; BalanceError if it can't be read (no key in the message).
    `refresh` makes Deepgram list its projects again instead of trusting
    the cached list."""
    return _ask(name, checked, queries[name], timeout, refresh=refresh)


def _ask(
    name: str,
    checked: Mapping,
    call: Callable,
    timeout: float,
    *args,
    refresh: bool = False,
    compare: bool = False,
):
    """Read `name`'s key and call `call(secret, *args, **options)`; a
    BalanceError without the key in it. `compare`: the usage comparison's key."""
    key = key_for(name, checked, compare)
    if key is None:
        command_key, env_key = (COMPARE_KEY_SETTINGS if compare else KEY_SETTINGS)[
            name
        ]
        raise balance.BalanceError(f"no key: set {SECTION}.{command_key} or {env_key}")
    try:
        secret = key.get()
    except apikey.ApiKeyError as e:
        message = str(e)
        if "failed (exit" in message:
            # Without the command's stderr line: it may hold the key in a
            # form ApiKey can't tell (quoted, wrapped, in part).
            message = message.split(": ", 1)[0]
        raise balance.BalanceError(f"key: {message}") from None
    kwargs = {"timeout": timeout}
    if name == "deepgram" and checked.get("deepgram_project"):
        kwargs["project"] = checked["deepgram_project"]
    if name == "deepgram" and refresh:
        kwargs["refresh"] = True
    try:
        return call(secret, *args, **kwargs)
    except balance.BalanceError as e:
        message = str(e)
        if len(secret) >= 8:  # a short one would garble the words, not hide a key
            message = message.replace(secret, "[redacted]")
        raise balance.BalanceError(message) from None


def _in_parallel(names: Iterable[str], work: Callable[[str], object]) -> dict:
    """`work(name)` for every name, each in a daemon thread of its own (the
    key command included), so the wait is the slowest one's; results by
    name. Not a ThreadPoolExecutor: the interpreter joins its workers at
    exit, so a key command stuck on a locked store would hold TalkType
    after "Bye!"; a daemon thread is left behind. An exception in `work`
    is raised here, the first one in `names` order."""
    names = list(names)
    results, errors = {}, {}

    def run(name: str) -> None:
        try:
            results[name] = work(name)
        except BaseException as e:  # raised in the caller, not lost in a thread
            errors[name] = e

    threads = [
        threading.Thread(target=run, args=(n,), name=f"balance-{n}", daemon=True)
        for n in names
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for name in names:
        if name in errors:
            raise errors[name]
    return {name: results[name] for name in names}


def scope(name: str, checked: Mapping) -> str:
    """Whose balance `name`'s cache entry is: a hash of the provider, where
    its key comes from (the command or variable name as written, never a
    value) and, for Deepgram, the configured project (none: all of the
    key's). Another profile's account gets another scope, so its cached
    amount is neither shown nor kept as last known."""
    command_key, env_key = KEY_SETTINGS[name]
    parts = [name, checked.get(command_key), checked.get(env_key)]
    if name == "deepgram":
        parts.append(checked.get("deepgram_project"))
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]


def _cached(data) -> tuple[balance.Credit, float, str] | None:
    """A cache entry as (credit, time, scope), None if it isn't a good one."""
    if not isinstance(data, dict):
        return None
    amount, when = _number_any(data.get("amount")), _number_any(data.get("time"))
    unit, detail = data.get("unit"), data.get("detail", "")
    owner = data.get("scope")
    if (
        amount is None
        or when is None
        or not isinstance(unit, str)
        or not isinstance(detail, str)
        or not isinstance(owner, str)
    ):
        return None
    return balance.Credit(amount, unit, detail), when, owner


def _number_any(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _read_entries() -> dict[str, tuple[balance.Credit, float, str]]:
    """Every cached balance by provider, whatever its scope; a broken file
    or entry is none."""
    data = balance.read_json(balance.cache_dir() / BALANCE_CACHE_NAME)
    found = {}
    for name, entry in (data.items() if isinstance(data, dict) else ()):
        entry = _cached(entry)
        if name in balance.QUERIES and entry:
            found[name] = entry
    return found


def read_balance_cache(checked: Mapping) -> dict[str, tuple[balance.Credit, float]]:
    """The cached balances by provider that belong to `checked`'s accounts
    (`scope`); another profile's entry is not here."""
    return {
        name: (credit, when)
        for name, (credit, when, owner) in _read_entries().items()
        if owner == scope(name, checked)
    }


def remember_balances(
    checked: Mapping, fresh: Mapping[str, balance.Credit], now: float
) -> None:
    """Add what was just read (amounts, the time and the scope, never a
    key) to the cache file. A failed query isn't in `fresh`: its old value
    stays; a provider's entry of another scope is replaced."""
    if not fresh:
        return
    merged = {
        **_read_entries(),
        **{n: (c, now, scope(n, checked)) for n, c in fresh.items()},
    }
    data = {
        name: {
            "amount": credit.amount,
            "unit": credit.unit,
            "detail": credit.detail,
            "time": when,
            "scope": owner,
        }
        for name, (credit, when, owner) in merged.items()
    }
    try:
        balance.write_private(balance.cache_dir() / BALANCE_CACHE_NAME, data)
    except OSError:  # a cache that can't be written must not fail the report
        pass


def age(seconds: float) -> str:
    """How long ago, for people: `just now`, `2 min ago`, `3 h ago`, `2 d ago`."""
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds / 60:.0f} min ago"
    if seconds < 86400:
        return f"{seconds / 3600:.0f} h ago"
    return f"{seconds / 86400:.0f} d ago"


def balances(
    checked: Mapping,
    used: Iterable[str],
    queries: Mapping[str, Callable] = balance.QUERIES,
    refresh: bool = False,
    now: float | None = None,
) -> list[tuple[str, str]]:
    """What to show per provider: the balance where a key is configured,
    else how to get it for a provider in `used`; `console only` for
    OpenAI and Mistral when used.

    The providers are asked at the same time, the lines stay in
    `balance.QUERIES` order. A balance read less than `balance_cache_s`
    ago (default 300) is shown with its age instead of being asked,
    unless `refresh`; a failed query shows its error and the last good
    value (never overwritten) with its age (#226)."""
    used = set(used)
    now = time.time() if now is None else now
    max_age = checked.get("balance_cache_s", DEFAULT_CACHE_S)
    cache = read_balance_cache(checked)
    keyed = [name for name in balance.QUERIES if key_for(name, checked) is not None]
    young = {
        name
        for name in keyed
        if not refresh and name in cache and 0 <= now - cache[name][1] < max_age
    }

    def read(name: str):
        try:
            return query(name, checked, queries, refresh=refresh)
        except balance.BalanceError as e:
            return f"not read: {e}"
        except Exception as e:  # a bug: one line, not a traceback mid-report
            return f"not read: {type(e).__name__}"

    answers = _in_parallel((n for n in keyed if n not in young), read)
    remember_balances(
        checked,
        {n: a for n, a in answers.items() if isinstance(a, balance.Credit)},
        now,
    )
    shown = []
    for name in balance.QUERIES:
        label = balance.LABELS[name]
        if name in young:
            credit, when = cache[name]
            shown.append((label, f"{credit} (cached, {age(now - when)})"))
        elif name in answers:
            answer = answers[name]
            if isinstance(answer, balance.Credit):
                shown.append((label, str(answer)))
            elif name in cache:
                credit, when = cache[name]
                last = f"last known {credit}, {age(max(0, now - when))}"
                shown.append((label, f"{answer} ({last})"))
            else:
                shown.append((label, answer))
        elif name in used:
            command_key = KEY_SETTINGS[name][0]
            shown.append((label, f"set {SECTION}.{command_key} to see it"))
    for name, url in balance.CONSOLE_ONLY.items():
        if name in used:
            shown.append((balance.LABELS[name], f"console only: {url}"))
    return shown


def compare(
    checked: Mapping,
    used: Iterable[str],
    records: Iterable[dict],
    first: dt.date,
    last: dt.date,
    queries: Mapping[str, Callable] | None = None,
    timeout: float = balance.TIMEOUT_S,
) -> list[str]:
    """The providers' own usage per day beside TalkType's records (#227),
    as lines: for each provider with a key, asked in parallel; for a used
    provider without one, where to set it; for a used one without a usage
    API, that. Sorted by provider; no key in any line."""
    queries = usage_compare.QUERIES if queries is None else queries
    used = set(used) - {"local"}
    records = list(records)
    asked = [name for name in queries if key_for(name, checked, True) is not None]

    def one(name: str) -> list[str]:
        label = usage_compare.LABELS[name]
        try:
            billed = _ask(
                name, checked, queries[name], timeout, first, last, compare=True
            )
        except balance.BalanceError as e:
            return [f"{label}: not read: {e}"]
        except Exception as e:  # a bug: one line, not a traceback mid-report
            return [f"{label}: not read: {type(e).__name__}"]
        mine = usage_compare.own(records, name, first, last)
        # Records name no project, and a Soniox key covers one project: no
        # match can be claimed. Deepgram only with a project chosen.
        scoped = name == "soniox" or (
            name == "deepgram" and bool(checked.get("deepgram_project"))
        )
        return usage_compare.lines(label, billed, mine, first, last, scoped)

    found: dict[str, list[str]] = {}
    if asked:
        for name, lines in _in_parallel(asked, one).items():
            found[usage_compare.LABELS[name]] = lines
    for name in sorted(used):
        label = usage_compare.LABELS.get(name, name.capitalize())
        if name in queries and name not in asked:
            command_key = COMPARE_KEY_SETTINGS[name][0]
            found[label] = [f"{label}: set {SECTION}.{command_key} to compare"]
        elif name in usage_compare.NO_API:
            found[label] = [f"{label}: {usage_compare.NO_API[name]}"]
    return [line for label in sorted(found) for line in found[label]]


def low_balances(
    checked: Mapping,
    queries: Mapping[str, Callable] = balance.QUERIES,
    timeout: float = START_TIMEOUT_S,
) -> list[str]:
    """Warnings for the balances below `low_balance`, and for those that
    could not be read; nothing without `low_balance`."""
    warnings = []
    thresholds = checked.get("low_balance", {})

    def read(name: str):
        try:
            return query(name, checked, queries, timeout)
        except balance.BalanceError as e:
            return e

    answers = _in_parallel(thresholds, read)
    remember_balances(
        checked,
        {n: a for n, a in answers.items() if isinstance(a, balance.Credit)},
        time.time(),
    )
    for name, threshold in thresholds.items():
        label = balance.LABELS[name]
        credit = answers[name]
        if isinstance(credit, balance.BalanceError):
            warnings.append(f"{label} balance not read: {credit}")
            continue
        if credit.amount < threshold:
            limit = (
                f"${threshold:,.2f}"
                if credit.unit == "USD"
                else f"{threshold:,.0f} {credit.unit}"
            )
            warnings.append(
                f"{label} balance is low: {credit}, below {SECTION}.low_balance.{name} ({limit})"
            )
    return warnings


def warn_at_start(
    checked: Mapping, report: Callable[[str], None]
) -> threading.Thread | None:
    """Check `low_balance` in a thread of its own, so the start never waits
    for the network or a key command; report each warning."""
    if not checked.get("low_balance"):
        return None

    def run():
        try:
            for warning in low_balances(checked):
                report(warning)
        except Exception as e:  # a bug must not reach the user as a traceback
            report(f"balance check failed: {type(e).__name__}")

    thread = threading.Thread(target=run, name="low-balance", daemon=True)
    thread.start()
    return thread


# === The command ===


def config_dir() -> Path:
    return Path.home() / ".config" / "talktype"


def load_config(
    directory: Path | None = None,
    environ: Mapping[str, str] = os.environ,
    profile: str | None = None,
    with_language: bool = True,
    final_engine: str | None = None,
) -> dict:
    """config.yaml with the profile merged, as the app reads them:
    `profile` (--profile: a path, or `none`), else $TALKTYPE_PROFILE, else
    profile.yaml if present, then language.yaml (#139) unless the profile
    is `none` or `with_language` is False. ValueError if one can't be
    read."""
    directory = directory or config_dir()
    config = read_config(directory)
    chosen = profile if profile is not None else environ.get("TALKTYPE_PROFILE")
    if chosen is not None and chosen.strip().lower() in ("", "none"):
        return with_providers(config, None, final_engine)
    profile_path = Path(chosen).expanduser() if chosen else directory / "profile.yaml"
    try:
        profile = profiles.read(profile_path, directory / "profiles")
    except profiles.ProfileError as e:
        raise ValueError(str(e)) from None
    if profile is None and chosen:
        # Named, as for talktype: a missing one is an error, not no profile.
        raise ValueError(f"profile {profile_path} does not exist")
    config = with_providers(config, profile.data if profile else None, final_engine)
    if not with_language:
        return config
    try:
        return languages.apply(config, languages.read(directory))
    except languages.LanguageError as e:
        raise ValueError(str(e)) from None


def read_config(directory: Path) -> dict:
    """config.yaml alone, providers not resolved; ValueError if it can't be
    read."""
    path = directory / "config.yaml"
    config: dict = {}
    if path.exists():
        try:
            config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, UnicodeError, yaml.YAMLError) as e:
            raise ValueError(f"{path} can't be read: {e}") from None
        if not isinstance(config, dict):
            raise ValueError(f"{path} must be a mapping")
    return config


def with_providers(
    config: dict, profile_data: dict | None, final_engine: str | None = None
) -> dict:
    """config.yaml and the profile merged, each with its provider's settings
    filled in (#130), as the app does; ValueError for an unknown provider."""
    try:
        return provider_settings.resolve(config, profile_data, final_engine).config
    except provider_settings.ProviderError as e:
        raise ValueError(str(e)) from None


def providers_in_use(config: Mapping) -> set[str]:
    """The providers the config's engines are paid to, if it names valid ones."""
    try:
        setup = capabilities.capabilities_for(config)
    except ValueError:
        return set()
    entries = (setup.stream, setup.final, setup.retry)
    return {provider(e) for e in entries if e is not None}


def unused_providers(
    data: Mapping,
    shown: list[tuple[str, str]] | None,
    directory: Path | None = None,
) -> dict[str, list[str]]:
    """The providers the profiles in `directory`/profiles use that have no
    usage in the listed days and no balance line, each with its profiles
    (sorted). A profile that can't be read or names an unknown engine is
    skipped; no config.yaml problem or profiles folder means none."""
    # Imported here: profile_cli imports this module.
    from talktype import profile_cli

    directory = directory or config_dir()
    try:
        # Deliberately without the active profile and language file: each
        # profile is merged on top of config.yaml alone, as when it is used.
        base = read_config(directory)
        with_providers(base, None)  # a broken providers: section ends the report
    except ValueError:
        return {}
    # local is free and always at hand: naming it would only be noise.
    skip = {"local"}
    skip |= {
        provider.split()[0] for totals in data["days"].values() for provider in totals
    }
    labels = {label for label, _ in shown or ()}
    # Any balance line counts, "console only" (OpenAI, Mistral) included.
    skip |= {name for name, label in balance.LABELS.items() if label in labels}
    found: dict[str, list[str]] = {}
    for name in profile_cli.available(directory):
        try:
            profile = profiles.read(
                directory / "profiles" / f"{name}.yaml", directory / "profiles"
            )
            if profile is None:
                continue
            used = providers_in_use(with_providers(base, profile.data))
        except Exception:  # one odd profile must not end the report
            continue
        for provider_name in used - skip:
            found.setdefault(provider_name, []).append(name)
    return {p: sorted(found[p]) for p in sorted(found)}


def stdout_is_terminal() -> bool:
    return sys.stdout.isatty()


def add_format_options(
    p: argparse.ArgumentParser, json_help: str = "print JSON"
) -> None:
    """`--json` (`--pretty` / `--compact`), shared by the commands."""
    p.add_argument("--json", action="store_true", help=json_help)
    layout = p.add_mutually_exclusive_group()
    layout.add_argument(
        "--pretty",
        action="store_true",
        help="with --json: indent it (the default on a terminal)",
    )
    layout.add_argument(
        "--compact",
        action="store_true",
        help="with --json: one line (the default when piped or redirected)",
    )


def formatter(p: argparse.ArgumentParser, args) -> Callable[[object], str] | None:
    """The function turning the data into text for `--json`, else None.

    JSON is indented on a terminal and one compact line otherwise, unless
    `--pretty` / `--compact` say which; so what Emacs and scripts read through
    a pipe never changes."""
    if (args.pretty or args.compact) and not args.json:
        p.error("--pretty and --compact go with --json")
    if not args.json:
        return None
    pretty = args.pretty or (not args.compact and stdout_is_terminal())
    if pretty:
        return lambda data: json.dumps(data, indent=2, ensure_ascii=False)
    return json.dumps


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="talktype-usage",
        description="TalkType's dictation minutes and estimated cost per provider "
        "(from ~/.cache/talktype/usage.jsonl), and the providers' balances.",
    )
    p.add_argument(
        "--days", type=int, default=DAYS, help=f"days to list (default {DAYS})"
    )
    p.add_argument("--no-balance", action="store_true", help="don't ask the providers")
    p.add_argument(
        "--refresh",
        action="store_true",
        help="ask the providers even for balances cached less than "
        f"usage.balance_cache_s ({DEFAULT_CACHE_S}) seconds ago",
    )
    p.add_argument(
        "--compare",
        action="store_true",
        help="also ask the providers that report usage (Soniox, Deepgram) for "
        "theirs per day and show it beside TalkType's records",
    )
    add_format_options(
        p,
        "print JSON (indented on a terminal, one line when piped; "
        "--pretty, --compact)",
    )
    p.add_argument(
        "--by-profile",
        action="store_true",
        help="add the minutes and cost up per profile instead of per provider",
    )
    p.add_argument(
        "--profile",
        metavar="PATH",
        help="the profile TalkType runs with, if started with --profile (none: no profile)",
    )
    return p


def main(argv=None, today: dt.date | None = None, queries=balance.QUERIES) -> int:
    p = parser()
    args = p.parse_args(argv)
    dump = formatter(p, args)
    if args.days < 1:
        parser().error("--days must be 1 or more")
    try:
        records = read()
    except OSError as e:  # a directory in its place, no permission
        print(
            f"talktype-usage: can't read {usage_file()}: {e.strerror or e}",
            file=sys.stderr,
        )
        return 1
    utc_today = today  # a test's date; None means ask the clock
    today = today or dt.date.today()
    by_provider = summary(records, today, args.days)
    # The providers still decide the balances and the unused line.
    data = (
        summary(records, today, args.days, by="profile")
        if args.by_profile
        else by_provider
    )
    shown = None
    compared = None
    problem = None
    if not args.no_balance or args.compare:
        try:
            config = load_config(profile=args.profile)
            checked = settings(config)
        except ValueError as e:
            problem = f"config: {e}"
        else:
            used = {name.split()[0] for name in by_provider["total"]}
            used |= providers_in_use(config)
            if not args.no_balance:
                shown = balances(checked, used, queries, refresh=args.refresh)
            if args.compare:
                # The providers' days are UTC, so the window ends on UTC's today.
                today_ = utc_today or dt.datetime.now(dt.timezone.utc).date()
                first = today_ - dt.timedelta(days=args.days - 1)
                compared = compare(checked, used, records, first, today_)
    unused = unused_providers(by_provider, shown)
    if dump:
        if compared is not None:
            data["compare"] = compared
        data["balances"] = None if shown is None else dict(shown)
        data["unused"] = unused
        if problem:
            data["error"] = problem
        print(dump(data))
    else:
        print(render(data, shown, args.days))
        if compared is not None:
            print("\nCompared with the providers' own figures (UTC days)")
            for line in compared or ["  none: no provider used here reports usage"]:
                print(f"  {line}")
        if unused:
            named = "; ".join(f"{p} ({', '.join(n)})" for p, n in unused.items())
            print(f"\nNot used in this period: {named}")
        if problem:
            print(f"\nBalances not read: {problem}")
    return 1 if problem else 0


if __name__ == "__main__":
    sys.exit(main())
