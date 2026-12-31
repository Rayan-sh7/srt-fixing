"""What the terminal shows. English only: most terminals cannot lay out Arabic mixed with numbers."""

from pathlib import PurePosixPath

from .embed import EmbedRun
from .library import Case, Run, VideoResult

SHOWN = 40  # videos listed under each heading; the report has all of them
TITLES = {"fixed": "Fixed", "healthy": "Healthy", "review": "Needs your decision", "skipped": "Skipped", "error": "Errors"}

OUTCOMES = {"accepted": "Accepted: the corrected subtitle is beside the video.", "ignored": "Ignored.",
            "changed": "The video or its subtitle changed since the check. Run the check again first.",
            "gone": "This one was settled before."}


def plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def spent(seconds: float) -> str:
    return f"{seconds / 60:.0f} min" if seconds >= 90 else f"{seconds:.0f} s"


def _off(seconds: float) -> str:
    return "<0.1s" if seconds < 0.05 else f"{seconds:.1f}s"


def _done(result: VideoResult) -> str:
    facts = [result.reason.en]
    if result.moved and result.before and result.after:
        facts.append(f"{_off(result.before.median)} -> {_off(result.after.median)} off, {result.after.within:.0%} within 0.5s")
    if result.removed:
        facts.append(f"{plural(len(result.removed), 'credit line')} removed")
    if result.missing:
        facts.append(f"{plural(len(result.missing), 'part')} without Arabic")
    return "\n".join(f"      {fact}" for fact in facts)


def _listed(title: str, entries: list[str]) -> list[str]:
    more = [f"  ... and {len(entries) - SHOWN} more in the report"] if len(entries) > SHOWN else []
    return ["", title, *entries[:SHOWN], *more] if entries else []


def summary(run: Run) -> str:
    groups = {status: [r for r in run.results if r.status == status] for status in TITLES}
    lines = []
    if run.results:
        lines += [f"{plural(len(run.results), 'video')} in {spent(run.seconds)}",
                  "  " + " | ".join(f"{title} {len(groups[status])}" for status, title in TITLES.items())]
    elif not run.stopped:
        lines.append("Nothing new to check.")
    if run.unchanged:
        lines.append(f"  Unchanged since the last check: {run.unchanged}")
    if run.stopped:
        lines.append("Stopped early. Run the same command again to continue with the rest.")
    lines += _listed("Fixed", [f"  {PurePosixPath(r.path).stem}\n{_done(r)}" for r in groups["fixed"]])
    for status in ("review", "error"):
        lines += _listed(TITLES[status], [f"  {PurePosixPath(r.path).stem}: {r.reason}" for r in groups[status]])
    lines += _listed("Still waiting for your decision", [f"  {PurePosixPath(r.path).stem}: {r.reason}" for r in run.reminders])
    return "\n".join(lines)


def case_text(case: Case, waiting: int) -> str:
    lines = [f"{PurePosixPath(case.path).stem}  ({waiting} left)", f"  Reason: {case.reason}"]
    if not case.acceptable:
        return "\n".join(lines + ["  There is no correction to accept. The original subtitle is untouched."])
    if case.before and case.after:
        lines.append(f"  If accepted: {_off(case.before.median)} -> {_off(case.after.median)} off, "
                     f"{case.before.within:.0%} -> {case.after.within:.0%} within 0.5s")
    return "\n".join(lines)


def embed_summary(run: EmbedRun) -> str:
    lines = [f"Embedded into {plural(len(run.done), 'video')} in {spent(run.seconds)}."]
    if run.stopped:
        lines.append("Stopped early. The rest is unchanged; run the same command again to continue.")
    if run.failed:
        lines += ["", f"Not embedded, originals unchanged: {len(run.failed)}"]
        lines += [f"  {PurePosixPath(name).stem}: {reason}" for name, reason in run.failed]
    return "\n".join(lines)
