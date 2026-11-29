#!/usr/bin/env python3
"""First-run setup wizard for TalkType."""

from pathlib import Path
import os
import shutil
import urllib.parse
import subprocess
import sys
from pynput import keyboard
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from beaupy import select
import yaml
import time

from talktype import wizard_config
from talktype.keynames import hotkey_label, hotkey_name, same_key

console = Console()
CONFIG_PATH = Path.home() / ".config" / "talktype" / "config.yaml"

# The key comes from this variable (transcription.api_key_env). A systemd
# service doesn't see shell exports; api_key_command (e.g. gopass) works there.
KEY_HINT = (
    "\n  [yellow]\u26a0[/yellow]  Set the [bold]{var}[/bold] env variable, or put "
    "api_key_command (e.g. gopass show -o \u2026) in the config for the service"
)


def capture_hotkey(prompt: str, default: str) -> str:
    """Capture a single keypress from the user."""
    import termios
    import tty

    console.print(f"\n  [bold]{prompt}[/bold]")
    console.print(f"  [dim]Press any key... (default: {hotkey_label(default)})[/dim]")

    captured = [None]

    # Save terminal settings and switch to raw mode (no echo)
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)

    def on_press(key):
        try:
            if key in (keyboard.Key.enter, keyboard.Key.esc):
                # Enter confirms the default; it is also often still arriving
                # from the menu before, and must never become the hotkey.
                captured[0] = default
            elif isinstance(key, keyboard.Key):
                captured[0] = key.name.lower()
            elif isinstance(key, keyboard.KeyCode) and key.char:
                captured[0] = key.char.lower()
            else:
                # X keys without a character, such as XF86Tools
                captured[0] = hotkey_name(key) or default
        except Exception:
            captured[0] = default
        return False

    try:
        tty.setraw(fd)
        with keyboard.Listener(on_press=on_press) as listener:
            listener.join()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

    result = captured[0] or default
    console.print(f"  [green]\u2713[/green] Set to [bold cyan]{hotkey_label(result)}[/bold cyan]")
    return result


def select_option(title: str, options: list[str], cursor_index: int = 0) -> int:
    """Arrow-navigable selection menu using beaupy.

    Ctrl+C and Esc both raise KeyboardInterrupt. Without a config, beaupy 3
    returns None for both, and beaupy 4 returns None for Esc and raises
    KeyboardInterrupt for Ctrl+C. Setting ``Config.raise_on_interrupt`` on
    the class raises AttributeError in beaupy 4, and ``config=`` doesn't
    exist in beaupy 3, so the wizard passes neither.
    """
    console.print(f"\n  [bold]{title}[/bold]\n")

    result = select(
        options=options,
        cursor="  \u203a ",
        cursor_style="cyan bold",
        cursor_index=cursor_index,
        return_index=True,
    )

    if result is None:
        raise KeyboardInterrupt

    return result


