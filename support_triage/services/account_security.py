"""Notice reports that someone else may have a customer's account or PIN.

These are wording checks, not understanding. They only ever add a staff review, so a false
alarm costs a little staff time. They can still miss a report.
"""

import re
from collections.abc import Iterable

_ACCOUNT = r"\b(?:accounts?|akaunti|akaunt|profile|wasifu)\b"
_SECRET = (
    r"\b(?:pins?|passwords?|passcodes?|otps?|(?:verification|reset|security)\s+codes?|nywila"
    r"|nenosiri|neno\s+(?:la\s+)?siri|msimbo)\b"
)
# Another person, but not one who "helped me sign in".
_OTHERS = (
    r"\b(?:(?:some|another|other|unknown|unauthori[sz]ed)\s*(?:one|body|person|people|user|party"
    r"|individual)(?:\s+else)?|strangers?|hackers?|thie(?:f|ves)|scammers?"
    r"|mtu|watu|mwizi|wezi|tapeli|matapeli)\b(?!\s+(?:has\s+)?help)"
)
_USES = (
    r"(?:\bus(?:e|es|ed|ing)\b|\baccess(?:es|ed|ing)?\b|\bopen(?:s|ed|ing)?\b"
    r"|\b(?:sign|log)(?:s|ged|ned|ging|ning|ing|ed)?[\s-]?in(?:to)?\b|\btak(?:en|ing)\s+over\b"
    # "anatumia", "aliingia", "amefungua", "analogin"
    r"|\b(?:a|wa)(?:na|li|me)(?:ki|i)?-?(?:tumi|ingi|fungu|login|log\s*in|sign|access|use)\w*)"
)
_CHANGED = r"(?:\bchanged\b|\w*(?:badilish|change)w?\w*)"
_NOT_ME = (
    r"(?:\bnot\s+(?:by\s+)?(?:me|them|the\s+customer)\b|\b(?:did\s+not|didn['’]t|never)\b"
    r"|\bnot\s+the\s+one\b|\bsi(?:yo)?\s+mimi\b|\bsiku(?:i|ya|ki|li)?(?:badilish|change)\w*)"
)
_SAME = r"[^.?!\n]{0,80}?"  # Within one sentence.
_REPORT = re.compile(
    r"\b(?:\w+(?:me|li))?hack(?!athon)\w*|\bhijack\w*|\bcompromised\b|\w*dukuliwa\b"
    r"|\w*(?:me|li)dukua\b"
    r"|\bunauthori[sz]ed\s+(?:access|use|log-?in|sign-?in|person|user|change)"
    # Someone else is using the account.
    + "|" + _OTHERS + _SAME + _USES + _SAME + _ACCOUNT
    + "|" + _ACCOUNT + _SAME + _OTHERS + _SAME + _USES
    + "|" + _ACCOUNT + _SAME + r"\b(?:used|accessed|opened)\s+by\s+" + _OTHERS
    # Anyone using it "without my permission".
    + "|" + _USES + _SAME + r"(?:\bwithout\s+(?:\w+\s+){0,2}?(?:permission|consent|knowledge)\b"
    r"|\bbila\s+(?:ruhusa|idhini|kujua)\b)"
    # Something was changed, but not by the customer.
    + "|(?:" + _SECRET + "|" + _ACCOUNT + ")" + _SAME + _CHANGED + _SAME + _NOT_ME
    # Someone else knows or stole the PIN. Not "I do not know my PIN".
    + "|" + _OTHERS + _SAME + r"(?:\b(?:knows?|has|got|saw|stole)\b"
    r"|\b(?:a|wa)(?:na|li|me)(?:ki|i)?(?:ju|ib|on|pat)[ai]\b)" + _SAME + _SECRET
    + r"|\bstolen?\b" + _SAME + _SECRET + "|" + _SECRET + _SAME + r"\bstolen\b"
    # The customer gave someone a PIN. Not "I was told to change my PIN".
    + r"|\b(?:i|we|he|she|they|customer)\s+(?:(?:have|has|had|already|accidentally)\s+)*"
    r"(?:shared|gave|given|told|disclosed|revealed)\b" + _SAME + _SECRET
    + r"|\b(?:sharing|giving|disclosing|revealing)\b" + _SAME + _SECRET
    + r"|\bni(?:li|me)(?:mw?|wa)(?:pa|pea|ambia|tumia|tajia|onyesha)\b" + _SAME + _SECRET,
    re.IGNORECASE,
)


def reports_account_misuse(texts: Iterable[str]) -> bool:
    return any(_REPORT.search(text) for text in texts)
