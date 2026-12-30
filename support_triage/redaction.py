"""Mask common identifiers before customer text is stored or sent to a provider.

Patterns cannot find everything. Names, addresses and identifiers written in
words pass through, and some harmless numbers are masked. Use fictional data.
"""

import re

_SEP = r"[\s().\-\u2010-\u2015/]{0,3}"
# Up to three connecting words between a label and its value: "PIN yangu ni 1234".
_LINK = (
    r"(?:\W{0,3}\b(?:no|number|nambari|namba|code|id|is|was|ni|yangu|changu|my|the)\b){0,3}"
    r"\W{0,3}"
)

# Order matters: labelled and specific patterns run before general number patterns.
_RULES = [
    (re.compile(pattern, re.IGNORECASE), replacement)
    for pattern, replacement in [
        (r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "[EMAIL]"),
        (
            r"\b((?:pin|otp|cvv|passcode|nywila|nenosiri|msimbo|(?:namba|nambari)\s+ya\s+siri"
            r"|(?:verification|security|confirmation|sms|login|one[- ]time)\s+code)"
            + _LINK + r")\d{3,8}(?!\w)",
            r"\1[SECRET]",
        ),
        (r"\b(password" + _LINK + r")(?=\S*\d)[^\s\[]{4,}", r"\1[SECRET]"),
        # Kenyan numbers with a country code, then local ones, then other countries.
        (r"(?<!\w)(?:\+|00)?254" + _SEP + r"(?:\(?0\)?" + _SEP + r")?[17](?:" + _SEP
         + r"\d){8}(?!\d)", "[PHONE]"),
        (r"(?<!\w)0[17]\d{2}(?:" + _SEP + r"\d){6}(?!\d)", "[PHONE]"),
        (r"(?<!\w)\+\d(?:" + _SEP + r"\d){7,14}(?!\d)", "[PHONE]"),
        (r"(?<!\w)[17]\d{2}[\s-]\d{3}[\s-]\d{3}(?!\w)", "[PHONE]"),
        (r"(?<!\w)\d(?:[ -]?\d){12,18}(?!\w)", "[CARD]"),
        (
            r"\b((?:ref(?:erence)?|receipt|transaction|txn|kumbukumbu|risiti|muamala)"
            + _LINK + r")(?=[a-z0-9-]*\d)[a-z0-9][a-z0-9-]{4,}(?!\w)",
            r"\1[PAYMENT_REF]",
        ),
        # An M-Pesa code: ten letters and digits, starting with a letter.
        (r"(?<![\w-])(?=[a-z]*\d)[a-z][a-z0-9]{9}(?![\w-])", "[PAYMENT_REF]"),
        (r"\b((?:id|kitambulisho)" + _LINK + r")\d(?:[ .-]?\d){5,8}(?!\w)", r"\1[ID_NUMBER]"),
        (r"(?<![\w.,-])\d{7,8}(?!\w|[.,]\d)", "[ID_NUMBER]"),
        (r"(?<!\w)\d{9,}(?!\w)", "[NUMBER]"),
    ]
]


def redact(text: str) -> str:
    """Return the text with recognized identifiers masked. Safe to apply twice."""
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text
