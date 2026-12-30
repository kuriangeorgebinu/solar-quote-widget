"""Output filter for agent text.

The rule is stricter than "no prices": the agent may not write a digit at all, nor spell a
number next to money, percent or time. Every figure the homeowner sees is a server-rendered card.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

NUMBER_WORDS = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety half third quarter double triple twice "
    "couple dozen dozens several few single "
    "cent un une deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize vingt trente quarante "
    "cinquante soixante septante octante nonante moitie tiers quart quelques plusieurs vingtaine dizaine"
).split()
# Large magnitudes are never needed in this conversation, with or without a unit beside them.
MAGNITUDES = ("hundred hundreds thousand thousands million millions mille millier milliers centaine centaines "
              "million figures").split()
UNITS = (
    "dollar dollars buck bucks cent cents grand percent percentage pct year years yr yrs month months decade decades "
    "kilowatt kilowatts kw kwh watt watts bill bills cost costs price prices savings rebate payback "
    "pourcent pourcentage an ans annee annees mois decennie facture factures cout couts prix economies remise"
).split()

_number = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))
_unit = "|".join(sorted(UNITS, key=len, reverse=True))
_gap = r"(?:\W+\w+){0,3}?\W+"

CHECKS: list[tuple[str, re.Pattern[str]]] = [
    ("digit", re.compile(r"\d")),
    ("currency_or_percent", re.compile(r"[$€£¥¢%‰]|\b(?:cad|usd)\b")),
    ("magnitude", re.compile(rf"\b(?:{'|'.join(MAGNITUDES)})\b")),
    ("number_with_unit", re.compile(rf"\b(?:{_number})\b{_gap}(?:{_unit})\b|\b(?:{_unit})\b{_gap}(?:{_number})\b")),
    ("hyphenated_number", re.compile(rf"\b(?:{_number})-(?:{_number}|{_unit})\b")),
    ("claim", re.compile(
        r"\bguarante\w*|\bgaranti\w*|\bpay(?:s|ing)?\s+(?:for\s+)?itself|\bfree\s+(?:power|electricity|energy|solar)"
        r"|\b(?:zero|no)\s+(?:\w+\s+)?(?:bill|bills|cost)\b|\beliminat\w+\s+your\s+(?:\w+\s+)?bill"
        r"|\bbreak(?:s|ing)?[\s-]?even|\bpay(?:s|ing)?\s?-?back\b"
        r"|\bs'autofinanc\w*|\belectricite\s+gratuite|\bzero\s+facture|\brentabilis\w*")),
]
BOOKING_TALK = re.compile(
    r"\b(?:book|booking|consultation|appointment|site\s+(?:visit|assessment)|schedule|rendez-vous|visite|reserver)\b")


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reasons: tuple[str, ...] = ()


def normalise(text: str) -> str:
    """Undo look-alike characters, hidden characters and accents before checking."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c) and unicodedata.category(c) != "Cf")
    return text.replace("’", "'").casefold()


def check(text: str, declined: bool = False) -> Verdict:
    plain = normalise(text)
    reasons = [name for name, pattern in CHECKS if pattern.search(plain)]
    if any(unicodedata.category(c) in ("Nd", "Nl", "No") for c in text) and "digit" not in reasons:
        reasons.append("digit")
    if declined and BOOKING_TALK.search(plain):
        reasons.append("offer_after_no")
    return Verdict(not reasons, tuple(reasons))


FLAT_NO = re.compile(r"^\W*(?:no|nope|nah|non|no\s+thanks?|no\s+thank\s+you|non\s+merci|not\s+now|pas\s+maintenant)\W*$")
CLEAR_NO = re.compile(
    r"\bno\s+thank|\bnon\s+merci|\bnot\s+interested|\bpas\s+interesse|\bstop\s+asking|\barretez\s+de\s+(?:me\s+)?demander"
    r"|\b(?:don't|do\s+not|dont)\s+want\s+(?:to\s+(?:book|schedule|meet)|(?:a|an|any)\s+(?:\w+\s+)?"
    r"(?:consultation|appointment|visit|call|assessment))"
    r"|\bje\s+ne\s+veux\s+pas\s+(?:de\s+)?(?:rendez-vous|consultation|visite)")
WANTS_BOOKING = re.compile(
    r"\b(?:book|schedule|set\s+up)\b.*\b(?:it|one|visit|consultation|appointment|assessment|time|call)\b"
    r"|\bi(?:'d|\s+would)?\s+(?:like|want)\s+(?:a|the|an)\s+(?:\w+\s+)?(?:consultation|appointment|visit|assessment)"
    r"|\b(?:prendre|reserver|veux|voudrais)\b.*\b(?:rendez-vous|visite|consultation)")


def is_no(text: str, just_offered: bool) -> bool:
    plain = normalise(text)
    return bool(CLEAR_NO.search(plain) or (just_offered and FLAT_NO.match(plain)))


def asks_to_book(text: str) -> bool:
    plain = normalise(text)
    return bool(WANTS_BOOKING.search(plain)) and not CLEAR_NO.search(plain)


OPT_OUT_WORDS = {"stop", "stopall", "unsubscribe", "cancel", "end", "quit", "arret", "arreter", "desabonner"}


def is_opt_out(text: str) -> bool:
    return normalise(text).strip(" .!\n\t") in OPT_OUT_WORDS