def run_wizard() -> dict:
    """Run the interactive setup wizard."""
    console.clear()

    # Welcome banner
    console.print()
    console.print(Panel(
        "[bold cyan]TalkType Setup[/bold cyan]\n\n"
        "Voice typing that works everywhere.\n"
        "Let's configure your preferences.",
        border_style="cyan",
        padding=(1, 3),
        width=50
    ))

    config = {"hotkeys": {}, "transcription": {}, "ui": {}, "history": {}}

    # Step 1: Mode
    console.print()
    console.rule("[cyan]Step 1 of 4: Mode[/cyan]", style="dim")

    mode_options = [
        "Local Server    \u2192 Your Whisper server",
        "Cloud API       \u2192 Groq, OpenAI, etc.",
        "Local Model     \u2192 Standalone (slower startup)",
    ]
    mode_choice = select_option("How do you want to run transcription?", mode_options, 0)

    if mode_choice == 0:  # Local server
        config["transcription"]["mode"] = "api"
        config["transcription"]["api_url"] = "http://localhost:8002/transcribe"

    elif mode_choice == 1:  # Cloud API
        config["transcription"]["mode"] = "api"
        console.print()

        provider_options = [
            "Groq      \u2192 Free tier, very fast",
            "OpenAI    \u2192 Official Whisper API",
            "Custom    \u2192 Enter your own URL",
        ]
        provider = select_option("Select provider:", provider_options, 0)

        if provider == 0:
            config["transcription"]["api_url"] = "https://api.groq.com/openai/v1/audio/transcriptions"
            config["transcription"]["api_model"] = "whisper-large-v3"
            config["transcription"]["api_key_env"] = "GROQ_API_KEY"
        elif provider == 1:
            config["transcription"]["api_url"] = "https://api.openai.com/v1/audio/transcriptions"
            config["transcription"]["api_model"] = "whisper-1"
            config["transcription"]["api_key_env"] = "OPENAI_API_KEY"
        else:
            console.print()
            url = Prompt.ask("  [bold]API URL[/bold]")
            config["transcription"]["api_url"] = url
            model = Prompt.ask("  [bold]Model name[/bold]", default="whisper-1")
            config["transcription"]["api_model"] = model

    else:  # Local model
        config["transcription"]["mode"] = "local"

    # Step 2: Hotkeys
    console.print()
    console.rule("[cyan]Step 2 of 4: Hotkeys[/cyan]", style="dim")
    config["hotkeys"]["record"] = capture_hotkey("Press your RECORD hotkey:", "f9")
    # Re-paste, retry and undo keep what the config has (unbound by
    # default); set them in the config file if wanted.

    # Step 3: Model
    console.print()
    console.rule("[cyan]Step 3 of 4: Model[/cyan]", style="dim")

    models = ["tiny", "base", "small", "medium", "large-v3"]
    model_options = [
        "tiny      \u2192 ~1GB  Fastest",
        "base      \u2192 ~1GB  Recommended",
        "small     \u2192 ~2GB  Better accuracy",
        "medium    \u2192 ~5GB  High accuracy",
        "large-v3  \u2192 ~10GB Best accuracy",
    ]
    model_choice = select_option("Select Whisper model:", model_options, 1)
    config["transcription"]["model"] = models[model_choice]

    # Step 4: Language
    console.print()
    console.rule("[cyan]Step 4 of 4: Language[/cyan]", style="dim")

    langs = [None, "en", "es", "fr", "de", None]
    lang_options = [
        "Auto-detect",
        "English",
        "Spanish",
        "French",
        "German",
        "Other...",
    ]
    lang_choice = select_option("Language preference:", lang_options, 0)

    if lang_choice == 5:  # Other
        console.print()
        code = Prompt.ask("  [bold]Language code[/bold]", default="en")
        config["transcription"]["language"] = code
    else:
        config["transcription"]["language"] = langs[lang_choice]

    # Save: the answers on top of the existing config, which keeps every
    # key the wizard doesn't ask (#78); ui and history get defaults only
    # where unset. yaml.dump drops comments, so the old file is kept.
    del config["ui"], config["history"]
    backup = None
    fresh = False  # the old file could not be read: written from the answers
    try:
        existing = load_config()
    except (OSError, UnicodeError, yaml.YAMLError):
        existing, fresh = {}, True  # the old file is kept below
    fresh = fresh or not isinstance(existing, dict)  # e.g. a file of plain text
    if CONFIG_PATH.exists():
        backup = CONFIG_PATH.with_name(CONFIG_PATH.name + ".bak")
        try:
            write_private(backup, CONFIG_PATH.read_bytes())
        except OSError as e:
            # Without a copy the old file would be gone, all of it if it
            # could not be read: write nothing.
            console.print(
                f"\n  [red]✗[/red] Could not keep a copy of {CONFIG_PATH} as {backup.name}"
                f" ({e.strerror or e}); nothing written. Fix that and run"
                " [bold]talktype --setup[/bold] again.\n"
            )
            sys.exit(1)
    unbound = wizard_config.clashes(existing, config["hotkeys"]["record"], same_key)
    dropped = wizard_config.dropped(existing)
    asked_var = config["transcription"].get("api_key_env")
    config = wizard_config.updated(existing, config, same_key)
    if asked_var and config["transcription"].get("api_key_env") == asked_var:
        # Only when the key comes from the variable named: a kept key
        # source of the same provider stays as it was.
        console.print(KEY_HINT.format(var=asked_var))
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.dump(config, f, default_flow_style=False, sort_keys=False, allow_unicode=True)

    # Summary
    console.print()
    console.rule("[green]Setup Complete[/green]", style="dim")

    lang_display = config["transcription"]["language"] or "Auto-detect"
    mode_map = {"api": "API", "local": "Local Model"}

    lines = [
        f"[green]\u2713[/green] [bold]TalkType Configured[/bold]",
        "",
        f"  Mode:      {mode_map.get(config['transcription']['mode'], 'API')}",
    ]
    url = str(config["transcription"].get("api_url") or "")
    if config["transcription"]["mode"] == "api" and url:
        # Shorten URL for display
        if "localhost" in url:
            lines.append(f"  Server:    localhost:8002")
        elif "groq" in url:
            lines.append(f"  Provider:  Groq")
        elif "openai" in url:
            lines.append(f"  Provider:  OpenAI")
        else:
            lines.append(f"  API:       {wizard_config.shown(url)[:40]}")
    elif config["transcription"].get("final_engine") == "api" and url:
        # Kept from the config: the API still gets retry and the final pass.
        host = urllib.parse.urlsplit(wizard_config.shown(url)).netloc
        lines.append(f"  Final pass: API ({host[:30]})")

    lines.extend([
        f"  Model:     {config['transcription']['model']}",
        f"  Language:  {lang_display}",
        "",
        f"  [dim]Record:[/dim]   {hotkey_label(config['hotkeys']['record'])}",
    ])
    for name in unbound:
        lines.append(f"  [yellow]{name.capitalize()} key unbound: it was the record key[/yellow]")
    if dropped:
        lines.append(f"  [yellow]Not kept (not a mapping): {', '.join(dropped)}[/yellow]")
    if backup and fresh:
        lines.extend([
            "",
            "  [yellow]The previous file could not be read; this",
            f"  config is new, the old one is {backup.name}[/yellow]",
        ])
    elif backup:
        lines.extend([
            "",
            "  [dim]Other settings kept; the previous file",
            f"  (with its comments) is {backup.name}[/dim]",
        ])

    console.print(Panel("\n".join(lines), border_style="green", padding=(1, 2), width=50))

    # PATH tip
    if not shutil.which("talktype"):
        venv_bin = Path(__file__).parent.parent / "venv" / "bin"
        console.print()
        console.print(Panel(
            f"[yellow]Tip:[/yellow] To run [bold]talktype[/bold] from anywhere:\n\n"
            f"  echo 'export PATH=\"$PATH:{venv_bin}\"' >> ~/.zshrc\n"
            f"  source ~/.zshrc",
            title="Add to PATH",
            title_align="left",
            border_style="yellow",
            padding=(1, 2),
            width=60
        ))

    # Ask what to do next
    console.print()
    run_options = [
        "Run now         \u2192 Start in this terminal",
        "Run at startup  \u2192 Install as system service (always on)",
        "Exit            \u2192 Just save config, run later",
    ]
    run_choice = select_option("What would you like to do?", run_options, 0)

    if run_choice == 0:
        console.print("\n  [bold]Starting TalkType...[/bold]\n")
        time.sleep(0.3)
        return config, True  # Run now

    elif run_choice == 1:
        # Install systemd user service
        install_systemd_service(config)
        return config, False  # Don't run (service handles it)

    else:
        console.print("\n  [green]\u2713[/green] Config saved! Run [bold cyan]talktype[/bold cyan] anytime.\n")
        return config, False


