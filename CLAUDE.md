# CLAUDE.md

Guidance for coding agents (Claude Code, Devin) working on this fork of
TalkType. The [README](README.md) is the source of truth for user-facing
behaviour: installation, options, the config keys, streaming, Emacs, the
server and services. Link to it instead of copying it here, and update it
when behaviour changes.

## Project overview

TalkType is push-to-talk voice typing that works system-wide: press the
record key, speak, press it again, and the text lands in the focused window
(terminal, Emacs, browser, IDE). Transcription runs locally (faster-whisper,
NVIDIA Parakeet or Nemotron) or through a Whisper / OpenAI-compatible API.
With streaming, words are typed while you speak.

## Setup

The fork uses [uv](https://docs.astral.sh/uv/) only.

```bash
# System packages (Linux): xdotool and xclip type and paste (terminal-paste
# needs both), xprop (x11-utils) tells which window is focused, libportaudio2
# records; xvfb, emacs-nox, sakura, shellcheck and librsvg2-bin run the
# tests. CI installs the same
# packages; tests/test_docs.py checks that this line lists them all. CI also
# installs pulseaudio, for the sound server a desktop already runs (CI_ONLY there).
sudo apt install xdotool xclip x11-utils libportaudio2 xvfb emacs-nox sakura shellcheck librsvg2-bin

uv sync                       # project and the dev group (pytest)
uv sync --extra local         # plus faster-whisper for local transcription
uv sync --all-extras          # local, server, parakeet, nemotron, realtime
```

Extras are defined in `pyproject.toml`: `local`, `server`, `parakeet`,
`nemotron` (Python 3.11+), `realtime`, `all`.

## Running

```bash
uv run --extra local talktype                 # from the checkout
uv run --extra local talktype --help          # every flag
uv run --extra local talktype --which-key     # name of the next key pressed
uv run --extra local talktype --setup         # re-run the setup wizard

# Whisper API server (defaults to CUDA; add --device cpu without a GPU),
# and TalkType against it
uv run --extra local --extra server -m talktype.whisper_server --model base
uv run talktype --api http://localhost:8002/transcribe
```

Installed as a tool, the `talktype` command is on PATH (`~/.local/bin`):

```bash
uv tool install --force 'talktype[local] @ git+https://github.com/ChristianGeng/talktype'
talktype
```

Running TalkType and the server as systemd user services is described in
the README ([Running as a Service](README.md#running-as-a-service-linux),
[server as a service](README.md#running-the-server-as-a-service-linux)).

## Testing

Run exactly what CI runs (`.github/workflows/tests.yml`):

```bash
TALKTYPE_EXPECT_BEAUPY=4 xvfb-run -a uv run --python 3.13 pytest -q
TALKTYPE_EXPECT_BEAUPY=3 xvfb-run -a uv run --python 3.13 --with 'beaupy<4' pytest -q tests/test_wizard_select.py tests/test_setup_wizard.py tests/test_systemd_service.py
emacs --batch -Q -L . -l tests/talktype-test.el -f ert-run-tests-batch-and-exit
```

- `talktype.app` imports pynput, which needs an X display, so test modules
  that import it skip themselves without `DISPLAY`. Run pytest under
  `xvfb-run`, or a run that passes may have skipped most tests.
- Importing `talktype.app` also imports sounddevice, which initialises
  PortAudio. PortAudio 19.7 (Ubuntu 26.04) fails that when no PulseAudio
  server answers (`PulseAudio_Initialize: Can't connect to server`), so CI
  starts one before the tests. Any server that speaks the PulseAudio
  protocol will do (`pipewire-pulse` too): if `pactl info` reaches one,
  nothing is needed. Only where none runs (a headless machine, a
  container), install `pulseaudio` and run
  `pulseaudio --start --exit-idle-time=-1` before the commands above.
- With `emacs` and `emacsclient` installed, `tests/test_emacs_e2e.py` runs
  the emacs route against throwaway headless Emacs servers, also daemons
  on a named socket (`--fg-daemon=doom`) found through
  `EMACS_SOCKET_NAME` and through a runtime directory of the test's own.
- No test reaches the developer's own Emacs, keyboard or speakers
  (`tests/conftest.py`, autouse): `EMACS_SOCKET_NAME` is removed,
  `t.emacs_socket_dirs` points into the test's tmp directory, `t.XINPUT`
  is None (no stuck-modifier check; tests of it set it again), and
  sounddevice's `play` records instead of playing (the fixture
  `no_sound_on_the_desk` returns the calls), `wait` does nothing and
  `OutputStream` raises. xvfb-run isolates the display, not the sound
  server: before this, the suite's beeps reached the developer's
  headset. `tests/test_no_real_sound.py` fails if that fixture goes.
  A test needing a real X server for keys starts its own Xvfb
  (`tests/test_stuck_modifiers.py`), never the desktop's display.
- With `sakura`, `xdotool`, `xclip` and `xprop` installed, `tests/test_terminal_paste_e2e.py`
  pastes streamed chunks into a real VTE terminal on the test's display.
- Both e2e modules skip when a tool is missing. CI sets
  `TALKTYPE_REQUIRE_E2E=1`, which makes them fail instead; set it locally
  to make sure they ran.
- `tests/talktype-test.el` holds the ERT tests for `talktype.el`.
- The wizard supports beaupy 3 and 4 (#74), so CI runs its tests once
  with each. `tests/test_wizard_select.py` drives the real beaupy menu on
  a pseudo-terminal. A local `uv.lock` keeps the beaupy it resolved
  first; `uv lock --upgrade-package beaupy` gets beaupy 4.
  `TALKTYPE_EXPECT_BEAUPY` (3 or 4) makes the tests fail if another major
  version is installed; without it that check skips.
- Tests for the optional engines (`parakeet`, `nemotron`) do not need the
  models or their extras.
- Never patch `time.sleep` or `time.monotonic` (`t.time` is the time
  module, shared by every thread); set the named wait to 0 instead
  (`READY_PAUSE_S`, `CLIPBOARD_RESTORE_S`, `EMACS_END_RETRY_S`,
  `setup_wizard.START_PAUSE_S`), or give
  `talktype.app` a clock of its own. `tests/test_no_global_sleep_patch.py`
  checks this. Clipboard restore threads are named
  `CLIPBOARD_RESTORE_THREAD`; `tests/conftest.py` joins them after each test.
- Mutation testing (#107), by hand, not in CI: mutmut changes the pure
  modules one small edit at a time and runs their own tests against each
  change. `[tool.mutmut]` in `pyproject.toml` lists the modules and the
  test files; a run takes under a minute and leaves `mutants/`
  (git-ignored).

  ```bash
  xvfb-run -a uv run --with mutmut==3.9.0 mutmut run
  uv run --with mutmut==3.9.0 mutmut results            # the survivors
  uv run --with mutmut==3.9.0 mutmut show talktype.streaming.x_remainder__mutmut_10
  ```

  The last line shows one survivor's diff, by a name from `results`. The
  selected tests include ones that import `talktype.app`, so the run
  needs the display and the PulseAudio server the suite needs (above).

  A survivor gets a test that fails on it, or is recorded as equivalent
  (no input TalkType gives tells it apart). Of the 63 survivors left
  after #107, 62 are equivalent, each with its reason in that PR; the
  other (profiles' `read_text` encoding) is killed by a test that runs a
  subprocess, which mutmut doesn't mutate. Delete `mutants/` after
  changing tests, so the next run starts afresh. A new pure module or
  test file goes into both lists.

## Conventions

- uv only: no other installers, virtualenv tools or bare interpreter calls,
  in code, docs or instructions. Use `uv run python -c …` for one-off
  snippets.
- Modules go into the `talktype/` package, never the repository root
  (`tests/test_packaging.py`). Import them as `from talktype import
  streaming`; tests that patch the app's globals use
  `import talktype.app as t`.
- Commit subjects: at most 50 characters, imperative mood ("Add …",
  "Fix …"). Explain why in the body.
- CI must stay green: both commands above pass before a PR is ready.
- New behaviour comes with tests (pytest, and ERT for `talktype.el`).
  Keep logic that can be tested without audio or X11 in its own module in
  `talktype/`, as
  `apikey.py`, `engines.py`, `capabilities.py`, `credit.py`, `comparison.py`, `balance.py`, `usage.py`, `profiles.py`, `profile_cli.py`, `providers.py`, `language.py`, `streaming.py`, `numerals.py`,
  `replacements.py`, `interim.py`, `hotkey.py`, `autostop.py`, `undo.py`, `realtime.py`, `mistral_realtime.py`, `deepgram.py`, `elevenlabs.py`, `gemini.py`, `speechmatics.py`, `soniox.py`, `gladia.py`, `emacssocket.py`, `emacstext.py`,
  `modifiers.py` and `wizard_config.py` do.
- `requirements.txt` is the older all-in-one list: the core dependencies
  from `[project] dependencies` (platform markers included) plus the
  `local`, `realtime` and `server` extras, unconditionally. When a dependency changes
  in `pyproject.toml`, change it there too.
- `uv.lock` is not tracked; don't commit it.
- User-facing changes (flags, config keys, defaults) go into the README.

## Architecture

The Python modules form the `talktype/` package. `talktype/__init__.py`
stays empty, so importing `talktype.streaming` or `talktype.nemotron`
loads neither pynput, sounddevice nor X11
(`tests/test_package_imports.py`); `talktype/__main__.py` makes
`uv run python -m talktype` run the app like the `talktype` command.

- **`talktype/app.py`** — the client and the `talktype` entry point
  (`talktype.app:main`): argument and config parsing, hotkey listeners
  (pynput, X keysyms on Linux), recording (sounddevice), transcription
  (local faster-whisper, Parakeet, Nemotron or an HTTP API), speech and
  hallucination checks, window focus, paste and the stream routes,
  `StreamingSession` / `NemotronSession`, `TranscriptionHistory`
  (`~/.cache/talktype/history.jsonl`, pending audio in
  `~/.cache/talktype/pending.wav`), and the single-instance lock
  (`LOCK_FILE`, else `runtime_lock_file()` in `$XDG_RUNTIME_DIR`, #120).
  `made_up()` skips the hallucination check for an answer from
  `capabilities.hosted_provider` (#155), after the stop (`transcribe()`
  returns a `Transcript`, whose `hosted` is false after the Whisper
  fallback), on the retry key and in the API after a stream engine heard
  no words.
- **Status lines and dictated text (#245)** — `show_status` prints to stdout,
  the journal under the service. A detail holding dictated words goes through
  `dictated(text)` in `talktype/app.py` (the first 50 characters on a
  terminal, else `(N words)`, unless `log.dictated_text` /
  `--log-dictated-text`, read by `log_dictated_text()`); a new status quoting
  text must use it. `set_terminal_title` writes nothing and minimal mode
  prints plain lines when `stdout_is_terminal()` is false. `log` is in
  `profiles.SECTIONS`, so a profile switch refuses a non-mapping `log`.
  `tests/test_status_privacy.py`.
- **`talktype/apikey.py`** — `ApiKey`, the [API key](README.md#api-key) the API
  mode sends as a Bearer token, from `api_key_env` or the first line of
  `api_key_command`, read on the first request (not at start), kept in
  memory, forgotten on 401/403; `ApiKeyError` messages never contain it.
- **`talktype/profiles.py`** — the [profile](README.md#profiles) merged on top of
  `config.yaml`: `merge` (mappings deep, other values replaced) and `read`
  (reads a link once, so name and data come from one file; validates
  it; given the profiles directory, names a profile by its path below it,
  `api/openai`, via `name_in`). `load_config_file()` in `talktype/app.py` picks the file and turns a
  `ProfileError` into a config error; `tests/conftest.py` sets
  `TALKTYPE_PROFILE=none` so a developer's own profile never reaches the
  tests.
- **`talktype/cli.py`, `talktype/transcribe_file.py`** — `talktype --file PATH
  [--output FILE]` (#263, README's [Transcribing a file](README.md#transcribing-a-file)).
  The `talktype` command is `talktype.cli:console`, which looks for `--file`
  (`wants_file`) before importing `talktype.app` (pynput, sounddevice), which
  it imports only for the other modes (`--fil`, argparse's abbreviation,
  counts); `app.parse_args` lists `--file` / `--output` for `--help` only and
  refuses them, so a stray one never starts a dictation. `--output` may not
  be the input (`same_file`, hard links too); `--api` keeps only the key
  flags given with it (as `provider_after_args`); a WAV is read in chunks
  (`CHUNK_FRAMES`) through `scipy.signal.resample_poly`, and an API size
  limit is checked from its header; a Speechmatics job is deleted.
  `transcribe_file` never imports the app (`tests/test_package_imports.py`,
  and a subprocess test with a real HTTP server): config through
  `usage.load_config`, `settings_from` (engine: `--api` / `mode: api` →
  api, else `final_engine`, else whisper; never a stream engine), `decode`
  (PCM WAV with the standard library, else PyAV, 16 kHz mono float32;
  `FileError` for a file it can't read), local engines through
  `load_whisper` (tests replace it) / parakeet / nemotron, and `transcribe_api`,
  a copy of the app's batch requests (Deepgram, ElevenLabs, Speechmatics,
  OpenAI form, custom server) taking explicit `Settings`; a change to
  `app.transcribe_*` must be made here too. `API_MAX_BYTES` refuses a file
  over a provider's size limit (OpenAI 25 MB). Usage kind `file`
  (`usage.KINDS`). Text on stdout alone, everything else on stderr.
  `talktype-transcribe-file` in `talktype.el` runs `talktype-command --file`
  asynchronously (ERT tests with script commands).
- **`talktype/profile_cli.py`** — the `talktype-profile` command
  (`talktype.profile_cli:main`, behaviour in the README's
  [Profiles](README.md#profiles)): `selectable` names (`/` for folders
  below profiles/, each `part` checked, so `..` and absolute paths are
  refused), `available` (walks the folders, links too, a loop ended),
  `listing` (also
  `--json`, which `talktype-switch-profile` reads), `use` / `remove`
  (validated with `profiles.read`, the link replaced atomically) and
  `restart` (`systemctl --user is-active`, `run` injected for tests).
  `language [CODE]` shows or sets the dictation language (#139):
  `language_info` (also in the listing and its JSON) and `set_language`
  read config.yaml and the profile profile.yaml links to through
  `usage.load_config` (not `$TALKTYPE_PROFILE`: the service's profile);
  after a profile switch it prints the set language's line. Imports
  `usage` (with `balance` and `apikey`) and `language`, but no app,
  pynput or sounddevice (`tests/test_package_imports.py`),
  so it runs beside a running TalkType; the instance lock is the app's.
- **`talktype/providers.py`** — [providers defined once](README.md#providers-defined-once)
  (#130): `check` validates the `providers:` section (name without padding →
  `KEYS`, text values, an `api_url` and exactly one key source) and
  `resolve(config, profile)` decides the endpoint once: an explicit
  `api_url` (profile's over config.yaml's) with the key source of its own
  layer only, else the selected provider's URL, key and model (other
  layers' key sources and models dropped; a model in the selecting layer
  wins). Without `transcription.provider` it is `profiles.merge` as before.
  `Resolved` holds `selected`, `used`, and the used provider's `realtime_url`
  and `api_url`. `stream_url` decides by host, never by the provider's name,
  whether that provider may key a cloud stream engine: the host of its
  `realtime_url` (a vendor's host belongs to that vendor's engine; another
  host to the engine of the `api_url`'s vendor) or of its `api_url` must be
  the engine's vendor host (that of its default URL in
  `capabilities.STREAM_URLS`); else `ProviderError`, a start-up config
  error, never a swap to another layer's key. A separately set stream URL
  must be on a host the provider names. An explicit `api_url` (rule 1)
  behaves as without a provider. `provider_after_args()` in
  `talktype/app.py` runs after `parse_args()`: `given_options()` parses the
  command line again without defaults, so abbreviations and values equal to
  a default count as given; `--api` keeps only the key flags given with it;
  a key flag given without `--api` clears every other key source, whether
  or not the provider is used; and the final `--stream-engine` gets
  `stream_url`'s URL, except that an explicit stream-URL flag, even an
  empty or blank one, is never replaced (it then fails as "must be
  text"). `stream_url` compares hosts only (not port or scheme) and
  raises `ProviderError` for a URL that isn't text. `ProviderError`
  messages hold names, never values. Applied before `language.apply` by
  `with_providers()` in `talktype/app.py` (a config error, `--help` still
  works) and `usage.with_providers()` (a `ValueError`; `unused_providers`
  resolves each profile over the raw `usage.read_config`), which
  `talktype-profile` and `talktype-usage` use, so all three see the same
  settings.
- **`talktype/language.py`** — the [dictation
  language](README.md#dictation-language) on top of the profile (#139):
  `read` / `write` / `clear` of `~/.config/talktype/language.yaml`
  (`language: CODE` or `auto`), `apply` (merged after the profile by
  `load_config_file()` in `talktype/app.py` and by `usage.load_config`;
  `auto` unsets `transcription.language`; neither reads it with the
  profile `none`), and, from `capabilities`, `setup_for` (the engines a
  start runs, the installed extras counted through `installed`, which
  `tests/test_language.py` replaces), `check` (Nemotron's codes
  only), `choices` (what Emacs offers), `notes` (Parakeet ignores it,
  Nemotron has no slot for a stale code, Deepgram's `multi`, numbers off
  without one of `numerals.LANGUAGES`) and `line`, the
  `Language:` start-up line (`language_line()` in the app). The app's
  global `language_override` holds what the file said. `stale` names the
  engines that lack the language (the listing JSON, the switch output);
  `whisper_code` is a code as faster-whisper takes it (`en` for `en-GB`;
  None for `multi`, Deepgram's and Speechmatics' detection, #205),
  used by `whisper_language()` in the app and by `whisper_server.py`.
- **`talktype/translate.py`** — [translate to English](README.md#translate-to-english)
  (#262, `transcription.translate` / `--translate`): `can` / `problem`
  (by `capabilities.Capability.translates`: Whisper, `server-api`,
  `openai-api` only with `whisper-1`), `translations_url` (the OpenAI form's
  `/audio/translations`, which takes no language), `line`. In
  `talktype/app.py` `translate_without_streaming()` turns streaming off
  before `resolve_engines()`, `translate_problem()` is the start-up config
  error, `whisper_task()` adds `task="translate"` to every
  `whisper_model.transcribe` call, `transcribe_api` sends the `task` form
  field to a Whisper server (`whisper_server.py` passes it on), and numbers
  use `en` (`numbers_language`). `made_up(text, hosted, audio)` /
  `dropped(…, audio)` skip the phrase list when translating and
  `has_clear_speech(audio)`: loud for `CLEAR_SPEECH_S` (0.15 s, three 50 ms
  segments) in total, so one bump is no evidence, a quick "Danke" is,
  steady loud noise still is (the English text doesn't tell what was
  said); a translation the filter still drops keeps the pending audio
  (stop and retry paths) for the retry key;
  every caller passes its audio. `transcribe_api` requires the custom
  server's answer to carry `"task": "translate"` (else `RuntimeError`, the
  recording kept). `engines.choose(local_optional=…)` and
  `needs_local_model()` let an `api` final engine translate without the
  `local` extra; `provider_after_args` skips the stream host check with
  translate (streaming is off). The suites run in `tests/test_translate.py`.
- **`talktype/engines.py`** — which engines run (`choose`): a configured
  `stream_engine` or `final_engine` whose extra is missing falls back to
  an installed one (stream: nemotron, else parakeet, else whisper; final:
  whisper) with a warning naming the full `uv tool install` command;
  only a missing faster-whisper exits. Checks the extras with
  `importlib.util.find_spec`, without importing the engines. `final_engine`
  may also be `api` (`FINAL_ENGINES`; what it does is in the README's
  [Local streaming, the API after you stop](README.md#local-streaming-the-api-after-you-stop));
  `uses_api_after_stop()` and `api_endpoint()` in `talktype/app.py` decide
  where those requests go. A loader raises `ModelError` (a `SystemExit`)
  for a model that can't be downloaded or loaded; `load_engines()` passes
  its reason as a `ModelFailure`, which gets no install command (#118);
  only a load failure names the cache directory to remove.
- **`talktype/capabilities.py`** — each engine's and API provider's
  capabilities in one place (#137): `ENTRIES` (output word / phrase /
  correcting / after-stop, local or cloud, languages and detection,
  `cost_per_min` as of `PRICE_DATE` (a day, `YYYY-MM-DD`), `price_url`
  (the vendor's pricing page, every priced entry) and `api_docs_url` (its
  API changelog, every cloud entry but `compatible-api` and `server-api`;
  both read by the provider watch, #207), `balance`, `vocabulary_hint`,
  `verbatim_switch`: which filler switch the provider's request builder
  sends for `text.verbatim: false`, #188; metadata for the README table
  and `verbatim_line()`: the builders in `deepgram.py` and
  `elevenlabs.py` hard-code the parameter, given the bool `verbatim()`
  in `talktype/app.py`, and `tests/test_verbatim_requests.py` keeps the
  two in step),
  `for_api` (the provider from `api_url`, in `transcribe_api`'s order)
  and `capabilities_for` (the stream, final and retry entries a merged
  config uses, through
  `engines.choose`); `entry()` is one engine's entry for the app's
  settings. `cost_per_min()` reads the config's `cost_per_min:`
  overrides, which price the usage records (#138); `balance` is
  `balance.deepgram` for the Deepgram entries, `balance.elevenlabs`
  for the ElevenLabs ones and `balance.soniox` for Soniox's (#221). `hosted_provider` tells a hosted provider
  not running Whisper from Whisper (#155): the Whisper server, an
  OpenAI-compatible API, and OpenAI or OpenRouter with a `whisper-*`
  model (`whisper_model`; `whisper-1` without `api_model`).
  `tests/test_capabilities.py`
  checks the entries against the
  modules that build the requests, and `capabilities_for` against the app.
- **`talktype/credit.py`** — a cloud stream engine whose credit or quota is
  used up (#153; README's [When the cloud credit runs out](README.md#when-the-cloud-credit-runs-out)).
  Each provider's own module decides which of its errors that is, as a
  `quota` flag on its `Transcript` (and `realtime.RealtimeError.quota` for
  an HTTP 402 handshake; `elevenlabs.batch_quota`, `deepgram.batch_quota`,
  `gladia.quota_error`), with the doc page named in a comment. Shared here:
  `lacks` / `error_lacks` (words of a spent balance, never a rate limit:
  429, concurrency, "per minute", "retry in" exclude), `payment_required`
  (HTTP 402), `local_engine` (Nemotron if installed, else Whisper) and the
  status / log wording (names only, never a key or text). In
  `talktype/app.py`, `RealtimeSession._fail` sets `quota` (from the
  transcript or `RealtimeError`), shows `⚠️ CREDIT` and plays no error beep;
  `transcribe_and_paste` then calls `rescue_credit()` before the API
  "asking" branch and the retry-key failure path: `switch_to_local()` loads
  the engine on demand (`load_nemotron`, `load_whisper_late`; the other
  one if it fails; `None` if both, and then the old failure path runs),
  sets `config.stream_engine` (a cloud one) to it for the rest of the run
  and `credit_local` (the engine the retry key then uses, Nemotron maybe
  being the only one loaded); `final_engine` (`api`) follows only if the
  API is the vendor that ran out (`capabilities.same_vendor`, by host: the
  stream's `vendor_hosts` or the vendor's batch-host test in
  `BATCH_VENDOR`, `speechmatics.is_speechmatics`, `deepgram.is_deepgram`,
  `elevenlabs.is_elevenlabs`; the WebSocket host validation is
  unchanged; the batch path, where the API itself refused, always), and
  `transcribe_locally()` transcribes the whole recording, of which
  `streaming.aligned_rest` writes the words not typed. `rescue_credit`
  returns False (STREAM FAILED, recording kept for the retry key) when the
  local engine hears nothing, only what `dropped()` calls made up, or when
  `aligned_rest` finds no boundary (None). `aligned_rest` accepts only a
  tight span (`_span_ends`): typed words in order, the last matched, at
  most `max(1, len(typed) // 5)` transcript words skipped and as many
  typed words unmatched, no skipped word ending a sentence, the span
  starting within that many words of the transcript's start, the first
  typed word allowed to be missing; all matches must end at one word and
  the last typed word must not occur again after it. So "22" against
  "twenty two" passes only in a long phrase, and a phrase stitched from
  other sentences never does. The search is bounded: a best-first search
  over matched words (heap on typed words used, then lost + skipped), a
  state dominated by one with no more lost and skipped words at the same
  (typed words used, last index) dropped, a stop at a second distinct end,
  and `ALIGN_MAX_STATES` expansions (and `ALIGN_MADE_PER_STATE` times as
  many queued) before it gives up with None, so a few minutes of agreeing
  text is a few hundred states and a pathological one keeps the recording.
  `rescue_credit` catches any exception from the alignment, `MemoryError`
  too, logs its type and returns False, so the pending audio is cleared
  only after a rescue that worked. The batch APIs raise
  `CreditExhausted` (a `RuntimeError`, the old message), which
  `transcribe()`, the retry key and the empty-stream recovery turn into the
  same switch (`transcribe_api_or_local`).
  `transcription.credit_fallback` / `--credit-fallback` (#238): `local`
  (default; `true`), `error` or `off` (`false`, `--no-credit-fallback`),
  normalised by `credit.mode` in `parse_args()` (else a config error naming
  the three) and read with `credit_mode()` (`credit_fallback_on()` is
  `local`). The status carries the provider's message: `credit.reason`
  scrubs it (given secrets, URLs, `key=`, key-like runs; the session's
  `_secret` and `credit_secrets()`, the API key), `status_detail` /
  `error_detail` shorten it into 50 characters, `now <engine>` always kept;
  `RealtimeSession._fail` stores it as `credit_why`. Under `error`:
  `_fail` shows `❌ CREDIT` with a beep and `block_credit()` records the
  engine (stream) or host (batch: `refuse_credit`, which also puts the
  status on `CreditExhausted.detail`) in `credit_blocked`; no switch, no
  asking the API after the stream; the recording stays for the retry key,
  also when words were typed already (the `CreditExhausted` handler of
  `transcribe_and_paste` returns before the pending audio is cleared);
  `credit_refusal()` (the record key's `on_press`, before `RecordKey`
  moves) refuses a dictation that needs that account until restart: its
  stream engine, or a batch pass it can't finish without
  (`batch_is_mandatory()`: the API mode, or `final_engine: api` beside
  Whisper or Parakeet). Beside Nemotron or a cloud stream the API is only
  a backup: `backup_refusal()` is checked when the stop is about to call
  it, which then sends no request, shows `❌ CREDIT` and keeps the
  recording. The retry key is never refused and shows `❌ CREDIT` for a
  refusal. `tests/conftest.py` resets `credit_blocked`.
  **The profile follows the engine (#246,
  `transcription.credit_fallback_profile`, default `credit.DEFAULT_PROFILE`
  `local/nemotron`, `none` off):** `switch_to_local` calls
  `switch_credit_profile(kind, source)` after the in-process switch: it
  links the profile with `profile_cli.use` (shared code, atomic rename, no
  subprocess, **never `restart`**), only if `profile_owns[kind]`
  (`stream` or `batch`): `load_config_file` records `profile_keys` (the
  linked profile's `transcription` keys) and `profile_linked` (not
  `--profile` / `$TALKTYPE_PROFILE`), `parse_args` decides
  `profile_owns` through `decide_profile_owns(given_options, args)` and
  `credit.profile_selected` (stream: `stream_engine` set by the profile,
  no flag; batch: the profile's `api_url`, or its `provider` while
  config.yaml (`base_keys`) sets no `api_url`; never `mode` or
  `final_engine`; no `--api` or key flag, `credit.KEY_FLAGS`). It also
  records `profile_link` (the link's target at start) and `cli_values`
  (the stream flag, engines and `--api` the command line gave). A switch
  needs `link_unchanged()` (a `use --no-restart` since is the user's) and
  `fallback_start_problem(name)`, side-effect-free: the profile over
  config.yaml (`providers.resolve`) and the language override, the engine
  names, key settings as text, `engines.choose` with the installed extras
  (skipped for an API-only start: `--api`, or `mode: api` with an
  `api_url`); the same check is the start-up warning. It never raises: an
  unexpected error is a problem named by its type, so the start and the
  rescue go on. `base_keys` holds only keys with a set value
  (`providers._is_set`), as the resolver counts a base `api_url`. `credit_profile_name()` keeps a parsed `None` as off
  (the default only for a missing attribute). A failure (`SwitchError`, a
  profile the next start rejects) only logs
  `credit: profile not switched: …`; `credit_profile_problem()` is the
  start-up warning in `print_banner` (only when `profile_owns`). The log
  line is `credit.profile_line`, the status `status_detail(…, profile)`
  (`; profile NAME` replaces `; now ENGINE`). `tests/conftest.py` resets
  `profile_owns` so no test touches a real link. `talktype.el`'s watch
  sees the rename (ERT test).
  `tests/test_credit.py` (pure, per provider)
  and `tests/test_credit_session.py` (fake sessions);
  `tests/test_credit_profile_pure.py` and `tests/test_credit_profile.py`
  for the profile. **Written from the
  docs, never run against an account without credit.**
- **`talktype/comparison.py`** — the README's engine comparison table
  ([Choosing an engine](README.md#choosing-an-engine), #140), generated
  from `capabilities.ENTRIES` (plus `engines.ENGINE_EXTRA` and
  Nemotron's codes) between the `BEGIN` and `END` markers. After changing
  an entry, `uv run python -m talktype.comparison README.md` rewrites it;
  `tests/test_docs.py` fails while the README differs, and checks that
  `docs/providers.md` shows the README's sample profiles unchanged and
  that each runs the engines its name says.
- **`talktype/usage.py`** — the [usage and cost](README.md#usage-and-cost)
  (#138): `record` and `append` write one line per engine use to
  `~/.cache/talktype/usage.jsonl` (0600 in the 0700 directory; kind
  stream / final / retry, engine, provider, model, seconds, the price per
  minute then; no key, no text); `summary` and `render` add them up per
  provider by day and month; `settings` checks the config's `usage:`
  section (balance keys, `low_balance`), `balances` and `low_balances`
  query `talktype/balance.py` (Deepgram's projects and balances with a
  `billing:read` key, ElevenLabs' subscription, Soniox's
  `/v1/organization/balance` with an organization-permission key: a 403
  is a line naming the permission, invoice billing an error, an exhausted
  balance a note; `settings` takes `soniox_key_*`, else the Soniox stream's
  `api_key_*`; OpenAI and Mistral are console only), `warn_at_start` in a thread of its own;
  `balances` and `low_balances` ask the providers in parallel
  (`_in_parallel`: one daemon thread each, key command included, so a
  blocked key store never delays the interpreter's exit; output order
  fixed), the queries share one `requests.Session` each,
  `balance.ProjectCache` keeps Deepgram's project ids for
  `PROJECTS_MAX_AGE_S` (listed again on 403/404, when older, and on
  `--refresh`), and `balances.json` (`read_balance_cache`,
  `remember_balances`, `usage.balance_cache_s`, `--refresh`; #226) shows
  young balances with their age. Each entry carries a `scope`, a hash of
  the provider, the key settings (command or variable name, never a
  value) and the Deepgram project: another profile's balance is neither
  shown nor offered as last known; `tests/conftest.py` points
  `balance.cache_dir` at a temporary directory;
  `unused_providers` (#159) names the providers the profiles use
  (`profile_cli.available`, each merged over config.yaml without the
  active profile or language file) with no usage in the listed days and
  no balance line, never `local` (`--json`: `unused`); `main` is the
  `talktype-usage` command, which reads config and profile itself, as
  profile_cli does, without the app. In `talktype/app.py`,
  `record_usage` writes a record and never fails the dictation:
  `transcribe_api` counts each answered request (`kind` final or
  retry), `record_dictation` (in `transcribe_and_paste`'s `finally`) a
  cloud stream's `seconds_sent`, a local stream, or a local final engine.
  `tests/conftest.py` points `usage.usage_file` at a temporary file, so
  no test writes the real one.
- **`talktype/usage_compare.py`** — `talktype-usage --compare` (#227,
  README's [Compare with the provider](README.md#compare-with-the-provider)):
  the providers' own usage per UTC day beside the records. `soniox`
  (`/v1/usage/summary`, `total.cost_usd` per day, Bearer) and `deepgram`
  (`/projects/{id}/usage/breakdown?endpoint=listen`, `hours` × 3600, a
  key with the usage scope; a refusal says so) return `{day: Billed}` or
  raise `BalanceError`; `own` sums a provider's records by UTC day,
  `lines` words each day. Soniox's figure is dollars and TalkType's is
  minutes × the recorded price (an estimate, a `cost_per_min` override may
  be low), so a surplus is "billed above that estimate", never attributed
  to another machine; only Deepgram's audio time says "not from this
  machine". Records name no project, so a Soniox figure (one key, one
  project) and Deepgram's with `deepgram_project` set are `scoped`: shown
  beside the all-project estimate, no match or gap claimed. The window ends on the UTC day. ElevenLabs, OpenAI and
  Mistral are `NO_API`. `usage.compare` reads the keys
  (Soniox: `usage.soniox_usage_key_*`, a project key, else the stream's
  `api_key_*` via `_soniox_stream_key`, not under `mode: api` or an
  `api_url`, where it is the API's key; never the balance's organization
  key `soniox_key_*`; Deepgram's billing key and project) through
  `key_for(..., compare=True)` and `_ask`, asks the providers through `_in_parallel` and never puts a key
  into a line; `talktype-usage-compare` in `talktype.el` passes
  `--compare` (not with the prefix argument).
- **`talktype/streaming.py`** — which words of a growing transcript are safe to
  type (stable prefix, sentence cut, remainder) and which form the
  unsettled tail (`tail`), and where the final pass after streaming starts
  (`final_pass`: from the open sentence for Whisper and Parakeet) and
  what it adds (`final_remainder`, `shares_words`); `Pause`, decoded audio
  without words, after which Nemotron releases a held number;
  engine-independent. Both stream engines report word start times
  (Whisper's passes ask faster-whisper for `word_timestamps`), so
  `StreamingSession` moves its offset to the open sentence for either.
- **`talktype/interim.py`** — interim words typed ahead of the final
  outside Emacs (`transcription.type_interim`, #186; Gemini's rule since
  #175/#179, moved here): `agreed` (the words two interim results agree
  on, the last one included), `completion` (an interim's words after the
  finals', "" for one that lags), `aligned` (where typed words end in a
  contradicting final) and `Segment`, the state for engines whose interim
  covers the audio since the last final (Deepgram's `is_final`,
  ElevenLabs' committed transcript; a word ending in `-` is never typed):
  typed words the final doesn't cover carry into the next segment
  (`carry`; `covered` drops only the next words that repeat them, by
  letters or as a `similar` revision, never other words; `beyond` keeps
  what a final splitting words differently leaves), an empty final
  carries nothing, a contradiction sets `uncertain`, the log line holds
  counts only.
  `deepgram.Transcript` and `elevenlabs.Transcript` hold one (`type_interim`,
  `catch_up`); `gemini.Transcript` uses the functions per turn. In
  `talktype/app.py` the route decision (`_decide_typing` at the first
  interim, `_typing_decision` on the paste thread, `write` taking the hint,
  `uncertain_end`) lives in `DeepgramRealtimeSession`, which ElevenLabs
  and Gemini inherit; `_typing_option` (Gemini: `type_interim`, else
  `gemini_type_interim`) and `_is_interim` are per engine.
- **`talktype/numerals.py`** — `text.numbers`: spoken numbers as digits through
  text2num's `alpha2digit`, in `transcription.language` (`LANGUAGES`: en,
  de, fr, es, pt, it, nl, the ones whose `CONNECTORS` and `ATOMS` are
  listed; off otherwise, also where the installed text2num rejects the
  language: said once on stderr; `SUFFIXES` are atoms that are only parts
  of words, Italian's elided "trent|otto"; `may_continue` tries every way
  of taking a cut-off word apart; an ordinal alone ("vigésimo", "first")
  and a whole scale word ("milioni") are held like a number word;
  `LONG_SCALE`: under `pt-PT` a number with bilião/biliões/trilião/
  triliões stays words, `apply` converting the text around it).
  `Stream` holds back the number words and
  connectors at the end of a piece, and a cut-off word that may still
  become one, so streamed output equals converting the whole text;
  `Chain` feeds it into the replacements stream. `release()` writes what
  is held after a pause (`NemotronSession`, once `streaming.Pause` counts
  `NUMBER_PAUSE_S` of decoded audio without words); the stream goes on. `talktype/app.py` writes through `written_form()` (whole texts) and
  `text_stream()` (pieces): numbers first, then replacements.
- **`talktype/replacements.py`** — the config's `replacements:` (heard → written),
  applied to streamed and final text before it is written; `Stream` holds
  back only words that may still match, and `Stream.preview` shows a tail
  with them without changing the stream. The
  [vocabulary](README.md#vocabulary) is read by `read_vocabulary` and
  turned into replacements `lower(term) → term` by `vocabulary`;
  `build_replacer()` in `talktype/app.py` merges both, the replacements
  winning, and `config.vocabulary` keeps the terms themselves. With
  `text.hotwords`, `load_hotwords()` turns them into Whisper's `hotwords`
  (`engines.whisper_hotwords()`: whole terms within the prompt budget),
  passed to every `whisper_model.transcribe` call (`tests/test_hotwords.py`
  checks the source for that).
- **`talktype/hotkey.py`** — `PressGate` (ignores key auto-repeat) and `RecordKey`
  (the record modes); no pynput or X11 dependencies.
- **`talktype/autostop.py`** — `AutoStop`, when a recording stops by itself
  (silence, maximum length, warning, held key), and `LoudnessMeter`, speech
  in the audio fed block by block; no pynput, X11 or sounddevice dependencies. A watchdog thread in
  `talktype/app.py` asks it once per second and stops through the record
  key's stop path, never from the audio callback. Also `peak_level`
  (the loudest 50 ms segment, as `has_speech()` measures it) and
  `silence_reason`, the cause in every NO SPEECH line. `DecodeWatch`
  (#124) is `NemotronSession`'s diagnostic: from each batch of audio fed
  and whether it gave words it returns the log lines (first sound and
  first word delays, a run of `LOUD_RUN_S` loud audio without words, loud
  audio after the last word at `finish()`); seconds and levels only, no
  text, no audio kept; times come from `stream_clock`.
- **`talktype/undo.py`** — `LastDictation`, what the undo key removes: the last
  dictation's routes, kitty window, the text written (after
  replacements; its length is the DEL count, a line break refuses),
  keys pressed since, and the refusals; no pynput or X11 dependencies.
  `talktype/app.py` runs the whole undo under `state_lock` in a thread of its
  own, off the key listener; `emacsclient` gets the text, so
  `talktype-undo-last` refuses another dictation.
- **`talktype/apiprompt.py`** — the form of an OpenAI-compatible API request
  (`is_openai`, `form`) and the [vocabulary](README.md#vocabulary) as its
  hint (`fields`: `prompt` or Mistral's `context_bias`). `transcribe_api`
  in `talktype/app.py` sends `form(…, api_vocabulary_terms(), api_prompt())`,
  empty unless `text.api_vocabulary` or `text.prompt`; `bench/asr_compare.py`
  (engines `api`, `api-vocab`) sends the same form to measure the hint.
  `text.prompt` (#192, README's [Prompt](README.md#prompt)) goes into the
  same `prompt` after the glossary (`prompt_text(terms, prompt)`): whisper
  reads a prompt's end, so the prompt, `clipped` to its last whole words
  within `PROMPT_CHARS`, stays whole and the terms get the room left;
  Mistral gets none. In the app `api_prompt()` is the text,
  `whisper_prompt()` the clipped one for every `whisper_model.transcribe`
  (`initial_prompt`) but the streaming pass (typed unchecked) and the
  custom server's `prompt` field (`whisper_server.py` passes it on);
  `made_up()` also drops a transcript that `echoes` the prompt (a run of
  two or more of its words, Whisper's answer to near-silence); `RealtimeSession._prompt` sends it
  (`realtime.session_update` drops it for `gpt-realtime-whisper`), and
  `prompt_line()` is the `Prompt:` start-up line (lengths, never the
  text). `capabilities.Capability.takes_prompt` marks the engines that
  get it (the `text.prompt` column); `tests/test_prompt.py`.
- **`talktype/keynames.py`** — key names as `get_hotkey` accepts them
  (`hotkey_name`, X keysym names such as `XF86Tools`) and their labels;
  shared by `talktype/app.py` and `setup_wizard.py`, so the wizard can name a
  key without importing the app.
- **`talktype/emacssocket.py`** — which Emacs server sockets to try
  (#151): `socket_dirs` (`$XDG_RUNTIME_DIR/emacs`, `$TMPDIR/emacs<uid>`),
  `sockets_in` ("server" first; only the user's sockets in a directory
  that is the user's and closed to others, as emacsclient checks),
  `candidates` (the config's `emacs_socket` alone, else
  `EMACS_SOCKET_NAME`, then the sockets found, each socket file once by
  `resolve`; `[None]`, emacsclient's default, if none), `name` (for
  logs), `client_socket` (an emacsclient's `-s`, else its own
  `EMACS_SOCKET_NAME`, as given), `client_dirs` and `client_path` (that
  socket seen from the client: its environment's socket directories, a
  relative path from its cwd; `client_socket_file()` in `talktype/app.py`
  reads both from /proc) and `resolve` (the socket file a name or path
  means, for comparing). In
  `talktype/app.py`, `emacs_route()` takes the first candidate whose
  `(emacs-pid)` is the frame's `_NET_WM_PID` (or, in kitty, the
  `emacs -nw` or the emacsclient's server), sets `emacs_socket_used`,
  which every later `emacsclient()` call uses, and `emacs_frame` (the
  recorded GUI frame, where `emacs_begin()` opens the dictation, logging
  when no frame has that id), and raises `EmacsNotWritten` for an Emacs
  whose server it doesn't find, clearing both. Otherwise both stay until
  the next Emacs is found (the undo key needs them). `write_text()` closes
  the region with `emacs_end()`, retried like a session's `end()`.
- **`talktype/emacstext.py`** — the filesystem part of keeping dictated
  text out of emacsclient's argv (#158; behaviour in the README's
  [Emacs section](README.md#emacs)): `emacs_text_dir` (the private
  directory, its parent checked by `safe_parent` / `parent_ok`, the
  `mkdtemp` `fallback_dir` removed at exit by `clean_up`), `write` (a
  0600 file, after `prune` of the files older than `MAX_AGE_S`) and
  `remove_files`. No pynput, X11 or sounddevice, so `tests/test_emacstext.py`
  runs headless. `emacs_text()` in `talktype/app.py` turns a path into the
  `(talktype-read-file …)` expression; `emacsclient()` removes the files
  after an answer, not after a timeout; `tests/conftest.py`'s
  `readable_emacs_text` shows the text in the expression again for tests.
- **`talktype/modifiers.py`** — parses `xinput --query-state`,
  `xinput --list --short` and `xmodmap -pm` (`keys_down`,
  `other_keyboards`, `modifier_keys`, `stuck`, `FALLBACK` keycodes).
  `release_stuck_modifiers()` in `talktype/app.py` runs after every
  `xdotool type` and `key` (`x_keys()`, also after a timeout) and
  releases modifiers left down on "Virtual core XTEST keyboard" with
  `xdotool keyup <keycode>`, except those another keyboard has down too
  (`held_keys()`: the user still holds them; `--clearmodifiers` pressed
  them back on XTEST). xinput and xmodmap are optional (`XINPUT`,
  `XMODMAP`). Before the keys go out (#194), `ready_for_keys(focus)`
  runs `wait_for_modifiers()`, then activates `target_window` (the final,
  re-paste and retry paste) or raises `FocusLeft` if the focus moved (a
  streamed chunk, #181); it is the one choke point of `stream_write`'s
  type route, `paste_into_terminal`, `send_paste_keys` and `paste_now`'s
  typing. `held_modifiers()` (`held_keys()` through `modifiers.stuck`) is
  polled every `MODIFIER_WAIT_S` by `modifier_clock` (tests set both); at
  `MODIFIER_WAIT_MAX_S` one `[keys]` line and `FocusLeft`, which the
  sessions stop on and the final, re-paste and retry paths report as
  `⚠️ FOCUS` (`report_unpasted`), the text kept in the history; the
  status names the held key (`focus_moved_detail(str(error))`). A
  modifier bound as one of TalkType's own keys (`own_keysyms()`, the
  `HOTKEY_OPTIONS`) is not waited for. The re-paste key's wait runs on the
  key listener, as its paste does. Without xinput nothing waits.
- **`talktype/parakeet.py`** — NVIDIA Parakeet TDT through onnx-asr (extra
  `parakeet`); re-transcribes the recording on each streaming pass.
- **`talktype/nemotron.py`** — NVIDIA Nemotron streaming through onnxruntime-genai
  (extra `nemotron`); each 560 ms chunk is decoded once, no
  re-transcription.
- **`talktype/realtime.py`** — OpenAI's Realtime API in transcription-only
  mode for `stream_engine: openai-realtime` (extra `realtime`, websockets):
  the events sent (`session_update`, `append`, `commit`), `Resampler`
  (16 kHz float blocks to 24 kHz, block-wise equal to the whole), `pcm16`,
  `Transcript` (server events to text in the order spoken: turns by
  `input_audio_buffer.committed`, a later turn waits for the ones before)
  and `connect` (the only part needing websockets, imported on call).
  `RealtimeSession` in `talktype/app.py` sends from its own thread,
  receives in another and writes like `NemotronSession`; with
  `final_engine: api`, `needs_local_model()` is false and no Whisper loads.
  Every cloud session logs one `timing ENGINE:` line at the end of
  `finish()` (#189, README's "Cloud streaming: where the time goes"):
  `_mark(step)` keeps the first time of each step after the record key
  (the session's start; the line shows milliseconds), from `stream_clock`
  (talktype.app's own clock, which tests replace; never
  `time.monotonic`), and `_timing_line()` words it: steps and amounts
  only, never text, the key or the URL. `finish()` logs it in a `finally`
  around `_finish()`, so an exception still leaves the line.
  `SETUP_ANSWER` says where an engine waits for the server's answer:
  `"ready"` (Mistral's `session.created`, in `_ready`) or `"setup"`
  (Gemini's `setupComplete`, in `_setup`). `StreamingSession.write`
  marks `first written` for a session with `_times` (the cloud ones; the
  local sessions share `write` and have none).
- **`talktype/mistral_realtime.py`** — Mistral's Voxtral Realtime for
  `stream_engine: mistral-realtime` (same extra): `url` (the model in the
  query), `session_update` (16 kHz `pcm_s16le`, `target_streaming_delay_ms`,
  language, `context_bias`), `append` (at most one second per message),
  `end`, `valid_delay`, and `Transcript` (deltas are final and written as
  they arrive; `transcription.done` ends it). No SDK: the connection is
  `realtime.connect`. `MistralRealtimeSession` in `talktype/app.py` is
  `RealtimeSession` with these hooks (`_url`, `_setup`, `_appends`,
  `_last`) and releases a held number after `NUMBER_PAUSE_S` of audio sent
  without words (`_sent`, `_heard`). `engines.CLOUD` lists the cloud engines.
- **`talktype/deepgram.py`** — Deepgram Nova-3 for
  `stream_engine: deepgram-realtime` (same extra) and its pre-recorded
  endpoint for the retry: `stream_url` (the settings in the query:
  model, language or `multi`, linear16 at 16 kHz, interim results,
  smart_format/endpointing/utterance_end_ms defaults a URL may change,
  `keyterm`; `NO_FILLERS`, `filler_words=false`, as a default when not
  `verbatim`, in `listen_url` too, #188), `media` (binary messages, at most one second, never empty),
  `close_stream`, `Transcript` (only `is_final` results are written;
  `interim` keeps the latest interim result; `UtteranceEnd` ends a turn,
  `speech_final` doesn't (300 ms); the Metadata after CloseStream ends it),
  `keyterms_that_fit` (50 terms, 1000 characters),
  `is_deepgram`, `listen_url` and `transcript` (the pre-recorded answer).
  `DeepgramRealtimeSession` in `talktype/app.py` is `RealtimeSession` with
  these hooks plus `_connect` (`realtime.connect(..., scheme="Token")`);
  `_setup` returns None (nothing to send). `transcribe_deepgram` posts the
  WAV as the body with `ApiKey.auth(scheme="Token")`.
- **`talktype/elevenlabs.py`** — ElevenLabs Scribe v2 Realtime for
  `stream_engine: elevenlabs-realtime` (same extra, #134) and its batch
  API for the retry: `stream_url` (the settings in the query: `model_id`,
  `pcm_16000`, `commit_strategy=vad`, `language_code` as the language
  part of the code, the `vad_silence_threshold_secs` default a URL may
  change, `keyterms` within `keyterms_that_fit`: 100 terms, 1000
  characters; `NO_VERBATIM`, `no_verbatim=true`, as a default when not
  `verbatim`, #188), `chunks` (base64 in JSON, at most one second), `commit`
  (an empty chunk with `commit: true`), `Transcript` (committed
  transcripts are written, each ending a turn; `interim` keeps the latest
  partial one; the error message types in `ERRORS` end the stream,
  `auth_error` sets `refused`; after the last commit an empty committed
  transcript is the answer, a non-empty one only `settling` for `grace`
  seconds by the `now` clock, since a VAD commit may cross the last one),
  `is_elevenlabs`, `form` (not `verbatim`: `BATCH_NO_VERBATIM`, also
  `tag_audio_events=false`), `batch_keyterms`, `error_message` and
  `transcript` (the batch answer). `ElevenLabsRealtimeSession` in
  `talktype/app.py` is `DeepgramRealtimeSession` (the partial transcript
  as the Emacs tail) with these hooks plus `_connect`
  (`realtime.connect(..., header="xi-api-key")`); a `threading.Timer`
  wakes `finish()` when `ELEVENLABS_FINAL_GRACE_S` is over, and
  `_closed_complete` takes a clean close (not a receive error) while
  settling as the end. An end by the grace sets `Transcript.uncertain`
  (`uncertain_end` on the session), and `transcribe_and_paste` then keeps
  the recording for the retry key. `elevenlabs.UNSUPPORTED` URL
  parameters (`entity_redaction`, `transcript_edit`) are a config error:
  TalkType types the committed text as it is.
  `transcribe_elevenlabs` posts the multipart form with
  `ApiKey.auth(header="xi-api-key")` and no redirects (requests would
  carry the header to another host).
- **`talktype/gemini.py`** — Google's Gemini Transcribe Live for
  `stream_engine: gemini-realtime` (#171, same extra; behaviour in the
  README's [Gemini section](README.md#gemini-transcribe-live-text-per-phrase-a-live-tail-in-emacs)):
  `stream_url` (the URL **without** the key: what logs may name),
  `connect_url` (with `?key=`, handed only to the connection),
  `setup` (model, `responseModalities: TEXT`, `inputAudioTranscription`
  with `languageCodes` from `language`, which completes a bare code to
  BCP-47 via `REGIONS`, and `customVocabulary` within
  `vocabulary_that_fit`: 1000 terms), `chunks` (base64 in JSON, 100 ms),
  `end` (`audioStreamEnd`), `too_long` (`SESSION_LIMIT_S`: a session
  lasts ten minutes; `recording.max_s` must stay `SESSION_MARGIN_S`
  below it, for connect and setup) and `Transcript`
  (after the end, `flush()` completes the finals from the latest interim,
  which is cumulative while the server's final text may stop at the first
  pause, #173: `completion(finals, interim)` gives the interim's words
  after the finals' words (case and punctuation aside), or None, which
  writes nothing and sets `uncertain` (#177: an interim that runs out
  before the finals' words lags behind them, nothing missing, `""`, not
  None; `_continues` is the strict form `feed` uses to drop a stale
  `last_interim`); once, only when answered (by a
  turn's end or a wait: a wait completes too and stays `uncertain`, the
  recording kept for the retry key), never after a failure (`failed`,
  set by the session's `_fail`); `log` (`log_stream_safely`) names word
  counts for the completed and the uncertain case, no text;
  **Per turn (#175):** the interim restarts in each turn, so
  `Transcript` keeps `turn_finals` / `turn_words` / `turn_prev`, reset at
  a turn's end (`generationComplete`, `turnComplete`, a
  `voiceActivity.type` `ACTIVITY_END`, `voiceActivityType` as a fallback;
  the answering end keeps them for `flush()`), and
  `completion` compares the interim with the current turn's words only.
  `_turn_end()` first writes the interim words after the turn's finals
  (`_completion()`, also `flush()`'s rule: a mismatch sets `uncertain`),
  then resets, and every turn end returns the `("", True)` marker, so held
  numbers and replacements are released at that boundary. An
  `ACTIVITY_END` ends a turn only once its final has arrived
  (`turn_finals` non-empty): before it nothing resets, so the turn's
  interim and typed words stay for the final.
  The live server sends `voiceActivity` top level, usually as a message of
  its own with an empty `serverContent`, `ACTIVITY_START` the same way
  (it changes nothing); `feed` handles it **after** the message's
  `serverContent`, so an `ACTIVITY_END` next to a final never resets the
  turn before that final is written.
  `setup(..., silence)` adds `realtimeInputConfig.automaticActivityDetection`
  (`END_SENSITIVITY_HIGH`, `silenceDurationMs`) for
  `transcription.gemini_silence_ms` (`DEFAULT_SILENCE_MS` 300; 0 / null
  or anything but a positive whole number, `silence_ms()`, sends nothing).
  With `type_interim` (`transcription.type_interim`, or its older
  name `gemini_type_interim`,
  off) `_type_stable` writes the interim words the last two interims
  agree on (`agreed`, #179: the last word too, unlike
  `streaming.stable_prefix`), never retracted, in the interim's form (case
  and punctuation of the final are not applied to them), and a final
  writes only its words after the typed ones. A final that contradicts
  them sets `uncertain` and is aligned (#179): `aligned` keeps the
  boundary where the final's letters equal the typed ones (a word split or
  joined), else takes as many final words as were typed, moved to just
  after the last typed word if the final has it within two words; the
  final's words after that are written and become `turn_words`
  (`turn_aligned`), so later finals of the turn continue them, and the
  turn's end aligns its interim with them the same way; a final with
  fewer words than that waits for the next. A log line of counts.
  `GeminiRealtimeSession` decides the route once, never on the receiver
  thread or under `self._changed`: at the first interim `_decide_typing`
  reads a route a write already chose, else queues an `_Update(decide=True)`
  and the paste thread's `_typing_decision` calls `_decide()` (one
  `choose_route()`, kept as `_hint` and also what the tail-only branch of
  `_paste_loop` uses), then sets `type_interim` (not on `emacs` or `none`).
  `write` hands `_hint` to the first write only when typing was asked for
  (`_typing_asked`) or the hint is `emacs`; without typing, a tail-only
  update's non-Emacs hint is not taken (that route is chosen at the first
  write, after the focus check), and a tail-only update still pins no
  kitty window before the focus check.
  Interims arriving before the decision type nothing until it is made;
  then `_typing_decision` writes `Transcript.catch_up()`, the agreed
  words of the last two interims (`turn_before`, `turn_prev`), at once.
  `inputTranscription` is final and written, `interimInputTranscription`
  is `interim`, `turnComplete` / `generationComplete` end a turn and
  answer only once text arrived after the end message (a turn end of
  earlier speech doesn't); the docs leave open what follows
  `audioStreamEnd`, so `grace` after a final piece, `quiet` (counted from
  `end_sent` or the latest text) and a clean close while settling
  (`close_settling`) end it with `uncertain` set, which keeps the
  recording for the retry key; `language` gives `[]` for `auto`).
  **The key is in the URL's query, so it must never reach a log line,
  error, status or usage record**: `realtime.connect(..., in_url=True)`
  sends no key header and words its errors with `redacted(url)` (no
  query), `GeminiRealtimeSession._url()` is the keyless URL, and
  `scrub` cuts the session's own key (`Transcript.secret`, any length),
  `key=` and key-like runs from server errors and failure texts;
  `tests/test_gemini_session.py` fails if the key shows in the output, a
  status, a close reason, an error or the usage file, with the real client
  too. `GeminiRealtimeSession` in `talktype/app.py` is
  `ElevenLabsRealtimeSession` with these hooks plus `_setup` (sends the
  setup and waits for `setupComplete`, `GEMINI_SETUP_S`), `_last_sent`
  (after the end message was sent: `end_sent` and the quiet timer;
  `RealtimeSession._run` calls it) and `_closed_complete`.
  **No 2 s wait after a done turn (#177):** `turn_ended` is set by a turn's
  end that closed text (`text_since_end`: an interim or final arrived since
  the previous turn end; a late end for earlier speech after a new phrase
  began does not count) and cleared by any interim or final and by an
  `ACTIVITY_START` (new speech). `committing()` with `turn_ended` sets
  `short_wait`: `done()` then answers after `done_quiet`
  (`GEMINI_DONE_QUIET_S`, 0.6 s, from `end_sent()`; `None` means `quiet`),
  **not** `uncertain`, instead of the quiet/grace, and logs one count-only
  line (`turns`, finals' words; no text, no key). Any text in that time
  clears `short_wait` and the normal waits and completion apply, so a late
  final without an interim is still written. An empty or whitespace-only
  `inputTranscription` is no text: it neither settles nor answers.
  `_last_sent` wakes `finish()` at both delays. The start-up
  line warns when `max_s` is 0 or above `SESSION_LIMIT_S` less
  `SESSION_MARGIN_S`.
- **`talktype/speechmatics.py`** — Speechmatics real-time for
  `stream_engine: speechmatics-realtime` (#201, same extra) and its batch
  jobs API for the retry: `start_recognition` (the first message: 16 kHz
  `pcm_s16le`, `model`, not the deprecated `operating_point`; the
  language part of the code; `enable_partials`, `max_delay`
  (`DEFAULT_MAX_DELAY` 1 s, `valid_max_delay` 0.7-4), an
  `end_of_utterance_silence_trigger` of `END_OF_UTTERANCE_S`,
  `additional_vocab` within `vocab_that_fit` (1000 terms of at most six
  words) and, not `verbatim`, `transcript_filtering_config.remove_disfluencies`,
  #188); `MULTI_MODELS` (melia-1, oak-1) get `language: multi` and none of
  max_delay, vocabulary, disfluency removal or end of utterance, which
  they refuse (melia-1 closes with 1003 on max_delay, live 2026-12);
  enhanced and standard take one language (real-time detects none), so
  `effective_model` runs `AUTO_MODEL` (melia-1) without one or with
  `multi`: a language override `auto` never stops the service (#205
  review); capabilities' entry has `auto_language: multi` at melia-1's
  price, and `_entry` drops hint and switch for the effective multi model.
  `_language` keeps a bilingual pack (`BILINGUAL_PACKS`, `cmn_en`) and
  sends a locale's language (`de` for `de_DE`); `job_config` sends `auto`
  for `multi` with enhanced or standard; `REGION_HOSTS` are the
  vendor hosts `capabilities.vendor_hosts` gives `providers.stream_url`. `chunks` (binary, at most a
  second; the server counts them as seq_no), `end_of_stream(last_seq_no)`,
  `Transcript` (`AddTranscript` is written, a space before it unless it
  starts with punctuation; an empty one writes nothing and ends no
  `interim.Segment` stretch; `AddPartialTranscript` is `interim`;
  `EndOfUtterance` ends a turn; `EndOfTranscript` after `committing()`
  answers, and, as it sometimes never comes, once `end_sent` and a final
  arrived `done()` also answers `covered_grace` after a final whose
  `end_time` reaches the audio sent (`END_MARGIN_S`) or `grace` after the
  last final, setting `uncertain` and logging one line of counts; without
  a final only EndOfTranscript or the deadline ends it; `AudioAdded` sets `acked`; `Error` sets `error` (reason and
  type, key-like runs cut) and, for `not_authorised`, `refused`;
  `Warning` is logged by its type only). Batch: `is_speechmatics`,
  `batch_url` (`/v2/jobs/?wait=BATCH_WAIT_S&format=txt`, the synchronous
  form), `job_config` (`auto` without a language: batch detects it),
  `job_id`, `batch_text` (`done` gives id and text; `created` after the wait,
  `rejected`, `deleted` are errors), `job_url` and `error_message`.
  `SpeechmaticsRealtimeSession` in `talktype/app.py` is
  `DeepgramRealtimeSession` with these hooks: `_connect` (Bearer),
  `_setup` (sends StartRecognition, waits for `RecognitionStarted`,
  `SPEECHMATICS_SETUP_S`; `SETUP_ANSWER = "setup"`), `_appends` (counts
  `_seq`), `_last` (EndOfStream with it), `_last_sent` (`end_sent` with
  `seconds_sent`; timers wake `finish()` at `SPEECHMATICS_COVERED_GRACE_S`
  and `SPEECHMATICS_FINAL_GRACE_S`, again after each final after the end)
  and `_fail`, which cuts the
  session's own key from any failure text. `transcribe_speechmatics`
  posts the multipart job with `allow_redirects=False` (`wait` capped at
  `BATCH_WAIT_S`), then deletes the job in a `finally`, also one not
  done or rejected (`requests.delete`, a failure only logged).
  `EndOfTranscript` with typed partial words no final confirmed
  (`Segment.typed_ahead`) sets `uncertain`.
- **`talktype/soniox.py`** — Soniox real-time for
  `stream_engine: soniox-realtime` (#200, same extra; behaviour in the
  README's [Soniox section](README.md#soniox-final-words-while-you-speak-a-live-tail-in-emacs)):
  `start` (the first, text message: `model`, `pcm_s16le` at 16 kHz mono,
  `enable_endpoint_detection`, `language_hints` from `language`, the
  language part, and `context.terms` within `terms_that_fit`,
  `TERM_BYTES` of UTF-8 (each term plus a separator) of Soniox's 8000
  context tokens; **never the key**: it goes
  as `Authorization: Bearer`, `realtime.connect`'s default, since the start
  request's `api_key` is deprecated and refused from 2027-01-15),
  `chunks` (binary, at most a second, none for no audio), `end` (an empty
  **text** frame; `realtime.Connection.send` sends a str as it is, an
  empty binary frame would be an empty audio chunk), `is_interim`,
  `scrub` and `Transcript`: tokens are subwords and spaces, joined as
  sent; final ones (never repeated) are written whole words at a time,
  with their own separators (`_spaced` adds a space only where a phrase
  starts, `gap`, never next to a `_wide` CJK character) (`held`: a word
  whose tokens are final may still grow, so it waits for a space in the
  final or provisional text, a wide character, `_cut`, a marker or
  `finished`); typed-ahead words a marker or `finished` leaves
  unconfirmed set `uncertain` and carry nothing (`_unconfirmed`);
  `<end>` / `<fin>` (`MARKERS`) end a turn (the `("", True)` marker);
  `interim` is `held` plus the provisional tokens (the Emacs tail);
  `finished` answers only after `committing()`; an error response
  (`error_code`, `error_type`, `error_message`) sets `error`, 401
  `refused`; `flush` writes `held` after a failure. With `type_interim`
  an `interim.Segment` types the agreed provisional words, the last one
  only once whitespace or a sentence mark ends it (`_typable`).
  `SonioxRealtimeSession` in `talktype/app.py` is
  `DeepgramRealtimeSession` with these hooks (`_setup` returns the start
  request) plus `_fail`, which cuts the session's own key (`_secret`, any
  length) from every failure text, and `_handle`, which forgets a refused
  key. `tests/test_soniox_session.py` fails if the key reaches a message,
  the output, a status, a close reason or the usage file, with the real
  client too. No retry engine: the async API needs upload, job and
  polling; the retry goes to Whisper or an `api_url`.
- **`talktype/assemblyai.py`** — AssemblyAI streaming for
  `stream_engine: assemblyai-realtime` (#215, same extra; behaviour in the
  README's [AssemblyAI section](README.md#assemblyai-a-turns-final-text-while-you-speak-a-live-tail-in-emacs);
  the doc pages each detail comes from are in the module docstring; **not
  run live**: no key in CI): `stream_url` (the settings in the query:
  `speech_model`, `pcm_s16le`, 16 kHz, `language_codes` as a JSON list of
  the language part, a bias, `keyterms_prompt` within `keyterms_that_fit`:
  100 terms of at most 50 characters; the URL's other parameters kept; **no
  key**: it goes as the `Authorization` header alone, no scheme,
  `realtime.connect(..., header="Authorization")`), `chunks` (binary,
  100 ms; the server wants 20 to 1000 ms, so a remainder under 20 ms joins
  the piece before or is padded), `terminate` (`{"type": "Terminate"}`,
  which finalizes the open turn), `REGION_HOSTS` (the US and EU hosts, for
  `providers.stream_url`) and `Transcript`: a `Turn` with `end_of_turn` is
  written whole and ends a turn (the `("", True)` marker), once per
  `turn_order` (a formatted repeat is ignored; an empty one writes
  nothing); a partial `Turn` is `interim` (the Emacs tail), and with
  `type_interim` goes through `interim.Segment` (the last word only
  complete after a space or sentence mark); `Termination` after
  `committing()` answers, and a turn still open then (or `flush()` after a
  failure) is written from its partial text and sets `uncertain`;
  `Error` (`error_code`, `error`) sets `error`, and 1008 or
  "Unauthorized Connection" `refused` (`refused_text`: AssemblyAI closes
  with 1008, no HTTP status, so `AssemblyAIRealtimeSession._fail` also
  forgets the key by it); `scrub` cuts the session's own key (`_secret`,
  any length) and key-like runs from every failure text.
  `tests/test_assemblyai_session.py` fails if the key reaches a message, the
  URL, the output, a status, a close reason or the usage file, with the
  real client too. `AssemblyAIRealtimeSession` in `talktype/app.py` is
  `DeepgramRealtimeSession` with these hooks (`_setup` returns None).
  No `text.verbatim` switch, no `text.prompt`; no retry engine (the retry
  goes to Whisper or an `api_url`, as Soniox).
  `Termination`'s `session_duration_seconds` (what AssemblyAI bills) and
  `audio_duration_seconds` are kept (`_seconds`: finite numbers >= 0, a
  later unusable value keeps the earlier one);
  `AssemblyAIRealtimeSession.billed_seconds()` returns the session time,
  else `seconds_sent` (`RealtimeSession`'s default), and `record_dictation`
  writes it to the usage file.
- **`talktype/gladia.py`** — Gladia live for `stream_engine: gladia-realtime`
  (#216, same extra; behaviour in the README's
  [Gladia section](README.md#gladia-final-utterances-while-you-speak-a-live-tail-in-emacs)).
  The one cloud engine that starts with HTTP: `init_body` (model, `wav/pcm`
  16 kHz mono, `language_config.languages` from `language`, partial and
  final transcripts, `endpointing` `ENDPOINTING_S`, the vocabulary as
  `realtime_processing.custom_vocabulary` within `terms_that_fit`, 100
  terms: the docs name no limit) and `headers` (the key as `x-gladia-key`,
  never in the body) make `POST /v2/live`; `websocket_url` takes the
  answer's `url` (wss, or ws to this machine; ValueError otherwise), which
  holds a temporary token; `error_message` reads a refused request's body.
  Audio is binary frames (`chunks`, at most a second), the end is
  `end()` = `{"type": "stop_recording"}`. `Transcript`: `transcript`
  messages with `data.is_final` (final utterances written with a space
  before, each ending a turn; partial ones are `interim`, the Emacs tail,
  and with `type_interim` an `interim.Segment`); the answer is
  `post_final_transcript` after `committing()`, or a clean close after it
  (`close()`); an `error` object (`status_code`, `exception`, `message`)
  sets `error`, 401/403 `refused`; typed words no final confirmed at the
  end set `uncertain`. **The key and the WebSocket URL's token must never
  reach a log line, error, status, close reason or usage record**: `scrub`
  cuts the secrets given (key and `token_values(url)`), `token=` queries
  and key-like runs. `GladiaRealtimeSession` in `talktype/app.py` is
  `DeepgramRealtimeSession` with `_init` (the POST through
  `requests.post`, `allow_redirects=False`, errors named by
  `redacted(url)` and status only), `_connect` (init, then
  `realtime.connect(ws_url, key, in_url=True)`: no key header on the
  socket), `_fail` (scrubs key and token) and `_closed_complete`.
  `gladia_realtime_url` is the https init URL, which the config check
  accepts instead of wss (`capabilities.STREAM_URLS` holds it too; the
  vendor host for providers is `api.gladia.io`). No retry engine
  (pre-recorded is an upload and a job): the retry goes to Whisper or an
  `api_url`. No filler switch, no `text.prompt`. **Written from the docs,
  never run against the live service** (no key in CI).
- **`talktype/setup_wizard.py`** — first-run wizard (mode, hotkey by key press,
  model, language, optional systemd user service); writes the config.
  `wizard_config.py` (`updated`, `clashes`, `shown`) is its config logic
  without a terminal; what a re-run keeps is in the README's
  [First Run](README.md#first-run--setup-wizard).
- **`talktype/whisper_server.py`** — FastAPI server (extra `server`) that
  keeps a Whisper model loaded: `/health`, `/stats`, `/transcribe`,
  `/docs`; run as `-m talktype.whisper_server`.

In the repository root:

- **`talktype.el`** — Emacs side of the emacs route: `talktype-begin`,
  `talktype-append`, `talktype-set-tail`, `talktype-replace-region`,
  `talktype-end`, called via `emacsclient --eval`; also
  `talktype-switch-profile`, which runs `talktype-profile` (the list
  synchronously, the switch in the background), `talktype-set-language`
  and `talktype-toggle-language` (`talktype-profile language --json`
  synchronously, `language CODE` in the background; the toggle cycles
  `talktype-language-cycle`), and `talktype-usage`,
  which runs `talktype-usage` in the background and shows its output in
  `*TalkType usage*`. The tail is a second
  overlay at the end of the dictation overlay; append and replace work
  before it, and `talktype-end` deletes it inside the change group before
  remembering the text for `talktype-undo-last`. `talktype-read-file`
  returns a file's UTF-8 text and deletes it (`talktype/emacstext.py`).
  `talktype-mode` (#183, global, off by default) puts
  `talktype--status-element` into `global-mode-string`:
  `talktype--status-text` builds ` TT:PROFILE/LANGUAGE` or ` TT:off` from
  the cache (`talktype--status-listing`, `talktype--service-state`, read
  once per redisplay by `talktype--status-parts`) and never runs a
  process; `talktype--status-short` shortens the name by
  `talktype-status-abbreviations` (#196; the full name if the rules
  leave nothing or fail), and the tooltip, `talktype--status-help`,
  names the whole path; in a graphical frame (`talktype--status-icons-wanted`:
  the drawn window is selected, so `(window-frame)`) `talktype--status-iconify`
  puts each abbreviation's logo over its text where it is a whole part
  of the name (`talktype--abbreviation-regexp`) as a `display` image
  (#198), made once per height in `talktype--status-icons` (files changed
  by hand: `talktype-reload-icons`, which also `image-flush`es) from the
  files `talktype-fetch-icons` alone downloads, the only network access,
  never at redisplay (`talktype--icon-download`: https only, each URL
  once, a whole PNG or SVG by `talktype--icon-type`, no SVG with
  `var(`: librsvg draws it empty;
  `talktype--icon-write` renames into place, file names by
  `talktype--icon-slug`); the logos of `talktype-status-icon-light-background`
  (#210) go through an SVG wrapper whose feColorMatrix
  (`talktype--status-icon-matrix`, from the drawn window's mode-line face)
  drops the white and, on a dark mode line, lightens toward its foreground
  (`talktype-status-icon-style` `original`: never); the cache key holds
  the matrix, and `talktype--status-theme-changed`, on the theme hooks
  while the mode is on, empties it and the per-colour matrices;
  `talktype-test-logo-wrapper-renders` draws it with `rsvg-convert`;
  `talktype--status-run` runs
  `talktype-profile --json` and `talktype-service-command` asynchronously,
  one each at a time (asked again while running: once more after it),
  on a `file-notify` watch of `talktype-config-directory`
  (`talktype--status-files`), after the profile/language sentinel and on
  a `talktype-status-interval` timer (a number above 0, checked before
  anything starts). The timer reads the service state, and the profile
  and language too while no watch is live; each tick sets the watch up
  again if the directory appeared or the watch died. Running service
  states are `talktype--service-running`, as `profile_cli.RUNNING`. A
  command that can't start is named once in the echo area and leaves the
  value unknown (` TT:?`). Turning it off cancels the timer, removes the
  watch and kills the processes with their stderr pipes, whose sentinels
  then change nothing; a failed start leaves the mode off and nothing
  started. `talktype--global-guard` (on adding and on each
  status refresh): a `global-mode-string` starting with a symbol (EMMS's)
  or keyword is a mode-line conditional or construct that hides what
  follows, so the other elements are wrapped unchanged as one element
  behind `""` and TalkType's follow. The emacsclient
  functions never depend on it. `talktype-command-map` is unbound
  (`talktype-mode-map` stays empty). The lighter's mouse-1 and mouse-3
  (`talktype--status-mouse-map`) call `talktype-status-menu` (#213), a
  popup of `talktype--status-menu` (an `easy-menu` list; the items are in
  the README's [Mode line section](README.md#emacs)), built from
  `talktype--status-listing` only (never a process; "not read yet"
  without a listing; the empty folder is "Top-level profiles", an
  errored language listing ticks nothing). Opening it starts
  `talktype--status-refresh`, since the watch ignores profile files.
  `talktype-dispatch` is a `transient` prefix over
  `talktype--dispatch-suffixes`, defined on first call after
  `(require 'transient nil t)`, else the popup at point; `d` in
  `talktype-command-map`.
- **`install.sh`** — Linux installer: system packages per distro
  (apt/dnf/pacman/zypper), uv via the official installer if missing, then
  `uv tool install --force --managed-python --python 3.13 'talktype[<extras>] @ git+…'`
  (a uv-managed Python has the headers evdev builds against).
  Extras from `--extras` or `TALKTYPE_EXTRAS` (default `local`);
  `INSTALL_DRY_RUN=1` prints the commands instead of running them, which
  `tests/test_install_sh.py` checks (plus `bash -n` and shellcheck).
- **`.github/workflows/provider-watch.yml`** — the provider watch (#207):
  monthly (the 1st) and by `workflow_dispatch`, Claude reads each
  `price_url` (job `prices`) and each `api_docs_url` (`api-changes`), and
  implements each new breaking change (`implement`, a matrix over the
  issues filed). Its prompts are `.github/provider-watch/prices.md`,
  `api-changes.md` and `implement.md` (pages are data, not
  instructions). The Claude jobs hold a read-only token, an explicit
  `--allowedTools` (shell only for the test commands, in `implement`) and
  `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` (with bubblewrap in `implement`,
  whose commands run tests Claude wrote); Claude answers with a
  `--json-schema` structured output and leaves its change as a patch.
  Jobs without Claude then file the issues (`issues`: label
  `provider-api`, plus `breaking`; a title filed before is skipped) and
  open the pull requests (`prices-pr`, `implement-pr` as drafts): they
  apply the patch to a fresh checkout, refuse paths
  `.github/provider-watch/check-paths.sh` doesn't list, defuse
  mentions, `#N` and closing keywords in Claude's text
  (`.github/provider-watch/defuse.sh`), and push only
  `provider-watch/*` branches. `tests/test_provider_watch.py` holds these
  guards.
- `tests/` — pytest suite and `talktype-test.el` (ERT).
- `assets/` — README media.

### Flow

```
record key → RECORDING → record key → TRANSCRIBING → focus original window → write text → IDLE
                ↓ (streaming)
        words written while speaking
```

State machine: `State.IDLE` → `State.RECORDING` → `State.TRANSCRIBING` →
`State.IDLE`.

### Record modes

`hotkeys.record_mode` / `--record-mode`, implemented in `hotkey.RecordKey`:

- `toggle` (default): press to start, press again to stop.
- `hold`: hold to talk, release to stop.
- `auto`: a tap toggles; holding at least `hold_ms` (default 500) stops on
  release, timed from when the recording went live (`RecordKey.started()`),
  not from the press.

### Stream routes

`transcription.stream_output` / `--stream-output`, chosen once per
recording by `choose_route()` and written by `stream_write()`:

- `auto` (default): `emacs` when the focused window is an Emacs whose
  server `emacs_route()` finds (a GUI frame of the server, or kitty running
  `emacsclient -nw` / the server); an Emacs without one gets `none`, a
  `⚠️ NO EMACS SERVER` status and a log line naming the sockets tried and
  `emacs_socket`, never keys (#151). Else `kitty` when the focused kitty
  answers on its socket, else `terminal-paste` in the terminals of
  `PASTE_TERMINALS` (Linux; WM_CLASS compared exactly, not with the
  substrings of `is_terminal_window()`), else keystrokes, pasting only chunks with non-ASCII characters.
- `emacs`: `emacsclient --eval` into `talktype.el` whenever a server
  answers; no fallback to keys (they would be commands in Emacs).
- `kitty`: `kitten @ send-text --match id:<window>` into the kitty window
  focused at route choice (`kitty_window()`), for every chunk; falls back
  to paste, except into an Emacs frame (emacs or none, as auto).
- `type`: `xdotool type` keystrokes.
- `paste`: clipboard and Ctrl+V per chunk.
- `terminal-paste` (auto only): clipboard and Ctrl+Shift+V per chunk, no
  window activation; the session saves the clipboard once when the route
  is chosen and restores it once at the end, as for `paste`.

With `transcription.stream_tail` (default on) and `stream_output` `auto` or
`emacs`, `StreamingSession` (whisper, parakeet) also sends each pass's
unsettled words to the emacs route: `streaming.tail` picks them,
`Stream.preview` applies the replacements, and `emacs_tail()` appends the
settled words and sets the tail in one `emacsclient` call from the
session's own thread (never the key listener, never under `state_lock`),
with `ignore-errors` around `talktype-set-tail` so no normal pass waits for
a signalled error. An unchanged tail is not sent; the first write after
`stop()` clears it. `DeepgramRealtimeSession` shows Deepgram's latest
interim result (with held words, through `Stream.preview`) the same way:
`_handle` queues a message's text and tail as one `_Update` for its paste
thread, which writes what queued up in one call with the last tail; a
tail-only update before the route is known chooses it only if it is emacs
(else no kitty window is pinned before the focus check after the stop), and
`_fail` clears the tail. `ElevenLabsRealtimeSession` inherits this for
ElevenLabs' partial transcripts. `NemotronSession`, the other
cloud sessions and the other routes never get one.

The final (non-streamed) text, the re-paste key's and the retry key's go
through `write_text()`: into an Emacs (`emacs_route()`) by
`talktype-begin` / `talktype-append` / `talktype-end`, and if its server
isn't found or Emacs refuses, `EmacsNotWritten` (nothing written, the
history keeps the text, `report_unpasted(error)` shows why). Every other
window gets `paste_text()`; the `[paste]` log line names the window's
WM_CLASS, as the `[stream] route` line does. `paste_text()` itself is
the clipboard primitive and never looks for Emacs. The pasted text goes
through the clipboard, with
Ctrl+Shift+V in terminals and Ctrl+V elsewhere (`is_terminal_window()`).
Linux uses xdotool / xclip; Windows and macOS use pyautogui. Into the
`TYPE_TERMINALS` (xterm, urxvt: no Ctrl+Shift+V paste) `paste_now()`
types instead (`types_instead()`, `type_text()`), without the clipboard,
unless the text holds a control character (a line break would be
Return, a tab would complete) or the locale can't encode it (#121).

Every clipboard restore, a paste's and a session's, goes through
`schedule_restore()`, which keeps one pending restore (`_pending_clipboard`,
with a generation number). `take_clipboard()`, used by `paste_now()` and
`save_clipboard()`, takes its saved text over and cancels it (#119); a
restore thread writes only if its generation is still pending. A paste's
restore, which knows the text it pasted, is not taken over if the user
copied something since; a session's restore doesn't know its last chunk
and is taken over (and writes) in any case. A paste whose copy fails
reschedules the restore it took over; one that restores nothing
(`stream_output: paste` chunks) leaves it alone. `tests/conftest.py`
resets it per test.

A streamed dictation never activates a window (#181): `stream_write()`
checks `focus_left()` before typing, a streamed paste goes through
`paste_text(..., focus=False)` (no `windowactivate`; `send_paste_keys()`
checks the focus just before Ctrl+V), both through `ready_for_keys()`,
after the #194 wait for held modifiers, and the first write after the stop
calls `require_focus()` (formerly #92's refocus), which only raises
`FocusLeft`. `write()` and `_write` turn `FocusLeft` into route "none",
the `⚠️ FOCUS` status (`focus_moved_detail()`, naming the re-paste key)
and the text in the history. The session keeps what it wrote (`written`)
and `focus_moved`; after `history.add`, `note_unwritten_rest()` sets
`recovery_rest` (whole text, `streaming.rest_after(written, text)`), and
the re-paste key pastes only that rest while the text is still the
history's last entry (else, or when the rest can't be told, the whole
text). Emacs and pinned kitty routes need no
focus; choosing a route in kitty (pinning) does. The non-streamed final
paste, the re-paste and the retry keys still activate their window.

Every xdotool and xprop call goes through `x_output()` / `x_run()`, with
`X_TIMEOUT_S` (#117). Running out raises `XTimeout`, which the window
helpers pass on instead of a harmless-looking answer (no PID, no
terminal, focus unknown): `choose_route()` then picks "none" (latched
for the recording, also by Deepgram's tail-only results),
`focus_left()` raises it too, `write()` stops the recording like `FocusLeft`,
and the final, re-paste and retry pastes keep the text in the history
(`report_unpasted()`); the undo key refuses. Other failures keep their
defaults. The record, re-paste and retry keys take their window with
`take_target()`: a timeout there sets `target_lost`, and `check_target()`
makes `choose_route()` (but not the emacs mode, which needs no window)
and `paste_now()` refuse as for `XTimeout`.
`tests/test_window_helpers.py` fails on an xdotool or xprop
argv that isn't passed to one of the two. The `kitten @` calls have
timeouts of their own (2 s, `UNDO_TIMEOUT_S` for the undo key).

The clipboard goes through `clipboard_copy()` / `clipboard_paste()`
(#147): `xclip -selection clipboard` through `x_run()` / `x_output()`
where `xclip_in_use()` (Linux with xclip, not Wayland with wl-copy),
pyperclip, unbounded, elsewhere; `tests/conftest.py` makes
`xclip_in_use()` False, so tests replace pyperclip as before. A read
that runs out is not an unreadable clipboard: its owner may hold text
the user cut, so `take_pending()` raises `XTimeout` before anything is
copied over it, leaving the pending restore in place (the paste and the
session's `save_clipboard()` stop as above). A restore that runs out
keeps its saved text pending and tries again (`RESTORE_TRIES`,
`RESTORE_RETRY_S`), then leaves it for the next paste to take over.

## Configuration

`~/.config/talktype/config.yaml`, written by the setup wizard. Command-line
flags override it. The README's
[Configuration file](README.md#configuration-file) section lists every key
with its default; `talktype --help` lists every flag. Don't duplicate either
here.

## Hotkeys

The record key defaults to F9 (`hotkeys.record`, `--hotkey`). The README
recommends Pause where F9 is taken by the focused programs, and
`talktype --which-key` to find a key's name; see
[Recovery Hotkeys](README.md#recovery-hotkeys) for the per-program table.
The re-paste (`hotkeys.recovery`) and retry (`hotkeys.retry`) keys are
unbound by default.

## Troubleshooting

See the README's [Troubleshooting](README.md#troubleshooting) first. For
development:

- **"No speech detected"**: check the input with
  `pactl get-default-source`. To measure the peak segment energy that
  `has_speech()` compares with its 0.01 threshold:

  ```bash
  uv run python -c "
  import numpy as np, sounddevice as sd
  audio = sd.rec(32000, samplerate=16000, channels=1, dtype='float32'); sd.wait()
  seg = 800  # 50 ms at 16 kHz
  peak = max(np.sqrt(np.mean(audio[i:i+seg]**2)) for i in range(0, len(audio), seg) if len(audio[i:i+seg]) >= 400)
  print(f'Peak segment energy: {peak:.4f} (threshold: 0.01)')
  "
  ```

- **Server not answering**: `curl http://localhost:8002/health`.
- **Port 8002 in use**: `lsof -i :8002`, or
  `uv run --extra local --extra server -m talktype.whisper_server --port 8003`.
- **Wayland**: pynput needs X11; use an X11 session or `GDK_BACKEND=x11`.
- **Stale environment**: `uv sync --reinstall`.
