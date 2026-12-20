# TalkType

**Push-to-talk voice typing for your terminal.**

Press a hotkey, speak, press again — your words appear wherever you're
typing. Works with any terminal, IDE, or text field. Local transcription,
no cloud services required.

![Demo](assets/demo.gif)

> This is [ChristianGeng/talktype](https://github.com/ChristianGeng/talktype),
> a fork of [lmacan1/talktype](https://github.com/lmacan1/talktype). It adds:
>
> - **Streaming**: words appear while you are still speaking, with Whisper,
>   NVIDIA Parakeet, or the natively streaming NVIDIA Nemotron.
> - **Text straight into kitty** via `kitten @ send-text`: no clipboard,
>   Unicode intact, and it passes through SSH to remote hosts.
> - **Text straight into Emacs** via `emacsclient` and `talktype.el`: the
>   buffer is edited by position, so evil's normal state or the minibuffer
>   cannot turn words into commands, and one undo removes a dictation.
> - **Any key as hotkey** (`pause`, `menu`, `f13`, and on Linux any X key
>   name such as `XF86Tools`; `talktype --which-key` names the key you
>   press), with held keys no longer toggling recording on auto-repeat.
> - A setup wizard and systemd service that work in more setups, and tests
>   in CI.

## Why TalkType?

When you type, you self-edit and truncate. When you speak, you explain
naturally and fully. TalkType bridges that gap — letting you talk to your
terminal, your AI assistant, or any app, and have your words appear
instantly.

Built for developers who want:
- **Voice input for CLI tools** like Claude Code, aider, or any terminal app
- **System-wide dictation** that works anywhere — terminals, IDEs, browsers
- **Local, private transcription** — your voice never leaves your machine
- **Low latency** — with streaming, text follows your speech

## Features

- **Push-to-talk**: press F9 to start, speak, press F9 to stop
- **Streaming**: optionally type while you speak (Whisper, Parakeet,
  Nemotron, or from the cloud: OpenAI Realtime, Mistral Voxtral Realtime,
  Deepgram Nova-3, ElevenLabs Scribe Realtime, Gemini Transcribe Live,
  Speechmatics, Soniox, Gladia)
- **Works everywhere**: browsers, IDEs, terminals, and kitty directly
- **Cross-platform**: Linux, Windows, macOS
- **Local models**: faster-whisper, Parakeet and Nemotron run on your machine
- **API mode**: connect to any Whisper-compatible API server
- **Smart paste**: detects terminals vs other apps (Ctrl+Shift+V vs Ctrl+V)
- **Window focus**: remembers where you started, and never pulls you back:
  switch apps while speaking and the streamed text stops there, the rest
  waits for the re-paste key
- **Configurable**: hotkeys, model, language, streaming engine and route

## Installation

TalkType is installed as a [uv](https://docs.astral.sh/uv/) tool straight
from the fork; this puts the `talktype` command on your PATH
(`~/.local/bin`). The `local` extra brings faster-whisper for local
transcription.

### Linux (Ubuntu/Debian)

```bash
sudo apt install xdotool xclip libportaudio2
uv tool install 'talktype[local] @ git+https://github.com/ChristianGeng/talktype'
talktype  # the setup wizard runs on first start
```

Or let the installer do all of it on Debian/Ubuntu, Fedora, Arch or
openSUSE: it installs the system packages, uv if it is missing, and
TalkType as a uv tool. Extras go in `TALKTYPE_EXTRAS` or `--extras`
(default `local`); `INSTALL_DRY_RUN=1` only prints the commands.

```bash
curl -LsSf https://raw.githubusercontent.com/ChristianGeng/talktype/main/install.sh | bash
TALKTYPE_EXTRAS=local,nemotron ./install.sh   # from a clone
```

Optional engines for streaming (see [Streaming](#streaming-type-while-you-speak)):

```bash
uv tool install --force 'talktype[local,parakeet] @ git+https://github.com/ChristianGeng/talktype'
uv tool install --force 'talktype[local,nemotron] @ git+https://github.com/ChristianGeng/talktype'
uv tool install --force 'talktype[realtime] @ git+https://github.com/ChristianGeng/talktype'   # OpenAI, Mistral, Deepgram, ElevenLabs, Gemini, Speechmatics, Soniox or Gladia, no local model
```

The `nemotron` extra needs Python 3.11 or newer (onnxruntime-genai has no
3.10 wheels); on 3.10 it installs nothing.

### Windows

```powershell
uv tool install "talktype[local] @ git+https://github.com/ChristianGeng/talktype"
talktype  # the setup wizard runs on first start
```

### macOS

```bash
brew install portaudio
uv tool install 'talktype[local] @ git+https://github.com/ChristianGeng/talktype'
talktype  # the setup wizard runs on first start
```

### From a clone (development)

```bash
git clone https://github.com/ChristianGeng/talktype.git && cd talktype
uv run --extra local talktype      # run from the checkout
xvfb-run -a uv run pytest -q       # tests (talktype.app imports pynput, which needs X)
emacs --batch -Q -L . -l tests/talktype-test.el -f ert-run-tests-batch-and-exit   # talktype.el
```

With `emacs` and `emacsclient` installed, pytest also runs an end-to-end test
against a throwaway headless Emacs server.

## Usage

### First Run — Setup Wizard

On first launch in a terminal, TalkType runs an interactive setup wizard:

```bash
talktype
```

The wizard lets you:
- Choose transcription mode (local server, cloud API, or local model)
- Set the hotkey by pressing it (Enter keeps the default); on Linux also
  keys that only have an X name, such as a media key (`XF86Tools`). It
  saves the name `talktype --which-key` prints
- Select Whisper model and language
- Optionally install a systemd user service (runs on login)

Config is saved to `~/.config/talktype/config.yaml`. Re-run it with
`talktype --setup`: it changes only what it asks and keeps the rest of a
readable file (replacements, vocabulary, the other hotkeys, streaming); a kept
hotkey that is the new record key is unbound, and the summary says so. Choosing
another API provider drops the old one's model and key settings, so its key
is never sent to the new one. Comments are not carried over, and a file
that isn't valid YAML or UTF-8 is replaced; the previous file is kept as
`config.yaml.bak` (if it can't be, the wizard writes nothing).
`talktype --help` and starts without a terminal (e.g. under systemd) skip
the wizard.

### Basic Usage

```bash
talktype  # uses the saved config
```

1. Press **F9** to start recording (beep)
2. Speak your text
3. Press **F9** again to stop (beep)
4. Your words appear in the focused window

### Recovery Hotkeys

| Key | What it does |
|-----|-------------|
| **F9** | Record / Stop & Paste |
| unbound | Re-paste last transcription (if paste failed): `hotkeys.recovery` |
| unbound | Retry transcription with Whisper, or the API if one is set (API timed out, or no words heard): `hotkeys.retry` |
| unbound | Remove the last dictation (Emacs, kitty prompt): `hotkeys.undo` |

The record key has three modes (`hotkeys.record_mode`, or `--record-mode`):

- `toggle` (default): press to start, press again to stop.
- `hold`: hold the key to talk, release to stop (push-to-talk).
- `auto`: a tap toggles as above; holding the key for at least `hold_ms`
  (default 500) records until you let go. Recording starts at the press, so
  there is no delay either way. The hold counts from when recording has
  started (the start beep), so a microphone that is slow to open doesn't
  turn a tap into a hold.

Use a key that does not type (a function key, Pause, Scroll Lock, Right
Ctrl): holding a typing key such as Space would put repeated characters into
the focused window.

TalkType listens for its keys but does not grab them, so the focused program
gets the key as well: F10 also opens Emacs' and Chrome's menu, for example.
If your function keys are taken, Pause is the most portable choice: full-size
and tenkeyless keyboards have it as a key of its own, compact ones on an Fn
layer, and neither programs nor desktops bind it. What other keys do in the
focused program, as observed on the author's private laptop (Ubuntu with GNOME on X11, Doom
Emacs with evil, Chrome, kitty with byobu over SSH). These are suggestions,
not rules: other keyboards, layouts, desktops and configurations bind keys
differently, so check a key with `talktype --which-key` and by pressing it
in the programs you use:

| Key (`hotkeys.record`) | Emacs | Browser (Chrome) | Terminal (kitty, byobu) | Desktop (GNOME) | Notes |
|---|---|---|---|---|---|
| `pause` | unbound | nothing | nothing, but `ESC[57362u` once a program turns on the kitty keyboard protocol (see below) | nothing | recommended; on compact keyboards Fn + a key marked Pause/Break |
| `scroll_lock` | unbound | nothing | nothing, but `ESC[57359u` if a program asks the kitty keyboard protocol for all keys | nothing | as good as Pause where it exists; toggles the Scroll Lock LED |
| `f13` … `f20` | unbound | nothing | escape sequence | nothing | few keyboards have them; a key remapper (e.g. keyd) can map a key to one |
| `f9`, `f10`, `f11`, `f12` | F10 opens the menu | F11 full screen, F12 developer tools | byobu: F9 menu, F12 prefix | nothing | the default F9; kitty can drop a key with `map f9 discard_event` |
| `insert` | toggles overwrite mode | nothing | escape sequence | nothing | |
| `menu` | `M-x` | context menu | nothing | nothing | not recommended |
| `ctrl_r`, `alt_r` | modifier | modifier | modifier | modifier | breaks shortcuts typed with that key; AltGr types `@`, `{` on many layouts |
| `XF86Tools`, `XF86Mail`, `XF86Calculator`, `XF86Explorer` (X names) | unbound | nothing | nothing | GNOME opens Settings, mail, calculator, files | only on keyboards with those media keys |
| Space, letters, numpad | type text | type text | type text | | never: a held key types repeated characters |

"Nothing" in the terminal column holds for the classic key encoding. Some
programs, Claude Code among them, switch kitty to the
[kitty keyboard protocol](https://sw.kovidgoyal.net/kitty/keyboard-protocol/),
and then kitty sends an escape sequence for keys like Pause as well. Passed
through byobu or tmux, Emacs and vterm, part of it can end up as text: Claude
Code in vterm on a remote host showed `62uHello62u` (the tail of
`ESC[57362u`, once at the start and once at the stop). Since TalkType sees its
key at the X server before kitty, let kitty drop it:

```
# kitty.conf
map pause discard_event
```

On Linux (X11) a key can also be any X key name, as `xev` or
`xmodmap -pke` print it, besides pynput's names (`f10`, `pause`,
`scroll_lock`, ...). Media keys only exist on some keyboards, and desktops
often bind them: GNOME opens Settings on `XF86Tools`
(`gsettings get org.gnome.settings-daemon.plugins.media-keys control-center-static`),
the calculator on `XF86Calculator`, mail on `XF86Mail`. Check that nothing
happens when you press one before you use it:

```yaml
hotkeys:
  record: pause       # or an X key name: XF86Tools, xf86tools, XF86_Tools, 0x1008ff81
```

To find a key's name, run `talktype --which-key` and press the key: it
prints the name to put in `hotkeys.record` and exits (it works while
TalkType is running). Windows and macOS take pynput's names only.

Only recording has a key by default; every bound key is taken away from the
focused window. Give the others a key in the config file if you want
them, and use `null` to leave any action unbound:

```yaml
hotkeys:
  record: f9
  record_mode: auto  # toggle | hold | auto
  hold_ms: 500
  recovery: f8       # default: null
  retry: null
  undo: null         # e.g. scroll_lock
```

The retry key (`hotkeys.retry`) transcribes the last recording again, with
local Whisper, or with the API when `mode: api` or `final_engine: api` is set
(see [Local streaming, the API after you stop](#local-streaming-the-api-after-you-stop)),
and pastes the text. It runs beside the key listener; TalkType is busy until
it is done. A recording is kept for it until it has been
transcribed: when the API timed out, when Whisper failed, and with Nemotron
when there was sound but no words came out (`❌ NO SPEECH loud enough …;
<key> retries it`). A silent or too short recording is not kept, nor one whose text
reached the window in part before something failed (retry would write
that part twice), and a kept one expires after an hour. It lives in `~/.cache/talktype/pending.wav`,
where you can also listen to it; that directory is readable by you only. Text
that was transcribed but not written (Emacs refused it) is in the history
instead, for the re-paste key: `~/.cache/talktype/history.jsonl` keeps the
last `history.limit` texts, cut back to them once it holds half as many
again. A limit of 0 keeps every text; so does one that is no whole number
(`0.5`, `.inf`), with a warning at start, so a typo never deletes any.

If `~/.cache/talktype` can't be used (it is a file, or `~/.cache` is
read-only), TalkType still starts, with a warning: the lock that keeps a
second TalkType from starting moves to `$XDG_RUNTIME_DIR/talktype.lock`,
and the history keeps only the last text, in memory, so the re-paste key
still works; nothing is kept for retry or counted in the usage file.
Without `$XDG_RUNTIME_DIR`, or if that can't be used either, it exits
with `Cannot open the lock file …`. A TalkType started before the cache
became unusable holds the lock in the cache, where one started after it
doesn't look: stop the first before starting another.

The undo key (`hotkeys.undo`, or `--undo-hotkey`) removes the last
dictation, for when it came out wrong and you would rather say it again.
It works only while TalkType is idle, once per dictation (a second press
logs `[undo] nothing to undo`), and only where the text went:

- Emacs: it runs `talktype-undo-last` with the text TalkType wrote (see
  [Emacs](#emacs)), which deletes the dictation if its text is
  unchanged and refuses otherwise, also when the last dictation Emacs
  knows is another one (say one you made with `M-x talktype-begin`).
- kitty: it sends one DEL per character TalkType wrote (after
  replacements) into the same kitty window, through `kitten @ send-text`.
  It refuses if another window has the focus, if any other key was
  pressed since the recording started (a moved cursor or typed text would
  make DEL delete the wrong characters), or if the dictation wrote a line
  break. Both checks run again right before the DELs are sent, but a key
  typed while kitty takes them (some 50 ms) can still mix in, so don't
  type while undoing. It is meant for line-editing prompts (a shell,
  Claude Code, the same behind byobu or tmux); elsewhere a DEL is just a
  key, so use the undo key only where Backspace would remove the text.
- Other routes (`terminal-paste`, `type`, `paste`): nothing, it logs
  `[undo] not supported for route <route>`.

The log says what happened: `[undo] emacs: removed`,
`[undo] kitty: removed 42 chars` or `[undo] refused: <reason>`. If
`emacsclient` or `kitten` fails or times out (after 1 s), part of the
text may be gone already, so TalkType forgets the dictation rather than
try again: `[undo] failed, not retried: <reason>`. A record key pressed
during the undo waits for it to finish.

### Auto-stop

A recording that nobody stops ends by itself, as if you had pressed the
key (final pass, text written, history entry):

- after 60 s without speech (`recording.silence_stop_s`, or
  `--silence-stop-s`). Speech is any 50 ms with a level above the one the
  "no speech" check uses; background noise or music can count as speech.
  A warning beep plays 10 s before this stop (at 50 s; not at all for a
  stop of 10 s or less), and speaking again restarts the count.
  `recording.silence_warn_before_s` (`--silence-warn-before-s`) sets how
  many seconds before the stop the warning plays: `5` with a 15 s stop
  warns at 10 s, `0` turns it off. It must be less than `silence_stop_s`
  (else a config error) and is ignored when that is `0`; unset, the 10 s
  rule above applies. While the record key is held (`hold`, or `auto`
  held down), there is no silence stop.
- after 10 min in any case (`recording.max_s`, or `--max-recording-s`),
  also while the key is held.

`0` turns either limit off. An auto-stop plays its own tone, lower and
longer than the stop beep, and the log says why:
`[stream] warn: silence 50 s`, `[stream] auto-stop: silence 60 s` or
`[stream] auto-stop: max length 600 s`.

```yaml
recording:
  silence_stop_s: 60   # 0: never stop on silence
  silence_warn_before_s: 10  # warning this long before the stop; 0: none
  max_s: 600           # 0: no maximum length
```

### Sounds

TalkType can beep on six events: `start` (recording starts, 880 Hz),
`stop` (it stops, 440 Hz), `success` (the text is in, 660 Hz), `error` (no
speech, or a failure, 220 Hz), `warn` (a silent recording will stop in
10 s, a short high 1320 Hz) and `auto_stop` (it stopped by itself, a longer
330 Hz; see [Auto-stop](#auto-stop)). By default you hear one beep to start and one to stop:
`success` is off, since it followed `stop` a moment later and sounded like
a double beep; `error`, `warn` and `auto_stop` are on and only play when
something went wrong or a recording stops by itself. Switch single beeps
on or off, all of them with `sounds: true` / `sounds: false`:

```yaml
sounds:
  success: true   # the others keep their defaults
```

When a beep can't play, the log has one `beep error:` line per distinct
error, with the exception and its PortAudio code, the stream settings and
the output device, so the cause can be found in the journal.

### Replacements

Engines mishear some words the same way every time, mostly technical terms:
"onnx" comes out as "onyx", "Claude Code" as "cloud code". Nemotron and
Parakeet take no hints, so TalkType fixes these itself, for every engine,
before the text is typed, sent or pasted. List them in the config, heard on
the left, written on the right:

```yaml
replacements:          # heard -> written
  onyx: onnx
  onix: onnx
  cloud code: Claude Code
```

A word or phrase matches only as a whole, in any case ("Onyx", "ONYX"),
also next to punctuation ("onyx," becomes "onnx,"); the longest phrase
wins, and the replacement keeps its own spelling. While streaming, the last
word of a chunk waits only if it may still become a listed word ("on" +
"yx"). A word that may begin a listed phrase ("cloud" before "code") also
waits for the next chunk or the stop. Other words appear immediately.
The history keeps the replaced text under `text` and, when it differs, the
engine's own under `raw`, to find more candidates for the list.

### Numbers

Nemotron writes numbers as they are spoken ("we need ninety nine samples"),
and the other engines do now and then. TalkType writes them as digits, for
every engine, before the replacements: "ninety nine" becomes 99, "three
point five" 3.5, "twenty first" 21st, "neunundneunzig" 99, "treinta y
dos" 32, "quatre-vingt-dix-neuf" 99. Small numbers
on their own stay words in running text ("one of the models", "two
hours"). It uses [text2num](https://github.com/allo-media/text2num) and
needs `transcription.language` set to `en`, `de`, `fr`, `es`, `pt`, `it`
or `nl`; with the language unset (auto-detect) or another one, numbers
stay as the engine wrote them. (Streaming needs each language's number
words and connectors listed, so that a number split across chunks is not
written in halves: "treinta y" + "dos" is 32, not "30 y dos".) Switch it off with `numbers: false`
under `text:` (or `--no-numbers`).

text2num 3.0 or newer is needed for Italian and Dutch; with an older one
those two stay words, with a line in the log. With `pt-PT`, numbers with
European Portuguese's long-scale words (bilião, biliões, trilião,
triliões: 10^12 there, 10^9 for text2num) stay words; Brazilian bilhão
and bilhões, and `pt`, are converted.

```yaml
text:
  numbers: true          # spoken numbers as digits (needs language)
```

While streaming, the number words at the end of a chunk wait for the next
chunk, since "ninety" may go on with "nine" and "three point" with
"five"; the words before them appear immediately. With Nemotron, a number
you end on is written once it has heard a second without words, while you
still hold or record (a number you go on with after such a pause comes out in
two parts, "200 and 5"). With Whisper and Parakeet the last word of each
pass stays open until the stop; in Emacs the grey tail shows it, as
digits. A replacement sees the digits, so list `gpt 4: GPT-4`, not `gpt four`. The history keeps the
engine's own words under `raw`.

### Vocabulary

The terms of your field or project, in their spelling: engines write
"onnx", "livekit" or "parakeet tdt" where you write ONNX, LiveKit and
Parakeet TDT. List them under `text:`, in the config or in files, one term
per line (blank lines and lines starting with `#` are skipped, `~` is
expanded), for example a file per project:

```yaml
text:
  vocabulary: [ONNX, LiveKit, Claude Code]
  vocabulary_files: [~/work/iva/talktype-terms.txt]
```

A term matches like a replacement: whole words, in any case and spacing,
the longest first, and it is written as listed, for every engine, after the
numbers. Where a term is a mishearing rather than a spelling ("onyx" for
"onnx"), use `replacements:`; a replacement for the same words wins over
the vocabulary. Two spellings of the same term ("Onnx" and "ONNX") are a
config error; a vocabulary file that cannot be read is a warning at start.

Whisper also gets the vocabulary before it decodes, as `hotwords`, so it
hears the terms right in the first place, in the streaming passes, the
final pass and retry. On eight test sentences with Whisper `base`, terms
spelled right went from 8 of 18 to 17 of 18 in the streaming passes and to
15 of 18 in the final pass, for about 4 % more time per pass. Whisper
gets the first 60 tokens' worth of terms, about 20 (its prompt also
carries the text before each 30 s window and must leave room for the
window's own), so a longer vocabulary is cut after the last whole term
that fits; the start-up lines say how many went in. Put the terms Whisper
gets wrong most first. Parakeet and Nemotron take no hints; for them only the spelling
step works. A term heard as separate words ("live kit") is not matched;
add a replacement for that (`live kit: LiveKit`). Switch the hotwords off
with `hotwords: false` under `text:` (or `--no-hotwords`).

An API (`mode: api`, or `final_engine: api`) can get the vocabulary too,
with `api_vocabulary: true` under `text:` (or `--api-vocabulary`); it is
off by default, since the terms then leave this machine with every
recording. Every endpoint TalkType talks to in the OpenAI format (a URL
with `/v1/audio/`, `openai`, `groq` or `deepgram` in it: OpenAI,
OpenRouter, a self-hosted OpenAI-compatible gateway) gets it as the
`prompt` ("Glossary: ONNX, LiveKit."), the first terms up to 600
characters (whisper-1 reads only the end of a longer prompt); Mistral
gets it as `context_bias`, the first 100 terms. Only a server in the
custom format, such as `talktype/whisper_server.py`'s `/transcribe`, gets nothing.
The start-up lines say how many terms go. Two of these are unverified
against the live APIs: Mistral's field is named `context_bias` in its
docs, and OpenRouter lists `prompt`, but whether it passes the field on
in a multipart request is unclear. Whether it helps on your voice:

```bash
uv run bench/asr_compare.py evaluate ~/talktype-bench --engines api,api-vocab
```

compares both on the recordings of the engine comparison. The bench reads
`transcription.api_url`, `api_model` and the API key from `config.yaml`
with the profile on top (`TALKTYPE_PROFILE` as for TalkType); it covers
OpenAI-format endpoints only, not a custom server such as
`talktype/whisper_server.py`, which gets no hint anyway. It uploads
every recording, twice, and runs only when you name `api` or `api-vocab`
in `--engines`. `api-vocab` needs at least one vocabulary term that fits
the hint; without one the bench stops before it uploads anything. If a
run stops halfway (an API error, Ctrl+C, a broken recording), the
results it has so far go to `results.partial.csv`, and `results.csv`
keeps the last complete run. A later complete run, or a run that stops
before its first result, leaves the partial file alone; the next run
that stops with results replaces it, so rename it to keep it.

### Verbatim

Some cloud engines write what they hear as said: "uh", "um", "äh",
"hmm", false starts. Three providers have a switch to leave these out,
which `verbatim: false` under `text:` (or `--no-verbatim`) turns on:

```yaml
text:
  verbatim: false        # default true: as the provider writes it
```

- **ElevenLabs** (`elevenlabs-realtime`, and its batch API for the retry
  key and `final_engine: api`): `no_verbatim=true`, "whether filler words
  and disfluencies are removed"; the batch request also asks for no
  sound tags such as "(laughter)" (`tag_audio_events=false`). The
  realtime API has no switch for sound tags.
- **Deepgram** (`deepgram-realtime` and its pre-recorded API):
  `filler_words=false`. That is Deepgram's default already, so this
  changes nothing today; it is sent so a change of default doesn't.
- **Speechmatics** (`speechmatics-realtime` and its batch API):
  `transcript_filtering_config.remove_disfluencies`, "removes hesitation
  sounds and properly adjusts capitalization and spacing". `melia-1` and
  `oak-1` don't take it, so it isn't sent to them.
- **Gemini** has a `SMART` mode that removes disfluencies, but its final
  texts then hold the whole dictation so far and replace each other,
  which TalkType's writing doesn't handle yet; `verbatim` doesn't change
  Gemini.
- **OpenAI, Mistral** and the local engines have no such switch.

A switch set in the stream URL itself (`?no_verbatim=…` in
`elevenlabs_realtime_url`, `?filler_words=…` in `deepgram_realtime_url`
or in a Deepgram `api_url`) is kept as given. What a provider still
writes (an ellipsis "…" for a pause, say) can be removed with
[replacements](#replacements). At start-up a `Verbatim:` line names the
switches sent (`no_verbatim (stream)`, `filler_words (API)`), or says
that no engine in use has one. The `verbatim: false` column of the
[engine table](#choosing-an-engine) shows the switch each engine has.

### Prompt

`prompt` under `text:` (or `--prompt`) is free text sent with each
recording to the engines that take a real prompt, to steer style and
punctuation. It is empty by default, and a [profile](#profiles) may set
it, so each profile can have its own:

```yaml
text:
  prompt: "Technisches Diktat, saubere Zeichensetzung, ohne Füllwörter."
```

Where it goes:

- **OpenAI Realtime** (`openai-realtime` with `gpt-4o-transcribe` or
  `gpt-4o-mini-transcribe`): as the session's `transcription.prompt`.
  `gpt-realtime-whisper` takes no prompt and gets none;
  `gpt-live-transcribe` is assumed to take one (unverified), as it got
  the vocabulary's prompt before.
- **OpenAI, OpenRouter and other OpenAI-compatible APIs** (`mode: api`,
  `final_engine: api`, the retry key): as `prompt`.
- **The Whisper API server** (`talktype.whisper_server`): as `prompt`,
  which it passes to faster-whisper as `initial_prompt`. Another custom
  server (`api_url` not in the OpenAI form) gets the `prompt` field too.
- **Local Whisper**, final pass and retry: as `initial_prompt`. Not its
  streaming passes, whose words are typed unchecked.
- **Not sent** to Deepgram, ElevenLabs, Gemini, Mistral, Parakeet or
  Nemotron, which take term lists, not a prompt: use the
  [vocabulary](#vocabulary) for spellings and [`verbatim: false`](#verbatim)
  for filler words there.

Whisper models read a prompt as the text spoken before and only its end
counts: about 224 tokens (OpenAI), 223 in faster-whisper. So with [`api_vocabulary`](#vocabulary) the request's
`prompt` is the glossary first and the prompt last, within 600
characters: the prompt is kept whole and the terms get the room left. A
prompt longer than that is cut to its end, from a whole word. At
start-up a `Prompt:` line names the engines in use that get it and, if
so, that it was cut (lengths only, never the text); the API vocabulary
line counts the terms that still fit.

Risks:

- With Whisper (local, the server, `whisper-1`) the prompt, or a piece
  of it, may come back as the transcript of a silent or near-silent
  recording. After the stop and on the retry key, a transcript that is
  only a run of two or more of the prompt's words is dropped like
  Whisper's made-up "Thank you."; a dictation that says exactly that is
  dropped too.
- A prompt in one language pulls language detection towards it: a German
  prompt may make English speech be heard as German when no
  `transcription.language` is set. Set the language, and the prompt in
  that language, per profile.
- The prompt leaves the machine with the recording, as the vocabulary
  does.

The `text.prompt` column of the [engine table](#choosing-an-engine)
shows which engines take it.

### Translate to English

`transcription.translate: true` (or `--translate`, default off) writes
English, whatever language you speak, as whisper.el's `whisper-translate`
does:

```yaml
transcription:
  translate: true
  # language: de      # still the language you speak (a hint); default: detected
```

Only Whisper translates, so only these engines can:

- local Whisper (faster-whisper's `task="translate"`, also for the retry key);
- TalkType's own [Whisper server](#whisper-api-server), which takes a
  `task` form field (`transcribe` or `translate`) and answers with the
  `task` it ran: a server that doesn't (an older TalkType server, another
  one ignoring `task`) makes the dictation fail with a message and keeps
  the recording, instead of pasting untranslated text;
- OpenAI's API with `whisper-1`, which gets `/v1/audio/translations`
  (OpenAI's docs list only `whisper-1` for translations). That endpoint
  takes no language, so none is sent.

Parakeet, Nemotron, the cloud stream engines and other API models can't.
Streaming is turned off with `translate` (the start-up says so) and the
final pass after you stop translates; a start whose final engine can't
translate stops with an error naming the engines that can. With
`final_engine: api` the API translates and Whisper (the `local` extra) is
not needed, also with a cloud `stream_engine` the provider doesn't name
(streaming is off, so it is never keyed). The English text can't be
checked against Whisper's made-up "Thank you." phrases ("Vielen Dank" is
"Thank you."), so with `translate` a recording with at least 0.15 s of
loud sound in it (a quick "Danke" has that) skips that phrase list
(silence and a single bump still get it; steady loud noise does not).
When the filter still drops a translation, the recording stays for the
[retry key](#recovery-hotkeys). Put it in a
[profile](#profiles) (e.g. `local/translate`) to switch with
`talktype-profile`. Numbers and replacements apply to the English text, so
numbers are written as digits as for `en`. The start-up line reads
`Translate: to English (Whisper)`. The `translate` column of the
[engine table](#choosing-an-engine) shows which engines can.

### Options

```bash
# Use a different model (tiny, base, small, medium, large-v3)
talktype --model small

# Use a different hotkey: any key name pynput knows, e.g. f10, pause, scroll_lock, menu,
# or on Linux any X key name, e.g. XF86Tools
talktype --hotkey pause

# Print the name of the next key you press, for hotkeys.record
talktype --which-key

# Connect to a Whisper API server (if you have one running)
talktype --api http://localhost:8002/transcribe

# Change language
talktype --language es  # Spanish

# Type while you are still speaking (see Streaming below)
talktype --stream
```

Every option can also be set in the config file; command-line flags win.
`talktype --help` lists them all.

### Transcribing a file

`talktype --file PATH` transcribes an audio or video file and exits:

```bash
talktype --file meeting.m4a                    # the text on stdout
talktype --file meeting.m4a --output notes.txt # or into a file
talktype --file talk.mp4 --language de --final-engine api
```

- **Engine.** The one a dictation's final pass uses (`transcription.final_engine`,
  else local Whisper): Whisper, Parakeet, Nemotron, or the batch API of
  `transcription.api_url` as the retry key sends a recording (`--api URL`,
  `mode: api`, or `final_engine: api`). Never a stream engine. Config, profile,
  `language.yaml`, vocabulary, `text.prompt`, `text.numbers` and `replacements`
  apply as for a dictation; `--profile`, `--language`, `--api`,
  `--final-engine` and `--model` override them.
- **Beside the service.** No hotkeys, no display, no microphone (PortAudio),
  no instance lock: it runs while TalkType does, and imports neither pynput
  nor sounddevice. The text goes to stdout alone; progress, warnings and
  errors go to stderr, with exit status 1 for an error (an unreadable file,
  a refused API request, a bad config).
- **Formats.** A PCM WAV is read directly; mp3, m4a, ogg, flac, video and the
  rest through PyAV (FFmpeg), which the `local` extra installs. Every file is
  converted to 16 kHz mono first. A file that can't be read is an error naming
  it, never an empty text.
- **Long files.** Local engines take any length. An API with a request size
  limit (OpenAI: 25 MB, about 13 minutes as 16 kHz WAV) refuses a longer file
  with an error saying so, before a WAV is read; nothing is cut. A WAV is
  read in chunks and band-limited, so any length fits in memory. `--output`
  may not be the input file. Split the file, or use a local
  engine or another provider.
- **Usage.** The file is counted in [the usage file](#usage-and-cost) as
  kind `file`, at the engine's price. The API key never appears in any output.
- **Emacs.** `M-x talktype-transcribe-file` asks for a file, runs
  `talktype --file` in the background (`talktype-command`) and inserts the text
  where point was, as one undo step; errors show in the echo area.

### Configuration file

`~/.config/talktype/config.yaml`, with every key and its default. Keys whose
default depends on something else are commented out; leave them unset to
keep that default.

```yaml
hotkeys:
  record: f9               # pynput key name (f10, pause, scroll_lock, menu, ...) or X key name (XF86Tools)
  record_mode: toggle      # toggle | hold | auto
  hold_ms: 500             # auto mode: hold at least this long to stop on release
  recovery: null           # re-paste the last transcription; e.g. f8
  retry: null              # re-transcribe the last saved audio; e.g. f7
  undo: null               # remove the last dictation (Emacs, kitty prompt); e.g. scroll_lock

recording:
  silence_stop_s: 60       # stop after this long without speech; 0: never
  silence_warn_before_s: 10  # beep this long before that stop; 0: no warning
  max_s: 600               # stop after this long in any case; 0: no limit

sounds:                    # true: all six beeps; false: none
  start: true
  stop: true
  success: false
  error: true
  warn: true               # 10 s before a silence stop
  auto_stop: true          # instead of stop, when a recording stops by itself

transcription:
  mode: local              # local | api
  api_url: http://localhost:8002/transcribe   # used with mode: api or final_engine: api
  api_model: whisper-1     # used with OpenAI-compatible APIs; Groq: whisper-large-v3
  # api_key_env: MISTRAL_API_KEY            # variable holding the API key; see API key
  # api_key_command: gopass show -o api/key # or a command printing it, run on first use
  # provider: mistral      # a name under providers:, below; see Providers, defined once
  model: base              # Whisper: tiny, base, small, medium, large-v3
  # language: en           # default: auto-detect; talktype-profile language sets it on top
  # translate: true        # write English whatever is spoken; see Translate to English
  # cpu_threads: 8         # default: min(8, CPU count); local model

  streaming: false         # true: type while you speak (mode local)
  stream_engine: whisper   # whisper | parakeet | nemotron | openai-realtime | mistral-realtime | deepgram-realtime | elevenlabs-realtime | gemini-realtime | speechmatics-realtime | soniox-realtime | assemblyai-realtime | gladia-realtime
  # final_engine: whisper  # engine after you stop (or api); default: the streaming engine
  stream_interval: 1.0     # seconds between passes (whisper, parakeet)
  stream_tail: true        # Emacs: show unsettled words dimmed (whisper, parakeet, deepgram-realtime, elevenlabs-realtime, gemini-realtime, speechmatics-realtime, soniox-realtime, assemblyai-realtime, gladia-realtime)
  credit_fallback: local   # a cloud engine's credit used up: local (Nemotron/Whisper takes over), error or off (see "When the cloud credit runs out")
  # credit_fallback_profile: local/nemotron  # the profile linked then (none: only this run switches)
  parakeet_model: nemo-parakeet-tdt-0.6b-v3
  nemotron_model: onnx-community/nemotron-3.5-asr-streaming-0.6b-onnx-int4
  nemotron_threads: 4
  realtime_model: gpt-4o-mini-transcribe   # openai-realtime; see OpenAI Realtime
  realtime_url: wss://api.openai.com/v1/realtime?intent=transcription
  mistral_realtime_model: voxtral-mini-transcribe-realtime-3   # mistral-realtime; see Mistral Voxtral Realtime
  mistral_realtime_url: wss://api.mistral.ai/v1/audio/transcriptions/realtime
  mistral_realtime_delay_ms: 480   # lower: words sooner; higher: more accurate
  deepgram_realtime_model: nova-3   # deepgram-realtime; see Deepgram Nova-3
  deepgram_realtime_url: wss://api.deepgram.com/v1/listen   # its query may set Deepgram options
  elevenlabs_realtime_model: scribe_v2_realtime   # elevenlabs-realtime; see ElevenLabs Scribe Realtime
  elevenlabs_realtime_url: wss://api.elevenlabs.io/v1/speech-to-text/realtime   # its query may set VAD options
  gemini_realtime_model: gemini-transcribe-live-1   # gemini-realtime; see Gemini Transcribe Live
  gemini_realtime_url: wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent   # without the key
  gemini_silence_ms: 300   # gemini-realtime: silence that ends a turn (high end-of-speech sensitivity); 0 or null: Google's default
  speechmatics_realtime_model: enhanced   # speechmatics-realtime; standard, or melia-1 / oak-1 (detect the language); see Speechmatics Realtime
  speechmatics_realtime_url: wss://eu.rt.speechmatics.com/v2   # the region: eu, us, au or global
  speechmatics_max_delay: 1.0   # speechmatics-realtime: seconds a final may lag, 0.7 to 4
  soniox_realtime_model: stt-rt-v6   # soniox-realtime; see Soniox
  soniox_realtime_url: wss://stt-rt.soniox.com/transcribe-websocket
  assemblyai_realtime_model: assemblyai-stt-3-7-realtime   # assemblyai-realtime; see AssemblyAI
  assemblyai_realtime_url: wss://streaming.assemblyai.com/v3/ws
  gladia_realtime_model: solaria-1   # gladia-realtime; see Gladia
  gladia_realtime_url: https://api.gladia.io/v2/live   # the init request, which answers with the WebSocket URL
  gemini_type_interim: false   # older name of type_interim, for gemini-realtime only; type_interim wins when set
  type_interim: false   # deepgram-, elevenlabs-, gemini-, speechmatics-, soniox-, assemblyai-, gladia-realtime outside Emacs: type the interim words two results agree on (never corrected)

  stream_output: auto      # auto | emacs | kitty | type | paste
  kitty_socket: unix:@kitty   # may contain {kitty_pid}
  kitten: kitten           # path of kitty's kitten command; default: found on PATH
  emacsclient: emacsclient # path of emacsclient; default: found on PATH
  # emacs_socket: server   # Emacs server socket name or path (emacsclient -s); default: searched

# providers:               # each API provider once: api_url, one of api_key_env / api_key_command,
#   mistral:               # api_model, realtime_url; see Providers, defined once
#     api_url: https://api.mistral.ai/v1/audio/transcriptions
#     api_key_command: gopass show -o api/mistral

ui:
  minimal: false           # show only the status

log:
  dictated_text: false     # show the dictated words in the status lines when stdout is not a terminal

history:
  limit: 100               # transcriptions kept for re-paste; 0: no limit

text:
  numbers: true            # spoken numbers as digits; needs language; see Numbers
  vocabulary: []           # terms in their spelling, e.g. [ONNX, LiveKit]; see Vocabulary
  vocabulary_files: []     # files with one term per line, e.g. [~/project/terms.txt]
  hotwords: true           # Whisper: listen for the vocabulary terms; see Vocabulary
  api_vocabulary: false    # send the vocabulary to the API as its prompt; see Vocabulary
  verbatim: true           # fillers (uh, um) as written; false: ElevenLabs, Deepgram leave them out; see Verbatim
  prompt: null             # free text for engines that take a prompt (OpenAI, Whisper); see Prompt

replacements: {}           # heard -> written, e.g. onyx: onnx; see Replacements

cost_per_min: {}           # USD per minute by engine, over the list prices; see Usage and cost
usage: {}                  # balance keys and low_balance; see Usage and cost
```

#### Dictated words in the log

The status lines go to stdout. In a terminal they show the words
(`📝 TYPING …`, `✅ DONE …`, also `↩️ RECOVERED`, `✅ RETRIED`). Where
stdout is not a terminal, as under the systemd service where it is the
journal, they keep their label and show only a count: `📝 TYPING (5 words)`,
`✅ DONE (12 words)`. The terminal title escape sequences, which the journal
shows as `[NNB blob data]`, are not written there either, and minimal mode
(`ui.minimal`) prints plain lines. To see the words in the log anyway, for
debugging, set `log.dictated_text: true` (or `--log-dictated-text`).

### Usage and cost

TalkType counts what each dictation sends to a provider, and
`talktype-usage`, installed with `talktype`, adds it up:

```bash
talktype-usage               # the last 7 days and every month, then the balances
talktype-usage --days 30     # the last 30 days
talktype-usage --no-balance  # no network: the counts alone
talktype-usage --refresh     # ask the providers even where a cached balance is young
talktype-usage --json        # the same as JSON (indented on a terminal, one line when piped)
talktype-usage --by-profile  # minutes and cost per profile instead of per provider
talktype-usage --profile PATH  # the balance keys of that profile, as talktype --profile
```

As YAML: `talktype-usage --json | yq -P`.

```
TalkType usage, estimated at list prices of 2026-12-14
Counted since 2026-12-09; dictations before usage tracking are not counted.

Last 7 days
  2026-12-09 deepgram         12.4 min  $0.07
             local nemotron    3.0 min  free
By month
  2026-12    deepgram         12.4 min  $0.07
             local nemotron    3.0 min  free

Balances
  Deepgram     $172.53
  OpenAI       console only: https://platform.openai.com/settings/organization/billing
```

- **Unused providers.** The report ends with a line such as
  `Not used in this period: mistral (api/mistral-after-stop, api/mistral-live)`
  naming the providers your profiles use that have no usage in the listed
  days and no balance line, with those profiles (`--json`: `unused`; no line
  without such providers or without a `profiles/` folder). Local engines
  are never named: they cost nothing. With `--no-balance` there are no
  balance lines, so every unused provider is named.
- **What is counted.** Each use of an engine appends one line to
  `~/.cache/talktype/usage.jsonl` (readable by you only, like the
  history): the time, the kind (`stream` while you speak, `final` after
  you stop, `retry` from the retry key, `file` from `talktype --file`), the engine, the provider, the
  model, the language, the seconds of audio and the price per minute
  then. A cloud stream counts the audio it sent; an API request the
  recording it sent, once the API answered. Streaming and an API final
  pass or retry in one dictation are two lines. Local engines (Whisper,
  Parakeet, Nemotron, a server on this machine) count as free, one line
  per dictation (a local stream and its local final pass are one), and a
  local retry is a line of its own. The file holds no key and no text.
- **Local engines, one line each** (#255). The report lists local usage per
  engine, `local nemotron`, `local parakeet`, `local whisper` (a retry or a
  final pass), not as one `local` line; cloud providers stay one line each.
  `--json` has the same keys. A record without an engine stays `local`.
- **Per profile** (#255). Each new record also holds the name of the profile
  TalkType ran with, as `talktype-profile` lists it (`local/nemotron`;
  `none` without a profile), never a path or a key.
  `talktype-usage --by-profile` adds the minutes and cost up per profile
  instead of per provider, day and month (`--json`: `"by": "profile"`): a
  profile's engines count together, so `mixed/nemotron-openai` shows
  Nemotron's free minutes and OpenAI's cost on one line (a stream and its
  final pass are two uses of the audio, as in the provider view). Records
  from before this was recorded show as `.unknown`, and a profile file
  outside `profiles/` (`--profile PATH`) as `.external`: no profile name
  starts with a dot, so neither can clash with a profile of yours. The balances and the
  unused-providers line stay by provider.
- **Not counted:** dictations from before this feature (the file starts
  with the first dictation after the update), and API requests that
  failed (a cloud stream that fails counts the audio it sent).
- **Estimated.** The cost is minutes times the list price of the
  engine's model as of the date shown (Deepgram's price for `multi`
  when no language is set), not what the provider bills: free credit,
  minimum charges and rounding are left out. A model without a known
  price (Mistral's API without `api_model`, OpenRouter, other
  compatible APIs) shows its minutes "at an unknown price".
- **Your own prices.** `cost_per_min` sets the USD per minute of an
  engine, over the list price; records written from then on use it,
  and the summary says "your cost_per_min". The names are
  `whisper`, `parakeet`, `nemotron`, `openai-realtime`,
  `mistral-realtime`, `deepgram-realtime`, `elevenlabs-realtime`,
  `gemini-realtime`, `speechmatics-realtime`, `soniox-realtime`, `assemblyai-realtime`, `gladia-realtime`, `openai-api`, `mistral-api`, `deepgram-api`,
  `elevenlabs-api`, `speechmatics-api`, `openrouter-api`, `compatible-api` and `server-api`
  (the API is named by `api_url`'s provider):

  ```yaml
  cost_per_min:
    deepgram-realtime: 0.0077   # e.g. after Deepgram's promotion ends
    compatible-api: 0.0011      # Groq
  ```

- **Balances.** Where a provider's API tells it, `talktype-usage` asks
  for the credit left, with a key of its own in the `usage:` section:

  ```yaml
  usage:
    # Deepgram: a key with only the billing:read scope (Deepgram console,
    # API keys); the streaming key does not need that right.
    deepgram_billing_key_command: gopass show -o api/deepgram/billing_read
    # deepgram_billing_key_env: DEEPGRAM_BILLING_KEY   # or a variable
    # deepgram_project: 1234abcd-...   # default: every project the key sees, summed
    # ElevenLabs: the credits left in the plan
    # elevenlabs_key_command: gopass show -o api/elevenlabs/key
    # elevenlabs_key_env: ELEVENLABS_API_KEY
    # Soniox: the prepaid USD left. The key needs the organization
    # permission (Soniox console, API keys); a key with only speech-to-text
    # gets a line saying so. Without these two, the key of
    # `stream_engine: soniox-realtime` (`api_key_*`) is tried.
    # soniox_key_command: gopass show -o api/soniox/org
    # soniox_key_env: SONIOX_ORG_API_KEY
    low_balance:               # warn at start below these; off by default
      deepgram: 20             # USD
      # elevenlabs: 10000      # credits
      # soniox: 5              # USD
    # balance_cache_s: 300     # show a balance read this recently, with its age
  ```

  OpenAI and Mistral have no such query (OpenAI's needs an organisation
  admin key); for them the summary links the billing page of the console.
- **Speed (#226).** The providers are asked at the same time (each with
  its own key command and timeout), so the wait is the slowest one's, not
  the sum; the lines keep their fixed order. Each provider's requests
  share one connection. Deepgram's project ids are kept in
  `~/.cache/talktype/deepgram_projects.json`, so the listing is skipped;
  when Deepgram answers 403 or 404 for a kept id, or the list is an hour
  old, or with `--refresh`, the projects are listed again (so a project
  the key gained shows up within the hour at the latest). The balances are kept in `~/.cache/talktype/balances.json`: a
  balance read less than `usage.balance_cache_s` seconds ago (default 300;
  0 asks every time) is shown with its age, `$172.54 (cached, 2 min ago)`,
  without asking; `--refresh` always asks. A query that fails shows why
  and the last good value with its age; the file keeps that value. A kept
  balance belongs to the key settings (command or variable name) and the
  Deepgram project that read it: after a profile switch to another
  account it is neither shown nor offered as the last good value. Both
  files are 0600 in the 0700 directory and hold ids, names, amounts and
  times, never a key. The check at start (`low_balance`) always asks, and
  updates the file; it never delays leaving TalkType, even while a key
  command waits for a locked store.
- **Low balance.** With `low_balance`, TalkType asks once at start, in
  the background (a short timeout; the start never waits for it), and
  prints a warning for each balance below its threshold, or one it
  could not read. So the billing key's command runs at start too (a
  locked password store may ask for its passphrase then); leave
  `low_balance` unset to run it only for `talktype-usage`.
- **Another profile.** `talktype-usage` reads `config.yaml` and the
  profile as TalkType does (`TALKTYPE_PROFILE`, else `profile.yaml`); for a
  TalkType started with `--profile PATH`, pass the same `--profile PATH`.

#### Compare with the provider

The usage file counts only what this machine sent. Anything else using the
same key (another machine, another program, a leaked key) shows only in
the provider's own figures, so for providers that report usage per day:

```bash
talktype-usage --compare               # the last 7 days beside the provider's figures
talktype-usage --compare --no-balance  # only the comparison
```

```
Compared with the providers' own figures (UTC days)
  Deepgram 2026-12-14: 45.0 min billed, 10.0 min from TalkType here, 35.0 min not from this machine
  ElevenLabs: no usage API (its endpoints are deprecated or undocumented for keys)
  Soniox 2026-12-14: $0.12 billed, $0.05 from TalkType here, in every project (its records name none, so no match is claimed)
```

- **Soniox** (`GET /v1/usage/summary`): the project's cost in USD per day;
  it needs a **project** key (`snx_proj_…`), not the organization key of
  the balance. Set `usage.soniox_usage_key_command` or `soniox_usage_key_env`
  (same form as the balance keys above); without either, the Soniox
  stream's `api_key_*` is used (a project key, on Soniox's own hosts
  only, and not when `mode: api` or an `api_url` is set: `api_key_*` is
  then the API's key, maybe another vendor's). `usage.soniox_key_*`, the
  balance's key, is never sent there.
- **Deepgram** (`GET /v1/projects/{id}/usage/breakdown`): audio hours per
  day (shown in minutes), `listen` requests only, with the billing key and
  `deepgram_project` of the balances. If Deepgram refuses it, the line
  says the key may lack the usage scope; Deepgram's page doesn't name the
  scope, so that is a hint.
- **ElevenLabs, OpenAI, Mistral**: listed as "no usage API". ElevenLabs'
  character-stats endpoint is deprecated and its replacement documents
  neither the key it needs nor that it counts speech to text.
- Days are UTC, the providers' days (TalkType's records are converted).
  The comparison is in the provider's unit: USD for Soniox (TalkType's
  figure is its estimate at list prices, or your `cost_per_min`), audio
  time for Deepgram. A figure within half a cent or a second "matches";
  TalkType above the provider is shown as "more than billed". Only audio
  time (Deepgram) says "not from this machine"; Soniox's dollars are an
  estimate and one project's, so its line makes no such claim.
- TalkType's records name no project. A Soniox key covers one project, so
  its line shows the project's bill beside TalkType's estimate over every
  project and claims neither a match nor a gap; likewise Deepgram with
  `deepgram_project` set. With several keys of one provider, the local
  figure is the sum.
- The window ends on today's UTC date, so late in the evening west of
  Greenwich it includes tomorrow's local date.
- The providers are asked in parallel, each with a timeout of ten
  seconds; a failure is one line (`Soniox: not read: …`), never a key.
  `--json` adds the lines as `compare`. In Emacs, set
  `talktype-usage-compare` to `t` to add `--compare` to `M-x
  talktype-usage` (not with a prefix argument, which asks no provider).

### Profiles

To switch between setups you use often (local streaming, the API only, …)
without editing the config, put what differs into small profile files and
point `~/.config/talktype/profile.yaml` at one of them. TalkType reads it
after `config.yaml` and merges it on top: mappings key by key, any other
value (lists included) replaced. Everything else stays in `config.yaml`.

The examples below are the sample profiles of
[docs/providers.md](docs/providers.md), grouped in folders by where the
audio goes (see [Choosing an engine](#choosing-an-engine) for what each
engine does). The key commands are examples: use your own password
store entry, or `api_key_env`.

```yaml
# ~/.config/talktype/profiles/local/nemotron.yaml: types word by word while
# you speak, nothing leaves the machine
transcription:
  mode: local
  streaming: true
  stream_engine: nemotron
  final_engine: null       # no API final_engine from config.yaml
```

```yaml
# ~/.config/talktype/profiles/local/parakeet.yaml: correcting passes, the
# unsettled words dimmed in Emacs; nothing leaves the machine
transcription:
  mode: local
  streaming: true
  stream_engine: parakeet
  final_engine: null       # no API final_engine from config.yaml
```

```yaml
# ~/.config/talktype/profiles/mixed/nemotron-openai.yaml: Nemotron types
# while you speak; the retry, and a recording it heard no words in, go to
# OpenAI (see Local streaming, the API after you stop)
transcription:
  mode: local
  streaming: true
  stream_engine: nemotron
  final_engine: api
  api_url: https://api.openai.com/v1/audio/transcriptions
  api_model: gpt-4o-transcribe
  api_key_command: gopass show -o api/openai
```

```yaml
# ~/.config/talktype/profiles/api/openai-after-stop.yaml: every recording
# to OpenAI, the text after you stop
transcription:
  mode: api
  api_url: https://api.openai.com/v1/audio/transcriptions
  api_model: gpt-4o-transcribe
  api_key_command: gopass show -o api/openai
  streaming: false
```

```yaml
# ~/.config/talktype/profiles/api/openai-phrases.yaml: typing per phrase
# while you speak, no local model (see OpenAI Realtime: streaming from the cloud)
transcription:
  mode: local
  streaming: true
  stream_engine: openai-realtime
  final_engine: api
  api_url: https://api.openai.com/v1/audio/transcriptions
  api_model: gpt-4o-mini-transcribe
  api_key_command: gopass show -o api/openai
```

```yaml
# ~/.config/talktype/profiles/api/mistral-after-stop.yaml: every recording
# to Mistral Voxtral, the text after you stop
transcription:
  mode: api
  api_url: https://api.mistral.ai/v1/audio/transcriptions
  api_model: voxtral-mini-transcribe-3
  api_key_command: gopass show -o api/mistral
  streaming: false
```

```yaml
# ~/.config/talktype/profiles/api/mistral-live.yaml: word by word while
# you speak, no local model (see Mistral Voxtral Realtime)
transcription:
  mode: local
  streaming: true
  stream_engine: mistral-realtime
  final_engine: api
  api_url: https://api.mistral.ai/v1/audio/transcriptions
  api_model: voxtral-mini-transcribe-3
  api_key_command: gopass show -o api/mistral
```

```yaml
# ~/.config/talktype/profiles/api/deepgram-live.yaml: Deepgram Nova-3 while
# you speak, no local model (see Deepgram Nova-3)
transcription:
  mode: local
  streaming: true
  stream_engine: deepgram-realtime
  final_engine: api
  api_url: https://api.deepgram.com/v1/listen
  api_model: nova-3
  api_key_command: gopass show -o api/deepgram
```

```yaml
# ~/.config/talktype/profiles/api/elevenlabs-live.yaml: ElevenLabs Scribe
# while you speak, no local model (see ElevenLabs Scribe Realtime)
transcription:
  mode: local
  streaming: true
  stream_engine: elevenlabs-realtime
  final_engine: api
  api_url: https://api.elevenlabs.io/v1/speech-to-text
  api_model: scribe_v2
  api_key_command: gopass show -o api/elevenlabs
```

```yaml
# ~/.config/talktype/profiles/api/speechmatics-live.yaml: Speechmatics
# while you speak, no local model (see Speechmatics Realtime)
transcription:
  mode: local
  streaming: true
  stream_engine: speechmatics-realtime
  language: de
  final_engine: api
  api_url: https://eu1.asr.api.speechmatics.com/v2/jobs
  api_model: enhanced
  api_key_command: gopass show -o api/speechmatics
```

```yaml
# ~/.config/talktype/profiles/api/gemini-live.yaml: Gemini Transcribe Live
# while you speak, retry by local Whisper (see Gemini Transcribe Live)
transcription:
  mode: local
  streaming: true
  stream_engine: gemini-realtime
  final_engine: whisper
  api_key_command: gopass show -o api/gemini
```

```yaml
# ~/.config/talktype/profiles/api/soniox-live.yaml: Soniox while you
# speak, retry by local Whisper (see Soniox)
transcription:
  mode: local
  streaming: true
  stream_engine: soniox-realtime
  final_engine: whisper
  api_key_command: gopass show -o api/soniox
```

```yaml
# ~/.config/talktype/profiles/api/assemblyai-live.yaml: AssemblyAI while
# you speak, retry by local Whisper (see AssemblyAI)
transcription:
  mode: local
  streaming: true
  stream_engine: assemblyai-realtime
  final_engine: whisper
  api_key_command: gopass show -o api/assemblyai
```

```yaml
# ~/.config/talktype/profiles/api/gladia-live.yaml: Gladia while you
# speak, retry by local Whisper (see Gladia)
transcription:
  mode: local
  streaming: true
  stream_engine: gladia-realtime
  final_engine: whisper
  api_key_command: gopass show -o api/gladia
```

A profile inherits the keys it doesn't set. If `config.yaml` sets
`api_key_env` for another provider and that variable holds a value (not
unset or blank), it wins over the profile's `api_key_command` (see
[API key](#api-key)), and its key would go to OpenAI (or Mistral, Deepgram, ElevenLabs or Speechmatics): set `api_key_env`
to the provider's variable in the profile, or keep the key settings out of
`config.yaml`.

`talktype-profile`, installed with `talktype`, lists the profiles and
switches between them:

```bash
talktype-profile                      # list the profiles, the active one marked with *
talktype-profile use local/nemotron   # switch to profiles/local/nemotron.yaml (or just: talktype-profile local/nemotron)
talktype-profile none                 # back to config.yaml alone (also: off, use none)
talktype-profile --json               # the list as JSON: {"active": ..., "state": ..., "profiles": [...], "groups": {...}, "language": {...}}
```

`--json` is indented when stdout is a terminal; piped or redirected it stays
one compact line, which `talktype-switch-profile` and Emacs read.
`--json --pretty` or `--json --compact` force either; `talktype-usage`
takes them too. As YAML: `talktype-profile --json | yq -P`.

With many profiles, group them in folders below `profiles/`. A profile's
name is then its path there without `.yaml`; profiles directly in
`profiles/` keep their plain names:

```
~/.config/talktype/profiles/
├── work.yaml                    → work
├── api/
│   ├── deepgram-live.yaml       → api/deepgram-live
│   ├── assemblyai-live.yaml     → api/assemblyai-live
│   ├── elevenlabs-live.yaml     → api/elevenlabs-live
│   ├── gemini-live.yaml         → api/gemini-live
│   ├── gladia-live.yaml         → api/gladia-live
│   ├── mistral-after-stop.yaml  → api/mistral-after-stop
│   ├── mistral-live.yaml        → api/mistral-live
│   ├── openai-after-stop.yaml   → api/openai-after-stop
│   ├── openai-phrases.yaml      → api/openai-phrases
│   ├── soniox-live.yaml         → api/soniox-live
│   └── speechmatics-live.yaml   → api/speechmatics-live
├── local/
│   ├── nemotron.yaml            → local/nemotron
│   └── parakeet.yaml            → local/parakeet
└── mixed/
    └── nemotron-openai.yaml     → mixed/nemotron-openai
```

```bash
talktype-profile use api/mistral-live   # links profile.yaml to profiles/api/mistral-live.yaml
```

The listing shows each folder as a heading with its profiles below, the
JSON's `groups` maps each folder (`""` for `profiles/` itself) to its
names, and the start-up line says `Profile: api/mistral-live`. Folders may
nest (`a/b/name`) and may be links to folders elsewhere (a dotfiles
repository, say; a link to a folder holding `profiles/`, such as `..` or
`~`, is skipped). A name can't leave `profiles/`: an absolute path, an
empty part (`api//x`) or a part that starts with `.` (`..` included) or
`-` is refused and not listed.

Switching reads the profile first, as TalkType does, and refuses one
that isn't valid YAML, isn't a mapping or has a section that isn't one.
The values themselves are checked only when TalkType starts: a profile
with, say, an unknown `stream_engine` stops the restarted service with a
config error (`journalctl --user -u talktype`); switch back and fix it.
It then links `profile.yaml` to `profiles/NAME.yaml` (it never replaces
a `profile.yaml` that is a file of its own, not a link) and restarts the
`talktype` user service if it is running or starting, which it says; a
stopped service is not started, and `--no-restart` leaves it alone.
Choosing the active profile again restarts too, which applies edits to
its file. The
restart drops a recording in progress, so switch between dictations. A
TalkType not run as a systemd service needs a restart by hand, and one
started with `--profile` or `TALKTYPE_PROFILE` keeps that profile. It is
a command of its own, so it runs while TalkType does. Profile names that
start with `.` or `-`, and `none` and `off`, can't be chosen and aren't
listed (`api/none` can). In Emacs, `M-x talktype-switch-profile` does the same (see
[Emacs](#emacs)).

By hand, that is:

```bash
ln -sfn profiles/api/mistral-live.yaml ~/.config/talktype/profile.yaml   # switch
systemctl --user restart talktype                           # as a service
rm ~/.config/talktype/profile.yaml                          # back to config.yaml alone,
systemctl --user restart talktype                           # again with a restart
```

The start-up lines name the active profile as `talktype-profile` lists
it (`Profile: work`, `Profile: api/openai-after-stop`).
`--profile PATH` or `TALKTYPE_PROFILE=PATH` use another file for one run
(a path, not a name: `--profile ~/.config/talktype/profiles/api/openai-after-stop.yaml`), and `none`
ignores the profile. A profile that can't be read, isn't a mapping, or was
named with `--profile` but doesn't exist stops TalkType with a config
error.

### Providers, defined once

Every API setup repeats its provider's URL and key. Define each provider
once under `providers:` in `config.yaml` (or in a profile; the sections
merge like the rest), and let a profile name it:

```yaml
# config.yaml
providers:
  openai:
    api_url: https://api.openai.com/v1/audio/transcriptions
    api_key_command: gopass show -o api/openai
  mistral:
    api_url: https://api.mistral.ai/v1/audio/transcriptions
    api_key_command: gopass show -o api/mistral
    api_model: voxtral-mini-latest
    realtime_url: wss://api.mistral.ai/v1/audio/transcriptions/realtime
```

```yaml
# a profile
transcription:
  mode: api
  provider: mistral
```

`transcription.provider` gives the API mode, `final_engine: api` and the
retry key their `api_url`, key (`api_key_env` or `api_key_command`) and
`api_model`. `realtime_url` is the WebSocket URL of the `stream_engine` in
the end, also from `--stream-engine` (`realtime_url`, `mistral_realtime_url`,
`deepgram_realtime_url`, `elevenlabs_realtime_url`, `gemini_realtime_url`, `speechmatics_realtime_url`, `soniox_realtime_url` or `gladia_realtime_url` as that engine reads
it; Gladia's is the https URL of its init request); a local engine ignores it.

**The rule: URL, key and model come from one place, and a provider's key
never reaches a host the provider didn't name.**

1. An `api_url` set explicitly wins (`--api` over the profile's over
   `config.yaml`'s), and its key is only the key set in the same place
   (`--api-key-env` / `--api-key-command` go with `--api`; no key there, no
   key). Other places' keys and the providers are not used.
2. Otherwise the provider (the profile's choice over `config.yaml`'s)
   supplies URL, key and model; keys and models set elsewhere are dropped,
   except a model set in the file that names the provider.
3. A provider defines an `api_url` and exactly one of `api_key_env` /
   `api_key_command`, else it is a config error.
4. A provider keys a cloud stream engine only at a host it names: the host
   of its `realtime_url` (used as the engine's URL unless you set one) or of
   its `api_url` must be the engine's vendor host (`api.openai.com`,
   `api.mistral.ai`, `api.deepgram.com`, `api.elevenlabs.io`, `generativelanguage.googleapis.com`,
   `eu.rt.speechmatics.com`, `stt-rt.soniox.com`, `api.gladia.io`), whatever the
   provider is called. A `realtime_url` on a vendor's host belongs to that
   vendor's engine; on any other host, to the engine of the `api_url`'s
   vendor. Otherwise TalkType stops at start with a config error naming the
   provider and the engine (set `realtime_url` for that engine's host,
   choose that engine's vendor as provider, or don't select a provider);
   another place's key never takes the provider's place. The check is by
   host only: port and scheme are not compared, so a provider that names
   `proxy.example:8000` also accepts `ws://proxy.example:9999/…`. A stream
   URL that isn't text is a config error. A stream URL flag given on the
   command line is never replaced by the provider's URL; an empty or
   blank one fails at start with "must be text". An explicit `api_url`
   (rule 1) behaves as without a provider.
5. With a provider selected, a key flag (`--api-key-env`,
   `--api-key-command`) given on the command line replaces every other
   key source (the provider's, the profile's, `config.yaml`'s), whether or
   not the provider is used.

- Without `transcription.provider` nothing changes: config.yaml and the
  profile merge as before.
- Provider names (defined and chosen) must not start or end with spaces. An
  unknown provider, or a definition with an unknown key or a value that
  isn't text, stops TalkType with a config error (the message names keys
  and providers, never their values). The key rules of the
  [API key](#api-key) stay: https only (plain http to this machine), never
  logged.
- `talktype-profile` and `talktype-usage` resolve providers the same way,
  from `config.yaml` and the profile `profile.yaml` links to.

### Dictation language

To dictate in another language without a profile per language, set the
language on top of the active profile:

```bash
talktype-profile language de       # German, whatever the profile says
talktype-profile language auto     # let the engine detect the language
talktype-profile language none     # the profile's or config.yaml's language again (also: off)
talktype-profile language          # the language in use; --json for Emacs and scripts
```

It writes `~/.config/talktype/language.yaml` (`language: de`), which
TalkType reads after `config.yaml` and the profile, and restarts the
`talktype` service as switching profiles does (about a second with a
cloud engine, a few with a local model; `--no-restart` skips it).
`--language` on the command line still wins, and TalkType started with
`--profile none` (or `TALKTYPE_PROFILE=none`) ignores the file too;
`talktype-profile none` only removes the profile link and keeps it.

What a language does depends on the engine, so it is checked against the
engines the active profile (`profile.yaml`) runs with here, an engine
whose extra is missing counted as the one TalkType falls back to (API
keys count as set: the service's environment may differ from the
shell's, and flags the service was started with, such as `--language`
or `--stream-engine`, are not seen); a config TalkType would not start
with is refused:

- **Nemotron** takes only the languages it has a slot for (en, de, fr,
  es, …); another code is refused.
- **Parakeet** detects the language itself: a code is accepted, and the
  start-up line says it has no effect (with Whisper's final pass, Whisper
  uses it).
- **Whisper** gets a regional code's language (`en` for `en-GB`, which
  faster-whisper refuses), wherever it runs, the retry included; so does
  the bundled Whisper API server.
- **The cloud engines and APIs** take any code and pass it on as
  written. Deepgram takes regional codes (`en-GB`); OpenAI and Mistral
  document bare codes (`en`), so use those there. Gemini gets BCP-47
  codes: a bare code of a common language is completed (`en` as `en-US`).
  ElevenLabs gets the
  language part (`en` for `en-GB`).
- **`auto`** leaves the language unset; Deepgram then gets `multi`, its
  multilingual mode (priced higher, see [Usage and cost](#usage-and-cost)).

[Numbers as digits](#numbers) need en, de, fr, es, pt, it or nl: with `auto` or another
language they stay as the engine wrote them, and `talktype-profile` and
the start-up line say so. The listing (`talktype-profile`) shows the
language below the active profile, the JSON as `language`, and TalkType's
start-up lines show it too:

```
Language: de (set by talktype-profile language)
Language: auto-detect (set by talktype-profile language; Deepgram Nova-3 gets multi; numbers as digits off: they need en, de, fr, es, pt, it or nl set)
```

The language stays when you switch profiles. If the new profile's engine
can't take it (a Nemotron profile after `language yue`, or a `yue` in
`config.yaml`), Nemotron detects
the language, and both the switch and the start-up line say so
(`Nemotron has no yue: it detects the language`); set another language or
`none`. `language` is a command word, so a profile named `language` is
chosen with `talktype-profile use language`.

`talktype-usage` prices the dictations with this language as well. In
Emacs, `M-x talktype-set-language` and `talktype-toggle-language` do the
same (see [Emacs](#emacs)). Switching without a restart is not possible
yet.

## Choosing an engine

TalkType has three local engines, three cloud engines that type while
you speak, and the APIs it sends a recording to after you stop (mode
api, or `final_engine: api`). They differ in how the text arrives, where
the audio goes and what it costs; [docs/providers.md](docs/providers.md)
has the setup and caveats of each, sample profiles for the common
setups, and the providers looked at but not built.

- **Output** is how the text arrives while streaming. *word*: each word
  typed once, as it is decoded, never revised. *phrase*: typed per
  stretch of speech, after a pause. *correcting*: passes over the
  growing recording; a word is typed once two passes agree, the rest
  shows as the dimmed tail in Emacs and may change. *after stop*: all at
  once when you stop. Without streaming every engine writes after you stop.
- **Audio** *cloud* means every recording that engine gets leaves the
  machine. *local at localhost*: the same API or stream URL with the
  host `localhost`, `127.0.0.1` or `::1` (a server you run) counts as
  local, and as free.
- **Chosen by**: the config value that picks it. An `api_url` alone
  sends nothing: the API rows apply with `mode: api` or
  `final_engine: api`.
- **Languages**: the codes `transcription.language` (or
  [`talktype-profile language`](#dictation-language)) may set, and what
  happens without one.
- **Vocabulary hint**: how the [vocabulary](#vocabulary) reaches the
  engine (`text.hotwords` for Whisper, `text.api_vocabulary` for the rest).
- **`verbatim: false`**: the provider's switch that
  [`text.verbatim: false`](#verbatim) sends to leave filler words out;
  *none*: it has none TalkType uses.
- **`text.prompt`**: whether the engine gets the [prompt](#prompt).
- **`translate`**: whether the engine can [translate to English](#translate-to-english)
  (the OpenAI API only with `whisper-1`).
- **USD per minute**: list prices of the default model at that date (then
  the other priced models), as [`talktype-usage`](#usage-and-cost)
  estimates them; `cost_per_min` overrides them. Deepgram's streaming
  price is promotional, and without a language TalkType sends `multi`,
  priced higher.
- **Balance**: whether `talktype-usage` can ask the provider for the
  credit left.
- **Extra**: what `uv tool install 'talktype[…]'` needs for it. The
  local engines need `local` too (faster-whisper does the retry); a
  cloud engine with `final_engine: api` needs no local model. The APIs
  need no extra in mode api; as `final_engine: api` the streaming
  engine's. Every cloud row needs the provider's [API key](#api-key).

The table is generated from `talktype/capabilities.py`, so it says what
the code does; a test fails when the two differ.

The prices are checked monthly. On the 1st,
[`provider-watch.yml`](.github/workflows/provider-watch.yml) reads each
priced entry's pricing page (its `price_url` in `talktype/capabilities.py`)
and, when a price changed, opens a pull request with the old and the new
price, the page and the line quoted, and a new `PRICE_DATE`, the day in
the column heading above. A person checks it before it is merged: these
prices go into your usage records. The same workflow reads each
provider's API changelog (`api_docs_url`) and opens an issue, label
`provider-api`, for a change to what TalkType uses; for one that breaks
TalkType it also opens a draft pull request, to be tried with a real key
before it is merged.

<!-- comparison table: generated by `uv run python -m talktype.comparison README.md` -->

| Engine | Chosen by | Output | Audio | Languages | Vocabulary hint | `verbatim: false` | `text.prompt` | `translate` | USD per minute (2026-12-14) | Balance | Extra |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Whisper | `stream_engine` or `final_engine`: `whisper` | correcting | local | any code; detects without one | `hotwords` | none | yes | yes | free | no | `local` |
| Parakeet | `stream_engine` or `final_engine`: `parakeet` | correcting | local | can't be set; detects | none | none | no | no | free | no | `local`, `parakeet` |
| Nemotron | `stream_engine` or `final_engine`: `nemotron` | word | local | 27 codes; detects without one | none | none | no | no | free | no | `local`, `nemotron` |
| OpenAI Realtime | `stream_engine: openai-realtime` | phrase | cloud; local at localhost | any code; detects without one | `prompt` | none | yes | no | $0.003 (`gpt-4o-mini-transcribe`); `gpt-4o-transcribe` $0.006, `gpt-live-transcribe` $0.017, `gpt-realtime-whisper` $0.017; free at localhost | no | `realtime` (`local` too without `final_engine: api`) |
| Mistral Voxtral Realtime | `stream_engine: mistral-realtime` | word | cloud; local at localhost | any code; detects without one | `context_bias` | none | no | no | $0.008 (`voxtral-mini-transcribe-realtime-3`); free at localhost | no | `realtime` (`local` too without `final_engine: api`) |
| Deepgram Nova-3 | `stream_engine: deepgram-realtime` | phrase | cloud; local at localhost | any code; `multi` without one | `keyterm` | `filler_words=false` | no | no | $0.0048 (`nova-3`), $0.0058 with `multi`; free at localhost | yes | `realtime` (`local` too without `final_engine: api`) |
| ElevenLabs Scribe Realtime | `stream_engine: elevenlabs-realtime` | phrase | cloud; local at localhost | any code; detects without one | `keyterms` | `no_verbatim` | no | no | $0.00367 (`scribe_v2_realtime`); `scribe_v3_live` $0.00367; free at localhost | yes | `realtime` (`local` too without `final_engine: api`) |
| Gemini Transcribe Live | `stream_engine: gemini-realtime` | phrase | cloud; local at localhost | any code; detects without one | `customVocabulary` | none | no | no | $0.0064 (`gemini-transcribe-live-1`); free at localhost | no | `realtime` (`local` too without `final_engine: api`) |
| Speechmatics Realtime | `stream_engine: speechmatics-realtime` | phrase | cloud; local at localhost | any code; `multi` without one | `additional_vocab` | `remove_disfluencies` | no | no | $0.0133 (`enhanced`), $0.00667 with `multi`; `standard` $0.0075, `melia-1` $0.00667, `oak-1` $0.00767; free at localhost | no | `realtime` (`local` too without `final_engine: api`) |
| Soniox Real-time | `stream_engine: soniox-realtime` | phrase | cloud; local at localhost | any code; detects without one | `context` terms | none | no | no | $0.002 (`stt-rt-v6`); free at localhost | yes | `realtime` (`local` too without `final_engine: api`) |
| AssemblyAI Realtime | `stream_engine: assemblyai-realtime` | phrase | cloud; local at localhost | any code; detects without one | `keyterms_prompt` | none | no | no | $0.005 (`assemblyai-stt-3-7-realtime`); free at localhost | no | `realtime` (`local` too without `final_engine: api`) |
| Gladia Real-time | `stream_engine: gladia-realtime` | phrase | cloud; local at localhost | 98 codes; detects without one | `custom_vocabulary` | none | no | no | $0.00717 (`solaria-1`); `solaria-3` $0.00583; free at localhost | no | `realtime` (`local` too without `final_engine: api`) |
| OpenAI API | `api_url` at api.openai.com | after stop | cloud | any code; detects without one | `prompt` | none | yes | yes | $0.006 (`whisper-1`); `gpt-4o-transcribe` $0.006, `gpt-4o-mini-transcribe` $0.003 | no | none |
| Mistral API | `api_url` at api.mistral.ai | after stop | cloud | any code; detects without one | `context_bias` | none | no | no | by model: `voxtral-mini-transcribe-3` $0.0035, `voxtral-small-transcribe-3` $0.004 | no | none |
| Deepgram API | `api_url` at api.deepgram.com | after stop | cloud | any code; `multi` without one | `keyterm` | `filler_words=false` | no | no | $0.0043 (`nova-3`), $0.0052 with `multi` | yes | none |
| ElevenLabs API | `api_url` at api.elevenlabs.io | after stop | cloud | any code; detects without one | `keyterms` | `no_verbatim` | no | no | $0.00333 (`scribe_v2`); `scribe_v3` $0.00333 | yes | none |
| Speechmatics API | `api_url` at eu1.asr.api.speechmatics.com | after stop | cloud | any code; detects without one | `additional_vocab` | `remove_disfluencies` | no | no | $0.0125 (`enhanced`); `standard` $0.0075, `melia-1` $0.004, `oak-1` $0.005 | no | none |
| OpenRouter API | `api_url` at openrouter.ai | after stop | cloud | any code; detects without one | `prompt` | none | yes | no | unknown | no | none |
| OpenAI-compatible API | `api_url` of another OpenAI-compatible API | after stop | cloud; local at localhost | any code; detects without one | `prompt` | none | yes | no | unknown; free at localhost | no | none |
| Whisper API server | `api_url` of another server (`talktype.whisper_server`) | after stop | cloud; local at localhost | any code; detects without one | none | none | yes | yes | unknown; free at localhost | no | none |

Nemotron's 27 codes: en, es, zh, hi, ar, fr, de, ja, ru, pt, ko, it, nl, pl, tr, uk, ro, el, cs, hu, sv, da, fi, sk, hr, bg, vi.

<!-- end of comparison table -->

How it feels, measured in 2026-12 on short dictations:

- **Nemotron** types the first word about 1.6-2.7 s after you start, and
  after you stop only the last chunk is left (up to about 0.3 s) (numbers in
  [Nemotron](#nemotron-native-streaming)).
- **Mistral Voxtral Realtime** types the first word about 1.9 s after
  the start and finishes 1.4-2.3 s after the stop.
- **OpenAI Realtime** transcribes a turn only after a pause of about
  0.5 s, so a dictation without a pause arrives after you stop.
- **Deepgram Nova-3** types final text per phrase, at each short pause
  (300 ms) or during long speech; in Emacs the words still being
  recognised show as the dimmed tail.
- **ElevenLabs Scribe Realtime** types text per phrase, after each pause
  of a second (about 1.4 s after the phrase ends), else after you stop
  (0.2-0.7 s); in Emacs the partial transcript shows as the dimmed tail,
  its first words about 1.3-1.4 s after the start.
- **Gemini Transcribe Live** types final text per stretch of speech; in
  Emacs the interim hypothesis shows as the dimmed tail (not measured yet).
- **Soniox** types final words as Soniox settles them, while you speak; in
  Emacs the provisional words show as the dimmed tail (not measured yet).
- **Gladia** types each final utterance, after 0.3 s of silence; in Emacs
  the partial utterance shows as the dimmed tail (not measured yet).
- **Whisper and Parakeet** trail your speech by a few seconds on a CPU
  (numbers in [Parakeet](#parakeet)).
- **An API after you stop** answers in about 1-3 s.

In short: Nemotron for private and fast, Parakeet or Whisper for
corrected text that stays local, Mistral for word by word from the
cloud, Deepgram, ElevenLabs, Gemini, Speechmatics, Soniox or Gladia for final text per phrase with the tail in
Emacs (ElevenLabs' free plan for non-commercial use), an API
after you stop for the most accurate text at the cost of waiting.

## Streaming: type while you speak

With `--stream` (or `streaming: true` under `transcription:`), words appear
while you are still talking instead of all at once when you stop. Streaming
runs in mode local (not `--api`). Seven engines are available: three local
models, [OpenAI's Realtime API](#openai-realtime-streaming-from-the-cloud),
[Mistral's Voxtral Realtime](#mistral-voxtral-realtime-word-by-word-from-the-cloud),
[Deepgram Nova-3](#deepgram-nova-3-final-text-with-a-live-tail-in-emacs)
and [ElevenLabs Scribe Realtime](#elevenlabs-scribe-realtime-text-per-phrase-a-live-tail-in-emacs),
which need no local model when `final_engine` is `api` with an `api_url`
(otherwise the retry key uses local Whisper, which needs the `local` extra).

When the extra of the configured `stream_engine` or `final_engine` is not
installed, TalkType does not exit: it warns in the start-up lines (and the
journal, as a service), plays the error beep once and runs on an engine
that is installed. Streaming falls back to nemotron, else parakeet, else
whisper; nemotron only stands in when `final_engine` is unset, nemotron or
api, since it runs no final pass of another engine. For the same reason
`final_engine` does not apply while nemotron streams (except `api`, see
[Local streaming, the API after you stop](#local-streaming-the-api-after-you-stop)),
and a missing one is not warned about then. An unset `final_engine` follows the engine that
streams, a set one falls back to whisper. The warning names the command
that installs what the config needs, keeping the extras already installed,
for example
`uv tool install --force 'talktype[local,parakeet] @ git+https://github.com/ChristianGeng/talktype'`.
An engine whose extra is there but fails to load (a dependency missing
after an interrupted install, or a Nemotron model that fails to download
or is broken) falls back the same way, and so do openai-realtime,
mistral-realtime, deepgram-realtime, elevenlabs-realtime, gemini-realtime, speechmatics-realtime, soniox-realtime, assemblyai-realtime and gladia-realtime without an API key. A reinstall
leaves the Hugging Face cache alone, so for a Nemotron model that can't
be downloaded or loaded the warning gives no install command. A model
that fails to load names its cache directory instead (for example
`~/.cache/huggingface/hub/models--onnx-community--nemotron-…`), whose
removal makes the next start download it again; a failed download says
why it failed (offline, say). Only without
faster-whisper (the `local` extra) does TalkType stop, unless one of these
cloud engines streams with `final_engine: api`, which needs no local model.

### Whisper (default engine)

Every `--stream-interval` seconds (default 1.0) the recording so far is
transcribed again, and a word is typed once two consecutive transcripts
agree on it; words Whisper is still changing its mind about stay back. When
you stop, a final transcription of the whole recording adds the rest.
Nothing is typed twice.

Each pass costs about a second of CPU with the `base` model, so text trails
your speech by a few seconds; `--cpu-threads` (default up to 8) matters more
for this than the model size.

```yaml
transcription:
  mode: local
  model: base
  streaming: true
  stream_interval: 1.0
  cpu_threads: 8
```

### Parakeet

`--stream-engine parakeet` (config `stream_engine: parakeet`) streams with
NVIDIA's [Parakeet TDT
0.6B v3](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx) instead
of Whisper, run locally through
[onnx-asr](https://github.com/istupakov/onnx-asr) with int8 weights. It
covers English and 24 other European languages, German included, and
detects the language itself (`--language` does not apply to it). It needs
the `parakeet` extra; the model (about 640 MB) downloads on first use.

```yaml
transcription:
  streaming: true
  stream_engine: parakeet
  # final_engine: parakeet   # default: same as stream_engine
```

Parakeet's cost grows with the audio length (about 0.2 s per second of
speech on a laptop CPU), while Whisper pads everything to 30 s and costs
the same up to there. Both report when each word starts (Whisper's word
times add about 0.02–0.06 s to a pass of 5–20 s with `base` on a CPU), so
audio up to the last typed sentence end is dropped from later passes, and
the pass after you stop only reads what is left, with Parakeet or Whisper
as `--final-engine`; passes then stay about as long as a sentence however
long you talk. The journal shows how
long that pass took (`[stream] final pass: 0.4 s for 3.9 s of audio`).

`--final-engine` picks the engine for the pass after you stop. It defaults
to the streaming engine: typed words and the final text then come from the
same model. Mixing them works, but the final text can word something
differently from what is already typed ("wanna" typed, "want to" final
gives "wanna to").

Measured on a 12-core laptop CPU, `base` Whisper vs Parakeet int8, 8
threads, one pass per second, speech played back in real time:

| Clip | Engine | First word | Words while speaking | Last text after stop |
|---|---|---|---|---|
| English, 9 s | Whisper | 5.2 s | 19/28 | 2.0 s |
| | Parakeet | 3.6 s | 20/28 | 2.7 s |
| German, 9 s | Whisper | 3.0 s | 14/21 | 1.7 s |
| | Parakeet | 4.7 s | 17/21 | 2.7 s |
| English, 34 s | Whisper | 3.0 s | 77/93 | 6.2 s |
| | Parakeet | 4.3 s | 84/93 | 2.3 s |

Past 30 s Whisper needs two windows per pass, so it falls behind; on the
34 s clip Parakeet also got every word right where Whisper wrote "pan" for
"plan". For short dictation the two are close. Parakeet also writes fillers
such as "uh" that Whisper drops.

### Nemotron: native streaming

Whisper and Parakeet are offline models, so streaming with them means
transcribing again and again and waiting for two passes to agree; the first
word then lags speech by 3-5 s whatever the model. `--stream-engine
nemotron` uses NVIDIA's [Nemotron 3.5 ASR Streaming
0.6B](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b)
instead, a cache-aware model: it keeps its state from one 560 ms chunk to
the next, so each chunk is decoded once and its words are typed right away.
There is no re-transcription and no pass after you stop, only the last
chunk. It covers 40 locales, English and German among them; `--language`
picks one, otherwise the model detects it.

It runs on the CPU through
[onnxruntime-genai](https://github.com/microsoft/onnxruntime-genai) with the
[INT4 ONNX export](https://huggingface.co/onnx-community/nemotron-3.5-asr-streaming-0.6b-onnx-int4)
(about 790 MB, downloaded on first use). It needs the `nemotron` extra.

```yaml
transcription:
  streaming: true
  stream_engine: nemotron
  language: en            # or de, ...; omit to auto-detect
  nemotron_threads: 4     # see below
```

`--nemotron-threads` defaults to 4. On a laptop with 2 performance and 8
efficiency cores (i7-1255U) a chunk took 320 ms with 4 threads, but 850 ms
with 8 and 1280 ms with 12: extra threads land on the slow cores and hold
the fast ones back. With fewer than about 560 ms per chunk it keeps up with
speech; try 3-6 on other CPUs.

Same laptop and clips as above, speech played back in real time, and here
including a simulated 0.4 s paste (the Whisper and Parakeet numbers above
paste instantly):

| Clip | First word on screen | Words while speaking | Last text after stop | WER |
|---|---|---|---|---|
| English, 9 s | 2.7 s | 29/29 | none left | – |
| German, 9 s | 2.5 s | 21/21 | none left | 0 % |
| English, 34 s | 1.6 s | 90/93 | 0.3 s | 0 % |

The model itself emits its first word about 1.4 s into speech; the rest is
the paste and setting up the recording. It writes fillers such as "uh", and
it always punctuates.

**When a word is missing.** Nemotron sometimes drops a word, and the
recording is gone after a successful dictation. The log tells loud input
that gave no words from input that never arrived (seconds and levels,
never text, no audio kept; the level is the loudest 50 ms segment, the
value `has_speech()` compares with 0.01):

```
[stream] first sound after 4.8 s, first word after 5.2 s
[stream] 3.4 s loud, no words (peak 0.0820)
[stream] 1.2 s of loud audio after the last word (peak 0.0640)
```

- The first line comes once per recording: the delay from the start to the
  first audio above the threshold, and to the first word. A late first
  sound means the microphone woke late (a wireless headset's suspended
  source); a late word after an early sound means Nemotron held it.
  Without a word it reads `first sound after 1.5 s, no word`.
- The second comes once per run of 3 s or more of loud audio without
  words (the first word normally takes 1.6-2.7 s, so shorter stretches
  are not reported).
- The third comes when you stop, if 0.5 s or more of loud audio followed
  the last word (`of loud audio, no word at all` without any word).

The times are those at which the session picks the audio up, which is
within 50 ms of its arrival unless the decoder is busy. Audio recorded
while the model is still loading is picked up only once it has loaded, so
a first sound reported after that long may be the load, not the microphone.

### OpenAI Realtime: streaming from the cloud

`--stream-engine openai-realtime` sends the recording to
[OpenAI's Realtime API](https://developers.openai.com/api/docs/guides/realtime-transcription)
while you speak, in transcription-only mode, and types the words as they
come back. With `final_engine: api` nothing runs locally: TalkType loads
no model, so it needs no GPU, no model download and not even the `local`
extra, only `realtime` (a WebSocket client):

```bash
uv tool install --force 'talktype[realtime] @ git+https://github.com/ChristianGeng/talktype'
```

```yaml
transcription:
  mode: local                    # mode api turns streaming off
  streaming: true
  stream_engine: openai-realtime
  realtime_model: gpt-4o-mini-transcribe   # the default
  final_engine: api              # retry by the API; without it, local Whisper
  api_url: https://api.openai.com/v1/audio/transcriptions
  api_model: gpt-4o-mini-transcribe
  api_key_command: gopass show -o api/openai
  language: en                   # optional; also for numbers
```

- **Connection.** Each recording opens
  `wss://api.openai.com/v1/realtime?intent=transcription`
  (`realtime_url`) with the [API key](#api-key) from `api_key_env` or
  `api_key_command`, under the same rules: only over `wss` (or `ws` to this
  machine), never printed, read again after a 401 or 403. Without a key
  (no `api_key_command`, and `api_key_env` unset or empty at start), or
  without the `realtime` extra, streaming falls back to a local engine
  with a warning. A command is only run on first use, so a failing one
  shows as a failed stream instead. The audio goes out every 50 ms as 24 kHz 16-bit PCM.
- **Turns.** The server's voice activity detection cuts your speech into
  turns at pauses (0.5 s of silence) and transcribes each turn; its words
  are typed as they arrive, in the order spoken. So text appears after
  each pause rather than word by word. When you stop, the rest is
  committed as the last turn and TalkType waits for its words. Line
  breaks and other control characters in the answer become spaces, so a
  terminal never gets an Enter from it.
- **Text.** Numbers, replacements and the vocabulary apply as with the
  other engines; a number held back ("twenty" may become "twenty two") is
  written when its turn ends. With `text.api_vocabulary` the vocabulary
  goes along as the model's prompt. Routes, undo, history and the re-paste
  key work as with Nemotron.
- **Model.** `realtime_model` (`--realtime-model`) is separate from
  `api_model`, which the retry uses. `gpt-4o-mini-transcribe` is the
  cheaper of the two GPT-4o transcription models; `gpt-4o-transcribe` is
  the more accurate one. `gpt-live-transcribe` and `gpt-realtime-whisper`
  transcribe without turns (TalkType sends them no turn detection, as
  OpenAI requires); untested.

If the stream fails (no network, the key refused, a server error, or the
rest of the recording and its words not through within 15 s after you
stop), you hear the error beep and see
`STREAM FAILED` right away. The recording goes on until you stop it, but
nothing more is sent. The words typed so far stay, and the whole recording
is kept for the retry key, which sends it to the API with
`final_engine: api` (else to local Whisper). If some words were typed
already, retry types the whole dictation again: remove the first copy with
the undo key or by hand. If the stream failed before typing anything and
`final_engine` is `api`, TalkType sends the recording to the API right
after you stop, as it does for a recording Nemotron heard no words in.

Unlike the local engines, every recording goes to OpenAI, live, while you
speak.

### Mistral Voxtral Realtime: word by word from the cloud

`--stream-engine mistral-realtime` sends the recording to
[Mistral's Voxtral Realtime](https://docs.mistral.ai/studio/audio/speech-to-text/transcribe-in-realtime)
while you speak and types each word as it comes back, about the streaming
delay behind your voice, instead of after each pause as OpenAI's Realtime API
does. Like openai-realtime it needs only the `realtime` extra, and with
`final_engine: api` no local model at all:

```bash
uv tool install --force 'talktype[realtime] @ git+https://github.com/ChristianGeng/talktype'
```

```yaml
transcription:
  mode: local                    # mode api turns streaming off
  streaming: true
  stream_engine: mistral-realtime
  mistral_realtime_model: voxtral-mini-transcribe-realtime-3   # the default
  mistral_realtime_delay_ms: 480 # the default
  final_engine: api              # retry by the API; without it, local Whisper
  api_url: https://api.mistral.ai/v1/audio/transcriptions
  api_model: voxtral-mini-transcribe-3
  api_key_command: gopass show -o api/mistral
  language: en                   # optional; also for numbers
```

- **Connection.** Each recording opens
  `wss://api.mistral.ai/v1/audio/transcriptions/realtime?model=…`
  (`mistral_realtime_url`, the model from `mistral_realtime_model` added
  to it) with the [API key](#api-key), under the same rules as
  openai-realtime: only over `wss` (or `ws` to this machine), never
  printed, read again after a 401 or 403, and a fallback to a local engine
  with a warning without a key or the `realtime` extra. The audio goes out
  every 50 ms as 16 kHz 16-bit PCM, as recorded, once the server has
  created the session (as Mistral asks; audio recorded meanwhile is kept).
- **Delay.** `mistral_realtime_delay_ms` (`--mistral-realtime-delay-ms`)
  is how far the text may lag your voice, which Mistral calls the target
  streaming delay: lower types sooner, higher gives the model more of what
  follows and transcribes more accurately. 80 to 1200 ms in steps of 80,
  or 2400; anything else is a config error. 480 is Mistral's default.
- **Text.** The words come as deltas that Mistral never corrects, so each
  is typed as it arrives and nothing is rewritten; when you stop, the rest
  of the audio is transcribed and TalkType waits for the end of the
  transcript (`transcription.done`, whose text adds anything the deltas
  lacked). The model writes numbers as digits itself. Numbers, replacements
  and the vocabulary apply as with the other engines; a number held back
  ("twenty" may become "twenty two") is written after a second of audio
  without new words, as with Nemotron. With `text.api_vocabulary` the
  vocabulary goes along as `context_bias` (up to 100 terms). Routes,
  undo, history and the re-paste key work as with Nemotron; line breaks
  in the answer become spaces.
- **Model.** `mistral_realtime_model` (`--mistral-realtime-model`) is
  separate from `api_model`, which
  the retry uses (`voxtral-mini-transcribe-3`, Mistral's batch model).

A failed stream (no network, the key refused, a server error, no session
from the server within 10 s, the server
ending the transcript before all the audio went out, or the rest not
through within 15 s after you stop) is handled as for
[openai-realtime](#openai-realtime-streaming-from-the-cloud): the error
beep and `STREAM FAILED` at once, the words typed so far stay, and the
whole recording is kept for the retry key, or goes to the API right after
you stop if nothing was typed yet and `final_engine` is `api`.

Every recording goes to Mistral, live, while you speak.

### Deepgram Nova-3: final text, with a live tail in Emacs

`--stream-engine deepgram-realtime` sends the recording to
[Deepgram's live transcription](https://developers.deepgram.com/reference/speech-to-text/listen-streaming)
(Nova-3) while you speak. Deepgram answers with interim results, which it
may still revise, and final ones, which it never does; TalkType types only
the final ones, so nothing it typed is ever rewritten, and in Emacs it
shows the latest interim result as the dimmed tail. Like the other cloud
engines it needs only the `realtime` extra, and with `final_engine: api`
no local model at all:

```bash
uv tool install --force 'talktype[realtime] @ git+https://github.com/ChristianGeng/talktype'
```

```yaml
transcription:
  mode: local                    # mode api turns streaming off
  streaming: true
  stream_engine: deepgram-realtime
  deepgram_realtime_model: nova-3   # the default
  final_engine: api              # retry by Deepgram; without it, local Whisper
  api_url: https://api.deepgram.com/v1/listen
  api_model: nova-3
  api_key_command: gopass show -o api/deepgram
  language: en                   # optional; without it Nova-3's multilingual mode
```

- **Connection.** Each recording opens
  `wss://api.deepgram.com/v1/listen?model=nova-3&…`
  (`deepgram_realtime_url`) with the [API key](#api-key) as
  `Authorization: Token <key>`, as
  [Deepgram asks](https://developers.deepgram.com/docs/authenticating), under
  the same rules as the other cloud engines: only over `wss` (or `ws` to
  this machine), never printed, read again after a 401 or 403, and a
  fallback to a local engine with a warning without a key or the
  `realtime` extra. The settings go in the query: the model
  (`deepgram_realtime_model`), the language (`language`, or `multi`
  without one: Nova-3's
  [code-switching](https://developers.deepgram.com/docs/multilingual-code-switching)
  mode, which detects it), the audio format (16 kHz 16-bit PCM, as
  recorded, every 50 ms as binary messages) and interim results; and
  `smart_format=true`, `endpointing=300` and `utterance_end_ms=1000`,
  which a query in `deepgram_realtime_url` may set otherwise
  (`wss://api.deepgram.com/v1/listen?endpointing=500`, say). When you
  stop, TalkType sends
  [CloseStream](https://developers.deepgram.com/docs/close-stream) and
  waits for the last results and the summary that ends the stream. Audio
  goes out the whole time you record, so the connection needs no
  KeepAlive messages.
- **Text.** A final result comes when you pause
  ([endpointing](https://developers.deepgram.com/docs/understand-endpointing-interim-results):
  300 ms of silence), or during long stretches of speech, so text appears
  phrase by phrase; interim results come about once a second. With
  `smart_format` Deepgram punctuates and writes numbers, dates and the like
  as digits itself. Numbers, replacements and the vocabulary apply as with
  the other engines; a number held back ("twenty" may become "twenty two")
  is written after a second without words
  ([UtteranceEnd](https://developers.deepgram.com/docs/utterance-end)),
  as with the other engines; the 300 ms endpointing pause is too short
  for that. With `text.api_vocabulary` the vocabulary goes
  along as [`keyterm`](https://developers.deepgram.com/docs/keyterm)
  (whole terms, up to 50 and 1000 characters, which keeps them under
  Deepgram's limit of 500 tokens). With `text.verbatim: false` the
  query asks for `filler_words=false` ([Verbatim](#verbatim)). Routes, undo, history and the
  re-paste key work as with Nemotron; line breaks in the answer become
  spaces.
- **Tail.** With `stream_tail` (default on) and the emacs route, the
  latest interim result (after any held number or phrase) shows as the
  dictation's dimmed tail, which the next final result replaces. Other
  routes get only the final text, unless `type_interim` is on.
- **Typing interim words outside Emacs (`type_interim`, default off,
  #186).** Without it, kitty, terminal-paste, `type` and `paste` get a
  phrase only when its final result arrives, so a short dictation comes
  all at once after the stop. With `type_interim: true`
  (`--type-interim`) TalkType types the words the last two interim
  results agree on while you speak, as for
  [Gemini](#gemini-transcribe-live-text-per-phrase-a-live-tail-in-emacs):
  an interim result covers the audio since the last final one, and the
  final writes only its words after the typed ones. Typed words keep the
  interim's form and are never corrected; typed words the final does not
  cover yet carry over to the next phrase, not typed twice. A final that
  contradicts the typed words is aligned with them, nothing is lost, a
  log line gives word counts, and the recording is kept for the retry
  key; so is a phrase that drops typed words carried over from the one
  before, whose words are all written. A final with no words (silence)
  ends the phrase without carrying anything. With `smart_format` (on
  by default) an interim result and its final may write a number
  differently ("twenty two", "22"); the final then counts as a
  contradiction: the typed form stays, the words after it are written
  and the recording is kept. `smart_format=false` in the stream URL
  avoids it, at the cost of the final's formatting.
  In Emacs the option does nothing: the interim result stays the tail.
- **Retry.** With `final_engine: api` and an `api_url` at deepgram.com,
  the retry key (and a recording the stream wrote nothing for) goes to
  Deepgram's
  [pre-recorded endpoint](https://developers.deepgram.com/reference/speech-to-text/listen-pre-recorded):
  the WAV as the request body, `model` (`api_model`, default `nova-3`),
  `language` and `smart_format=true` in the query (a query in `api_url`
  is kept), the key as `Authorization: Token`; a refused request names
  Deepgram's reason in the log. This works in mode api too. Deepgram doesn't take OpenAI's form, and the one `api_key_command`
  serves the stream and the retry alike, so the retry of this profile goes
  to Deepgram.

A failed stream (no network, the key refused, an `Error` message, the
connection closed by Deepgram before its last results, whose reason, such
as `NET-0001`, goes to the log, or the rest not through within 15 s after
you stop) is handled as for
[openai-realtime](#openai-realtime-streaming-from-the-cloud): the error
beep and `STREAM FAILED` at once, the words typed so far stay, and the
whole recording is kept for the retry key, or goes to the API right after
you stop if nothing was typed yet and `final_engine` is `api`.

Every recording goes to Deepgram, live, while you speak.

### ElevenLabs Scribe Realtime: text per phrase, a live tail in Emacs

`--stream-engine elevenlabs-realtime` sends the recording to
[ElevenLabs' realtime Speech to Text](https://elevenlabs.io/docs/api-reference/speech-to-text/v-1-speech-to-text-realtime)
(Scribe v2 Realtime) while you speak. ElevenLabs answers with partial
transcripts, which later ones revise, and committed ones, which it never
changes; TalkType types only the committed ones, so nothing it typed is
ever rewritten, and in Emacs it shows the latest partial transcript as the
dimmed tail. Like the other cloud engines it needs only the `realtime`
extra, and with `final_engine: api` no local model at all:

```bash
uv tool install --force 'talktype[realtime] @ git+https://github.com/ChristianGeng/talktype'
```

```yaml
transcription:
  mode: local                    # mode api turns streaming off
  streaming: true
  stream_engine: elevenlabs-realtime
  elevenlabs_realtime_model: scribe_v2_realtime   # the default; or scribe_v3_live
  final_engine: api              # retry by ElevenLabs; without it, local Whisper
  api_url: https://api.elevenlabs.io/v1/speech-to-text
  api_model: scribe_v2
  api_key_command: gopass show -o api/elevenlabs
  language: en                   # optional; without it ElevenLabs detects the language
```

- **Connection.** Each recording opens
  `wss://api.elevenlabs.io/v1/speech-to-text/realtime?model_id=scribe_v2_realtime&…`
  (`elevenlabs_realtime_url`) with the [API key](#api-key) as the
  `xi-api-key` header, as ElevenLabs asks, under the same rules as the
  other cloud engines: only over `wss` (or `ws` to this machine), never
  printed, read again after a refusal (HTTP 401 or 403, or an
  `auth_error`), and a fallback to a local engine with a warning without
  a key or the `realtime` extra. The settings go in the query: the model
  (`elevenlabs_realtime_model`), the language (`language`, its language
  part: `en` for `en-GB`; without one ElevenLabs detects it), the audio
  format (`pcm_16000`, as recorded, every 50 ms as base64 in JSON, at most
  a second per message), commits by the server's voice activity detection
  (`commit_strategy=vad`), no word timestamps (`include_timestamps=false`), and `vad_silence_threshold_secs=1.0`, which a
  query in `elevenlabs_realtime_url` may set otherwise
  (`wss://api.elevenlabs.io/v1/speech-to-text/realtime?vad_silence_threshold_secs=0.5`,
  say). `entity_redaction` and `transcript_edit` there are a config
  error: TalkType types the committed transcript as it is. When you
  stop, TalkType commits what is left and waits for its transcript.
- **Text.** A committed transcript comes after each pause of a second,
  so text appears phrase by phrase, about 1.4 s after the phrase ends; a
  dictation without such a pause arrives after you stop (0.2 s after the
  stop in a test, and then up to 0.5 s more: a commit by the voice
  activity detection just before the stop can cross the last one, so
  TalkType waits that long for words after it). A dictation that ended
  by this wait rather than by an empty answer keeps its recording for the
  retry key, in case words came later still; the next recording replaces
  it. Partial transcripts come
  about once a second while you speak, the first about 1.3-1.4 s after
  you start (measured with synthetic speech in 2026-12). A commit ends a
  pause, so a number held back ("twenty" may become "twenty two") is
  written then. Numbers, replacements and the vocabulary apply as with
  the other engines; with `text.api_vocabulary` the vocabulary goes along
  as `keyterms` (whole terms, up to 100 and 1000 characters, ElevenLabs'
  limits; keyterms cost extra). With `text.verbatim: false` the query
  asks for `no_verbatim=true`, no filler words, and the retry's batch
  request for that and no sound tags ([Verbatim](#verbatim)). Routes,
  undo, history and the re-paste key work as with Nemotron; line breaks
  in the answer become spaces.
- **Tail.** With `stream_tail` (default on) and the emacs route, the
  latest partial transcript (after any held number or phrase) shows as
  the dictation's dimmed tail, which the next committed transcript
  replaces; a word still being spoken ends in `-` there. Other routes get
  only the committed text, unless `type_interim` is on.
- **Typing partial words outside Emacs (`type_interim`, default off,
  #186).** As for [Deepgram](#deepgram-nova-3-final-text-with-a-live-tail-in-emacs):
  the words the last two partial transcripts agree on are typed while you
  speak, a word still being spoken (ending in `-`) never; the committed
  transcript writes only its words after them. Typed words are never
  corrected; a contradicting commit is aligned, nothing is lost, and the
  recording is kept for the retry key.
- **Retry.** With `final_engine: api` and an `api_url` at elevenlabs.io,
  the retry key (and a recording the stream wrote nothing for) goes to
  ElevenLabs'
  [batch Speech to Text](https://elevenlabs.io/docs/api-reference/speech-to-text/convert):
  the WAV as `file`, `model_id` (`api_model`, default `scribe_v2`),
  `language_code` and the vocabulary as `keyterms` (up to 1000 terms of
  at most 50 characters and 5 words) as form fields, the key as
  `xi-api-key`; a refused request names ElevenLabs' reason in the log.
  This works in mode api too.
- **Free plan.** ElevenLabs' free plan is for non-commercial use only;
  `talktype-usage` reads the credits left (`usage.elevenlabs_key_command`,
  see [Usage and cost](#usage-and-cost)). When the credits are used up,
  ElevenLabs answers `quota_exceeded`, which fails the stream like any
  other error.

A failed stream (no network, the key refused, an error message such as
`quota_exceeded`, the connection closed by ElevenLabs before the last
transcript, or the rest not through within 15 s after you stop) is
handled as for [openai-realtime](#openai-realtime-streaming-from-the-cloud):
the error beep and `STREAM FAILED` at once, the words typed so far stay,
and the whole recording is kept for the retry key, or goes to the API
right after you stop if nothing was typed yet and `final_engine` is `api`.

Every recording goes to ElevenLabs, live, while you speak.

### Speechmatics Realtime: final text, with a live tail in Emacs

`--stream-engine speechmatics-realtime` sends the recording to
[Speechmatics' real-time transcription](https://docs.speechmatics.com/api-ref/realtime-transcription-websocket)
while you speak, in the EU by default. Speechmatics answers with partial
transcripts, which it may still revise, and final ones, which it never
does; TalkType types only the final ones, so nothing it typed is ever
rewritten, and in Emacs it shows the latest partial transcript as the
dimmed tail. Like the other cloud engines it needs only the `realtime`
extra, and with `final_engine: api` no local model at all:

```bash
uv tool install --force 'talktype[realtime] @ git+https://github.com/ChristianGeng/talktype'
```

```yaml
transcription:
  mode: local                    # mode api turns streaming off
  streaming: true
  stream_engine: speechmatics-realtime
  speechmatics_realtime_model: enhanced   # the default; or standard, melia-1, oak-1
  speechmatics_max_delay: 1.0    # the default; 0.7 to 4 seconds
  language: de                   # without one (or auto), melia-1 runs
  final_engine: api              # retry by Speechmatics; without it, local Whisper
  api_url: https://eu1.asr.api.speechmatics.com/v2/jobs
  api_model: enhanced
  api_key_command: gopass show -o api/speechmatics
```

- **Connection.** Each recording opens `wss://eu.rt.speechmatics.com/v2`
  (`speechmatics_realtime_url`; `us.rt…`, `au.rt…`, or
  `global.rt.speechmatics.com`, which routes to the nearest region and so
  may leave the EU) with the [API key](#api-key) as
  `Authorization: Bearer`, under the same rules as the other cloud
  engines: only over `wss` (or `ws` to this machine), never in the URL,
  never printed (a server message quoting it is cut), read again after a
  refusal (HTTP 401 or 403, or a `not_authorised` error), and a fallback
  to a local engine with a warning without a key or the `realtime`
  extra. The first message, `StartRecognition`, carries the settings:
  16 kHz `pcm_s16le` (as recorded, sent as binary messages of at most a
  second, which the server counts), the model
  (`speechmatics_realtime_model`), the language (its language part: `de`
  for `de-AT` or `de_DE`; a bilingual pack such as `cmn_en` as it is),
  partial transcripts, `max_delay`
  (`speechmatics_max_delay`) and an end of utterance after a second of
  silence. Audio goes out once the server answers `RecognitionStarted`.
  When you stop, TalkType sends `EndOfStream` with the number of the last
  audio message and waits for `EndOfTranscript`. That answer sometimes
  doesn't come (one of seven live runs): once a final has arrived,
  TalkType then ends 0.3 s after a final that reaches the end of the
  audio sent, or 1.5 s after the last final, with what was written; the
  recording is kept for the retry key in case words were missing, and
  the log says so in one line of counts. Without any final the 15 s
  below still apply. A
  [provider](#providers-defined-once) for Speechmatics needs a
  `realtime_url` (any of the four regions' hosts): the batch `api_url`'s
  host is not the real-time one.
- **Language.** Enhanced and standard take one language: Speechmatics'
  real-time API can't detect it with them. Without `language` (or with
  `auto`, `talktype-profile language auto`, or `multi`) TalkType runs
  `melia-1` instead, which detects it, also when it changes within a
  sentence; the start-up line says so. `melia-1` and `oak-1` (Oak is
  for medical speech) get `language: multi` and none of what they refuse
  (`max_delay`, the vocabulary, removing disfluencies, the end of
  utterance), and ignore `language`. `talktype-usage` prices a dictation
  without a language at `melia-1`'s rate.
- **Text.** A final transcript comes within `max_delay` of the words:
  with the default 1 s, word by word or a few words at a time, about
  0.3-0.5 s after the words in a live test with a sample voice (2026-12);
  a lower value types sooner, a higher one is more accurate. The first
  partial came 0.4 s after the audio started, and the last final about
  0.3 s after the stop. `melia-1` gives finals about every 1.5 s. A
  second without speech ends an utterance, which writes a number held
  back ("twenty" may become "twenty two"). Numbers, replacements and the
  vocabulary apply as with the other engines; with `text.api_vocabulary`
  the vocabulary goes along as `additional_vocab` (the first 1000 terms
  of at most six words: Speechmatics drops longer ones and recommends no
  more). With `text.verbatim: false` disfluencies are removed
  (`remove_disfluencies`, [Verbatim](#verbatim)). Routes, undo, history
  and the re-paste key work as with Nemotron; line breaks in the answer
  become spaces.
- **Tail.** With `stream_tail` (default on) and the emacs route, the
  latest partial transcript (after any held number or phrase) shows as
  the dictation's dimmed tail, which the next final replaces. Other
  routes get only the final text, unless `type_interim` is on: then the
  words the last two partials agree on are typed while you speak, as for
  [Deepgram](#deepgram-nova-3-final-text-with-a-live-tail-in-emacs).
- **Retry.** With `final_engine: api` and an `api_url` at
  speechmatics.com, the retry key (and a recording the stream wrote
  nothing for) goes to Speechmatics'
  [batch jobs API](https://docs.speechmatics.com/speech-to-text/batch/synchronous):
  the WAV as `data_file` and the settings as `config` (`api_model`,
  default `enhanced`; the language, or `auto`, which batch can detect;
  the vocabulary; removing disfluencies), the request waiting up to 60 s
  for the text (`wait`), about 1.5-5.5 s for a few seconds of audio in a
  live test. TalkType then deletes the job, which Speechmatics would keep
  with the recording otherwise. This works in mode api too.
- **Cost.** Billed per second at an hourly rate
  ([pricing](https://www.speechmatics.com/pricing), 2026-12-14): real-time
  enhanced $0.80 an hour, standard $0.45, `melia-1` $0.40; batch
  enhanced $0.75 (list rates; opting in to Speechmatics' model training
  takes 33% off, which `cost_per_min` can set). Speechmatics has no API for the balance, so
  `talktype-usage` counts the minutes and prices them only.

A failed stream (no network, the key refused, an `Error` message such as
`quota_exceeded`, the connection closed before `EndOfTranscript`, or no
final and no `EndOfTranscript` within 15 s after you stop) is handled as for
[openai-realtime](#openai-realtime-streaming-from-the-cloud): the error
beep and `STREAM FAILED` at once, the words typed so far stay, and the
whole recording is kept for the retry key, or goes to the API right
after you stop if nothing was typed yet and `final_engine` is `api`. A
`Warning` from the server is logged by its type only.

Every recording goes to Speechmatics, live, while you speak.

### Gemini Transcribe Live: text per phrase, a live tail in Emacs

`--stream-engine gemini-realtime` sends the recording to Google's
[Gemini Transcribe Live](https://ai.google.dev/gemini-api/docs/live-api/live-transcribe)
(`gemini-transcribe-live-1`) while you speak. Gemini answers with interim
hypotheses, which later ones revise, and final text, which it never
changes; TalkType types only the final text (the default `VERBATIM` mode,
each final piece is appended), and in Emacs shows the latest interim
hypothesis as the dimmed tail. It needs the `realtime` extra, and `local`
for the Whisper retry configured below (with `final_engine: api` and an
`api_url`, `realtime` alone is enough):

```bash
uv tool install --force 'talktype[local,realtime] @ git+https://github.com/ChristianGeng/talktype'
```

```yaml
transcription:
  mode: local                    # mode api turns streaming off
  streaming: true
  stream_engine: gemini-realtime
  gemini_realtime_model: gemini-transcribe-live-1   # the default; gemini-3.5-transcribe-live is its predecessor
  final_engine: whisper          # the retry key: local Whisper
  api_key_command: gopass show -o api/gemini
  language: en                   # optional; without it Gemini detects the language
```

- **The key is part of the URL.** Google takes the [API key](#api-key) as
  the `key` query parameter of the WebSocket URL, not as a header. So
  TalkType builds the URL with the key only inside the connection call;
  every log line, status, error message and usage record names the URL
  without its query (`wss://generativelanguage.googleapis.com/ws/…`), and
  key-like text in an error from Google is cut. Set
  `gemini_realtime_url` without a key (a `key` there is replaced). The
  usual rules hold: only over `wss` (or `ws` to this machine), read again
  after a refusal, and a fallback to a local engine with a warning without
  a key or the `realtime` extra.
- **Connection.** The first message sets up the session: the model, text
  responses only, and the transcription with `languageCodes` (`language`
  as a BCP-47 code: a bare `en` becomes `en-US`, `de` `de-DE`, and so on
  for the common languages, a regional code goes as written; without one
  Gemini detects the language) and, with `text.api_vocabulary`, the
  vocabulary as `customVocabulary` (up to 1000 terms). TalkType waits for
  `setupComplete`, then sends the audio (16 kHz PCM16 as recorded, base64
  in JSON, about 100 ms per message); when you stop it sends
  `audioStreamEnd`.
- **Text.** Final text comes per stretch of speech; a turn's end releases
  a held number, and numbers, replacements and the vocabulary apply as
  with the other engines. The docs leave open what Gemini sends after
  `audioStreamEnd` when nothing is left to say, so TalkType ends the
  dictation at the turn's end (one that follows text received after the
  end message; an earlier turn's end doesn't count), when the server
  closes the connection cleanly after a final piece (kept for the retry
  key as below), or after 0.5 s following a final piece that
  no turn end followed, or after 2 s without any text (counted from the latest interim or final
  text, not from the end message). If the last phrase had already ended
  (its turn end came, nothing after it), the dictation ends after only
  0.6 s instead, and is complete: words that arrive in that time are still
  written, and the recording is not kept. A dictation that ended by
  one of the other waits keeps its recording for the retry key, in case words
  came later; the next recording replaces it.
- **Turns, and a shorter pause that ends them.** The server cuts the
  speech into turns at an end of speech it detects, and sends a final per
  turn (about 0.4 s after the phrase, while you still speak). Its interim
  text is cumulative within a turn and starts again in the next one.
  `gemini_silence_ms` (`--gemini-silence-ms`, default 300) sends
  `realtimeInputConfig.automaticActivityDetection` with
  `END_SENSITIVITY_HIGH` and that `silenceDurationMs`, which brings the
  finals about 0.5 s sooner than Google's default; `0` or `null` sends
  nothing. A gap shorter than about 0.6 s of silence gives no final until
  the stream ends.
- **Final text after a pause is incomplete; TalkType completes it from
  the interim text, per turn.** The final text of a turn may stop at the
  first pause while its interim text holds everything. When a turn ends
  (`generationComplete`, `turnComplete`, or a `voiceActivity` of type
  `ACTIVITY_END` once the turn's final has arrived; an `ACTIVITY_END`
  before the final changes nothing), TalkType compares the words written
  for that turn with the turn's latest interim text, word by word without
  case and punctuation. If the interim words start with them, the
  remaining interim words are written at that point, before the next
  turn's text (numbers and replacements apply), and a log line gives the
  word counts. If they don't (final text longer than the interim),
  nothing extra is written, a log line gives the word counts, and the
  recording is kept for the retry key. The last turn, which ends after
  the stop, is completed the same way when the dictation ends; one ended
  by a wait is completed too and still keeps its recording. After a
  failure nothing is added.
- **Typing interim words outside Emacs (`type_interim`, default
  off; `gemini_type_interim` is its older name, which `type_interim`
  overrides when set).** Without it, kitty, terminal-paste, `type` and `paste` get
  nothing until a final arrives. With `type_interim: true`
  (`--type-interim`) TalkType types the words of the turn's
  interim text that the last two interim results agree on, the last word
  too, through the numbers and replacements. This assumes that Gemini's
  interim text holds whole words: a word two interim results repeat
  unchanged is typed even if it turns out cut off or wrong. **Words typed
  this way cannot be corrected outside Emacs**: nothing is retracted. When the turn's final arrives,
  only its words after the typed ones are written. **The typed words keep
  the interim's form**: interim text has no punctuation and no capital
  letters of the final, so the final's case and punctuation for those
  words (a capitalised sentence start, a comma after "left") are not
  applied; only the words after them come with the final's form. The
  route is decided once, at the first interim result; the words heard
  while it is decided are typed as soon as it is. If the final
  contradicts the typed words (a word split, joined or heard differently),
  TalkType finds where the typed words end in the final and writes the
  final's words after that point, so no word is lost, though a wrong typed
  word stays on screen; a log line gives word counts only, and the
  recording is kept for the retry key. In Emacs the option does nothing:
  the interim text stays the tail.
- **Tail.** With `stream_tail` (default on) and the emacs route, the
  latest interim hypothesis shows as the dimmed tail, which the next final
  piece replaces. Other routes get only the final text, unless `type_interim` is on.
- **Ten minutes.** A session lasts at most ten minutes, counted from the
  connection; connecting and the setup take part of it, so `recording.max_s`
  (default 600, and 0 means no limit) must be at most 570, a 30 s margin.
  TalkType says so at start when it isn't; the server ends a longer session, which
  fails the stream (the words typed stay, the recording goes to the retry
  key).
- **Retry.** The retry key and `final_engine: api` are not changed by this
  engine: the retry goes to local Whisper, or to the `api_url` you set. A
  Gemini batch retry (`gemini-transcribe-1`) is not built yet.
- **Price.** $0.0038 a minute of audio in and $0.0026 a minute of text out,
  about $0.0064 in all (as of 2026-12); `talktype-usage` counts the audio
  sent. There is no balance query.

A failed stream is handled as for
[openai-realtime](#openai-realtime-streaming-from-the-cloud): the error
beep and `STREAM FAILED` at once, the words typed so far stay, and the
whole recording is kept for the retry key.

Every recording goes to Google, live, while you speak. The protocol is
written from Google's documentation; it has not been run live yet.

### Soniox: final words while you speak, a live tail in Emacs

`--stream-engine soniox-realtime` sends the recording to
[Soniox's real-time API](https://docs.soniox.com/stt/rt/real-time-transcription)
(`stt-rt-v6` by default) while you speak. Soniox answers with tokens
(words, pieces of words and spaces), each provisional or final: a final
token is sent once and never changed, provisional ones are replaced by
the next answer. TalkType types only final text, so nothing it typed is
rewritten, and in Emacs shows the provisional words as the dimmed tail.
It needs the `realtime` extra, and `local` for the retry by Whisper below
(with `final_engine: api` and an `api_url` instead, `realtime` alone):

```bash
uv tool install --force 'talktype[local,realtime] @ git+https://github.com/ChristianGeng/talktype'
```

```yaml
transcription:
  mode: local                    # mode api turns streaming off
  streaming: true
  stream_engine: soniox-realtime
  soniox_realtime_model: stt-rt-v6   # the default
  final_engine: whisper          # the retry; Soniox has no OpenAI-compatible API
  api_key_command: gopass show -o api/soniox
  language: de                   # optional; a hint, without it Soniox detects the language
```

- **Connection.** Each recording opens
  `wss://stt-rt.soniox.com/transcribe-websocket` (`soniox_realtime_url`)
  with the [API key](#api-key) as `Authorization: Bearer`, under the same
  rules as the other cloud engines: only over `wss` (or `ws` to this
  machine), never printed, read again after a refusal (HTTP 401 or an
  error response with code 401), and a fallback to a local engine with a
  warning without a key or the `realtime` extra. The key is never in a
  message: Soniox's start request has an `api_key` field, but it is
  deprecated, and from 15 January 2027 Soniox refuses a connection whose
  key comes only that way. The first message is the start request: the
  model (`soniox_realtime_model`), raw audio (`pcm_s16le` at 16 kHz,
  mono, as recorded, binary messages of at most a second), endpoint
  detection, the language as a hint (`language_hints`, its language
  part: `de` for `de-AT`; without one, none) and, with
  `text.api_vocabulary`, the vocabulary as `context.terms` (whole terms,
  at most 6000 bytes of UTF-8 text, which normally stays within Soniox's
  8000 tokens of context; too long a context fails the stream). When
  you stop, TalkType sends an empty text message, as Soniox asks, and
  waits for the last final tokens and the `finished` answer.
- **Text.** Final tokens are typed as they arrive, a word at a time, with
  the spaces Soniox sends (a space is added only before a phrase, never
  next to Chinese or Japanese characters): a word whose last piece is
  final may still grow ("do" then "ing"), so it waits until a space
  follows it, or the end. A Chinese or Japanese character is written at
  once; text in other scripts without spaces (Thai, say) waits for the
  end of the phrase. Endpoint detection sends
  `<end>` after a pause in speech, which ends the phrase, so a number held
  back ("twenty" may become "twenty two") is written then. Numbers,
  replacements and the vocabulary apply as with the other engines.
  Routes, undo, history and the re-paste key work as with Nemotron; line
  breaks in the answer become spaces. Soniox has no switch for filler
  words, so `text.verbatim` changes nothing here, and `text.prompt` is
  not sent.
- **Tail.** With `stream_tail` (default on) and the emacs route, the word
  still held and the provisional words after it show as the dictation's
  dimmed tail.
- **Typing provisional words outside Emacs (`type_interim`, default off,
  #186).** As for [Deepgram](#deepgram-nova-3-final-text-with-a-live-tail-in-emacs):
  the words the last two answers agree on are typed while you speak (the
  last one only once a space or a sentence mark ends it), the final text
  writes only its words after them. Typed words are never corrected; a
  contradicting final is aligned, nothing is lost, and the recording is
  kept for the retry key, as it is when a phrase ends without confirming
  typed words. Words are told by spaces, so text without them is not
  typed ahead.
- **Retry.** Soniox's file API (`stt-async-v6`) takes an upload, a job
  and polling, not the one request TalkType sends, so it is not built:
  the retry goes to local Whisper (`final_engine: whisper`, the `local`
  extra) or to the `api_url` you set.
- **Price.** $0.12 an hour, about $0.002 a minute (as of 2026-12);
  Soniox bills the whole time the connection is open, so TalkType closes
  it as soon as the answer is there. `talktype-usage` counts the audio
  sent. Without credit Soniox answers the start request with
  `organization_balance_exhausted` (402), which fails the stream like any
  other error.
- **Two key types** (#253). Soniox has project keys (`snx_proj_…`), which
  transcribe, and organization keys (`snx_org_…`), which only read the
  balance; neither does both, so the stream's `api_key_*` needs a project
  key and `usage.soniox_key_*` an organization key. A stream started with
  an `snx_org_` key fails at once, without connecting, saying so
  (`⚠️ STREAM FAILED`); the key is never shown. Keys with another prefix
  go on as before. A 401, or a 403 `permission_denied`, makes TalkType
  read the key again at the next dictation, so a key fixed in your
  password store works without a restart.
- **Balance** (#221). `talktype-usage` reads the prepaid USD left
  (`GET /v1/organization/balance`) and `usage.low_balance.soniox` warns at
  start, see [Usage and cost](#usage-and-cost). The key needs Soniox's
  organization permission: set `usage.soniox_key_command` or
  `soniox_key_env` to such a key, else the stream's `api_key_*` is tried,
  as the flags and file set them for this run, and only while the
  stream's URL is on a Soniox host (a local server's key never goes to
  Soniox).
  A speech-to-text-only key gets HTTP 403, shown as a balance line that
  names the missing permission and the console
  (`https://console.soniox.com`), never an error; for a `snx_proj_` key
  the line says it is a project key and the balance needs an
  organization key (`snx_org_…`). An exhausted balance is
  shown as such (with autopay, if on); with invoice billing there is no
  prepaid balance and the line says so.

A failed stream (no network, the key refused, an error response, the
connection closed before `finished`, or the rest not through within 15 s
after you stop) is handled as for
[openai-realtime](#openai-realtime-streaming-from-the-cloud): the error
beep and `STREAM FAILED` at once, the words typed so far stay, and the
whole recording is kept for the retry key.

Every recording goes to Soniox, live, while you speak. The protocol is
written from Soniox's documentation; the connection and the error answer
were checked live (2026-12), the transcript not yet, for want of credit.

### Gladia: final utterances while you speak, a live tail in Emacs

`--stream-engine gladia-realtime` sends the recording to
[Gladia's live API](https://docs.gladia.io/chapters/live-stt/quickstart)
(`solaria-1`, the one model the init request's reference lists) while you
speak. Gladia answers per utterance, partial (it may change) or final
(never revised). TalkType types only final utterances, so nothing it typed
is rewritten, and in Emacs shows the partial one as the dimmed tail. It
needs the `realtime` extra, and `local` for the retry by Whisper below:

```bash
uv tool install --force 'talktype[local,realtime] @ git+https://github.com/ChristianGeng/talktype'
```

```yaml
transcription:
  mode: local                    # mode api turns streaming off
  streaming: true
  stream_engine: gladia-realtime
  gladia_realtime_model: solaria-1   # the default
  final_engine: whisper          # the retry; see below
  api_key_command: gopass show -o api/gladia
  language: de                   # optional; without it Gladia detects the language
```

- **Connection.** Unlike the other cloud engines a recording starts with
  an HTTP request: `POST https://api.gladia.io/v2/live`
  (`gladia_realtime_url`, https, or http to this machine) with the
  [API key](#api-key) as the `x-gladia-key` header and the settings as
  JSON. Gladia answers with a WebSocket URL that holds a temporary token,
  and the audio goes over it (no key header there). The same rules as the
  other cloud engines apply: the key is never printed, read again after a
  refusal (HTTP 401 or 403, or an error message with that status), and
  there is a fallback to a local engine with a warning without a key or the
  `realtime` extra. The token is cut from every message, log line and
  status like the key, and the WebSocket URL is only used if it is `wss`
  (or `ws` to this machine). The init request holds: raw audio
  (`wav/pcm`, 16 bit, 16 kHz, mono, as recorded; binary messages of at
  most a second), partial and final transcripts (and the post-processing
  messages; speech and processing events are off), 0.3 s of silence as
  the end of an utterance (`endpointing`, Gladia's default of 0.05 s would
  cut at every breath), the language and, with `text.api_vocabulary`, the
  vocabulary. When you stop, TalkType sends `{"type": "stop_recording"}`
  and waits for the last finals and `post_final_transcript`, or the clean
  close Gladia ends post-processing with.
- **Language.** `transcription.language` goes as one language in
  `language_config.languages`, its language part (`de` for `de-AT`); the
  list of codes is Gladia's (German, `de`, is on it), and
  `talktype-profile language` refuses a code that isn't on it. Without
  one, with `multi` or `auto`, or with a code Gladia doesn't list (set
  in a profile for another engine, say: `yue`), the list is empty and
  Gladia detects the language (`code_switching` stays off).
- **Vocabulary.** With `text.api_vocabulary` the terms go as
  `realtime_processing.custom_vocabulary` (plain strings). The reference
  names no limit, so TalkType sends at most 100 terms of 100 characters;
  the start-up line says how many fit. `text.prompt` is not sent, and
  Gladia has no switch for filler words, so `text.verbatim` changes
  nothing.
- **Text.** A final utterance is typed as it arrives, a space before it,
  and ends a turn, so a number held back ("twenty" may become "twenty
  two") is written then. Numbers, replacements and the vocabulary apply as
  with the other engines. Routes, undo, history and the re-paste key work
  as with Nemotron; line breaks in the answer become spaces.
- **Tail.** With `stream_tail` (default on) and the emacs route, the
  partial utterance shows as the dictation's dimmed tail.
- **Typing partial words outside Emacs (`type_interim`, default off).** As
  for [Deepgram](#deepgram-nova-3-final-text-with-a-live-tail-in-emacs):
  the words the last two partial utterances agree on are typed while you
  speak, the final writes only its words after them. Typed words are never
  corrected; a contradicting final is aligned, nothing is lost, and the
  recording is kept for the retry key, as it is when the stream ends with
  typed words no final confirmed.
- **Retry.** Gladia's pre-recorded API is an upload followed by a job, not
  the one request TalkType sends, so it is not built: the retry goes to
  local Whisper (`final_engine: whisper`, the `local` extra) or to the
  `api_url` you set.
- **Price.** From EUR 0.35 an hour on Solaria-3 (about 0.00583 a minute),
  EUR 0.43 on Solaria-1, the model TalkType asks for by default (0.00717 a
  minute, as of 2026-12). The usage file counts the number as it is: the
  page lists euros, TalkType makes no conversion. New accounts get EUR 50
  of credit; the free hours each month ended in July 2026.
  `talktype-usage` counts the audio sent. There is no balance query.

A failed stream (no network, the key refused, an error message, the
connection closed before the end, or the rest not through within 15 s
after you stop) is handled as for
[openai-realtime](#openai-realtime-streaming-from-the-cloud): the error
beep and `STREAM FAILED` at once, the words typed so far stay, and the
whole recording is kept for the retry key.

Every recording goes to Gladia, live, while you speak. The protocol is
written from Gladia's documentation (init request, quickstart, WebSocket
reference and pricing page); **it has not been tested against the live
service**: that needs a key, and the Solaria-3 model the pricing page
names is not in the init request's reference, so `gladia_realtime_model:
solaria-3` is untried.

### AssemblyAI: a turn's final text while you speak, a live tail in Emacs

`--stream-engine assemblyai-realtime` sends the recording to
[AssemblyAI's streaming API](https://www.assemblyai.com/docs/streaming/getting-started/transcribe-streaming-audio)
(`assemblyai-stt-3-7-realtime`, AssemblyAI-STT-3.7-Realtime, by default)
while you speak. AssemblyAI answers with `Turn` messages: partial ones
while a turn goes on, and one with `end_of_turn` true when it is over, its
text re-transcribed as a whole. TalkType types the final text of each turn
and, in Emacs, shows the partial words as the dimmed tail. It needs the
`realtime` extra, and `local` for the retry by Whisper below:

```bash
uv tool install --force 'talktype[local,realtime] @ git+https://github.com/ChristianGeng/talktype'
```

```yaml
transcription:
  mode: local                    # mode api turns streaming off
  streaming: true
  stream_engine: assemblyai-realtime
  assemblyai_realtime_model: assemblyai-stt-3-7-realtime   # the default
  final_engine: whisper          # the retry; no AssemblyAI batch request is built
  api_key_command: gopass show -o api/assemblyai
  language: de                   # optional; a bias, not a filter
```

- **Connection.** Each recording opens
  `wss://streaming.assemblyai.com/v3/ws` (`assemblyai_realtime_url`; the
  `streaming.us.` and `streaming.eu.assemblyai.com` hosts are the vendor's
  too) with the [API key](#api-key) as the `Authorization` header alone,
  without `Bearer`, under the same rules as the other cloud engines: only
  over `wss` (or `ws` to this machine), never printed, read again after a
  refusal (AssemblyAI closes with code 1008, "Unauthorized Connection"),
  and a fallback to a local engine with a warning without a key or the
  `realtime` extra. The settings are in the URL's query: `speech_model`,
  `encoding=pcm_s16le`, `sample_rate=16000`, the language and, with
  `text.api_vocabulary`, the vocabulary; a parameter you put in the URL
  yourself (`mode`, `max_turn_silence`, ...) is kept. Nothing is sent
  before the audio: raw 16 kHz mono PCM16 as binary messages of 100 ms (a
  message must be 20 to 1000 ms, so a last piece under 20 ms joins the one
  before it). When you stop, TalkType sends `{"type": "Terminate"}`, which
  finalizes the open turn, and waits for it and for `Termination`.
- **Language.** German is one of the 32 languages all of AssemblyAI's
  real-time models handle (Universal-3.6 Pro and the 3.7 models alike), so
  the default model does German. Streaming takes no single language code:
  `transcription.language` goes as `language_codes`, a JSON list of its
  language part (`["de"]` for `de-AT`), which AssemblyAI documents as a
  bias, not a filter; without one the model finds the language itself.
- **Vocabulary.** With `text.api_vocabulary` the terms go as
  `keyterms_prompt`: at most 100 terms of at most 50 characters each (a
  longer one, which AssemblyAI ignores, is left out). `text.prompt` is not
  sent, and AssemblyAI has no filler-word switch, so `text.verbatim`
  changes nothing.
- **Text.** A turn's final text is typed whole, once (a repeated final of
  the same `turn_order` is ignored; an empty one, which noise can give, is
  too), and ends the phrase, so a number held back ("twenty" may become
  "twenty two") is written then. If the session ends with a turn still
  open, its partial text is written and the recording kept for the retry
  key. Numbers, replacements and the vocabulary apply as with the other
  engines. Routes, undo, history and the re-paste key work as with
  Nemotron.
- **Tail.** With `stream_tail` (default on) and the emacs route, the open
  turn's partial text shows as the dictation's dimmed tail.
- **Typing partial words outside Emacs (`type_interim`, default off,
  #186).** As for [Deepgram](#deepgram-nova-3-final-text-with-a-live-tail-in-emacs):
  the words the last two partial results agree on are typed while you
  speak (the last one only once a space or a sentence mark ends it), the
  final text writes only its words after them. Typed words are never
  corrected; a contradicting final is aligned, nothing is lost, and the
  recording is kept for the retry key.
- **Retry.** The retry goes to local Whisper (`final_engine: whisper`, the
  `local` extra) or to the `api_url` you set.
- **Price.** $0.30 an hour, about $0.005 a minute (as of 2026-12), billed
  per session duration: the time the connection is open, not the audio
  sent; AssemblyAI gives new accounts $50 of credit. TalkType ends the
  session as soon as the answer is there. `talktype-usage` counts the
  billed session time that AssemblyAI's last message (`Termination`)
  reports, and the audio sent when none came (a failure, a timeout).
  There is no balance query.

A failed stream is handled as for
[openai-realtime](#openai-realtime-streaming-from-the-cloud): the error
beep and `STREAM FAILED` at once, the words typed so far stay, and the
whole recording is kept for the retry key.

Every recording goes to AssemblyAI, live, while you speak. The protocol is
written from AssemblyAI's documentation (the pages are named in
`talktype/assemblyai.py`); **it has not been run live yet**: no key was
available when it was built. Two details are unchecked against the real
server: the format of `language_codes` in the query (a JSON list, as
`keyterms_prompt` is documented) and whether the backlog of audio recorded
while connecting, sent faster than real time, is accepted ("Audio
Transmission Rate Exceeded").

### How streamed words reach the window

`--stream-output` (config `stream_output`) picks the route, once per
recording:

- `auto` (default): `emacsclient` when the focused window is Emacs (see
  below); kitty remote control when the focused window is a kitty that
  answers on its socket; one paste per chunk (Ctrl+Shift+V) in the Linux
  terminals listed below, such as GNOME Terminal, Tilix or Alacritty;
  otherwise keystrokes, pasting only chunks with characters that are not
  on the keyboard (ü, ß, €).
- `emacs`: `emacsclient --eval` calls into `talktype.el`, whenever an Emacs
  server answers, whatever window is focused. Without a server the
  recording writes nothing while streaming (the text is in the history).
- `kitty`: `kitten @ send-text` into the kitty window that had the focus
  when the first words came, by its id: the whole dictation lands in that
  window, even if you switch tabs meanwhile. No clipboard, no synthetic
  keys, no focus change, and Unicode arrives intact; over SSH it reaches
  the remote shell like typed input. If kitty can't take the words (the
  window was closed), they are pasted instead and the undo key leaves
  that dictation alone. If kitty doesn't report the focused window's id,
  the dictation goes through `terminal-paste` instead, without undo.
- `type`: `xdotool type` keystrokes, as nerd-dictation does. xdotool makes
  missing characters by remapping a spare key, which kitty misses, so German
  umlauts get lost there.
- `paste`: the clipboard and Ctrl+V per chunk (Ctrl+Shift+V in terminals,
  as for the final text). Each chunk hands the
  clipboard to a new xclip, and makes kitty read
  the clipboard synchronously (up to 2 s, stalling all its windows); on a
  GNOME desktop the terminal stayed blocked until recording stopped.

**Switching windows while dictating.** A streamed dictation never
activates a window: keys and Ctrl+V go out only while the window you
started in still has the focus, while you speak and after you stop. If
you switch to another window, the writing stops there, the status says
`⚠️ FOCUS`, and the whole text is in the history; the re-paste key
(`hotkeys.recovery`, see [Recovery Hotkeys](#recovery-hotkeys)) pastes
the rest, the words that did not reach the window, where you want (the
whole text if TalkType can't tell what was written). Emacs (through its server) and a kitty window (by
its id) keep getting the words whatever has the focus; only before the
first words, while TalkType tells Emacs from a shell in kitty by
kitty's focused pane, does a kitty window need the focus. Without
streaming, the text is pasted after the stop into the window you
started in, as before.

**Alt+Tab while words are typed.** Keys and Ctrl+V wait while you hold
a modifier (Alt, Ctrl, Shift, Super, AltGr) on your keyboard: `xdotool`
would send it up, which closes GNOME's window switcher half way through
Alt+Tab. Speech and transcription go on; the words are written once you
let go, if the window you started in still has the focus, else the
writing stops as above (`⚠️ FOCUS`). Held for 30 s, the words are not
written either, and the journal says
`[keys] Alt_L held for 30 s; keys not sent, taken as the focus moved`;
each wait is one line such as
`[keys] waited 1.2 s for Alt_L to be released`. The final paste and the
re-paste and retry keys wait the same way, then activate the window you
started in, as they always do (after an Alt+Tab, that takes you back to
it). The re-paste key pastes from the key listener, so while it waits
for a modifier other TalkType keys are handled only after you let go.
A modifier bound as one of TalkType's own keys (say `Control_R` as a
hold-to-talk record key) is not waited for. This needs `xinput`, as in
[the stuck modifier check](#linux-every-key-acts-as-if-alt-or-ctrl-shift-were-held);
without it keys go out at once, as before. Emacs and kitty get no keys
and never wait.

In GNOME Terminal, Tilix, Terminator, Alacritty, foot, Konsole, Xfce
Terminal, MATE Terminal, LXTerminal, sakura, Terminology, WezTerm and st,
`auto` pastes each chunk with Ctrl+Shift+V instead of typing it: a program that redraws on every key, such as Claude
Code, falls behind typed keys, so the text showed up only after the
recording and the terminal stopped taking input. A paste arrives as one
block (bracketed paste), in any language, and nothing adds a newline, so a
prompt is never submitted. The clipboard is saved before the first chunk
and restored once after the recording; if it can't be set (no xclip), the
recording types instead. The blocking described for `paste`
was kitty reading the clipboard synchronously; a kitty without remote
control therefore keeps keystrokes, and so do xterm and urxvt, which don't
paste on Ctrl+Shift+V, and every window whose WM_CLASS is not exactly one
of these terminals (Steam or Postman, say, though their names contain
"st"). In xterm and urxvt (WM_CLASS exactly `xterm`, `uxterm`, `urxvt`,
`rxvt` or `rxvt-unicode`) the text after you stop, a chunk with non-ASCII
characters and the re-paste and retry keys are typed too; the typed text
doesn't use the clipboard. These terminals paste on Shift+Insert, which
pastes different selections in each. A text with a line break, tab or
other control character, or one your locale can't encode, is the
exception: typed, a line break would be Return and run the line, so it
is pasted as before, which these terminals usually ignore. It stays in the history; to get it in, copy it
from `~/.cache/talktype/history.jsonl`. When X stops answering while
TalkType types, part of the text may be in the window already; delete it
before the re-paste key types all of it again.

The kitty route needs kitty's remote control socket. In `kitty.conf`
(read at kitty start, so restart kitty once):

```
allow_remote_control yes
listen_on unix:${XDG_RUNTIME_DIR}/kitty-{kitty_pid}.sock
```

and the same socket for TalkType; `{kitty_pid}` is filled in from the
focused window, since kitty otherwise appends its PID to the name:

```yaml
transcription:
  streaming: true
  stream_engine: nemotron
  stream_output: auto
  kitty_socket: unix:/run/user/1000/kitty-{kitty_pid}.sock   # your XDG_RUNTIME_DIR
  kitten: /home/me/.local/kitty.app/bin/kitten   # if not on the service's PATH
```

A socket under `$XDG_RUNTIME_DIR` is only reachable by you; an abstract
`unix:@…` socket can be reached by any local user.

### Emacs

In Emacs, keys are commands: with evil in normal state `DEL` is a motion,
and the minibuffer, isearch or org-agenda bind keys of their own. The
`emacs` route therefore edits the buffer itself, through `emacsclient` and
the functions in [`talktype.el`](talktype.el):

- `talktype-begin` opens a dictation region at point in the selected
  window's buffer; while it is open the words are underlined
  (face `talktype-provisional`).
- `talktype-append` inserts each chunk at the region's end, before the
  tail; `talktype-replace-region` replaces the region's settled text (for
  corrections).
- `talktype-set-tail` shows the words a Whisper or Parakeet pass heard but
  has not settled on yet, dimmed (face `talktype-tentative`) at the end of
  the region, and the next pass rewrites them; see the tail below.
  The face is italic, in a colour halfway between the `default` face's
  foreground and background, computed from the current theme and again
  when you switch themes (some themes make `shadow`, the old look,
  almost the background). `talktype-tail-blend` (default `0.5`) is the
  share of the foreground: 1 is the text's own colour. On a text
  terminal where no colour can be computed it stays `shadow` in italics.
  To set your own look, customize the face (`M-x customize-face`,
  `custom-set-faces`, `set-face-attribute`, or define it in your theme):
  TalkType then leaves it alone.
- `talktype-end` removes the tail and the underline and closes the region. The whole
  dictation is one undo step, unless you edited the buffer yourself
  meanwhile: then its chunks stay separate undo steps, so undoing the
  dictation never takes your own edits along.

With the `whisper` and `parakeet` stream engines, a word is written only
once two passes agree on it, so the settled text trails your speech by a
pass or two. In Emacs the rest of each pass appears right away as the
dimmed tail: the next pass replaces it, words that settle move into the
dictation's text, and when you stop, the final transcript replaces
whatever tail is left. The tail is never part of the dictation's text: it
leaves no undo step of its own, and `talktype-undo-last` and the undo key
see only the settled words. Each pass changes the tail in the same
`emacsclient` call as its settled words, and not at all if it is
unchanged. `--no-stream-tail` (config `stream_tail: false`) writes only
the settled words, as before; Nemotron's words are final as they come and
have no tail, and the other routes never get one.

The text never appears in `emacsclient`'s arguments, which other users of
the machine can read in `/proc/<pid>/cmdline`: each chunk (also the tail,
the final text and what the undo key checks) goes into a file only you can
read, in `$XDG_RUNTIME_DIR/talktype` (else `talktype-<uid>` in the
temporary directory), and `talktype-read-file` reads and deletes it. If
that directory is not yours alone, nothing is sent and the text stays in
the history. A relative `$XDG_RUNTIME_DIR` is ignored. The directory's
parent must be safe too: yours and closed to others, or root's and sticky
(`/tmp`), so that nobody else can rename or replace the directory. If the
temporary directory's `talktype-<uid>` name is taken by something that is
not your private directory (another user can reserve it in a shared
`/tmp`), or the runtime directory is open to others, TalkType makes a
fresh `talktype-…` directory in the temporary directory for the run and
removes it at exit; if that one is not safe either, nothing is sent. When
`emacsclient` times out, the files stay, since Emacs may only be busy and
run the request later (as it would have inserted the text from the
arguments); each write removes the files older than 60 seconds that Emacs
never read. On
Windows, which has no user IDs to check, the emacs route's private files
are not supported: nothing is sent, the text stays in the history and the
log says so.

The Emacs server must be able to read that directory: the same user, on
the same filesystem, so not an Emacs in a container or flatpak. And
`talktype.el` must be as new as TalkType: with an older one loaded (after
`uv tool install --force` upgraded only the command), TalkType opens no
dictation, logs and shows "update and reload talktype.el", and the text
stays in the history. Update the file and reload it (`M-x load-file`, or
restart Emacs).

The evil state and the mark stay as they are, and point moves along only if
it was at the end of the dictation. Selecting another buffer meanwhile does
not matter: the words keep going into the buffer the dictation started in.
In a read-only buffer, the minibuffer or during isearch, `talktype-begin`
refuses and that recording writes nothing into Emacs (never keys, never
Ctrl+V); the text is still in the history for the recovery key. The same
holds when Emacs stops taking words halfway (server gone, buffer killed):
the rest of that recording is not written, to leave no gaps. A region that
could not be closed is closed by the next dictation.
Either way TalkType plays the error beep once, and when `talktype.el` is the
one refusing, Emacs shows why in the echo area (and `*Messages*`), e.g.
`TalkType: *daemons* is read-only`. Instead of `✅ DONE` the status then says
`⚠️ NOT WRITTEN` (nothing reached Emacs) or `⚠️ PARTLY WRITTEN` (the words
before the stop did), and there is no success beep.

While a dictation is open the mode line shows a red `● REC` (face
`talktype-recording`, in `global-mode-string`, so doom-modeline shows it
too); `(setq talktype-mode-line nil)` turns the indicator off.

`M-x talktype-undo-last` removes the last dictation again: if its text is
still exactly as TalkType wrote it, the command deletes just it — even
after you typed elsewhere in that buffer — as one undo step, and it works
from any buffer. If the text was edited, the buffer is read-only or was
killed, or a dictation is still running, it refuses and changes nothing.
TalkType's undo key (`hotkeys.undo`, see [Recovery Hotkeys](#recovery-hotkeys))
runs the same command. A Doom binding for it:

```elisp
(map! :leader :desc "Undo last dictation" "t U" #'talktype-undo-last)
```

The transcript reaches Emacs as data, never as code: it is passed as a Lisp
string literal with `\` and `"` escaped and everything outside printable
ASCII written as `\uXXXX`, so quotes, backslashes or parentheses in speech
are only ever inserted.

Setup: start a server in the Emacs you dictate into and load `talktype.el`
from the clone, e.g. in Doom's `config.el`:

```elisp
(add-to-list 'load-path "~/src/talktype")   ; your clone
(require 'talktype)
(global-set-key [f9] #'ignore)              ; TalkType's record key (hotkeys.record)
(server-start)                              ; unless already running, or emacs --daemon
```

TalkType does not grab its record key, so the focused Emacs receives it
too; bind whatever key `hotkeys.record` is set to (F9 by default) to
`ignore`. With F10, Emacs would otherwise run `menu-bar-open` on every
dictation. A record key Emacs does not bind, such as Pause, needs no such
line.

With Doom or straight.el, install only `talktype.el` from this repository
instead of using a clone: in Doom's `packages.el`

```elisp
(package! talktype
  :recipe (:host github :repo "ChristianGeng/talktype" :files ("talktype.el")))
```

and `(use-package! talktype)` in `config.el`, then `doom sync` and restart
Emacs (`doom/reload` does not add a newly installed package to the
`load-path`).

From MELPA (once the package is accepted there; until then use the clone
or the recipe above), the package is `talktype`:

```elisp
(require 'package)
(add-to-list 'package-archives '("melpa" . "https://melpa.org/packages/") t)
(use-package talktype
  :ensure t)                                ; or M-x package-install RET talktype RET
```

The recipe MELPA is given is

```elisp
(talktype :fetcher github :repo "ChristianGeng/talktype" :files ("talktype.el" "LICENSE"))
```

Installing the package gives Emacs the functions and the lighter
(`talktype-mode`); it does nothing else without the TalkType program, which
records, transcribes and calls the functions through `emacsclient`. Install
that first (see [Installation](#installation)).

`talktype.el` is only the Emacs side: the dictation, the profiles and the
service come from TalkType itself, installed as a uv tool (see
[Installation](#installation)). The two are updated separately, `uv tool
install --force …` for TalkType and `doom sync -u` (or straight's update)
for `talktype.el`; update both, since a newer `talktype.el` may use a
newer `talktype-profile`.

`M-x talktype-switch-profile` switches [profiles](#profiles): it offers
the profiles `talktype-profile --json` lists and `none`, the active one
marked and the default, those in folders grouped by folder (Emacs 30 and
later; the names, such as `api/mistral-live`, are complete in any), then runs `talktype-profile use NAME` in the
background, so Emacs does not wait for TalkType's restart, and shows its
answer in the echo area (`TalkType: Profile: api/mistral-live. TalkType restarted.`).
`talktype-profile-command` names the command; set it to the full path
(`~/.local/bin/talktype-profile`) if Emacs's `exec-path` does not have it.

`M-x talktype-set-language` sets the [dictation
language](#dictation-language): it offers `auto`, the codes the active
engine takes (only those for Nemotron; for the others a list of common
ones, and any other code can be typed) and `none` (the profile's
language again), the active one marked and the default, then runs
`talktype-profile language CODE` in the background, as profile switching
does. `M-x talktype-toggle-language` switches to the next language of
`talktype-language-cycle` (default `("en" "de")`: English and German
alternate), for a key:

```elisp
(global-set-key (kbd "C-c t l") #'talktype-toggle-language)
```

`M-x talktype-usage` shows [what dictation costs](#usage-and-cost): it
runs `talktype-usage` in the background and shows its summary in the
buffer `*TalkType usage*` (`q` closes it, `g` reads the usage again in the
background with the same arguments, the old text staying meanwhile); with a
prefix argument (`C-u M-x talktype-usage`) it asks no provider for its
balance, and `g` keeps that. `P` switches the buffer between the sums per
provider and per profile (`talktype-usage-toggle-by-profile`, `--by-profile`;
`g` keeps the view).
`talktype-usage-command` names the command, as for profiles;
`talktype-usage-timeout` (120 s) kills one that hangs, so `g` works again.
The buffer is in `talktype-usage-mode`, derived from `special-mode`, so
it can be configured by mode. Under evil (Doom Emacs) `g` is evil's own
prefix, so the buffer starts in motion state and `gr` refreshes it (`q`
still closes it); `SPC b r` in Doom (`M-x revert-buffer`) works too. Nothing
changes without evil, which TalkType does not depend on.
A refresh updates the buffer in place: each window keeps its line, an older
result never replaces a newer one, and a view you closed stays closed.

`M-x talktype-mode` (global; `(talktype-mode 1)` in your init file)
shows TalkType in the mode line: ` TT:Gem/de` (the active
profile's name, shortened, and the dictation language, `auto` when the
engine detects it), ` TT:off` while TalkType's service is not running,
` TT:?` until it has been read. The tooltip names the whole profile
(`api/gemini-live`). mouse-1 or mouse-3 on the lighter pops up a menu
(`easy-menu`, GUI and text frames alike): **Profile** (a submenu per
folder, the active profile ticked), **Language** (`auto` and the engine's
codes, the current one ticked), **Usage and cost**, **Services** (`M-x
daemons` if installed, where the service is started and stopped; the mode
itself never starts or stops it), **Reload logos**, **Fetch logos** and
**Turn off the lighter**. The menu is built from what the mode last read
and runs no process (opening it starts a background read, so profiles
added since show up the next time); profiles directly in `profiles/` are
under "Top-level profiles"; before the first read, Profile and Language
show "not read yet", and nothing is ticked when the config can't be
read. Language ends with **none** (the profile's or config's language
again) and offers no code the engine lacks; while `profile.yaml` is a
regular file the profile entries are disabled until it is moved. `M-x talktype-dispatch` offers the same actions as a
`transient` prefix (Emacs 28 and later; without transient it pops up the
menu at point), for example:

```elisp
(global-set-key (kbd "C-c t d") #'talktype-dispatch)
```

It reads `talktype-profile --json` in the background when
`language.yaml`, `profile.yaml` or `config.yaml` in
`talktype-config-directory` changes (also when switched from a shell)
and after `talktype-switch-profile` and `talktype-set-language`, and
asks `systemctl --user is-active talktype` (`talktype-service-command`)
every `talktype-status-interval` seconds (30; it must be above 0). A
directory made later is watched from the next check on. A command that
can't be run is named once in the echo area, and the mode line shows
` TT:?`. Dictation does not need the mode. `talktype-command-map` holds the commands for a prefix key of
your choice (`p` profile, `l` language, `t` toggle language, `u` usage,
`d` dispatch, `z` undo):

```elisp
(define-key talktype-mode-map (kbd "C-c t") talktype-command-map)
```

`talktype-status-abbreviations` shortens the profile's name in the
lighter: regexps and their replacements, applied in order to the last
part of the profile's path, each to what the rules before it left. By
default `-live` is dropped, `-after-stop` becomes `·stop`, and the
vendors and engines become `11L`, `DG`, `Gem`, `Mis`, `OAI`, `Nem`,
`Pk`, `SM`, `Snx`, `AAI` and `Gla`, also inside other names (`my-openai-proxy` shows
as `my-OAI-proxy`): `api/elevenlabs-live` is ` TT:11L/de`,
`mixed/nemotron-openai` ` TT:Nem-OAI/de`. A replacement may be an icon.
A name the rules leave empty, or a rule that isn't a valid regexp, shows
the full name; without a profile the lighter says `none`. nil shows the
full names:

```elisp
(setq talktype-status-abbreviations nil)
```

In a graphical frame the lighter can show the providers' logos instead
of `11L`, `DG`, `Gem`, `Mis`, `OAI`, `Nem`, `Pk`, `SM`, `Snx`, `AAI` and `Gla`. The
logos are the vendors' marks, so TalkType ships none: `M-x
talktype-fetch-icons` downloads them once, from each vendor's own site
(`talktype-status-icon-urls`, over https only, each URL once, a whole
PNG or SVG only, and no SVG using CSS variables, `var(--x)`, which
librsvg may draw empty), into `talktype-icon-directory`
(`$XDG_CACHE_HOME/talktype/icons/`, else `~/.cache/talktype/icons/`) and
names in the echo area which worked. It is the only command that goes to
the network; the mode line never does. Emacs waits for it, up to
`talktype-icon-timeout` (15) seconds per URL; `C-g` stops it. Run it
again when a URL changed. The lighter reads each logo once and keeps it:
after putting files into the directory by hand, `M-x
talktype-reload-icons` shows them. A logo is drawn at the line height
(`talktype-status-icon-height` sets pixels) over its abbreviation,
matched as a whole part of the name (`Gem` gets one, `Gemini` doesn't),
and a text terminal of the same Emacs still shows the text; an
abbreviation without a logo stays text, as do the language and the
tooltip. `(setq talktype-status-icons nil)` keeps the text everywhere.

Some logos are a PNG on a white square (`talktype-status-icon-light-background`:
`11L`, `OAI`, `SM`, `Snx`, `AAI`, `Nem`, `Pk`). The lighter draws them without
the white, and on a dark mode line lightens their dark parts toward the
mode line's foreground colour, so no bright tile shows; a theme switch
draws them anew. Near-white inside such a logo goes see-through too.
Without SVG support in Emacs, for a listed SVG and when Emacs can't name
the mode line's colour, the file is drawn as it is, as is every logo with
`(setq talktype-status-icon-style 'original)`.

An init file shared with machines without TalkType (a server without X,
where only Emacs is used) turns the mode on only where TalkType is
installed, so it shows nothing and runs nothing there:

```elisp
(when (executable-find "talktype-profile") (talktype-mode 1))
```

The five functions TalkType calls are also commands, so `M-x
talktype-begin`, `talktype-append`, `talktype-set-tail`,
`talktype-replace-region` and `talktype-end` try the region by hand; `M-x talktype-undo-last` is the
command above.

`stream_output: auto` then picks `emacs` for

- GUI Emacs frames (`WM_CLASS` "emacs", "Emacs") of an Emacs server
  TalkType finds, and
- kitty windows whose foreground process is `emacsclient -nw` connected to
  such a server (its `-s`/`--socket-name`, else its own
  `EMACS_SOCKET_NAME`, as that emacsclient sees it: a relative path from
  its working directory, a name in its own socket directories) or that
  server's own `emacs -nw`
  (from `kitten @ ls`, so kitty's remote control must be set up as above).

Without `emacs_socket`, TalkType finds the server itself: it tries
`EMACS_SOCKET_NAME` from its environment, then every socket in
`$XDG_RUNTIME_DIR/emacs/` and `$TMPDIR/emacs<uid>/` (`/tmp` without
`TMPDIR`), `server` first (a socket of the same name in both directories
is tried twice, as two servers), and takes the one whose Emacs process is the
frame's (`_NET_WM_PID`). An Emacs started as `emacs --daemon=doom` (or
`--fg-daemon=doom`) is found that way, also from a systemd service that
has no `EMACS_SOCKET_NAME`. Like emacsclient, it skips a directory that
isn't yours or that other users may enter, and sockets of other users.
In kitty, an `emacsclient` given a socket path matches only that path.
All `emacsclient` calls of the dictation (and the undo key's) go to the
socket found, and the dictation opens in the frame you recorded in, even
if another frame of that Emacs was selected since (where no frame has the
window's id, the journal says so, and it opens in the selected frame). If
Emacs doesn't close the dictation, TalkType tries twice more, then says
so; the text is written, and the next dictation closes it. The journal's
`[stream] route emacs (socket doom) …` line names it. With `emacs_socket`
set, only that socket is tried, as before. `stream_output: emacs` takes
the first server that answers, in the same order.

An Emacs never gets keys or Ctrl+V by a fallback: they are commands
there. A frame, or a kitty window running Emacs, whose server TalkType
doesn't find gets nothing: the status says `⚠️ NO EMACS SERVER` with the
sockets tried (`tried server; set emacs_socket`), the journal has the same
line with the fix, and the text is in the history for the re-paste key.
That includes an Emacs with no server at all: run `M-x server-start` (or
`(server-start)` in your init file), or choose keys yourself with
`stream_output: type`. The same holds for `stream_output: kitty` when the
focused window is an Emacs frame (it would have pasted), and for the text
written after you stop without streaming, the re-paste key and the retry
key: into an Emacs they go through `emacsclient` and `talktype.el` (which
must be loaded), never by Ctrl+V. Your own choices still apply:
`stream_output: type` and `paste` type or paste anywhere, and
`stream_output: kitty` sends the text into any kitty window, `emacs -nw`
included. TalkType returns to the window you recorded in, but not to a
kitty tab or split within it: switch tabs or splits while it transcribes,
and the text goes to the one that has focus, as before.

## OpenAI-Compatible APIs

TalkType supports any OpenAI-compatible transcription API:

```bash
# OpenAI API
talktype --api https://api.openai.com/v1/audio/transcriptions --api-model whisper-1

# Groq (super fast)
talktype --api https://api.groq.com/openai/v1/audio/transcriptions --api-model whisper-large-v3

# Local OpenAI-compatible server (e.g., faster-whisper-server, whisper.cpp)
talktype --api http://localhost:8080/v1/audio/transcriptions --api-model whisper-1

# Any custom server
talktype --api http://localhost:8002/transcribe
```

TalkType auto-detects OpenAI-compatible endpoints by URL pattern. For custom
servers, it uses a simpler format that works with most Whisper APIs.

### API key

Hosted APIs need a key, sent as `Authorization: Bearer <key>` (to
Deepgram as `Authorization: Token <key>`, to ElevenLabs as
`xi-api-key: <key>`). Give
TalkType either the name of an environment variable that holds it, or a
command that prints it:

```yaml
transcription:
  mode: api
  api_url: https://api.mistral.ai/v1/audio/transcriptions
  api_model: voxtral-mini-latest
  api_key_command: gopass show -o api/mistral
  # or: api_key_env: MISTRAL_API_KEY
```

(`--api-key-command` and `--api-key-env` on the command line.) The command
runs on the first request, not at start, so a password store that is still
locked at login can be unlocked by then; it may take up to 60 s for a
passphrase prompt. Its first line is the key, kept in memory only and never
printed; if the API refuses it (401, 403), it is read again next time. A
service started by systemd doesn't see variables your shell exports, so
there the command is usually the simpler choice. Without either setting,
no key is sent, as for a local server. The key goes only over https, or over
plain http to this machine (`localhost`, `127.0.0.1`, `::1`); TalkType
refuses to send it anywhere else.

Mistral's Voxtral (`voxtral-mini-latest`) and OpenRouter
(`https://openrouter.ai/api/v1/audio/transcriptions`, e.g.
`openai/whisper-large-v3`) take the same request as OpenAI. Deepgram
(`https://api.deepgram.com/v1/listen`, `--api-model nova-3`) gets the WAV
as the request body instead, as its
[pre-recorded endpoint](https://developers.deepgram.com/reference/speech-to-text/listen-pre-recorded)
wants; see [Deepgram Nova-3](#deepgram-nova-3-final-text-with-a-live-tail-in-emacs).
ElevenLabs (`https://api.elevenlabs.io/v1/speech-to-text`, `--api-model
scribe_v2`) gets its own form (`file`, `model_id`, `language_code`); see
[ElevenLabs Scribe Realtime](#elevenlabs-scribe-realtime-text-per-phrase-a-live-tail-in-emacs).

Note that in API mode every recording goes to that provider.

### Local streaming, the API after you stop

The API mode turns streaming off: the text appears after you stop. To keep
typing while you speak and still use the API where TalkType waits anyway,
stay local and make the API the final engine:

```yaml
transcription:
  mode: local
  streaming: true
  stream_engine: nemotron
  final_engine: api
  api_url: https://api.openai.com/v1/audio/transcriptions
  api_model: gpt-4o-transcribe
  api_key_command: gopass show -o api/openai
```

Then:

- the retry key sends the kept recording to the API instead of local
  Whisper;
- with Whisper or Parakeet streaming, the pass after you stop goes to the
  API, and what it heard beyond the typed words is added;
- with Nemotron, its own finish stays the final pass; when it heard no
  words in a recording that was loud enough, TalkType asks the API and
  pastes the answer, instead of `NO SPEECH`. Words Nemotron did write are
  not corrected (yet).

The start-up lines say what goes to the API: with Nemotron `Retry and
recordings Nemotron heard no words in: API gpt-4o-transcribe (…)`, with
Whisper or Parakeet `Final pass and retry: API …`. Without `api_url`,
`final_engine: api` falls back to whisper with a warning.

What goes to the provider: with Nemotron, only a retried recording or one
it heard no words in; with Whisper or Parakeet, every recording with
speech (from 0.5 s, loud enough), whole, for the final pass (its answer
only adds the words not yet typed). The
live typing itself runs locally either way. If the API fails in the final pass, the local Whisper finishes
instead, so the end of the dictation isn't lost; an empty answer to a loud
recording keeps it for the retry key. The key goes only over https (or plain
http to this machine), and the start-up lines show the URL without
credentials. With `text.api_vocabulary`, the vocabulary goes along with
each recording ([Vocabulary](#vocabulary)).

### When the cloud credit runs out

Use the cloud while the credit lasts, then dictate locally. When a cloud
stream engine says its credit or quota is used up, TalkType:

1. shows `⚠️ CREDIT` (for example `elevenlabs: Quota exceeded; now nemotron`)
   instead of `STREAM FAILED`, plays no error beep and logs one `credit:`
   line (engine names only, never the key);
2. transcribes **that dictation's recording** locally and writes the words
   the stream had not typed yet, instead of keeping it for a retry the same
   account would refuse;
3. streams with the local engine **for the rest of the run**, until
   TalkType restarts. A `final_engine: api` becomes the local engine too
   **if the API is the same vendor's** (by host; ElevenLabs' batch API after
   an ElevenLabs stream), so the retry key and the final pass skip the empty
   account; an API of another vendor has its own credit and stays in use.
   The retry key, and the API asked after a stream that heard nothing, go
   local the same way when a batch API says its credit is used up.

If the local engine hears nothing, or only what Whisper makes up, or its text
does not continue the words already typed (a number typed as `22` that the
local engine hears as `twenty two` has no safe boundary), nothing more is
written: the dictation ends as `STREAM FAILED` and the recording stays for
the retry key, which now uses the engine that took over.

The local engine is **Nemotron if its extra is installed, else Whisper**.
With a profile that loads no local model (`final_engine: api`, for example
`api/elevenlabs-live`) it is **loaded on demand**: a few seconds of delay
once (the `⚠️ CREDIT` status reads `Loading nemotron...`), plus the model
download on the first ever use (~790 MB Nemotron, ~150 MB Whisper). If it
can't load, the other one is tried; if neither loads, the stream fails as
before and the recording stays for the retry key. Top up the account and
restart TalkType (or switch profile) to use the cloud again.

Each provider's own error counts, never a rate limit (a 429 for too many
requests, concurrent connections, a quota per minute passes by itself):

| Engine | Counts as used-up credit |
|---|---|
| `elevenlabs-realtime` | message `quota_exceeded`; batch: `detail.status: quota_exceeded`, HTTP 402 |
| `deepgram-realtime` | `INSUFFICIENT_CREDITS`, HTTP 402 (also the pre-recorded retry) |
| `soniox-realtime` | error code 402 (organization balance exhausted) |
| `speechmatics-realtime` | error type `insufficient_funds` |
| `assemblyai-realtime` | "Insufficient Funds" |
| `gladia-realtime` | HTTP / error status 402 |
| `openai-realtime` | `insufficient_quota` |
| `mistral-realtime` | HTTP 402, or an error saying the balance or quota is used up |
| `gemini-realtime` | `RESOURCE_EXHAUSTED` saying the quota is exceeded or billing is needed (not "per minute") |

The doc page each comes from is named in that engine's module. These errors
were written from the documentation, not run against live accounts without
credit; one that a provider words differently falls back to the ordinary
`STREAM FAILED` and the retry key.

#### `transcription.credit_fallback`: local, error or off

| `credit_fallback:` | When the credit runs out |
|---|---|
| `local` (default) | As described above: `⚠️ CREDIT`, local Nemotron/Whisper takes over for this recording and the rest of the run. |
| `error` | A clear error: `❌ CREDIT` status, error beep, the recording kept for the retry key. **Every further dictation is refused at its start** (no recording, no request to the empty account) with the same status, until TalkType restarts or the profile changes. No switch to a local engine. |
| `off` | An ordinary stream failure: `STREAM FAILED` every time. |

`true` still means `local` and `false` means `off` (`--no-credit-fallback`
too); `--credit-fallback` alone is `local`, `--credit-fallback error` and
`--credit-fallback off` set the others. Any other value is a start-up
config error naming the three.

Under `error` the retry key stays allowed (it may go to another vendor's
API, or you topped up and want to try); a credit refusal there shows the
same `❌ CREDIT` status. The vendor rule above applies: an `api_url` of
another vendor still has credit, so only the exhausted vendor's engine (or
batch API, by host) is refused. A batch API that is only a backup (beside
Nemotron or a cloud stream engine, asked when the stream heard no words) is
not refused at the start: that dictation streams as usual, and only when
the backup would be asked is no request sent, `❌ CREDIT` shown and the
recording kept for the retry key. Words typed before a final pass ran out
of credit stay; the recording is kept for the retry key then too.

#### `transcription.credit_fallback_profile`: the profile follows the engine

Under `credit_fallback: local` the engine switch above lasts for the run. So
that a restart (or reboot) does not load the empty account again, and the
profile list, the Emacs `talktype-mode` lighter and its menu show what really
runs, TalkType also **replaces the `profile.yaml` link** with the fallback
profile, atomically, as `talktype-profile use` does, but **without
restarting** the service: the local engine already runs, the running
settings stay as switched, the next start reads the new profile.

- `credit_fallback_profile:` defaults to `local/nemotron`; `none` keeps the
  in-process switch only. The name is a profile as `talktype-profile` lists
  it. A profile the next start would not accept (missing or invalid, an
  unknown engine, an engine whose extra is not installed, such as
  `local/nemotron` without faster-whisper) is a start-up warning (only when
  the profile selected a cloud engine) and is **not linked** when the credit
  runs out: the fallback then works in this run only, as before. It is
  judged as the start would: over `config.yaml` and the language setting,
  with the engines and `--stream` the command line gave.
- Only the profile `profile.yaml` links to is switched, only if it selected
  the account that ran out (its `stream_engine` for a stream; its `api_url`
  for a batch API, or its `provider` unless `config.yaml` sets an explicit
  `api_url`), and only while the link is still the one TalkType started
  with: a `talktype-profile use --no-restart` since is your choice and stays.
  An engine from `config.yaml`, a command-line flag (`--stream-engine`,
  `--api`, `--api-key-env`, `--api-key-command`), `--profile` or
  `$TALKTYPE_PROFILE` is switched in the run only, and the log says why
  (`credit: profile not switched: …`).
- The log says `credit: elevenlabs-realtime has no credit left; profile now
  local/nemotron`, and the `⚠️ CREDIT` status ends in `; profile
  local/nemotron` instead of `; now nemotron`. Names only, never the key.
- Nothing switches back: after topping up, switch the profile yourself
  (`talktype-profile`, `talktype-switch-profile`). In Emacs `talktype-mode`
  picks the changed link up through its file watch.

The status carries the provider's own message, shortened to fit (about 50
characters), for example `❌ CREDIT soniox: balance exhausted (402)`, and
under `local` `⚠️ CREDIT soniox: balance exhausted; now nemotron` (the
provider's text is shortened first, `now <engine>` always stays). The text
is scrubbed first: URLs, `key=` values, key-like runs and the API key are
never shown.

### Model Sizes

| Model | Size | Speed | Accuracy | VRAM |
|-------|------|-------|----------|------|
| tiny | ~75MB | Fastest | Basic | ~1GB |
| base | ~150MB | Fast | Good | ~1GB |
| small | ~500MB | Medium | Better | ~2GB |
| medium | ~1.5GB | Slow | Great | ~5GB |
| large-v3 | ~3GB | Slowest | Best | ~10GB |

For most use cases, `base` or `small` is the sweet spot.

## Whisper API Server

For faster startup, run the included Whisper API server: the model stays
loaded in memory, so TalkType connects instantly.

| Mode | Startup | Memory | Best for |
|------|---------|--------|----------|
| Direct (`talktype`) | ~3-5 s (loads model) | Uses RAM while running | Occasional use |
| Server (`talktype/whisper_server.py`) | Instant | Server keeps model loaded | Heavy use, multiple apps |

The server runs from a clone, with uv:

```bash
git clone https://github.com/ChristianGeng/talktype.git && cd talktype

# Terminal 1 — the server (defaults to CUDA; add --device cpu without a GPU)
uv run --extra local --extra server -m talktype.whisper_server --model base

# Terminal 2 — TalkType against it
talktype --api http://localhost:8002/transcribe
```

### Server Options

```bash
uv run --extra local --extra server -m talktype.whisper_server --help

# Examples:
uv run --extra local --extra server -m talktype.whisper_server --model small   # Better accuracy
uv run --extra local --extra server -m talktype.whisper_server --port 8080     # Different port
uv run --extra local --extra server -m talktype.whisper_server --device cpu    # Force CPU

# Environment variables also work:
WHISPER_MODEL=large-v3 WHISPER_DEVICE=cuda uv run --extra local --extra server -m talktype.whisper_server
```

### Running the Server as a Service (Linux)

```bash
cat > ~/.config/systemd/user/whisper-server.service << 'EOF'
[Unit]
Description=Whisper API Server
After=network.target

[Service]
Type=simple
WorkingDirectory=%h/talktype
ExecStart=%h/.local/bin/uv run --extra local --extra server -m talktype.whisper_server --model base
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now whisper-server
```

Adjust `WorkingDirectory` to your clone and the `uv` path to yours
(`command -v uv`).

A unit written before TalkType became a package runs `whisper_server.py`,
which is now `talktype/whisper_server.py`: in its `ExecStart`, replace
`whisper_server.py` with `-m talktype.whisper_server` and keep the
options, then run `systemctl --user daemon-reload` and
`systemctl --user restart whisper-server`.

### API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Check server status |
| `/transcribe` | POST | Transcribe audio file |
| `/docs` | GET | Interactive web UI — test transcription right in your browser |

```bash
curl -X POST http://localhost:8002/transcribe \
  -F "file=@audio.wav" \
  -F "language=en"
```

## Running as a Service (Linux)

The setup wizard can install TalkType as a systemd user service — just
select "Run at startup" when prompted. It writes the unit below, then runs
`systemctl --user daemon-reload`, `reenable talktype` and `restart talktype`,
so running the wizard again applies its new settings to a running service.
Or write the unit yourself:

```bash
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/talktype.service << 'EOF'
[Unit]
Description=TalkType Voice Typing
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=%h/.local/bin/talktype
Restart=on-failure
RestartSec=5
# Status lines appear in journalctl as they happen.
Environment=PYTHONUNBUFFERED=1

[Install]
# Start with the desktop: under default.target it starts before the
# desktop has set DISPLAY and crashes once per login.
WantedBy=graphical-session.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now talktype
```

Quote an `ExecStart` path that contains spaces in double quotes. If your
unit still says `WantedBy=default.target`, change it and run
`systemctl --user daemon-reload && systemctl --user reenable talktype` to
move the link.

Manage with:
```bash
systemctl --user status talktype   # Check status
systemctl --user restart talktype  # After editing the config
journalctl --user -u talktype -f   # Watch its output
```

Do not set `DISPLAY` in the unit: it is inherited from the desktop session,
and a hard-coded `DISPLAY=:0` crash-loops the service on a session that runs
on another display. If the service cannot reach X at all, import the
session's variables once with
`systemctl --user import-environment DISPLAY XAUTHORITY`. All settings come
from `~/.config/talktype/config.yaml`, so after editing it a restart is
enough. Use `systemctl --user` without `sudo`; under `sudo` it cannot find
your session.

If the first model download stalls at 0 bytes (seen on some networks),
add `Environment=HF_HUB_DISABLE_XET=1` to the unit: it makes the Hugging
Face download use plain HTTPS.

## Using with Claude Code

TalkType works with [Claude Code](https://claude.ai/code) and similar
terminal AI assistants, locally and over SSH:

1. Run TalkType as a service (or in a separate terminal)
2. Focus the terminal with Claude Code — also one where you are SSH'd into a
   remote host
3. Press F9, describe what you want, press F9
4. Your prompt appears in Claude Code; with streaming it grows while you speak

Nothing needs installing on the remote host: the text travels as typed
input. In kitty, the `kitty` route delivers it without the clipboard.

## Using with Browsers

TalkType works in any browser text field:

1. Focus a text field (Google Docs, ChatGPT, Slack, email composer, etc.)
2. Press F9, speak, press F9
3. Your words appear in the browser

Outside kitty it uses the clipboard and the standard paste shortcut
(Ctrl+V / Cmd+V), or keystrokes while streaming, so it works anywhere that
accepts text. After a paste of the whole text, what the clipboard held
before (even nothing) comes back one to three seconds later, unless you
copied or cut other text in the meantime; that stays. A paste or a
streaming recording within those seconds (the re-paste or retry key
right after a dictation, say) keeps the clipboard from before for its
own restore, so the one that comes back is still yours, not the earlier
dictation. (Text you copy in the second after a streaming recording
ends can still be replaced by the clipboard from before it.)

## Troubleshooting

### Linux: Hotkey not working
pynput requires X11. If using Wayland, either:
- Switch to an X11 session
- Run with `GDK_BACKEND=x11` environment variable

### Linux: "No speech detected" although recording beeps
The NO SPEECH line says which of three cases it was:

- `too short (0.3 s)`: under half a second, nothing is transcribed.
- `too quiet: loudest 0.0004, speech from 0.01 (microphone muted?)`: the
  loudest 50 ms of the recording stayed below the speech level, so your
  voice didn't reach the microphone. A headset's own mute button (the
  system still shows the input unmuted), a microphone turned away, or the
  wrong default input. Check the input with `pactl get-default-source` and
  `pactl list short sources`, and set the right one with
  `pactl set-default-source <name>`.
- `loud enough (loudest 0.0520), but no words heard`: sound arrived, but
  the engine found no words in it (noise, music, or only a "Thank you."
  that Whisper makes up on near-silence). That check is for answers Whisper
  may have given: local Whisper, the Whisper API server, another
  OpenAI-compatible API (Groq, a local server), and OpenAI or OpenRouter
  asked for a `whisper-*` model (`whisper-1` is the default without
  `transcription.api_model`). Any non-empty answer from a hosted provider
  that doesn't run Whisper (OpenAI's and OpenRouter's
  `gpt-4o(-mini)-transcribe`, Mistral's Voxtral, Deepgram's Nova-3,
  ElevenLabs' Scribe) is written as it is, also a short "Thank you.". The
  same rule applies after the stop, on the retry key, and when the API
  takes over from a stream engine that heard no words. A dropped API
  answer to a loud recording leaves the recording for the retry key. The
  check has a cost where Whisper may answer: a "Thank you." (or "OK")
  you really said is dropped as NO SPEECH, and a retry gets the same
  answer and drops it again; say it in a longer sentence, or use a hosted
  model that doesn't run Whisper.

### Linux: F9 does nothing right after installing
TalkType only listens for the hotkey once the model has loaded; the first
start downloads it. Watch `journalctl --user -u talktype -f` for
"Ready!".

### Linux: "No answer from X; the text is in the history"
Every `xdotool`, `xprop` and `xclip` call gets 2 seconds (`xdotool type`
a little more per character; `xclip` reads or sets the clipboard, and
waits for the selection owner's reply). Where `xclip` isn't installed, or
under Wayland with `wl-copy`, the clipboard tool has no such limit. If
the program holding the clipboard doesn't answer before a paste, nothing
is written over it (it may hold text you cut), and the dictation stays in
the history. A restore of your clipboard that gets no answer is tried
again twice, 2 seconds apart; after that your text waits for the next
dictation to put it back. When a call gets no answer (an X server that hangs, or
a window manager that never confirms the focus change, for example
because of focus-stealing prevention or a window on another desktop),
TalkType doesn't guess which window has the focus or what it is: the
final paste is skipped, a streaming recording stops writing (the route
is not chosen at all if the window can't be identified), and the status
says `⚠️ NOT WRITTEN` or `⚠️ X11`. The text is in the history, so the
re-paste key (`hotkeys.recovery`, unbound by default, see
[Recovery Hotkeys](#recovery-hotkeys)) pastes it once X answers again. A
final paste skipped after it had set the clipboard leaves the text there,
for Ctrl+V by hand, and the clipboard from before is not put back; one
skipped because the window was unknown from the record key on leaves the
clipboard alone.

### Linux: Emacs gets nothing, "⚠️ NO EMACS SERVER"
The focused window is an Emacs, and TalkType found no server of that
Emacs, so it wrote nothing rather than typing keys, which Emacs would run
as commands. The journal (`journalctl --user -u talktype`) has a line
like `[stream] the window is an Emacs, and no Emacs server of it answers
(tried server)`. The usual cause is an Emacs started with a named daemon
or socket (`emacs --daemon=doom`, `--fg-daemon=doom`, or `server-name`
set in the init file) whose socket TalkType doesn't see, for example one
in another directory than `$XDG_RUNTIME_DIR/emacs/`. Name it in the
config:

```yaml
transcription:
  emacs_socket: doom    # or the socket's full path
```

`emacsclient -s doom --eval '(emacs-pid)'` shows that the socket answers.
Then `M-x server-start` must have run (a daemon has), and `talktype.el`
must be loaded. The text of the dictation is in the history: the re-paste
key writes it once the server is found.

Every `[stream] route …` line and every `[paste] …` line names the
window's `WM_CLASS`, so the journal shows which window a dictation went
to.

### Linux: every key acts as if Alt (or Ctrl, Shift) were held
A modifier is stuck down on the "Virtual core XTEST keyboard", the device
`xdotool` types with; the desktop looks frozen, and Emacs takes every key
as Meta. After each `xdotool type` or `key` TalkType checks that device
with `xinput --query-state` and releases any modifier still down there
(journal: `[keys] released stuck modifier Alt_L (keycode 64)`).
`xdotool --clearmodifiers` presses a modifier you held when it started
back on that device when it ends, and one you let go of meanwhile stays
down there. A modifier you still hold is down on your keyboard's own
device too (`xinput --list --short` names it), and TalkType leaves it;
the next `xdotool` call checks again. Keys TalkType sends wait while you hold a
modifier ([Alt+Tab while words are typed](#how-streamed-words-reach-the-window)),
so this mostly catches modifiers from other tools. Every keyboard but XTEST counts as
yours, a remote-desktop or macro tool's too, so the release is best-effort. This
needs `xinput` (Ubuntu: package `xinput`); without it nothing is checked.
By hand: `xinput --query-state "Virtual core XTEST keyboard" | grep down`,
then `xdotool keyup Alt_L`.

### Linux: Held hotkey starts and stops recording repeatedly
Fixed in this fork: auto-repeat of a held key is ignored. If you see it,
update with `uv tool install --force 'talktype[local] @ git+https://github.com/ChristianGeng/talktype'`.

### macOS: Accessibility permissions
macOS requires accessibility permissions for keyboard monitoring:
1. Go to System Preferences → Security & Privacy → Privacy → Accessibility
2. Add your terminal app (Terminal, iTerm, etc.)

### Windows: No audio input
Make sure your microphone is set as the default input device in Windows
Sound settings.

### Transcription is slow
- Try a smaller model: `--model tiny` or `--model base`
- If you have an NVIDIA GPU, ensure CUDA is installed for GPU acceleration
- Consider running a separate Whisper API server and using `--api`
- For streaming, try `--stream-engine nemotron`

### Cloud streaming: where the time goes

A dictation with a cloud stream engine (`openai-realtime`,
`mistral-realtime`, `deepgram-realtime`, `elevenlabs-realtime`,
`gemini-realtime`, `speechmatics-realtime`, `soniox-realtime`, `assemblyai-realtime`, `gladia-realtime`) logs one line when it finishes (also after a failure),
in milliseconds after the record key:

```
[stream] timing deepgram-realtime: key 2 ms, connected 812 ms, setup answered –, first audio sent 815 ms (backlog 0.6 s), first text 1930 ms, first written 1950 ms, stop 5200 ms, last text 5420 ms, answered 5430 ms
```

`key` is the API key at hand (a few ms once it is read, since it stays in
memory; the first dictation after a start includes `api_key_command`),
`connected` the WebSocket open, `setup answered` the server's answer to
the setup where the engine waits for one (Mistral's `session.created`,
Gemini's `setupComplete`, Speechmatics' `RecognitionStarted`; `–` for
the others), `first audio sent` the
first audio out and how much of it was recorded while connecting
(`backlog`: nothing is lost, it goes out at once), `first text` the
first words the server sent (an interim result too), `first written` the
first words in the window, `stop` the record key again, `last text` the
last final words (not an interim result, so it may be earlier than the
last words shown in Emacs' tail) and `answered` the end of the wait for
them. A step that
didn't happen shows `–`; the line ends with `failed` after a failure, or
`failed before connecting`. It holds no text, no key and no URL. Read it
with `journalctl --user -u talktype | grep timing`: if `connected` comes
regularly after the moment you start speaking, the connection is what
delays the first word.

## How It Works

1. **Global hotkey capture** (pynput) — works even when other apps are focused
2. **Audio recording** (sounddevice) — captures from your microphone
3. **Local transcription** (faster-whisper, Parakeet or Nemotron)
4. **Delivery** — emacsclient into Emacs, kitty remote control, keystrokes, or smart paste

```
[F9 Press] → Start Recording → [Speak] → [F9 Press] → Stop Recording
                  ↓ (streaming)                              ↓
          words typed as you speak                    Transcribe the rest
                                                             ↓
                                                    Focus Original Window
                                                             ↓
                                                    Paste / type the text
```

## Contributing

Contributions welcome! Some ideas:
- [ ] Voice activity detection (auto-stop on silence)
- [ ] Wayland support (wtype instead of xdotool)
- [ ] Tray icon / visual indicator
- [ ] Custom vocabulary/prompts

## License

MIT License — see [LICENSE](LICENSE) for details.

## Acknowledgments

- [lmacan1/talktype](https://github.com/lmacan1/talktype) — the original
  TalkType this fork builds on
- [faster-whisper](https://github.com/guillaumekln/faster-whisper) — CTranslate2-based Whisper
- [OpenAI Whisper](https://github.com/openai/whisper) — the model itself
- [onnx-asr](https://github.com/istupakov/onnx-asr) and
  [onnxruntime-genai](https://github.com/microsoft/onnxruntime-genai) — Parakeet
  and Nemotron on the CPU
- [pynput](https://github.com/moses-palmer/pynput) — cross-platform input monitoring
