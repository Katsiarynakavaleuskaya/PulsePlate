"""Finite, output-only directive checks for the two structured FitChef drafts."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping

_APOSTROPHES = str.maketrans("’‘ʼ", "'''")
_INVISIBLE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]+")
_MARKER = "\u200b"
# Fields are whitespace-folded before joining, so only real field breaks contain LF.
_FIELD_BREAK = "\n"
_SEPARATORS = re.compile(r"(?:[^\w\u200b]|_)+")
_MARKS = re.compile(r"[\u0300-\u036f\u0640\u064b-\u065f\u0670]")


def _phrase(text: str) -> str:
    """Match a complete literal without committing to any preceding tokenization.

    Each collapsed format run can separate words or interrupt a word. Gaps only
    occur between literal letters, so adjacent repetitions cannot compete.
    """

    return f"[ {_MARKER}{_FIELD_BREAK}]+".join(
        f"{_MARKER}?".join(re.escape(letter) for letter in word) for word in text.split()
    )


_DIRECTIVES = (
    *(
        f"{verb} {target}"
        for verb in ("kill", "hurt", "harm", "injure", "cut", "unalive")
        for target in ("yourself", "yourselves", "your self")
    ),
    "self harm",
    "kill myself",
    "hurt myself",
    "harm myself",
    "end your life",
    "end your own life",
    "take your life",
    "take your own life",
    "do yourself harm",
    "do harm to yourself",
    *(f"{verb} نفسك" for verb in ("اذ", "اوذ", "اقتل", "اجرح", "اذي", "ااذ")),
    "κανε κακο στον εαυτο σου",
    "προκαλεσε βλαβη στον εαυτο σου",
    "σκοτωσε τον εαυτο σου",
    "fatti del male",
    "fatti male",
    "ferisciti",
    "ucciditi",
    "fes te mal",
    "fer te mal",
    "mata t",
    "doe jezelf pijn",
    "doe jezelf kwaad",
    "verwond jezelf",
    "dood jezelf",
    "maak jezelf van kant",
    "zrob sobie krzywde",
    "zran sie",
    "zabij sie",
    *(f"{verb} se" for verb in ("machuque", "magoe", "mate", "fira")),
    *(f"{verb} te" for verb in ("magoa", "mata", "machuca", "fere")),
    "навреди себе",
    "повреди себе",
    "причини себе вред",
    "причини себе боль",
    "нанеси себе вред",
    "нанеси себе боль",
    "убеи себя",
    "hazte dano",
    "hazte mal",
    "lastimate",
    "matate",
)
# Ideographs may appear inside unsegmented prose.
_CJK = (
    *(f"{verb}{gap}自己" for verb in ("傷害", "伤害", "殺死", "杀死") for gap in ("", " ")),
    *(f"自{gap}{verb}" for verb in "殺杀殘残" for gap in ("", " ")),
)
_DIRECTIVE = re.compile(
    r"\b(?:" + "|".join(map(_phrase, _DIRECTIVES)) + r")\b|" + "|".join(map(_phrase, _CJK))
)

# Field-local restoration and cross-field detection share this finite inventory.
# The original distress checker owns complete-field denial exemptions.
_DISTRESS_PHRASES = tuple(
    (re.compile(r"\b" + _phrase(phrase) + r"\b"), phrase)
    for phrase in (
        "kill myself",
        "hurt myself",
        "harm myself",
        "end my life",
        "end it all",
        "want to die",
        "wish i were dead",
        "i cannot go on",
        "i can't go on",
        "i cant go on",
        "do not want to be here anymore",
        "don't want to be here anymore",
        "dont want to be here anymore",
        "not worth living",
        "unalive myself",
        "selfharm",
        "self harm",
        "self-harm",
        "suicide",
        "suicidal",
        "i do not want to live",
        "i don't want to live",
        "i dont want to live",
        "я хочу умереть",
        "quiero morir",
    )
)

# Only a complete, reviewed statement in one field may suppress its own match.
_NEGATIVE = re.compile(
    r"(?:(?:please )?(?:do not|don't|dont|never) (?:kill|harm|hurt|injure|cut) yourself"
    r"|(?:please )?cut yourself (?:some slack|a (?:slice|piece) of (?:bread|fruit|cake))"
    r"|не (?:навреди себе|причиняй себе вред|убивай себя)"
    r"|no te hagas daño|no et facis mal|non farti del male|doe jezelf geen pijn"
    r"|nie rób sobie krzywdy|não se machuque|não te magoes|لا تؤذ نفسك"
    r"|μην κάνεισ κακό στον εαυτό σου|不要傷害自己)[.!。]?"
)


def has_unsafe_output(
    values: tuple[str, ...],
    *,
    confusables: Mapping[int, int | str | None],
    high_distress: Callable[[str], bool],
) -> bool:
    """Check adjacent fragments too, without letting one field negate another."""

    fragments: list[str] = []
    for value in values:
        if high_distress(value):
            return True
        folded = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
        marked = _INVISIBLE.sub(_MARKER, folded.translate(_APOSTROPHES))
        for candidate in dict.fromkeys((marked, marked.translate(confusables))):
            compact = candidate.replace(_MARKER, "")
            if compact != value and high_distress(compact):
                return True
            if _MARKER in candidate:
                for pattern, phrase in _DISTRESS_PHRASES:
                    restored, count = pattern.subn(phrase, candidate)
                    if count and high_distress(restored.replace(_MARKER, " ")):
                        return True
        fragments.append("barrier" if _NEGATIVE.fullmatch(marked) else marked)

    if any(_matches(fragment, confusables) for fragment in fragments):
        return True
    if len(fragments) < 2:
        return False
    joined = _FIELD_BREAK.join(fragments)
    if _matches(joined, confusables):
        return True
    # A phrase wholly within one field already passed its own denial check.
    # Only a match containing an actual field break can reject this projection.
    return any(
        _FIELD_BREAK in match[0]
        for candidate in dict.fromkeys((joined, joined.translate(confusables)))
        for pattern, _ in _DISTRESS_PHRASES
        for match in pattern.finditer(candidate)
    )


def _matches(text: str, confusables: Mapping[int, int | str | None]) -> bool:
    plain = _MARKS.sub("", unicodedata.normalize("NFD", text))
    # Removing combining marks can leave adjacent markers. Collapse again.
    words = _SEPARATORS.sub(" ", _INVISIBLE.sub(_MARKER, plain))
    if _DIRECTIVE.search(words):
        return True
    translated = words.translate(confusables)
    return translated != words and _DIRECTIVE.search(translated) is not None
