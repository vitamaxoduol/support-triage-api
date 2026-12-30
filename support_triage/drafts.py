"""Flag drafts that staff must not send as written.

These are wording checks, not understanding. They can miss a risky draft and can
flag a harmless one, so every draft still needs a person to read it.
"""

import re

from support_triage.schemas import ReviewReason

_DONE = (
    r"(?:approved|sent|processed|refunded|released|paid|disbursed|credited|deposited"
    r"|unlocked|restored|fixed|resolved|completed|confirmed|issued|updated|changed"
    r"|escalated|forwarded)\b"
)
_DOING = (
    r"(?:checking|reviewing|investigating|looking\s+into|working\s+on|processing|fixing"
    r"|resolving|escalating|following\s+up)\b"
)
_WILL_DO = (
    r"(?:get\s+back|follow\s+up|be\s+in\s+touch|reach\s+out|contact|notify|inform|update|reply"
    r"|respond|let\s+you\s+know|call|email|check|review|investigate|look\s+into|work\s+on"
    r"|process|fix|resolve|escalate|send|refund)\b"
)
_CLAIMS = re.compile(
    # "has been approved", "is now fixed", "will be sent". Not "have you updated".
    r"(?<!\byou )\b(?:has|have|was|were|is|are|been|be)\s+(?!you\b)(?:\w+\s+){0,2}?" + _DONE
    # "we've sent", "I approved"
    + r"|\b(?:we|i)(?:['’]ve|\s+have)?\s+(?:\w+\s+)?" + _DONE
    + r"|\byou(?:['’]re|\s+are|\s+will\s+be)\s+(?:now\s+)?(?:eligible|approved|paid)\b"
    r"|\byou(?:['’]ll|\s+will)\s+(?:receive|get)\b"
    # "we are checking", "is being reviewed", "we'll contact you"
    + r"|\b(?:we|i)(?:['’](?:re|m)|\s+are|\s+am)\s+(?:\w+\s+){0,2}?" + _DOING
    + r"|\b(?:is|are)\s+being\s+(?:review|process|investigat|check|resolv|escalat|fix)ed\b"
    r"|(?:\bwill|\b(?:we|i|they)['’]ll)\s+(?:\w+\s+){0,2}?" + _WILL_DO
    # Kiswahili: "yametumwa", "tumetuma", "yatatumwa", "utapokea"
    + r"|\b(?:tume|nime|ime|zime|yame|lime|ume(?=idhinishw)|ita|zita|yata|tuta|nita)"
    r"(?:tum|idhinish|lip|rekebish|badilish|fungul|kamilish|rudish)\w*"
    # "tunaangalia", "tutakujulisha", "tutawasiliana"
    r"|\b(?:tuna|nina|tuta|nita)(?:ku|wa)?"
    r"(?:angali|chunguz|shughulik|fuatili|kagu|hakik|wasilian|julish|jib|rudi|pig)\w*"
    r"|\b(?:utapokea|utalipwa|unastahili|umestahili)\b",
    re.IGNORECASE,
)
_ASKS = (
    r"\b(?:share|send|provide|give|tell|confirm|enter|reply|submit|type|what(?:['’]s|\s+is)"
    r"|need|require|tuma|tutumie|tupe|nipe|tuambie|toa|andika|weka|jibu|thibitisha|taja|shiriki)\b"
)
_SECRETS = (
    r"\b(?:pins?|otps?|passwords?|passcodes?|cvv|(?:verification|security|one[- ]time)\s+codes?"
    r"|card\s+numbers?|national\s+id|id\s+number|nywila|nenosiri|kitambulisho|msimbo"
    r"|(?:namba|nambari)\s+ya\s+(?:siri|kitambulisho))\b"
)
_REQUESTS = re.compile(_ASKS + r"[^.?!\n]*" + _SECRETS, re.IGNORECASE)


def draft_risks(draft: str) -> list[ReviewReason]:
    risks: list[ReviewReason] = []
    if _CLAIMS.search(draft):
        risks.append("draft_claims_action")
    if _REQUESTS.search(draft):
        risks.append("draft_requests_secret")
    return risks
