"""The one rule of a storable text, and the name of a refused character.

The rule is an invariant of every text of the project -- of the records of a
trip and of the texts of components -- not of the contract schemas, so it
lives here in the lowest layer, which every app may import. The validators of
a layer say it of an answer before a call is paid for, and the services say
it again, with the same words, when they write what the answer asked for."""

import unicodedata

# The bidirectional controls: they can make text read other than it is, so
# they are refused where every other format character is kept as typed.
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def unstorable(text: object) -> str | None:
    """The first character of ``text`` that the records of a trip and the
    texts of components cannot keep as it was typed, or None when every
    character can: a lone surrogate, a control character other than the line
    breaks a record keeps (newline, tabulator, return), or one of the
    bidirectional controls, which can make text read other than it is. Every
    other format character is kept as typed -- the zero-width joiner of a
    family emoji, the zero-width non-joiner, the zero-width space, the soft
    hyphen, the marks U+200E and U+200F. The validators of a layer say it of
    an answer, and the services say it again, with the same words, when they
    write what the answer asked for."""
    if not isinstance(text, str):
        return None
    for char in text:
        category = unicodedata.category(char)
        if category == "Cs" or char in _BIDI_CONTROLS:
            return char
        if category == "Cc" and char not in "\n\t\r":
            return char
    return None


def named(character: str) -> str:
    """The code point of a refused character, as a refusal of it names it."""
    return f"U+{ord(character):04X}"
