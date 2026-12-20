"""The command line of `talktype`, built without the desktop app (#266).

`build_parser` holds every flag with its default from the config file. It
needs neither pynput, sounddevice nor an X display, so the man page
generator (`talktype.manpage`) and `talktype.app` share one parser.
"""

import argparse
import os
import shutil

from talktype import (
    assemblyai, deepgram, elevenlabs, engines, gemini, gladia, mistral_realtime,
    nemotron, parakeet, realtime, soniox, speechmatics,
)
from talktype.hotkey import MODES

DEFAULT_MODEL = "base"


def package_version():
    from importlib import metadata
    try:
        return metadata.version("talktype")
    except metadata.PackageNotFoundError:
        return "unknown"


def build_parser(file_config):
    hotkeys = file_config.get("hotkeys", {})
    trans = file_config.get("transcription", {})
    ui = file_config.get("ui", {})
    log_section = file_config.get("log") or {}
    hist = file_config.get("history", {})
    rec = file_config.get("recording") or {}
    text = file_config.get("text") or {}

    # Determine API default from config
    api_default = None
    if trans.get("mode") == "api":
        api_default = trans.get("api_url")

    parser = argparse.ArgumentParser(
        prog="talktype",
        description="Push-to-talk voice typing for your terminal.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  talktype                     # Use local faster-whisper
  talktype --api http://localhost:8002/transcribe
  talktype --model small       # Use 'small' model for better accuracy
  talktype --hotkey f8         # Use F8 instead of F9
  talktype --setup             # Run setup wizard
        """
    )
    parser.add_argument(
        "--profile",
        help="Profile merged on top of the config (default: ~/.config/talktype/profile.yaml, "
             "or $TALKTYPE_PROFILE; 'none' for no profile)"
    )
    parser.add_argument(
        "--api", "-a",
        default=api_default,
        help="Whisper API URL (if not set, uses local faster-whisper)"
    )
    parser.add_argument(
        "--api-model",
        default=trans.get("api_model"),
        help="Model name for OpenAI-compatible APIs, Deepgram and ElevenLabs "
             f"(default: {trans.get('api_model') or 'whisper-1'}; Deepgram: {deepgram.DEFAULT_MODEL}; "
             f"ElevenLabs: {elevenlabs.BATCH_MODEL})"
    )
    parser.add_argument(
        "--api-key-env",
        default=trans.get("api_key_env"),
        help="Environment variable with the API key, sent as 'Authorization: Bearer' "
             "('Token' to Deepgram, 'xi-api-key' to ElevenLabs, 'x-gladia-key' to Gladia) (e.g. MISTRAL_API_KEY)"
    )
    parser.add_argument(
        "--api-key-command",
        default=trans.get("api_key_command"),
        help="Command that prints the API key, run on the first request "
             "(e.g. 'gopass show -o api/mistral')"
    )
    parser.add_argument(
        "--model", "-m",
        default=trans.get("model", DEFAULT_MODEL),
        help=f"Whisper model size: tiny, base, small, medium, large-v3 (default: {DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--record-mode",
        choices=MODES,
        default=hotkeys.get("record_mode", "toggle"),
        help="toggle: press to start, press to stop (default); hold: hold to talk; "
             "auto: tap to toggle, hold at least --hold-ms to talk"
    )
    parser.add_argument(
        "--hold-ms",
        type=int,
        default=hotkeys.get("hold_ms", 500),
        help="In auto mode, how long the record key must be held to stop on release "
             "(default: 500)"
    )
    parser.add_argument(
        "--silence-stop-s",
        type=int,
        default=rec.get("silence_stop_s", 60),
        help="Stop recording after this many seconds without speech, with a warning "
             "beep 10 s before; 0: never (default: 60)"
    )
    parser.add_argument(
        "--max-recording-s",
        dest="max_s",
        type=int,
        default=rec.get("max_s", 600),
        help="Stop recording after this many seconds in any case; 0: no limit (default: 600)"
    )
    parser.add_argument(
        "--hotkey", "-k",
        default=hotkeys.get("record", "f9"),
        help="Hotkey to use (default: f9). Examples: f10, pause, scroll_lock, menu"
    )
    parser.add_argument(
        "--language", "-l",
        default=trans.get("language"),
        help="Language code for transcription (default: auto-detect)"
    )
    parser.add_argument(
        "--stream",
        action=argparse.BooleanOptionalAction,
        default=trans.get("streaming", False),
        help="Type words while you are still speaking (mode local; see --stream-engine)"
    )
    parser.add_argument(
        "--cpu-threads",
        type=int,
        default=trans.get("cpu_threads", min(8, os.cpu_count() or 4)),
        help="CPU threads for the local model (default: up to 8; faster-whisper alone uses 4)"
    )
    parser.add_argument(
        "--stream-engine",
        choices=engines.ENGINES,
        default=trans.get("stream_engine", "whisper"),
        help="Engine for streaming (default: whisper). parakeet, nemotron, openai-realtime, "
             "mistral-realtime, deepgram-realtime, elevenlabs-realtime, gemini-realtime and "
             "speechmatics-realtime, soniox-realtime, assemblyai-realtime and gladia-realtime "
             "need their extras; "
             "nemotron streams natively, each chunk decoded once; openai-realtime, "
             "mistral-realtime, deepgram-realtime, elevenlabs-realtime, gemini-realtime, "
             "speechmatics-realtime, soniox-realtime, assemblyai-realtime and gladia-realtime "
             "send the audio to "
             "OpenAI's Realtime API, Mistral's Voxtral Realtime, Deepgram, ElevenLabs Scribe "
             "Realtime, Gemini Transcribe Live, Speechmatics, Soniox, AssemblyAI or Gladia "
             "while you speak"
    )
    parser.add_argument(
        "--stream-output",
        choices=["auto", "emacs", "kitty", "type", "paste"],
        default=trans.get("stream_output", "auto"),
        help="How streamed words reach the window: auto (default: emacsclient into Emacs, "
             "kitty remote control in kitty, one Ctrl+Shift+V paste per chunk "
             "(terminal-paste) in other Linux terminals such as GNOME Terminal, "
             "Tilix or Alacritty, but not xterm or urxvt; else keystrokes, pasting "
             "chunks with non-ASCII characters), emacs (emacsclient and talktype.el), kitty, "
             "type (keystrokes via xdotool) or paste (clipboard and Ctrl+V per chunk)"
    )
    parser.add_argument(
        "--credit-fallback",
        nargs="?",
        const="local",
        default=trans.get("credit_fallback", "local"),
        metavar="{local,error,off}",
        help="When a cloud engine's credit or quota is used up: local (default) transcribes "
             "that recording locally (Nemotron if installed, else Whisper, loaded on demand "
             "if nothing local runs) and streams with it until TalkType restarts; error shows "
             "a clear ❌ CREDIT status, keeps the recording for the retry key and refuses "
             "further dictations with that engine; off is an ordinary stream failure. "
             "true means local, false off"
    )
    parser.add_argument(
        "--no-credit-fallback",
        dest="credit_fallback",
        action="store_const",
        const="off",
        help="The same as --credit-fallback off"
    )
    parser.add_argument(
        "--stream-tail",
        action=argparse.BooleanOptionalAction,
        default=trans.get("stream_tail", True),
        help="In Emacs, show the words a whisper or parakeet pass has not settled "
             "on yet, or deepgram-realtime's interim result, elevenlabs-realtime's "
             "or speechmatics-realtime's or assemblyai-realtime's or gladia-realtime's "
             "partial transcript or "
             "soniox-realtime's provisional words, dimmed after the settled "
             "text, rewritten every pass (default: on)"
    )
    parser.add_argument(
        "--numbers",
        action=argparse.BooleanOptionalAction,
        default=text.get("numbers", True),
        help='Write spoken numbers as digits ("ninety nine" as 99); needs --language '
             "set to en, de, fr, es, pt, it or nl (default: on)"
    )
    parser.add_argument(
        "--hotwords",
        action=argparse.BooleanOptionalAction,
        default=text.get("hotwords", True),
        help="Give Whisper the vocabulary (text.vocabulary) as hotwords, so it hears "
             "those terms better; Whisper only (default: on)"
    )
    parser.add_argument(
        "--api-vocabulary",
        action=argparse.BooleanOptionalAction,
        default=text.get("api_vocabulary", False),
        help="Send the vocabulary (text.vocabulary) with every API request, as the "
             "prompt (OpenAI, OpenRouter) or context_bias (Mistral); the terms leave "
             "this machine with the recording (default: off)"
    )
    parser.add_argument(
        "--verbatim",
        action=argparse.BooleanOptionalAction,
        default=text.get("verbatim", True),
        help="Keep filler words and disfluencies (uh, um) as the provider writes "
             "them; --no-verbatim asks ElevenLabs (no_verbatim) and Deepgram "
             "(filler_words=false) to leave them out; the other engines have no "
             "such switch (default: on)"
    )
    parser.add_argument(
        "--prompt",
        default=text.get("prompt"),
        help="Free text sent as the prompt where the engine takes one: OpenAI "
             "realtime (not gpt-realtime-whisper), OpenAI-compatible APIs, the "
             "Whisper server and local Whisper (initial_prompt); after the "
             "vocabulary, within 600 characters (default: none)"
    )
    parser.add_argument(
        "--kitty-socket",
        default=trans.get("kitty_socket", "unix:@kitty"),
        help="kitty's remote-control socket, as set by listen_on in kitty.conf; "
             "{kitty_pid} is filled in from the focused window (default: unix:@kitty)"
    )
    parser.add_argument(
        "--kitten",
        default=trans.get("kitten") or shutil.which("kitten") or "kitten",
        help="Path of kitty's kitten command (default: found on PATH)"
    )
    parser.add_argument(
        "--emacsclient",
        default=trans.get("emacsclient") or shutil.which("emacsclient") or "emacsclient",
        help="Path of the emacsclient command for the emacs route (default: found on PATH)"
    )
    parser.add_argument(
        "--emacs-socket",
        default=trans.get("emacs_socket"),
        help="Emacs server socket name or path, as emacsclient -s takes it "
             "(default: EMACS_SOCKET_NAME, then the sockets in $XDG_RUNTIME_DIR/emacs, "
             "the one of the focused Emacs frame)"
    )
    parser.add_argument(
        "--final-engine",
        choices=engines.FINAL_ENGINES,
        default=trans.get("final_engine"),
        help="Engine for the transcription after you stop (default: the streaming engine "
             "when streaming, else whisper; mixing engines can repeat a word). api: retry, "
             "the final pass and what Nemotron heard nothing in go to transcription.api_url"
    )
    parser.add_argument(
        "--parakeet-model",
        default=trans.get("parakeet_model", parakeet.DEFAULT_MODEL),
        help=f"onnx-asr model name for --stream-engine parakeet (default: {parakeet.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--nemotron-model",
        default=trans.get("nemotron_model", nemotron.DEFAULT_MODEL),
        help=f"Hugging Face repo of the Nemotron ONNX export (default: {nemotron.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--nemotron-threads",
        type=int,
        default=trans.get("nemotron_threads", 4),
        help="CPU threads for Nemotron (default: 4; on laptops with efficiency cores, "
             "more threads were slower)"
    )
    parser.add_argument(
        "--realtime-model",
        # Only absent or null means the default: `false` must be a config error.
        default=realtime.DEFAULT_MODEL if trans.get("realtime_model") is None else trans.get("realtime_model"),
        help=f"Transcription model for --stream-engine openai-realtime (default: {realtime.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--realtime-url",
        default=realtime.DEFAULT_URL if trans.get("realtime_url") is None else trans.get("realtime_url"),
        help=f"WebSocket URL for --stream-engine openai-realtime (default: {realtime.DEFAULT_URL})"
    )
    parser.add_argument(
        "--mistral-realtime-model",
        default=(
            mistral_realtime.DEFAULT_MODEL
            if trans.get("mistral_realtime_model") is None
            else trans.get("mistral_realtime_model")
        ),
        help="Transcription model for --stream-engine mistral-realtime "
             f"(default: {mistral_realtime.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--mistral-realtime-url",
        default=(
            mistral_realtime.DEFAULT_URL
            if trans.get("mistral_realtime_url") is None
            else trans.get("mistral_realtime_url")
        ),
        help="WebSocket URL for --stream-engine mistral-realtime, without the model "
             f"(default: {mistral_realtime.DEFAULT_URL})"
    )
    parser.add_argument(
        "--mistral-realtime-delay-ms",
        type=int,
        default=(
            mistral_realtime.DEFAULT_DELAY_MS
            if trans.get("mistral_realtime_delay_ms") is None
            else trans.get("mistral_realtime_delay_ms")
        ),
        help="How far mistral-realtime's text may lag the speech, in ms: lower types "
             "sooner, higher is more accurate; 80 to 1200 in steps of 80, or 2400 "
             f"(default: {mistral_realtime.DEFAULT_DELAY_MS})"
    )
    parser.add_argument(
        "--deepgram-realtime-model",
        default=(
            deepgram.DEFAULT_MODEL
            if trans.get("deepgram_realtime_model") is None
            else trans.get("deepgram_realtime_model")
        ),
        help=f"Model for --stream-engine deepgram-realtime (default: {deepgram.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--deepgram-realtime-url",
        default=(
            deepgram.DEFAULT_URL
            if trans.get("deepgram_realtime_url") is None
            else trans.get("deepgram_realtime_url")
        ),
        help="WebSocket URL for --stream-engine deepgram-realtime; its query may set "
             f"Deepgram options such as endpointing (default: {deepgram.DEFAULT_URL})"
    )
    parser.add_argument(
        "--elevenlabs-realtime-model",
        default=(
            elevenlabs.DEFAULT_MODEL
            if trans.get("elevenlabs_realtime_model") is None
            else trans.get("elevenlabs_realtime_model")
        ),
        help=f"Model for --stream-engine elevenlabs-realtime (default: {elevenlabs.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--elevenlabs-realtime-url",
        default=(
            elevenlabs.DEFAULT_URL
            if trans.get("elevenlabs_realtime_url") is None
            else trans.get("elevenlabs_realtime_url")
        ),
        help="WebSocket URL for --stream-engine elevenlabs-realtime; its query may set "
             "ElevenLabs options such as vad_silence_threshold_secs "
             f"(default: {elevenlabs.DEFAULT_URL})"
    )
    parser.add_argument(
        "--speechmatics-realtime-model",
        default=(
            speechmatics.DEFAULT_MODEL
            if trans.get("speechmatics_realtime_model") is None
            else trans.get("speechmatics_realtime_model")
        ),
        help="Model for --stream-engine speechmatics-realtime: enhanced, standard, or "
             "melia-1 / oak-1, which detect the language "
             f"(default: {speechmatics.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--speechmatics-realtime-url",
        default=(
            speechmatics.DEFAULT_URL
            if trans.get("speechmatics_realtime_url") is None
            else trans.get("speechmatics_realtime_url")
        ),
        help="WebSocket URL for --stream-engine speechmatics-realtime: the region "
             f"(default: {speechmatics.DEFAULT_URL}, EU)"
    )
    parser.add_argument(
        "--speechmatics-max-delay",
        type=float,
        default=trans.get("speechmatics_max_delay", speechmatics.DEFAULT_MAX_DELAY),
        help="For --stream-engine speechmatics-realtime: seconds a final transcript may "
             "lag the speech, 0.7 to 4; lower types sooner, higher is more accurate "
             f"(default: {speechmatics.DEFAULT_MAX_DELAY:g})"
    )
    parser.add_argument(
        "--soniox-realtime-model",
        default=(
            soniox.DEFAULT_MODEL
            if trans.get("soniox_realtime_model") is None
            else trans.get("soniox_realtime_model")
        ),
        help=f"Model for --stream-engine soniox-realtime (default: {soniox.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--soniox-realtime-url",
        default=(
            soniox.DEFAULT_URL
            if trans.get("soniox_realtime_url") is None
            else trans.get("soniox_realtime_url")
        ),
        help=f"WebSocket URL for --stream-engine soniox-realtime (default: {soniox.DEFAULT_URL})"
    )
    parser.add_argument(
        "--assemblyai-realtime-model",
        default=(
            assemblyai.DEFAULT_MODEL
            if trans.get("assemblyai_realtime_model") is None
            else trans.get("assemblyai_realtime_model")
        ),
        help=f"Model (speech_model) for --stream-engine assemblyai-realtime (default: {assemblyai.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--assemblyai-realtime-url",
        default=(
            assemblyai.DEFAULT_URL
            if trans.get("assemblyai_realtime_url") is None
            else trans.get("assemblyai_realtime_url")
        ),
        help=f"WebSocket URL for --stream-engine assemblyai-realtime (default: {assemblyai.DEFAULT_URL})"
    )
    parser.add_argument(
        "--gladia-realtime-model",
        default=(
            gladia.DEFAULT_MODEL
            if trans.get("gladia_realtime_model") is None
            else trans.get("gladia_realtime_model")
        ),
        help=f"Model for --stream-engine gladia-realtime (default: {gladia.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--gladia-realtime-url",
        default=(
            gladia.DEFAULT_URL
            if trans.get("gladia_realtime_url") is None
            else trans.get("gladia_realtime_url")
        ),
        help="https URL of the init request for --stream-engine gladia-realtime, which "
             f"answers with the WebSocket URL (default: {gladia.DEFAULT_URL})"
    )
    parser.add_argument(
        "--gemini-realtime-model",
        default=(
            gemini.DEFAULT_MODEL
            if trans.get("gemini_realtime_model") is None
            else trans.get("gemini_realtime_model")
        ),
        help=f"Model for --stream-engine gemini-realtime (default: {gemini.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--gemini-realtime-url",
        default=(
            gemini.DEFAULT_URL
            if trans.get("gemini_realtime_url") is None
            else trans.get("gemini_realtime_url")
        ),
        help="WebSocket URL for --stream-engine gemini-realtime, without the key (TalkType "
             f"adds it as the key query parameter) (default: {gemini.DEFAULT_URL})"
    )
    parser.add_argument(
        "--gemini-silence-ms",
        type=int,
        default=trans.get("gemini_silence_ms", gemini.DEFAULT_SILENCE_MS),
        help="For --stream-engine gemini-realtime: milliseconds of silence after which the "
             "server ends a turn, with high end-of-speech sensitivity; 0 sends nothing "
             f"(Google's default) (default: {gemini.DEFAULT_SILENCE_MS})"
    )
    parser.add_argument(
        "--type-interim",
        action=argparse.BooleanOptionalAction,
        default=trans.get("type_interim"),
        help="For the cloud stream engines with interim results (deepgram-realtime, "
             "elevenlabs-realtime, gemini-realtime, speechmatics-realtime, soniox-realtime, "
             "assemblyai-realtime, gladia-realtime) outside Emacs: type the interim words "
             "that two interim results agree on before the final text arrives; typed words "
             "are never corrected (default: off; for gemini-realtime "
             "--gemini-type-interim when unset)"
    )
    parser.add_argument(
        "--gemini-type-interim",
        action=argparse.BooleanOptionalAction,
        default=trans.get("gemini_type_interim", False),
        help="For --stream-engine gemini-realtime outside Emacs: type the interim words "
             "that two interim results agree on before the final text arrives; typed "
             "words are never corrected (default: off)"
    )
    parser.add_argument(
        "--stream-interval",
        type=float,
        default=trans.get("stream_interval", 1.0),
        help="Seconds between re-transcriptions while streaming (default: 1.0)"
    )
    parser.add_argument(
        "--minimal", "-M",
        action="store_true",
        default=ui.get("minimal", False),
        help="Minimal UI - only show status (great for demos)"
    )
    parser.add_argument(
        "--log-dictated-text",
        action=argparse.BooleanOptionalAction,
        default=log_section.get("dictated_text", False),
        help="Show the dictated words in the status lines even when stdout is not "
             "a terminal (the systemd journal); by default only a word count "
             "(default: off)"
    )
    parser.add_argument(
        "--history-limit",
        type=int,
        default=hist.get("limit", 100),
        help="Maximum transcriptions to keep in history (default: 100)"
    )
    # Re-paste and retry take a key away from every window, and are rarely
    # needed (the paste route seldom fails; the local model saves no retry
    # audio for Nemotron), so they are unbound unless configured.
    parser.add_argument(
        "--recovery-hotkey",
        default=hotkeys.get("recovery"),
        help="Hotkey to re-paste the last transcription (default: none)"
    )
    parser.add_argument(
        "--retry-hotkey",
        default=hotkeys.get("retry"),
        help="Hotkey to retry a failed transcription from saved audio (default: none)"
    )
    parser.add_argument(
        "--undo-hotkey",
        default=hotkeys.get("undo"),
        help="Hotkey to remove the last dictation, in Emacs and in a kitty prompt (default: none)"
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Run setup wizard (reconfigure settings)"
    )
    parser.add_argument(
        "--which-key",
        action="store_true",
        help="Print the name of the next key pressed, for hotkeys.record, and exit"
    )
    parser.add_argument(
        "--version",
        action="version",
        version="talktype %(version)s" % {"version": package_version()},
        help="Print the version and exit"
    )
    parser.add_argument(
        "--man",
        nargs="?",
        const="talktype",
        metavar="PAGE",
        help="Print a man page to stdout and exit: talktype (default), "
             "talktype-profile or talktype-usage"
    )
    parser.add_argument(
        "--install-man",
        nargs="?",
        const="",
        metavar="DIR",
        help="Write the man pages of talktype, talktype-profile and talktype-usage "
             "into DIR and exit (default: ${XDG_DATA_HOME:-~/.local/share}/man/man1); "
             "run it again after an update"
    )
    return parser


MAN_FLAGS = ("--man", "--install-man")


def run_man(args) -> int:
    """talktype --man [PAGE] / --install-man [DIR]: man pages, no lock (#266)."""
    import sys
    from talktype import manpage
    if args.man is not None:
        if args.man not in manpage.PAGES:
            print(f"Unknown page {args.man!r}; one of: {', '.join(manpage.PAGES)}", file=sys.stderr)
            return 2
        sys.stdout.write(manpage.render(args.man))
        return 0
    try:
        written = manpage.install(args.install_man or None)
    except OSError as error:
        print(f"Could not write the man pages: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {len(written)} man pages to {written[0].parent}")
    if args.install_man:
        print(f"Read one with: man -l {written[0]}")
    else:
        print("Read them with: man talktype")
    return 0


def asks_for_manual(argv) -> bool:
    """Whether the command line is --version, --man or --install-man."""
    return any(
        arg == "--version" or arg in MAN_FLAGS or arg.startswith(("--man=", "--install-man="))
        for arg in argv
    )


def main(argv=None):
    """The `talktype` command. Version and man pages need no display, no
    config and no profile, so a broken one can't hide the manual, and
    `talktype --install-man` works from an SSH shell (#266); anything else
    loads the desktop app."""
    import sys
    argv = sys.argv[1:] if argv is None else argv
    if asks_for_manual(argv):
        # --version exits inside argparse.
        args = build_parser({}).parse_args(argv)
        if args.man is not None or args.install_man is not None:
            sys.exit(run_man(args))
    from talktype import app
    app.main()
