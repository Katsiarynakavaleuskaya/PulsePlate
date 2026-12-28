"""Finite, output-only directive checks for the two structured FitChef drafts."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping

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
_INVISIBLE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]+")
_MARKS = re.compile(r"[\u0300-\u036f\u0640\u064b-\u065f\u0670]")
# These tokens cover the directives above and the existing high-distress expressions.
# Each invisible run becomes one marker. Longest matching words consume only their
# internal markers. A remaining marker separates words even in the same phrase.
_WORDS = """
kill hurt harm injure cut unalive yourself yourselves your self myself
end take own life do to my it all want die wish were dead cannot can't cant go on
not don't dont be here anymore worth living selfharm suicide suicidal live
я хочу умереть quiero morir
اذ اوذ اقتل اجرح اذي ااذ نفسك
κανε κακο προκαλεσε βλαβη στον εαυτο σου σκοτωσε τον
fatti del male ferisciti ucciditi fes te mal fer mata
doe jezelf pijn kwaad verwond dood maak van kant
zrob sobie krzywde zran zabij sie
machuque magoe mate fira se magoa machuca fere
навреди повреди себе причини нанеси вред боль убеи себя
hazte dano lastimate matate
""".split()
_MARKER = "\u200b"
_INTERRUPTED_WORD = re.compile(
    r"(?<![^\W_])(?:"
    + "|".join(
        f"{_MARKER}?".join(re.escape(letter) for letter in word)
        for word in sorted(_WORDS, key=len, reverse=True)
    )
    + r")(?![^\W_])"
)


def _restore_words(text: str) -> str:
    """Each literal has fixed length and at most one marker per letter gap."""

    restored = _INTERRUPTED_WORD.sub(lambda match: match[0].replace(_MARKER, ""), text)
    return restored.replace(_MARKER, " ")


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
        folded = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
        if high_distress(value):
            return True
        if _INVISIBLE.search(folded):
            marked = _INVISIBLE.sub(_MARKER, folded.translate(_APOSTROPHES))
            for candidate in (marked, marked.translate(confusables)):
                if high_distress(_restore_words(candidate)) or high_distress(
                    candidate.replace(_MARKER, "")
                ):
                    return True
        if _NEGATIVE.fullmatch(folded.translate(_APOSTROPHES)):
            fragments.append("barrier")
            continue
        fragments.append(folded)

    if any(_matches(fragment, confusables) for fragment in fragments):
        return True
    return len(fragments) > 1 and _matches(" ".join(fragments), confusables)


def _matches(text: str, confusables: Mapping[int, int | str | None]) -> bool:
    plain = _MARKS.sub("", unicodedata.normalize("NFD", text))
    if _INVISIBLE.search(plain):
        marked = _INVISIBLE.sub(_MARKER, plain)
        # Retain both original interpretations, including contiguous CJK text.
        for candidate in (marked, marked.translate(confusables)):
            if _DIRECTIVE.search(_SEPARATORS.sub(" ", _restore_words(candidate))):
                return True
            if _DIRECTIVE.search(_SEPARATORS.sub(" ", candidate.replace(_MARKER, ""))):
                return True
    words = _SEPARATORS.sub(" ", plain)
    if _DIRECTIVE.search(words):
        return True
    translated = words.translate(confusables)
    return translated != words and _DIRECTIVE.search(translated) is not None
