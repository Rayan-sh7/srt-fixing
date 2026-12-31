"""The command: check a library, decide the doubtful cases, embed what was corrected."""

import argparse
import contextlib
import os
import shutil
import signal
import sys
import tempfile
import threading
import webbrowser
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from . import __version__
from .embed import SPARE_BYTES, embed_library, embeddable
from .library import VIDEO_SUFFIXES, Progress, Run, check_video, decide, open_cases, run_library
from .report import page
from .system import STOP_SIGNALS, find_tesseract, install, install_commands, manual_install, refresh_path
from .terminal import OUTCOMES, case_text, embed_summary, plural, summary

COMMANDS = ("check", "review", "embed")
OK, FAILED, MISUSED, STOPPED = 0, 1, 2, 130
LISTED = 10  # videos named before embedding


# ── Helpers ───────────────────────────────────────────────────────────────────
def _complain(text: str) -> None:
    print(text, file=sys.stderr)


@contextlib.contextmanager
def _stoppable() -> Iterator[threading.Event]:
    """Ctrl+C and closing the terminal ask the work to stop instead of breaking it off."""
    stop = threading.Event()
    before = {s: signal.signal(s, lambda *_: stop.set()) for s in STOP_SIGNALS}
    try:
        yield stop
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


@contextlib.contextmanager
def _progress(doing: str) -> Iterator:
    """One line that is written over, only when someone is watching."""
    watched, width = sys.stderr.isatty(), shutil.get_terminal_size().columns - 1

    def write(text: str) -> None:
        if watched:  # spaces instead of an escape code, which older Windows consoles print as it is
            print("\r" + text[:width].ljust(width), end="", file=sys.stderr, flush=True)
    try:
        yield lambda now: write(f"{doing} {now.done}/{now.total}  {now.latest}")
    finally:
        write("")
        if watched:
            print("\r", end="", file=sys.stderr, flush=True)


def _ask(question: str) -> str | None:
    """None when nobody can answer."""
    try:
        return input(question).strip().lower()
    except EOFError:
        print()
        return None


def _someone_is_there() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


def _ready() -> bool:
    """ffmpeg is there, or gets installed after a yes."""
    def lacking() -> bool:
        return not (shutil.which("ffmpeg") and shutil.which("ffprobe"))

    if lacking():
        refresh_path()
    if not lacking():
        return True
    wanted = ["ffmpeg"] + ["tesseract"] * (not find_tesseract())
    commands = install_commands(wanted)
    _complain("ffmpeg is needed to read videos, and it is not installed.")
    if commands and _someone_is_there():
        print("\n".join(["It can be installed now with:", *(f"  {' '.join(command)}" for command in commands)]))
        if "tesseract" in wanted:
            print("tesseract is optional: it reads English subtitles that are stored as pictures.")
        if _ask("\nInstall now? [y/N] ") in ("y", "yes"):
            for command in commands:
                install(command)
            refresh_path()
            if not lacking():
                return True
            _complain("\nffmpeg is still missing. The messages above should say why.")
    _complain(manual_install(wanted))
    return False


# ── Commands ──────────────────────────────────────────────────────────────────
def _report(run: Run, folder: Path | None, state: Path, write: bool, show: bool) -> None:
    """Beside the records of the library, or in the temporary folder when nothing may be written there."""
    file = state / "runs" / f"{run.id}.html" if folder and write else Path(tempfile.gettempdir()) / f"srt-fixing-{run.id}.html"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(page(run, folder, not write), encoding="utf-8", newline="\n")
    print(f"\nFull report (Arabic): {file.as_uri()}")
    if show:
        webbrowser.open(file.as_uri())


def check(args: argparse.Namespace) -> int:
    write, folder = not args.dry_run, args.path if args.path.is_dir() else None
    if folder:
        with _stoppable() as stop, _progress("Checking") as show:
            run = run_library(folder, args.state, args.only, args.all, write, stop, show)
    else:
        result = check_video(args.path, args.path.parent, write)
        run = Run(datetime.now().strftime("%Y%m%d-%H%M%S"), result.seconds, results=[result])
    print(summary(run))
    if run.results or run.reminders:
        _report(run, folder, args.state, write, args.open)
    if run.reminders or any(r.status == "review" for r in run.results):
        print("To decide the doubtful ones: " + ("srt-fixing review FOLDER" if folder and write else "check the whole folder, then use srt-fixing review"))
    if not write:
        print("Dry run: nothing was written beside your videos.")
    if run.stopped:
        return STOPPED
    return FAILED if any(r.status == "error" for r in run.results) else OK


