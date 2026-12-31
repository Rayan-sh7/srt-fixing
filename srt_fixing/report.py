"""The Arabic report: one HTML file that needs nothing else. Every number comes straight from the measurements."""

import re
from datetime import datetime
from html import escape
from importlib.resources import files
from pathlib import Path, PurePosixPath

from .library import Line, Reminder, Run, VideoResult
from .models import Quality
from .system import quoted

GROUPS = {"review": ("تحتاج قرارك", "!"), "error": ("خطأ", "×"), "fixed": ("انصلحت", "✓"),
          "skipped": ("متروكة", "–"), "healthy": ("سليمة", "✓")}
REMOVED, DOUBTFUL = "محذوف", "مشكوك فيه"
FOLDED = 12        # healthy and skipped videos are folded away when there are more than this
NARROWEST = 0.4    # percent of the timeline, so a short gap can still be seen


# ── Pieces ────────────────────────────────────────────────────────────────────
def clock(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}"


def _ltr(text: str) -> str:
    """Times and numbers keep their own direction inside Arabic."""
    return f'<bdi dir="ltr">{escape(text)}</bdi>'


def count(number: int, one: str, two: str, few: str, many: str) -> str:
    """Arabic counts its nouns in four ways."""
    if number in (1, 2):
        return one if number == 1 else two
    return f"{number} {few if 3 <= number % 100 <= 10 else many}"


def _videos(number: int) -> str:
    return count(number, "فيديو واحد", "فيديوهين", "فيديوهات", "فيديو")


def _spent(seconds: float) -> str:
    if seconds >= 90:
        return count(round(seconds / 60), "دقيقة", "دقيقتين", "دقايق", "دقيقة")
    return count(round(seconds), "ثانية", "ثانيتين", "ثواني", "ثانية")


def _off(seconds: float) -> str:
    return "أقل من 0.1 ث" if seconds < 0.05 else f"{seconds:.1f} ث"


def _whole(text: str) -> str:
    """The unit never drops to the next line without its number."""
    return re.sub(r"(\d) ث\b", "\\1\u00a0ث", text)


def _name(path: str) -> str:
    whole = PurePosixPath(path)
    folder = f'<span class="folder" dir="ltr">{escape(str(whole.parent))}</span>' if whole.parent.name else ""
    return f'<h3><bdi>{escape(whole.stem)}</bdi></h3>{folder}'


def _confidence(result: VideoResult) -> str:
    share = len(result.uncertain) / result.blocks if result.blocks else 1
    return "عالية" if share < 0.05 else "متوسطة" if share < 0.15 else "منخفضة"


def _change(before: Quality, after: Quality) -> str:
    """Two dots on one scale: how much of the subtitle was on time, then and now."""
    old, new = round(before.within * 100), round(after.within * 100)
    low, high = min(old, new), max(old, new)
    return (f'<div class="change"><span class="what">أسطر في وقتها (بفارق نصف ثانية)</span>'
            f'<div class="scale" role="img" aria-label="من {old}% إلى {new}%">'
            f'<i class="span" style="right:{low}%;width:{high - low}%"></i>'
            f'<i class="dot old" style="right:{old}%"></i><i class="dot new" style="right:{new}%"></i></div>'
            f'<span class="figure"><span class="was">{old}%</span> ← <b>{new}%</b></span></div>')


def _lanes(result: VideoResult) -> str:
    """Where in the video things happened. Time runs from left to right, as in a player."""
    length = result.duration
    if length <= 0:
        return ""

    def mark(kind: str, begin: float, tip: str, end: float | None = None, line: int | None = None) -> str:
        left = min(max(begin / length, 0), 1) * 100
        width = "" if end is None else f"width:{max((min(end, length) - begin) / length * 100, NARROWEST):.2f}%;"
        go = "" if line is None else f' data-line="{line}"'
        return f'<i class="mark {kind}" style="{width}left:{left:.2f}%" data-tip="{escape(tip)}"{go}></i>'

    def lines(kind: str, wanted: str) -> str:
        return "".join(mark(kind, line.time, f"{clock(line.time)}\n{line.text}", line=i)
                       for i, (what, line) in enumerate(_told(result)) if what == wanted)

    rows = [("بدون ترجمة", "".join(mark("gap", a, f"{clock(a)} – {clock(b)}", b) for a, b in result.missing)),
            (REMOVED, lines("cut", REMOVED)), (DOUBTFUL, lines("doubt", DOUBTFUL))]
    rows = [f'<span class="what">{label}</span><div class="lane" dir="ltr">{marks}</div>' for label, marks in rows if marks]
    if not rows:
        return ""
    return (f'<div class="lanes">{"".join(rows)}<span></span>'
            f'<div class="ends" dir="ltr"><span>0:00:00</span><span>{clock(length)}</span></div></div>')


def _told(result: VideoResult) -> list[tuple[str, Line]]:
    found = [(REMOVED, line) for line in result.removed] + [(DOUBTFUL, line) for line in result.uncertain]
    return sorted(found, key=lambda item: item[1].time)


