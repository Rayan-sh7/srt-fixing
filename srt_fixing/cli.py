"""The command: check a library, decide the doubtful cases, embed what was corrected."""

import argparse
import contextlib
import os
import shutil
import signal
import sys
import threading
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from . import __version__
from .embed import SPARE_BYTES, embed_library, embeddable
from .library import VIDEO_SUFFIXES, Progress, Run, check_video, decide, open_cases, run_library
from .report import OUTCOMES, case_text, details, embed_summary, summary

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
    signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    before = {s: signal.signal(s, lambda *_: stop.set()) for s in signals}
    try:
        yield stop
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


@contextlib.contextmanager
def _progress(doing: str) -> Iterator:
    """One line that is written over, only when someone is watching."""
    watched = sys.stderr.isatty()

    def show(now: Progress) -> None:
        if watched:
            print(f"\r\033[K{doing} {now.done}/{now.total}  {now.latest}", end="", file=sys.stderr, flush=True)
    try:
        yield show
    finally:
        if watched:
            print("\r\033[K", end="", file=sys.stderr, flush=True)


def _ask(question: str) -> str | None:
    """None when nobody can answer."""
    try:
        return input(question).strip().lower()
    except EOFError:
        print()
        return None


# ── Commands ──────────────────────────────────────────────────────────────────
def check(args: argparse.Namespace) -> int:
    write = not args.dry_run
    if args.path.is_file():
        result = check_video(args.path, args.path.parent, write)
        run = Run(datetime.now().strftime("%Y%m%d-%H%M%S"), result.seconds, results=[result])
        print(details(run))
        if result.status == "review":
            print("عشان تقرر فيها، شغّل srt-fixing على المجلد كامل ثم srt-fixing review.")
    else:
        with _stoppable() as stop, _progress("🔄 جاري الفحص") as show:
            run = run_library(args.path, args.state, args.only, args.all, write, stop, show)
        print(summary(run))
        if not write:
            print("\n" + details(run))
        elif any(r.status in ("fixed", "review", "error") for r in run.results):
            file = args.state / "runs" / f"{run.id}.txt"
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(details(run), encoding="utf-8-sig")  # the mark helps editors read the Arabic correctly
            print(f"\n📄 التفاصيل: {file}")
        if write and (run.reminders or any(r.status == "review" for r in run.results)):
            print("⚠️ فيه حالات تنتظر قرارك: srt-fixing review")
    if not write:
        print("🧪 تجربة فقط، ما انكتب أي ملف.")
    if run.stopped:
        return STOPPED
    return FAILED if any(r.status == "error" for r in run.results) else OK


def review(args: argparse.Namespace) -> int:
    cases = open_cases(args.path, args.state)
    if not cases:
        print("👌 ما فيه شيء يحتاج قرارك.")
    for i, case in enumerate(cases):
        print(f"\n{case_text(case, len(cases) - i)}\n")
        allowed = {"i": "تجاهل", "": "بعدين (Enter)", "q": "خروج"}
        if case.acceptable:
            allowed = {"a": "اعتمد التصحيح"} | allowed
        question = " | ".join(f"{key} = {what}" if key else what for key, what in allowed.items()) + "\n> "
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
        print("ما فيه شيء جاهز للدمج. افحص المجلد أول: srt-fixing المجلد")
        return OK
    sizes, free = [(args.path / name).stat().st_size for name in names], shutil.disk_usage(args.path).free
    print("\n".join([f"🎬 جاهزة للدمج: {len(names)} | الحجم: {sum(sizes) / 1e9:.1f} GB",
                     *(f"• {Path(name).stem}" for name in names[:LISTED]),
                     *([f"… و{len(names) - LISTED} غيرها"] if len(names) > LISTED else []), "",
                     "كل فيديو يُستبدل بنسخة فيها الترجمة المصححة كافتراضية، وباقي المسارات تبقى.",
                     "الأصل ما يتغير إلا بعد ما تنجح النسخة في الفحص."]))
    too_big = sum(size + SPARE_BYTES > free for size in sizes)
    if too_big:
        print(f"⚠️ {too_big} منها ما تكفيها المساحة الفارغة، وبتبقى مثل ما هي.")
    if not args.yes and _ask("\nأبدأ الدمج؟ [y/N] ") not in ("y", "yes", "نعم"):
        print("تمام، ما تغير شيء.")
        return OK
    with _stoppable() as stop, _progress("🎬 جاري الدمج") as show:
        run = embed_library(args.path, args.state, names, stop, show)
    print(embed_summary(run))
    return STOPPED if run.stopped else FAILED if run.failed else OK


# ── Reading the command line ──────────────────────────────────────────────────
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="srt-fixing", description="يصلح توقيت الترجمات العربية ويحذف أسطر الحقوق، بدون ما يغير الأصل.",
        epilog="«srt-fixing المجلد» اختصار لـ «srt-fixing check المجلد».")
    parser.add_argument("--version", action="version", version=f"srt-fixing {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, action, what in (("check", check, "افحص مجلد أو فيديو واحد، واكتب المصحح بجانبه"),
                               ("review", review, "قرر في الحالات المشكوك فيها"),
                               ("embed", embed, "ادمج الترجمة المصححة داخل الفيديو")):
        command = commands.add_parser(name, help=what, description=what)
        command.set_defaults(action=action)
        command.add_argument("path", type=Path, help="مجلد الفيديوهات" + (" أو فيديو واحد" if name == "check" else ""))
        command.add_argument("--state", type=Path, metavar="DIR", help="مكان السجل والتقارير (الافتراضي: .srt-fixing داخل المجلد)")
        if name != "review":
            command.add_argument("--only", default="", metavar="NAME", help="الفيديوهات اللي في مسارها هذا الاسم فقط")
        if name == "check":
            command.add_argument("--all", action="store_true", help="افحص الكل من جديد، حتى اللي ما تغير")
            command.add_argument("--dry-run", action="store_true", help="اعرض النتيجة بدون كتابة أي ملف")
        if name == "embed":
            command.add_argument("--yes", action="store_true", help="ابدأ بدون سؤال")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if os.name != "posix":
        _complain("❌ يشتغل على macOS وLinux. على ويندوز استخدم WSL.")
        return MISUSED
    if argv and argv[0] not in (*COMMANDS, "-h", "--help", "--version"):
        argv = ["check", *argv]
    args = _parser().parse_args(argv)

    args.path = args.path.expanduser().resolve()
    args.state = args.state.expanduser().resolve() if args.state else args.path / ".srt-fixing"
    video = args.command == "check" and args.path.is_file() and args.path.suffix.lower() in VIDEO_SUFFIXES
    if not args.path.is_dir() and not video:
        wanted = "مو مجلد ولا فيديو معروف" if args.command == "check" else "هذا الأمر يحتاج مجلد"
        _complain(f"❌ {wanted if args.path.exists() else 'غير موجود'}: {args.path}")
        return MISUSED
    missing = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
    if missing:
        _complain(f"❌ ناقص: {' و'.join(missing)}. ثبّت ffmpeg أول.")
        return MISUSED
    if args.command == "check" and not shutil.which("tesseract"):
        _complain("⚠️ tesseract مو مثبت، فالترجمة الإنجليزية المصورة (PGS) تُستخدم لتوقيتها فقط.")
    try:
        return args.action(args)
    except KeyboardInterrupt:
        print()
        return STOPPED
    except OSError as error:
        _complain(f"❌ {error}")
        return FAILED
