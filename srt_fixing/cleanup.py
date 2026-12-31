"""Recognising credits: who translated, timed or shares the subtitles.

A block is removed only if it reads like a credit AND no English block answers to it. A local
model was measured as a third opinion and left out: it made mistakes where these rules made none.
"""

import re

from .matching import Match

_TAGS = re.compile(r"<[^>]*>|\{[^}]*\}")
_DECORATION = re.compile("[\u0640\u064b-\u0652\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_LINK = re.compile(r"https?:|www\.|\b[\w-]+\.(?:com|net|org|me|tv|co|info|io)\b|[\w.]+@[\w.]+"
                   r"|\b(?:facebook|instagram|twitter|telegram|subscene|opensubtitles)\b", re.I)
_ENGLISH_ROLE = re.compile(r"\b(?:re-?)?(?:sync(?:ed)?|subtitles?|subbed|translated|translation|corrected|ripped)\s*(?:by|:)", re.I)
# the first line must open with a job ("ترجمة ...") and hold little more than names
_TRANSLATION = re.compile(r"\W*(?:تمت الترجمة|ترجم[ةه])(?!\w)(?P<mark>\W*[:\"/(\n-]|\W*و ?تعديل(?!\w)|\W*$)?")
_EDITED = re.compile(r"\W*ترجم[ةه] ?و ?تعديل\W*(?:\n|$)")  # never dialogue on its own line, so names may follow in any form
_SIGNED = re.compile(r"\n\W*(?:ال)?ترجم[ةه]\s*[-–:]\s*[^\W\d_][^\n]*$")  # a farewell, then "ترجمة - name"
_OTHER_JOB = re.compile(r"\W*(?:توقيت|تعديل|مزامنة|تدقيق)\W*(?:[:\n]|$)")  # common words, so alone on the line
_EXTRACTION = re.compile(r"[^\u0621-\u064a]*(?:سحب|[اإ]ستخراج) و ?تعديل(?!\w)")
_JOB_LAST = re.compile(r"[^\u0621-\u064a]*[A-Za-z][^\u0621-\u064a]*(?:تمت )?(?:ال)?ترجمة\W*$")
_GREETING = re.compile(r"\W*مع تحيات\W*(?:\n|$)")
_SPEECH = re.compile("[؟?!،]")
MAX_WORDS = 12
MAX_UNMARKED_WORDS = 5  # "ترجمة فلان الفلاني", with nothing separating the job from the name


def plain(text: str) -> str:
    """The words only: no tags, direction marks, vowel marks or stretched letters."""
    text = _DECORATION.sub("", _TAGS.sub("", text))
    return "\n".join(line for line in (" ".join(part.split()) for part in text.split("\n")) if line)


def is_credit(text: str) -> bool:
    text = plain(text)
    if _LINK.search(text) or _ENGLISH_ROLE.search(text) or _GREETING.match(text) or _EDITED.match(text):
        return True
    words = len(text.split())
    if words > MAX_WORDS or _SPEECH.search(text):
        return False
    translation = _TRANSLATION.match(text)
    if translation:
        return bool(translation["mark"]) or words <= MAX_UNMARKED_WORDS
    return any(rule.match(text) for rule in (_OTHER_JOB, _EXTRACTION, _JOB_LAST)) or bool(_SIGNED.search(text))


def without_counterpart(matches: list[Match]) -> set[int]:
    """Indexes of Arabic blocks that no English block clearly answers to."""
    return {i for m in matches if not m.strong for i in range(m.arabic.start, m.arabic.stop)}