def _details(result: VideoResult) -> str:
    facts = []
    if result.moved and result.before and result.after:
        facts += [("متوسط الفرق عن المرجع", f"من {_off(result.before.median)} إلى {_off(result.after.median)}"),
                  ("أسطر تغير وقتها", f"{result.moved} من {result.blocks}"),
                  ("الثقة", f"{_confidence(result)}، والمشكوك فيه {len(result.uncertain)} من {result.blocks}")]
    if result.removed:
        facts.append(("أسطر حقوق انحذفت", str(len(result.removed))))
    if result.overlaps:
        facts.append(("أسطر متداخلة انفصلت", str(result.overlaps)))
    rows = [(name, escape(value)) for name, value in facts]
    if result.missing:
        rows.append(("أجزاء بدون ترجمة عربية", "، ".join(_ltr(f"{clock(a)} – {clock(b)}") for a, b in result.missing)))
    if result.status == "fixed" and result.audio_offset is not None:
        rows.append(("بُعد النتيجة عن كلام الصوت", f"{_ltr(f'{abs(result.audio_offset):.2f}')} ث"))
    if result.reference_shift:
        rows.append(("الإنجليزي كان منحرف عن الصوت", f"تصحح بمقدار {_ltr(f'{result.reference_shift:+.1f}')} ث"))
    if result.output:
        rows.append(("الملف الجديد", _ltr(PurePosixPath(result.output).name)))
    rows += [("ملاحظة", escape(note.ar)) for note in result.notes]
    lines = "".join(f'<tr data-line="{i}"><td>{_ltr(clock(line.time))}</td><td>{kind}</td><td><bdi>{escape(line.text)}</bdi></td></tr>'
                    for i, (kind, line) in enumerate(_told(result)))
    table = f'<table><thead><tr><th>الوقت<th>النوع<th>النص</tr></thead><tbody>{lines}</tbody></table>' if lines else ""
    if not rows and not table:
        return ""
    listed = "".join(f"<div><dt>{name}</dt><dd>{value}</dd></div>" for name, value in rows)
    return f"<details><summary>التفاصيل</summary><dl>{listed}</dl>{table}</details>"


def _video(result: VideoResult | Reminder) -> str:
    reason = f'<p class="reason">{_whole(escape(result.reason.ar))}</p>' if result.reason else ""
    body = ""
    if isinstance(result, VideoResult):
        if result.before and result.after and (result.moved or result.status == "review"):
            body += _change(result.before, result.after)
        body += _lanes(result) + _details(result)
    else:
        reason += '<p class="reason">تنتظرك من فحص سابق.</p>'
    return f'<li class="video" data-path="{escape(result.path.casefold())}">{_name(result.path)}{reason}{body}</li>'


# ── The page ──────────────────────────────────────────────────────────────────
def _headline(run: Run, groups: dict[str, list]) -> str:
    if groups["fixed"]:
        return f"انصلحت ترجمة {_videos(len(groups['fixed']))}"
    if groups["review"] or groups["error"]:
        return "فيه فيديوهات تحتاج انتباهك"
    return "ما فيه شيء احتاج إصلاح"


def _section(status: str, found: list, hint: str) -> str:
    title, icon = GROUPS[status]
    videos = f'<ul class="videos">{"".join(map(_video, found))}</ul>'
    heading = f'<h2><span class="icon {status}" aria-hidden="true">{icon}</span>{title} <span class="count">{len(found)}</span></h2>'
    if status in ("healthy", "skipped"):
        opened = "" if len(found) > FOLDED else " open"
        return f'<section data-status="{status}" class="short"><details{opened}><summary>{heading}</summary>{videos}</details></section>'
    return f'<section data-status="{status}">{heading}{hint if status == "review" else ""}{videos}</section>'


def page(run: Run, folder: Path | None, dry: bool = False) -> str:
    """`folder` is what `srt-fixing review` should be pointed at; None after checking a single video."""
    groups = {status: [r for r in run.results if r.status == status] for status in GROUPS}
    groups["review"] += run.reminders
    facts = [f"{_videos(len(run.results))} في {_spent(run.seconds)}", datetime.now().strftime("%Y/%m/%d %H:%M")]
    if run.unchanged:
        facts.append(f"{_videos(run.unchanged)} بدون تغيير من آخر فحص")
    banners = ["تجربة فقط: ما انكتب أي ملف بجانب الفيديوهات."] * dry
    banners += ["توقف الفحص قبل ما يكمل. شغّل نفس الأمر ويكمل الباقي."] * run.stopped
    if folder and not dry:
        hint = f'<p class="hint">عشان تقرر فيها، شغّل: <code dir="ltr">srt-fixing review {escape(quoted(folder))}</code></p>'
    else:
        hint = '<p class="hint">عشان تقرر فيها، افحص المجلد كامل ثم شغّل <code dir="ltr">srt-fixing review</code>.</p>'
    filters = "".join(f'<button type="button" aria-pressed="false" data-show="{status}"><span class="icon {status}" aria-hidden="true">'
                      f'{GROUPS[status][1]}</span>{GROUPS[status][0]} <b>{len(found)}</b></button>'
                      for status, found in groups.items() if found)
    parts = {"HEADLINE": _headline(run, groups), "FACTS": "".join(f"<span>{fact}</span>" for fact in facts),
             "BANNERS": "".join(f'<p class="banner">{text}</p>' for text in banners), "FILTERS": filters,
             "SECTIONS": "".join(_section(status, found, hint) for status, found in groups.items() if found)}
    before, *rest = files(__package__).joinpath("report.html").read_text(encoding="utf-8").split("{{")
    # filled in one pass, so nothing inside a subtitle can be taken for a placeholder
    return before + "".join(parts[name] + after for name, after in (piece.split("}}", 1) for piece in rest))
