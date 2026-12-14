# Engines and providers

What each engine and provider TalkType supports does, how it feels, how to
set it up, and what to watch out for; then the providers looked at but
not built. The comparison table in the README's
[Choosing an engine](../README.md#choosing-an-engine) has the facts in
one place (output, languages, vocabulary hint, price, balance, extra),
generated from `talktype/capabilities.py`. Prices and observations are
as of 2026-12.

A profile inherits what it doesn't set from `config.yaml`, so the local
ones set `final_engine: null`: an API `final_engine` there would
otherwise send recordings to the API. Every sample profile goes into `~/.config/talktype/profiles/` and is
chosen with `talktype-profile use NAME` (see
[Profiles](../README.md#profiles)). The key commands are examples:
`gopass show -o api/openai` stands for any command that prints the key
on its first line, such as `pass show …` or `secret-tool lookup …`; or
set `api_key_env` to a variable holding it. The command runs on the
first request, not at start, and the key is never printed (see
[API key](../README.md#api-key)).

## Local engines

Nothing leaves the machine, and they cost nothing but CPU. They need no
key.

### Nemotron

NVIDIA's cache-aware streaming model: each 560 ms chunk is decoded once
and its words are typed at once, never revised. The first word appears
about 1.6-2.7 s after you start; after you stop only the last chunk
is left (up to about 0.3 s). It detects among 40 locales; `language:` pins one of 27
codes (`language: de`; another code, or none, detects),
writes fillers such as "uh" and always punctuates. Extras `local` and `nemotron`
(model about 790 MB, downloaded on first use).

```yaml
# ~/.config/talktype/profiles/local/nemotron.yaml: types word by word while
# you speak, nothing leaves the machine
transcription:
  mode: local
  streaming: true
  stream_engine: nemotron
  final_engine: null       # no API final_engine from config.yaml
```

Caveats: no corrections, so a misheard word stays. `nemotron_threads` matters: more threads than fast cores
slow it down (see [Nemotron](../README.md#nemotron-native-streaming)).
It needs about a second of audio without words before it writes a held
number ("twenty" may become "twenty two").

### Parakeet

NVIDIA Parakeet TDT 0.6B v3, an offline model: TalkType transcribes the
growing recording again every `stream_interval` and types a word once
two passes agree: the first word takes a few seconds, later words trail
about 1-2 s (numbers in [Parakeet](../README.md#parakeet)); in Emacs the
unsettled words show dimmed. Extras `local` and `parakeet` (model about 640 MB).

```yaml
# ~/.config/talktype/profiles/local/parakeet.yaml: correcting passes, the
# unsettled words dimmed in Emacs; nothing leaves the machine
transcription:
  mode: local
  streaming: true
  stream_engine: parakeet
  final_engine: null       # no API final_engine from config.yaml
```

Caveats: **Parakeet ignores the language.** It detects it itself among
25 European languages; `talktype-profile language de` is accepted but
has no effect (with Whisper as the final engine, Whisper uses it). It
writes fillers such as "uh".

### Whisper

faster-whisper, the default engine (extra `local`). Streaming works like
Parakeet's, by passes; without streaming it transcribes after you stop.
It takes any of its ~100 language codes and gets the vocabulary as
`hotwords`. On a CPU with `base` the text trails your speech by a few
seconds; larger models are more accurate and slower. Whisper is also
the retry engine whenever no API is configured.

## Cloud engines: typing while you speak

They need the `realtime` extra (a WebSocket client) and the provider's
key. With `final_engine: api` and an `api_url` no local model loads at
all, so they also need no `local` extra. Every recording goes to the
provider, live, while you speak. A failed stream beeps, says
`STREAM FAILED`, keeps the words typed so far, and keeps the recording
for the retry key.

### OpenAI Realtime (`openai-realtime`)

OpenAI's Realtime API in transcription-only mode, by default with
`gpt-4o-mini-transcribe`.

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

Caveats: **it is phrase-level, not word by word.** The server's voice
activity detection commits a turn after about 0.5 s of silence and only
then transcribes it, so text appears after each pause, and a dictation
without a pause arrives after you stop. `gpt-live-transcribe` and
`gpt-realtime-whisper` transcribe without turns (word by word), but cost
more and are untested. Balance: OpenAI has no query for it; see the
console.

### Mistral Voxtral Realtime (`mistral-realtime`)

Mistral's Voxtral Mini Transcribe Realtime: deltas that are never
corrected, typed as they arrive. The first word comes about 1.9 s after
the start and the dictation finishes 1.4-2.3 s after the stop.
`mistral_realtime_delay_ms` (default 480) trades speed for accuracy. A
European provider; it writes numbers as digits itself.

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

Caveats: no balance query (see the console). Mistral documents bare language codes (`en`, not `en-GB`).

### Deepgram Nova-3 (`deepgram-realtime`)

Deepgram's live transcription. It answers with interim results, which it
may still revise, and final ones, which it never does.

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

Caveats: **Deepgram types only final text**: per phrase, at each pause
of 300 ms or during long speech, so nothing typed is ever rewritten. The
interim result shows only as the dimmed tail in Emacs (with
`stream_tail`, the default); other routes see final text alone. Without
a language TalkType sends `multi`, Nova-3's code-switching mode, which
detects the language and is priced higher. The streaming price is
promotional as of 2026-12. Deepgram can report the remaining credit
(`talktype-usage`), but only with a separate key that has the
`billing:read` scope (`usage.deepgram_billing_key_command`).

### ElevenLabs Scribe Realtime (`elevenlabs-realtime`)

ElevenLabs' realtime Speech to Text, by default with Scribe v2 Realtime
(`scribe_v3_live` is the newer model at the same price). It answers with
partial transcripts, which it revises, and committed ones, which it
never does; its voice activity detection commits after a pause of
`vad_silence_threshold_secs` (TalkType sends 1.0).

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

Caveats: **text per phrase, after a pause of a second**: a committed
transcript comes about 1.4 s after the phrase ends, so a dictation
without such a pause arrives after you stop. Then it takes about 0.2 s,
plus up to 0.5 s that TalkType waits in case a commit of the voice
activity detection crossed its own (measured with synthetic speech in
2026-12; the first partial words came 1.3-1.4 s after the start); such a
dictation keeps its recording for the retry key. The
partial transcript shows only as the dimmed tail in Emacs (with
`stream_tail`); other routes see committed text alone. The free plan is
for non-commercial use only, and its credits are shared with ElevenLabs'
other products; `talktype-usage` reads the credits left with
`usage.elevenlabs_key_command`. When they are used up ElevenLabs answers
`quota_exceeded`, and the stream fails like for any other error: the
recording is kept for the retry key, which goes to the same account.
Keyterms cost extra (about $0.05 an hour). A regional language code goes
as its language part (`en` for `en-GB`).

### Speechmatics Realtime (`speechmatics-realtime`)

Speechmatics' real-time API in the EU (`wss://eu.rt.speechmatics.com/v2`),
`enhanced` by default (`standard` is cheaper and less accurate). It
answers with partial transcripts, which it revises, and final ones,
which it never does, each within `max_delay` (TalkType sends 1 s; 0.7 to
4, `speechmatics_max_delay`). The key goes as `Authorization: Bearer`.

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

Caveats: **`enhanced` and `standard` take one language**: Speechmatics'
real-time API can't detect it with them, so without `language` (or with
`talktype-profile language auto`) TalkType runs `melia-1`, which does.
`melia-1` (and the medical `oak-1`) detects the language,
also mid-sentence, but takes no `max_delay`, vocabulary or disfluency
removal, and its finals come about every 1.5 s. Measured live in
2026-12 with a sample voice: finals about 0.3-0.5 s after the words,
the last one 0.3 s after the stop; in one of seven runs the server
sent no `EndOfTranscript`. TalkType then ends 0.3 s after a final that
reaches the end of the audio, or 1.5 s after the last final, and keeps
the recording for the retry key. The retry goes to the batch jobs API
in the same region, which waits for the text in one request (1.5-5.5 s
for a few seconds of audio) and is then deleted. $0.80 an hour
real-time with `enhanced`, $0.45 `standard`, $0.40 `melia-1`, billed
per second (list rates, 2026-12-14; 33% less with the opt-in to model
training); no balance API. Accounts made before August 2026 got a
one-time $25 credit, new ones $100.

### Gemini Transcribe Live (`gemini-realtime`)

Google's Gemini Transcribe Live, `gemini-transcribe-live-1` by default
(`gemini-3.5-transcribe-live` is its predecessor with the same schema).
It answers with interim hypotheses, which it revises, and final text per
stretch of speech; TalkType uses the default `VERBATIM` mode, where each
final piece is appended (`SMART`, with cumulative text, is not supported).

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

Caveats: **the API key is a query parameter of the WebSocket URL**, so
TalkType never logs, prints or records the URL with its query, and cuts
key-like text from Google's error messages. A session **lasts at most ten
minutes**: keep `recording.max_s` below 600 (TalkType warns at start when
it is 600 or 0). The docs leave open what the server sends after
`audioStreamEnd`; TalkType ends at a turn's end or by a short wait, and
keeps the recording for the retry key in the second case. The retry goes
to local Whisper (this profile needs the `local` extra for it) or to an
`api_url` you set; a Gemini batch retry is not built. $0.0038 a minute
for the audio in plus $0.0026 for the text out, about $0.0064 (as of
2026-12). The protocol was written from the documentation and has not
been measured live yet. A bare language code goes as a BCP-47 one (`en`
as `en-US`).

### Soniox (`soniox-realtime`)

Soniox's real-time API, `stt-rt-v6` by default. It answers with tokens,
provisional (replaced by the next answer) or final (never changed);
TalkType types the final ones a word at a time, and endpoint detection
ends a phrase after a pause.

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

Caveats: **billed for the whole time the connection is open**, not only
the audio, so TalkType closes it as soon as the last words are there.
The key goes as `Authorization: Bearer`, never in a message (Soniox
refuses a key sent only in the start request from 15 January 2027). The
retry goes to local Whisper (this profile needs the `local` extra) or to
an `api_url` you set: Soniox's file API needs an upload, a job and
polling, which TalkType does not build. No filler-word switch, so
`text.verbatim` changes nothing. $0.12 an hour, about $0.002 a minute (as
of 2026-12). The connection and the error answer were checked live
(2026-12; the account had no credit, so Soniox answered
`organization_balance_exhausted`); the transcript has not been measured
yet. A regional language code goes as its language part (`de` for
`de-AT`), as a hint.

### AssemblyAI (`assemblyai-realtime`)

AssemblyAI's streaming API, `assemblyai-stt-3-7-realtime`
(AssemblyAI-STT-3.7-Realtime) by default. It answers with turns: partial
ones while you speak, one marked `end_of_turn` when the turn is over.
TalkType types a turn's final text whole, a turn at a time.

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

Caveats: **billed per session duration** (the connection open, not the
audio sent), so TalkType sends `Terminate` and closes as soon as the last
words are there. The key goes as the `Authorization` header alone, with no
`Bearer`. German is one of the 32 languages the real-time models share,
this one included; the language goes as a bias (`language_codes`), not a
filter. The retry goes to local Whisper (this profile needs the `local`
extra) or to an `api_url` you set: TalkType has no AssemblyAI batch
request. No filler-word switch, so `text.verbatim` changes nothing.
$0.30 an hour, about $0.005 a minute (as of 2026-12), $50 free credit for
new accounts. The protocol was written from the documentation and has not
been run live yet.

### Gladia (`gladia-realtime`)

Gladia's live API, `solaria-1` by default. A recording starts with an
HTTP request that answers with a WebSocket URL (carrying a temporary
token); Gladia then answers per utterance, partial or final, and
TalkType types the final ones.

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

Caveats: the key goes only as the `x-gladia-key` header of the init
request, the token only in the WebSocket URL; neither is ever logged. The
retry goes to local Whisper (this profile needs the `local` extra) or to
an `api_url` you set: Gladia's pre-recorded API is an upload and a job,
which TalkType does not build. No filler-word switch, so `text.verbatim`
changes nothing. Real-time from EUR 0.35 an hour (Solaria-3) or EUR 0.43
(Solaria-1, the default; the price is counted as the same number in
dollars, no conversion), EUR 50 credit for new accounts (as of 2026-12).
A regional language code goes as its language part (`de` for `de-AT`);
without one Gladia detects the language. **Written from the documentation,
not yet tested live.**

## APIs after you stop

The whole recording goes to the API once you stop, in mode api (no
streaming) or as `final_engine: api` (the retry key, and with Whisper or
Parakeet streaming the pass after the stop). The text arrives about 1-3 s
after you stop. They need no extra.

### OpenAI

`https://api.openai.com/v1/audio/transcriptions` with `whisper-1`,
`gpt-4o-transcribe` or `gpt-4o-mini-transcribe`; the vocabulary goes
along as `prompt`.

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

Local streaming with OpenAI as the safety net: Nemotron types, and only
the retry, or a recording Nemotron heard no words in, goes to OpenAI:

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

### Mistral

`https://api.mistral.ai/v1/audio/transcriptions`, OpenAI's request form,
with `voxtral-mini-transcribe-3` or `voxtral-small-transcribe-3`; the
vocabulary goes along as `context_bias`.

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

Caveats: set `api_model`; without it TalkType asks for `whisper-1`,
which Mistral doesn't price. `voxtral-mini-latest` is an alias whose
target may change, so `talktype-usage` gives it no price.

### Deepgram

`https://api.deepgram.com/v1/listen`, Deepgram's pre-recorded endpoint:
the WAV as the body, `nova-3` by default, the key as
`Authorization: Token`. The `api/deepgram-live` profile above uses it
for the retry; for mode api, set `mode: api` and `streaming: false` with
the same `api_url`.

### ElevenLabs

`https://api.elevenlabs.io/v1/speech-to-text`, ElevenLabs' batch API
with `scribe_v2` by default (`scribe_v3` at the same price): the WAV as
`file`, the model and language as form fields, the vocabulary as
`keyterms`, the key as `xi-api-key`. The `api/elevenlabs-live` profile
above uses it for the retry; for mode api, set `mode: api` and
`streaming: false` with the same `api_url`.

### Speechmatics

`https://eu1.asr.api.speechmatics.com/v2/jobs`, Speechmatics' batch jobs
API, synchronous: the WAV as `data_file` and the settings as `config`
(`enhanced` by default, the language or `auto`, the vocabulary as
`additional_vocab`), `wait` for the text in the same request, the key as
`Authorization: Bearer`; TalkType deletes the job once the text is in.
The `api/speechmatics-live` profile above uses it for the retry; for mode
api, set `mode: api` and `streaming: false` with the same `api_url`.

### OpenRouter

`https://openrouter.ai/api/v1/audio/transcriptions` routes to many
models (`openai/whisper-large-v3`, `google/chirp-3`, Deepgram Nova-3, …),
after you stop only. Its documented request is JSON with base64 audio,
but it also takes OpenAI's multipart form, which is what TalkType sends
([OpenRouter's docs](https://openrouter.ai/docs/guides/overview/multimodal/stt)).
The price depends on the model routed to, so `talktype-usage` counts
the minutes at an unknown price unless `cost_per_min` sets one.

### Other OpenAI-compatible APIs and the bundled server

Any other URL with `/v1/audio/` (or `openai`, `groq` or `deepgram`)
in it gets OpenAI's form (Groq, faster-whisper-server, whisper.cpp); any other
URL gets the plain form of `talktype.whisper_server`. Either one on `localhost` counts as local
and free; elsewhere its price is unknown unless `cost_per_min` gives it.

## Looked at, not built

Checked in 2026-12; prices and plans change, so check the linked pages.

- **OpenRouter** for streaming: it transcribes after you stop only, so it
  is supported as an API (above) but can't type while you speak.
- **Vercel AI Gateway** ([docs](https://vercel.com/docs/ai-gateway)):
  realtime transcription is in beta and goes through OpenAI's
  phrase-based models, so it would add nothing over `openai-realtime`.

## What a month costs

Multiply the minutes you dictate by the per-minute price in the
[table](../README.md#choosing-an-engine). For scale: a week of heavy
daily use, measured in 2026-12, was about 110 minutes of audio in 866
dictations, so about 470 minutes a month; at the table's cloud prices
that comes to a few dollars a month with the default models. `talktype-usage`
shows your own minutes and their estimated cost
([Usage and cost](../README.md#usage-and-cost)).
