"""The `talktype` command: `--file` runs without the desktop app (#263).

`talktype.app` imports pynput (an X display) and sounddevice (PortAudio) as
it loads. Transcribing a file needs neither, and runs beside the service,
so this module decides first and imports the app only for the other
modes. It imports nothing heavy itself.
"""

import sys


def wants_file(argv: list[str]) -> bool:
    """Whether the command line asks to transcribe a file (`--file PATH`)."""
    for arg in argv:
        if arg == "--":
            return False
        name = arg.split("=", 1)[0]
        # argparse takes any unambiguous prefix: `--fil` (`--fi` is also
        # `--final-engine`, which the parser refuses as ambiguous).
        if len(name) >= len("--fil") and "--file".startswith(name):
            return True
    return False


def main(argv: list[str] | None = None):
    """Run `talktype`: the file mode returns its exit status; the app
    runs until it is stopped."""
    args = sys.argv[1:] if argv is None else argv
    if wants_file(args):
        from talktype import transcribe_file

        return transcribe_file.main(args)
    from talktype import app

    return app.main()


def console() -> None:
    """The entry point of the `talktype` command."""
    status = main()
    if isinstance(status, int):
        sys.exit(status)
