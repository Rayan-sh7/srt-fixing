"""The report. Every number comes straight from the measurements."""

from pathlib import PurePosixPath

from .embed import EmbedRun
from .library import Case, Reminder, Run, VideoResult

SHOWN = 40              # videos in the summary; the details have all of them
SHOWN_IN_FULL = 5
NAME_LENGTH = 70
REASON_LENGTH = 90

TITLES = {"fixed": "✅ انصلحت", "healthy": "👌 سليمة", "review": "⚠️ تحتاج قرارك",
          "skipped": "⏭ متروكة", "error": "❌ خطأ"}


def clock(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}"


def _name(result: VideoResult | Reminder | Case) -> str:
    return PurePosixPath(result.path).stem


def _one_line(text: str) -> str:
    return " / ".join(part.strip() for part in text.splitlines() if part.strip())


def _confidence(result: VideoResult) -> str:
    share = len(result.uncertain) / result.blocks if result.blocks else 1
    level = "عالية" if share < 0.05 else "متوسطة" if share < 0.15 else "منخفضة"
    return f"{level} ({len(result.uncertain)} بلوك مشكوك فيه)"


def _missing(result: VideoResult) -> str:
    parts = [f"{clock(begin)} إلى {clock(end)}" for begin, end in result.missing]
    return "⚠️ بدون ترجمة عربية: " + "، ".join(parts[:3]) + (f" و{len(parts) - 3} غيرها" if len(parts) > 3 else "")


def _facts(result: VideoResult) -> list[str]:
    facts = [f"المشكلة: {result.reason}"]
    if result.moved and result.before and result.after:
        facts += [f"الفرق عن المرجع: {result.before.median:.1f} ث ← {result.after.median:.1f} ث",
                  f"ضمن نصف ثانية: {result.before.within:.0%} ← {result.after.within:.0%}",
                  f"بلوكات تغير توقيتها: {result.moved} من {result.blocks}"]
    if result.removed:
        facts.append(f"أسطر محذوفة: {len(result.removed)}")
    if result.overlaps:
        facts.append(f"أسطر متداخلة انفصلت: {result.overlaps}")
    if result.missing:
        facts.append(_missing(result))
    if result.moved:
        facts.append(f"الثقة: {_confidence(result)}")
    return facts


def summary(run: Run) -> str:
    """What the terminal shows after a run."""
    groups = {status: [r for r in run.results if r.status == status] for status in TITLES}
    lines = ["📋 تقرير SRT Fixing"]
    if not run.results:
        lines.append("✅ ما فيه جديد يحتاج فحص." if not run.stopped else "⏹ توقف قبل ما يبدأ.")
    else:
        spent = f"{run.seconds / 60:.0f} دقيقة" if run.seconds >= 90 else f"{run.seconds:.0f} ثانية"
        lines += [f"{len(run.results)} فيديو في {spent}", ""]
        lines += [f"{title}: {len(groups[status])}" for status, title in TITLES.items()]
    if run.unchanged:
        lines.append(f"💤 ما تغيرت من آخر فحص: {run.unchanged}")
    gaps = sum(bool(r.missing) for r in run.results)
    if gaps:
        lines.append(f"🕳 فيها أجزاء بدون ترجمة عربية: {gaps} (المواضع في التفاصيل)")
    if run.stopped and run.results:
        lines.append("⏹ توقف قبل ما يكمل. شغّل الأمر مرة ثانية ويكمل الباقي.")

    entries = []
    for r in groups["fixed"][:SHOWN_IN_FULL]:
        entries.append("\n".join([f"\n{_name(r)[:NAME_LENGTH]} ✅", *(f"• {f}" for f in _facts(r))]))
    for status in ("review", "error"):
        for i, r in enumerate(groups[status]):
            head = f"\n{TITLES[status]}\n" if i == 0 else ""
            entries.append(f"{head}• {_name(r)[:NAME_LENGTH]}: {r.reason[:REASON_LENGTH]}")

    for i, r in enumerate(run.reminders):
        head = "\n⏳ لسه تحتاج قرارك من قبل\n" if i == 0 else ""
        entries.append(f"{head}• {_name(r)[:NAME_LENGTH]}: {r.reason[:REASON_LENGTH]}")

    hidden = max(len(groups["fixed"]) - SHOWN_IN_FULL, 0) + max(len(entries) - SHOWN, 0)
    return "\n".join(lines + entries[:SHOWN]) + (f"\n\n… الباقي في التفاصيل ({hidden})" if hidden else "")


