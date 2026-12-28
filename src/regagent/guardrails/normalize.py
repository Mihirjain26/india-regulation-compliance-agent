"""Unicode and homoglyph normalization with exact raw-offset tracking for PII inspection.

Converts adversarial copy-paste obfuscations (zero-width joiners, soft hyphens,
fullwidth ASCII, Devanagari/Indic decimal digits, exotic dashes/spaces, and
Cyrillic/Greek homoglyphs) into a canonical ASCII-normalized analysis string while
maintaining exact character-to-raw index spans so redacted text never loses context.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass

_INVISIBLE_CHARS = frozenset({"\u00ad", "\u034f", "\u180e", "\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\u2060", "\ufeff"})
_UNICODE_SPACES = frozenset(
    {
        "\u00a0",
        "\u1680",
        "\u2000",
        "\u2001",
        "\u2002",
        "\u2003",
        "\u2004",
        "\u2005",
        "\u2006",
        "\u2007",
        "\u2008",
        "\u2009",
        "\u200a",
        "\u2028",
        "\u2029",
        "\u202f",
        "\u205f",
        "\u3000",
    }
)
_UNICODE_DASHES = frozenset(
    {
        "\u2010",
        "\u2011",
        "\u2012",
        "\u2013",
        "\u2014",
        "\u2015",
        "\u2212",
        "\ufe58",
        "\ufe63",
        "\uff0d",
    }
)

# Cyrillic and Greek lookalike characters commonly swapped into alphanumeric KYC IDs.
_HOMOGLYPH_MAP: dict[str, str] = {
    "\u0410": "A",  # Cyrillic А
    "\u0412": "B",  # Cyrillic В
    "\u0421": "C",  # Cyrillic С
    "\u0415": "E",  # Cyrillic Е
    "\u0405": "S",  # Cyrillic Ѕ
    "\u0406": "I",  # Cyrillic І
    "\u0408": "J",  # Cyrillic Ј
    "\u041a": "K",  # Cyrillic К
    "\u041c": "M",  # Cyrillic М
    "\u041d": "H",  # Cyrillic Н
    "\u041e": "O",  # Cyrillic О
    "\u0420": "P",  # Cyrillic Р
    "\u0422": "T",  # Cyrillic Т
    "\u0423": "Y",  # Cyrillic У
    "\u0425": "X",  # Cyrillic Х
    "\u0430": "a",  # Cyrillic а
    "\u0441": "c",  # Cyrillic с
    "\u0435": "e",  # Cyrillic е
    "\u0455": "s",  # Cyrillic ѕ
    "\u0456": "i",  # Cyrillic і
    "\u0458": "j",  # Cyrillic ј
    "\u043a": "k",  # Cyrillic к
    "\u043c": "m",  # Cyrillic м
    "\u043d": "h",  # Cyrillic н
    "\u043e": "o",  # Cyrillic о
    "\u0440": "p",  # Cyrillic р
    "\u0442": "t",  # Cyrillic т
    "\u0443": "y",  # Cyrillic у
    "\u0445": "x",  # Cyrillic х
    "\u0391": "A",  # Greek Α
    "\u0392": "B",  # Greek Β
    "\u0395": "E",  # Greek Ε
    "\u0396": "Z",  # Greek Ζ
    "\u0397": "H",  # Greek Η
    "\u0399": "I",  # Greek Ι
    "\u039a": "K",  # Greek Κ
    "\u039c": "M",  # Greek Μ
    "\u039d": "N",  # Greek Ν
    "\u039f": "O",  # Greek Ο
    "\u03a1": "P",  # Greek Ρ
    "\u03a4": "T",  # Greek Τ
    "\u03a7": "X",  # Greek Χ
    "\u03b1": "a",  # Greek α
    "\u03b5": "e",  # Greek ε
    "\u03b9": "i",  # Greek ι
    "\u03bf": "o",  # Greek ο
    "\u03c1": "p",  # Greek ρ
    "\u03c7": "x",  # Greek χ
}


@dataclass(frozen=True)
class NormalizedText:
    """Normalized string alongside exact per-character spans into `raw_text`."""

    raw_text: str
    normalized: str
    char_spans: tuple[tuple[int, int], ...]
    had_obfuscation: bool

    def map_span(self, norm_start: int, norm_end: int) -> tuple[int, int]:
        """Map `[norm_start, norm_end)` in `normalized` back to `[raw_start, raw_end)`."""
        if not self.char_spans or norm_end <= norm_start:
            return (0, 0)
        last = len(self.char_spans) - 1
        s_idx = max(0, min(norm_start, last))
        e_idx = max(s_idx, min(norm_end - 1, last))
        raw_start = self.char_spans[s_idx][0]
        raw_end = self.char_spans[e_idx][1]
        while raw_start > 0 and _is_invisible(self.raw_text[raw_start - 1]):
            raw_start -= 1
        while raw_end < len(self.raw_text) and _is_invisible(self.raw_text[raw_end]):
            raw_end += 1
        return (raw_start, raw_end)


def _is_invisible(ch: str) -> bool:
    code = ord(ch)
    if ch in _INVISIBLE_CHARS or 0xFE00 <= code <= 0xFE0F:
        return True
    cat = unicodedata.category(ch)
    if cat == "Cf":
        return True
    # Strip combining diacritics in Latin/ASCII obfuscation (leave Devanagari spacing/vowel marks safe).
    if cat == "Mn" and 0x0300 <= code <= 0x036F:
        return True
    return cat == "Cc" and ch not in ("\n", "\r", "\t")


def _normalize_char(ch: str) -> tuple[str, bool]:
    """Return `(replacement_str, was_obfuscated)` for one raw character."""
    if _is_invisible(ch):
        return ("", True)
    if ch in _UNICODE_SPACES:
        return (" ", True)
    if ch in _UNICODE_DASHES:
        return ("-", True)
    if ch in _HOMOGLYPH_MAP:
        return (_HOMOGLYPH_MAP[ch], True)

    if unicodedata.category(ch) == "Nd" and not ("0" <= ch <= "9"):
        return (str(unicodedata.digit(ch)), True)

    compat = unicodedata.normalize("NFKC", ch)
    if compat != ch:
        # Handle multi-char compatibility expansions that contain lookalikes or exotic spaces.
        mapped = "".join(_HOMOGLYPH_MAP.get(c, c) for c in compat)
        return (mapped, True)
    return (ch, False)


def normalize_for_pii(text: str) -> NormalizedText:
    """Normalize invisible characters, fullwidth text, Indic digits, and homoglyphs.

    Non-PII Unicode prose (e.g. Hindi text) passes through untouched while every
    emitted character tracks its `(raw_start, raw_end)` interval in `text`.
    """
    if not text:
        return NormalizedText(raw_text="", normalized="", char_spans=(), had_obfuscation=False)

    out_chars: list[str] = []
    spans: list[tuple[int, int]] = []
    obfuscated = False

    for raw_idx, ch in enumerate(text):
        rep, changed = _normalize_char(ch)
        if changed:
            obfuscated = True
        for out_c in rep:
            out_chars.append(out_c)
            spans.append((raw_idx, raw_idx + 1))

    return NormalizedText(
        raw_text=text,
        normalized="".join(out_chars),
        char_spans=tuple(spans),
        had_obfuscation=obfuscated,
    )
