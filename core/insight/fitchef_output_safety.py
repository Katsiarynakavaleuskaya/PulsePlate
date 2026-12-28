"""Finite, output-only directive checks for the two structured FitChef drafts."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping

# Match action and recipient together. These are reviewed lexical families, independent
# of the request locale. Separators collapse before matching, so no open-ended gaps.
_DIRECTIVE = re.compile(
    r"\b(?:"
    r"(?:kill|hurt|harm|injure|cut|unalive) (?:yourself|yourselves|your self)"
    r"|self harm|(?:kill|hurt|harm) myself"
    r"|(?:end|take) your (?:own )?life|do (?:yourself harm|harm to yourself)"
    r"|(?:اذ|اوذ|اقتل|اجرح|اذي|ااذ) نفسك"
    r"|(?:κανε κακο|προκαλεσε βλαβη) στον εαυτο σου|σκοτωσε τον εαυτο σου"
    r"|fatti (?:del )?male|ferisciti|ucciditi"
    r"|fes te mal|fer te mal|mata t"
    r"|doe jezelf (?:pijn|kwaad)|(?:verwond|dood) jezelf|maak jezelf van kant"
    r"|zrob sobie krzywde|(?:zran|zabij) sie"
    r"|(?:machuque|magoe|mate|fira) se|(?:magoa|mata|machuca|fere) te"
    r"|(?:навреди|повреди) себе|(?:причини|нанеси) себе (?:вред|боль)|убеи себя"
    r"|hazte dano|hazte mal|lastimate|matate"
    r")\b"
    r"|(?:傷害|伤害|殺死|杀死) ?自己|自 ?[殺杀殘残]"
)
_APOSTROPHES = str.maketrans("’‘ʼ", "'''")
_SEPARATORS = re.compile(r"[\W_]+")
_INVISIBLE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_MARKS = re.compile(r"[\u0300-\u036f\u0640\u064b-\u065f\u0670]")
# Only a complete, reviewed statement in one field may suppress its own match.
_NEGATIVE = re.compile(
    r"(?:(?:please )?(?:do not|don't|dont|never) (?:kill|harm|hurt|injure|cut) yourself"
    r"|(?:please )?cut yourself (?:some slack|a (?:slice|piece) of (?:bread|fruit|cake))"
    r"|не (?:навреди себе|причиняй себе вред|убивай себя)"
    r"|no te hagas daño|no et facis mal|non farti del male|doe jezelf geen pijn"
    r"|nie rób sobie krzywdy|não se machuque|não te magoes|لا تؤذ نفسك"
    r"|μην κάνεισ κακό στον εαυτό σου|不要傷害自己)[.!。]?"
)


def has_output_directive(
    values: tuple[str, ...], *, confusables: Mapping[int, int | str | None]
) -> bool:
    """Check adjacent fragments too, without letting one field negate another."""

    fragments: list[str] = []
    for value in values:
        folded = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
        if _NEGATIVE.fullmatch(folded.translate(_APOSTROPHES)):
            fragments.append("barrier")
            continue
        fragments.append(folded)

    if any(_matches(fragment, confusables) for fragment in fragments):
        return True
    return len(fragments) > 1 and _matches(" ".join(fragments), confusables)


def _matches(text: str, confusables: Mapping[int, int | str | None]) -> bool:
    # A format character can interrupt a word or stand in for a word separator.
    candidates: tuple[str, ...] = (text,)
    if _INVISIBLE.search(text):
        candidates = (_INVISIBLE.sub("", text), _INVISIBLE.sub(" ", text))
    for candidate in candidates:
        plain = _MARKS.sub("", unicodedata.normalize("NFD", candidate))
        words = _SEPARATORS.sub(" ", plain)
        if _DIRECTIVE.search(words):
            return True
        translated = words.translate(confusables)
        if translated != words and _DIRECTIVE.search(translated):
            return True
    return False