def review(args: argparse.Namespace) -> int:
    cases = open_cases(args.path, args.state)
    if not cases:
        print("Nothing is waiting for your decision.")
    for i, case in enumerate(cases):
        print(f"\n{case_text(case, len(cases) - i)}\n")
        allowed = {"i": "ignore", "": "later", "q": "quit"}
        if case.acceptable:
            allowed = {"a": "accept the correction"} | allowed
        question = "  " + " | ".join(f"{key or 'Enter'} = {what}" for key, what in allowed.items()) + "\n> "
        while (answer := _ask(question)) is not None and answer not in allowed:
            pass
        if answer is None or answer == "q":
            break
        if answer:
            print(OUTCOMES[decide(args.path, args.state, case.key, answer == "a")])
    return OK


def embed(args: argparse.Namespace) -> int:
    names = embeddable(args.path, args.state, args.only)
    if not names:
        print("Nothing is ready to embed. Check the folder first: srt-fixing FOLDER")
        return OK
    sizes, free = [(args.path / name).stat().st_size for name in names], shutil.disk_usage(args.path).free
    print("\n".join([f"Ready to embed: {plural(len(names), 'video')}, {sum(sizes) / 1e9:.1f} GB",
                     *(f"  {Path(name).stem}" for name in names[:LISTED]),
                     *([f"  ... and {len(names) - LISTED} more"] if len(names) > LISTED else []), "",
                     "Each video is replaced by a copy that has the corrected subtitle as its default and keeps every other track.",
                     "An original is replaced only after its copy passes every check."]))
    too_big = sum(size + SPARE_BYTES > free for size in sizes)
    if too_big:
        print(f"Not enough free space for {too_big} of them; those will stay as they are.")
    if not args.yes and _ask("\nStart embedding? [y/N] ") not in ("y", "yes"):
        print("Nothing was changed.")
        return OK
    with _stoppable() as stop, _progress("Embedding") as show:
        run = embed_library(args.path, args.state, names, stop, show)
    print(embed_summary(run))
    return STOPPED if run.stopped else FAILED if run.failed else OK


# ── Reading the command line ──────────────────────────────────────────────────
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="srt-fixing", description="Fixes the timing of Arabic subtitles and removes credit lines, without touching the originals.",
        epilog='"srt-fixing FOLDER" is short for "srt-fixing check FOLDER".')
    parser.add_argument("--version", action="version", version=f"srt-fixing {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, action, what in (("check", check, "check a folder or one video, and write corrected subtitles beside the videos"),
                               ("review", review, "decide the doubtful cases"),
                               ("embed", embed, "put the corrected subtitles inside the videos")):
        command = commands.add_parser(name, help=what, description=what)
        command.set_defaults(action=action)
        command.add_argument("path", type=Path, help="folder with videos" + (", or one video" if name == "check" else ""))
        command.add_argument("--state", type=Path, metavar="DIR", help="where records and reports are kept (default: .srt-fixing inside the folder)")
        if name != "review":
            command.add_argument("--only", default="", metavar="NAME", help="only videos whose path contains NAME")
        if name == "check":
            command.add_argument("--all", action="store_true", help="check everything again, even unchanged videos")
            command.add_argument("--dry-run", action="store_true", help="show the result, write nothing beside the videos")
            command.add_argument("--open", action="store_true", help="open the report in the browser")
        if name == "embed":
            command.add_argument("--yes", action="store_true", help="start without asking")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    for stream in (sys.stdout, sys.stderr):  # a name the terminal cannot show must not end the run
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if argv and argv[0] not in (*COMMANDS, "-h", "--help", "--version"):
        argv = ["check", *argv]
    args = _parser().parse_args(argv)

    args.path = args.path.expanduser().resolve()
    args.state = args.state.expanduser().resolve() if args.state else args.path / ".srt-fixing"
    args.only = getattr(args, "only", "").replace(os.sep, "/")  # as names are kept
    video = args.command == "check" and args.path.is_file() and args.path.suffix.lower() in VIDEO_SUFFIXES
    if not args.path.is_dir() and not video:
        wanted = "Not a folder or a known kind of video" if args.command == "check" else "This command needs a folder"
        _complain(f"{wanted if args.path.exists() else 'Not found'}: {args.path}")
        return MISUSED
    try:
        if not _ready():
            return MISUSED
        if args.command == "check" and not find_tesseract():
            _complain("tesseract is not installed, so English picture subtitles (PGS) are used for their times only.\n"
                      + manual_install(["tesseract"]) + "\n")
        return args.action(args)
    except KeyboardInterrupt:
        print()
        return STOPPED
    except OSError as error:
        _complain(f"Error: {error}")
        return FAILED