def systemd_quote(arg: str) -> str:
    """Quote one ExecStart argument by systemd's rules.

    % and $ are doubled so systemd takes them literally instead of as a
    specifier or a variable; an argument with whitespace, quotes or
    backslashes is put in double quotes with \\ and \" escaped.
    """
    arg = arg.replace("%", "%%").replace("$", "$$")
    if arg and not any(c.isspace() or c in "\"'\\;" for c in arg):
        return arg
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"') + '"'


def systemd_env(assignment: str) -> str:
    """Quote one Environment= assignment by systemd's rules.

    % is doubled so systemd takes it literally instead of as a specifier;
    $ stays, Environment= expands no variables. An assignment with
    whitespace, quotes or backslashes is put in double quotes with \\ and
    \" escaped.
    """
    assignment = assignment.replace("%", "%%")
    if not any(c.isspace() or c in "\"'\\" for c in assignment):
        return assignment
    return '"' + assignment.replace("\\", "\\\\").replace('"', '\\"') + '"'


def install_systemd_service(config: dict):
    """Install TalkType as a systemd user service."""
    service_dir = Path.home() / ".config" / "systemd" / "user"
    service_dir.mkdir(parents=True, exist_ok=True)

    # Find talktype command - works whether installed with `uv tool install`
    # or run from source
    talktype_cmd = shutil.which("talktype")
    python_path = ""
    if talktype_cmd:
        cmd_parts = [talktype_cmd]
    else:
        # Fallback: current Python runs the package of this checkout, found
        # through PYTHONPATH. The working directory stays the default (home),
        # where relative paths in the config (api_key_command, vocabulary)
        # have always been resolved.
        cmd_parts = [sys.executable, "-m", "talktype"]
        checkout = str(Path(__file__).resolve().parent.parent)
        python_path = "Environment=" + systemd_env("PYTHONPATH=" + checkout) + "\n"
    exec_start = " ".join(systemd_quote(part) for part in cmd_parts)

    # Settings come from the config file, so editing it and restarting the
    # service is enough. DISPLAY and XAUTHORITY are inherited from the user
    # manager, which the desktop session sets; hard-coding DISPLAY=:0 breaks
    # sessions on another display. PYTHONUNBUFFERED makes the status lines
    # show up in journalctl as they happen.
    # WantedBy=graphical-session.target, not default.target: under
    # default.target the service starts with the user manager, before the
    # desktop has imported DISPLAY, and crashes once per login.
    service_content = f"""[Unit]
Description=TalkType Voice Typing
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart={exec_start}
{python_path}Restart=on-failure
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=graphical-session.target
"""

    service_file = service_dir / "talktype.service"
    service_file.write_text(service_content)

    # reenable moves the link when WantedBy changed; restart applies the new
    # settings when the service is already running.
    console.print("\n  [dim]Installing systemd service...[/dim]")

    try:
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, capture_output=True)
        subprocess.run(["systemctl", "--user", "reenable", "talktype.service"], check=True, capture_output=True)
        subprocess.run(["systemctl", "--user", "restart", "talktype.service"], check=True, capture_output=True)

        console.print()
        console.print(Panel(
            "[green]\u2713[/green] [bold]TalkType installed as system service![/bold]\n\n"
            "  It will start automatically on login.\n\n"
            "  [dim]Manage with:[/dim]\n"
            "    systemctl --user status talktype\n"
            "    systemctl --user stop talktype\n"
            "    systemctl --user restart talktype",
            border_style="green",
            padding=(1, 2),
            width=55
        ))
    except subprocess.CalledProcessError as e:
        console.print(f"\n  [red]\u2717[/red] Failed to install service: {e}")
        console.print(f"  [dim]Service file saved to: {service_file}[/dim]")
    except FileNotFoundError:
        console.print("\n  [yellow]\u26a0[/yellow] systemctl not found. Service file saved to:")
        console.print(f"  [dim]{service_file}[/dim]")


def write_private(path: Path, data: bytes):
    """Write `data` to `path` readable by its owner only: the config may hold
    credentials (an API URL with a key in it). Written to a temporary file
    first and renamed, so a failure leaves an older `path` as it was."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)  # also when the file existed with wider rights
            # os.write may take only part: go on until all is written, so
            # the config is replaced only after a complete backup.
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def check_first_run() -> bool:
    """Return True if this is first run (no config file)."""
    return not CONFIG_PATH.exists()


def load_config() -> dict:
    """Load config from YAML file."""
    if not CONFIG_PATH.exists():
        return {}
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


if __name__ == "__main__":
    try:
        run_wizard()
    except KeyboardInterrupt:
        console.print("\n  [dim]Setup cancelled.[/dim]\n")
        sys.exit(0)