def details(run: Run) -> str:
    """Plain text file with everything."""
    out = [f"تقرير SRT Fixing - {run.id}", f"فيديوهات: {len(run.results)} | بدون تغيير من آخر فحص: {run.unchanged}"]
    for status, title in TITLES.items():
        chosen = [r for r in run.results if r.status == status]
        if not chosen:
            continue
        out += ["", "=" * 60, f"{title}: {len(chosen)}", "=" * 60]
        for r in chosen:
            if status in ("healthy", "skipped"):
                out.append(f"- {r.path}" + (f": {r.reason}" if r.reason else ""))
                out += [f"  {_missing(r)}"] * bool(r.missing)
            else:
                out += ["", r.path] + [f"  {fact}" for fact in (_facts(r) if status == "fixed" else [f"السبب: {r.reason}"])]
            if r.reference_shift:
                out.append(f"  الإنجليزي كان منحرف عن الصوت، وتصحح بمقدار {r.reference_shift:+.1f} ث")
            if status == "fixed" and r.audio_offset is not None:
                out.append(f"  فحص الصوت بعد التصحيح: {r.audio_offset:+.2f} ث (القريب من صفر ممتاز)")
            out += [f"  ملاحظة: {note}" for note in r.notes]
            if r.output:
                out.append(f"  الملف الجديد: {r.output}")
            for heading, found in (("أسطر محذوفة", r.removed), ("بلوكات بدون مقابل إنجليزي مؤكد", r.uncertain)):
                if found:
                    out.append(f"  {heading}:")
                    out += [f"    [{clock(line.time)}] {_one_line(line.text)}" for line in found]
    if run.reminders:
        out += ["", "=" * 60, f"⏳ لسه تحتاج قرارك من قبل: {len(run.reminders)}", "=" * 60]
        out += [f"- {r.path}: {r.reason}" for r in run.reminders]
    return "\n".join(out) + "\n"


OUTCOMES = {"accepted": "✅ اعتمدت التصحيح", "ignored": "⏭ تجاهلتها",
            "changed": "⚠️ الفيديو أو ترجمته تغيرت بعد الفحص. شغّل الفحص من جديد أول",
            "gone": "هذي الحالة انتهت من قبل"}


def case_text(case: Case, waiting: int) -> str:
    """Everything needed for one decision."""
    lines = [f"⚠️ تحتاج قرارك (باقي {waiting})", "", f"{_name(case)[:NAME_LENGTH]}",
             f"• السبب: {case.reason}"]
    if not case.acceptable:
        return "\n".join(lines + ["• ما فيه تصحيح جاهز لها، وترجمتها الأصلية ما تغيرت"])
    if case.before and case.after:
        lines += [f"• الفرق عن المرجع لو اعتمدته: {case.before.median:.1f} ث ← {case.after.median:.1f} ث",
                  f"• ضمن نصف ثانية: {case.before.within:.0%} ← {case.after.within:.0%}"]
    return "\n".join(lines)


def embed_summary(run: EmbedRun) -> str:
    """What the terminal shows after embedding."""
    spent = f"{run.seconds / 60:.0f} دقيقة" if run.seconds >= 90 else f"{run.seconds:.0f} ثانية"
    lines = [f"🎬 اندمجت الترجمة في {len(run.done)} فيديو ({spent})"]
    if run.stopped:
        lines.append("⏹ توقف قبل ما يكمل. الباقي ما تغير، وتقدر تكمله بنفس الأمر.")
    if run.failed:
        lines += ["", f"❌ ما اندمجت، وأصلها ما تغير: {len(run.failed)}"]
    lines += [f"• {PurePosixPath(name).stem[:NAME_LENGTH]}: {reason}" for name, reason in run.failed]
    return "\n".join(lines)
