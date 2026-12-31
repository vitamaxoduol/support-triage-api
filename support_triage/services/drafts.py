"""Flag drafts that staff must not send as written.

These are wording checks, not understanding. They can miss a risky draft and can
flag a harmless one, so every draft still needs a person to read it.
"""

import re
from typing import Literal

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
# Kiswahili puts the subject, tense and object before the verb: "tu-ta-li-chunguza" is
# "we will look into it". These are verb stems, so each one covers several endings.
_SW_OBJECT = r"-?(?:ku|wa|li|ya|zi|ki|vi|i|u|m)?-?"
_SW_DONE = (
    r"(?:tum|idhinish|lip|rekebish|badilish|fungul|kamilish|rudish|rejesh|sasish|tatu[al]"
    r"|wasilish|hamish|pelek|refund|fix|update|process)"
)
_SW_DOING = (
    r"(?:angali|chunguz|shughulik|fuatili|kagu|hakik|piti|rekebish|tatu[al]|tafiti"
    r"|fanyi\w+\s+kazi|check|review|fix|process)"
)
_SW_REPLY = (
    r"(?:wasilian|julish|fahamish|arif|jib|rudi|pig|contact|(?<=ku)elez"
    r"|(?<=ku)pa\s+(?:taarifa|majibu|jibu))"
)
_CLAIMS = re.compile(
    # "has been approved", "is now fixed", "will be sent". Not "have you updated",
    # "is not resolved" or "should be sent". "Has not been approved" is still a claim.
    r"(?<!\byou )\b(?:has|have|was|were|is|are|been|(?:will|going\s+to)\s+be)\s+(?!you\b)"
    r"(?!(?:\w+\s+)?not\s+(?:been\s+|yet\s+)?(?:changed|updated|resolved|fixed)\b)"
    r"(?:\w+\s+){0,2}?" + _DONE
    # "we've sent", "I approved"
    + r"|\b(?:we|i)(?:['’]ve|\s+have)?\s+(?:\w+\s+)?" + _DONE
    + r"|\byou(?:['’]re|\s+are|\s+will\s+be)\s+(?:now\s+)?(?:eligible|approved|paid)\b"
    r"|\byou(?:['’]ll|\s+will)\s+(?:receive|get)\b"
    # "we are checking", "is being reviewed", "we'll contact you"
    + r"|\b(?:we|i)(?:['’](?:re|m)|\s+are|\s+am)\s+(?:\w+\s+){0,2}?" + _DOING
    # "we have received your report and are looking into it". Not "you wrote and are following up".
    + r"|\b(?:we|i)\b(?:(?!\byou\b)[^.?!\n]){0,200}?\band\s+(?:are|am)\s+(?:\w+\s+)?" + _DOING
    + r"|\b(?:is|are)\s+being\s+(?:review|process|investigat|check|resolv|escalat|fix)ed\b"
    r"|(?:\bwill|\b(?:we|i|they)['’]ll)\s+(?:\w+\s+){0,2}?" + _WILL_DO
    # Kiswahili: "yametumwa", "tumekutumia", "tumeshatuma", "hayajaidhinishwa"
    + r"|\b(?:tu|ni|wa|i|zi|ya|li)me(?:sha)?" + _SW_OBJECT + _SW_DONE
    + r"|\bumeidhinishw|\b(?:tu|ni)(?:me|ta)" + _SW_OBJECT + r"fungua"
    r"|\bha(?:tu|i|zi|ya)ja(?:tum|idhinish|lip|rudish)"
    # "timu yetu itaangalia", "tutalichunguza", "litashughulikiwa", "yatatumwa"
    + r"|\b(?:tu|ni|wa|i|zi|ya|li)ta" + _SW_OBJECT
    + r"(?:" + _SW_DONE + r"|" + _SW_DOING + r"|" + _SW_REPLY + r")"
    # "tunaangalia", "ombi lako linashughulikiwa", "tunakujulisha"
    + r"|\b(?:tu|ni|wa|i|zi|ya|li)na" + _SW_OBJECT + _SW_DOING
    + r"|\b(?:tu|ni)na" + _SW_OBJECT + _SW_REPLY
    # "huku tukitafiti" (while we look into), "tunaendelea kuchunguza"
    + r"|\b(?:huku|wakati)\s+tuki" + _SW_OBJECT + _SW_DOING
    + r"|\btu(?:na|ta|ki)endelea\s+ku" + _SW_OBJECT + _SW_DOING
    # "utajibiwa", "utarudishiwa", "utapata". Not "utaangalia", which is the customer acting.
    + r"|\buta(?:" + _SW_DONE + r"|" + _SW_DOING + r"|" + _SW_REPLY + r")\w*w[ae]\b"
    r"|\b(?:utapokea|unastahili|umestahili)\b|(?<!ambiwa )\butapata\b"
    r"|\b(?:zita|yata)(?:fik|ingi)",
    re.IGNORECASE,
)
# What the customer reported or asked, which a draft may repeat: "an SMS saying the money
# was sent". It ends at a comma, or where the draft turns to "we", "tuta-" or "your".
_REPEATED = re.compile(
    r"\bsorry\s+to\s+hear\b(?:(?!\b(?:we|i|our)\b)[^,.?!;\n])*"
    r"|\b(?:saying|whether|if|when|inayosema|unaosema|ujumbe\s+wa)\b"
    r"(?:(?!\b(?:(?:we|i|our|your?)\b|tu(?:ta|na|me)|timu\s+yetu))[^,.?!;\n])*",
    re.IGNORECASE,
)
_ASKS = (
    r"\b(?:share|send|provide|give|tell|confirm|enter|reply|submit|type|what(?:['’]s|\s+is)"
    r"|need|require|tuma|kwa\s+kutuma|tutumie|tupe|nipe|tuambie|toa|andika|weka|jibu"
    r"|thibitisha|taja|shiriki|tu(?:ta|na)hitaji|tunaomba(?!\s+radhi))\b"
    r"(?!\s+you\b)"  # Not "send you".
)
_SECRETS = (
    r"\b(?:pins?|otps?|passwords?|passcodes?|cvv|(?:verification|security|one[- ]time)\s+codes?"
    r"|card\s+numbers?|national\s+id|id\s+number|number\s+or\s+id|nywila|nenosiri"
    r"|kitambulisho|msimbo(?!\s+wa\s+muamala)"
    r"|(?:namba|nambari)\s+(?:yako\s+)?ya\s+siri|neno\s+(?:lako\s+)?la\s+siri)\b"
)
_REQUESTS = re.compile(_ASKS + r"[^.?!\n]*" + _SECRETS, re.IGNORECASE)
_WARNING = re.compile(r"\b(?:do\s+not|don['’]t|never)\s+(?:ever\s+)?" + _ASKS, re.IGNORECASE)
# Context for a request, not the thing requested: "about the error when entering your PIN".
_CONTEXT = re.compile(
    r"\b(?:about|when|while|whether|so\s+(?:that\s+)?(?:we|our)|ili|kisha|jinsi|kama)\b"
    r"(?:(?!" + _ASKS + r")[^,.?!;\n])*",
    re.IGNORECASE,
)
# A mask from redaction.py, such as [PHONE], or a blank such as [Name]. The customer would
# see it as written.
_PLACEHOLDER = re.compile(r"\[[a-z][^\]\n]{0,60}\]", re.IGNORECASE)

# Common words that belong to one language only. "Ni-" verbs are "I ...", as in "nimepata".
_ENGLISH = re.compile(
    r"\b(?:the|is|are|was|i|my|you|your|it|this|that|and|or|of|for|not|have|has|do|does|can"
    r"|how|what|when|if|with|from|should)\b", re.IGNORECASE)
_KISWAHILI = re.compile(
    r"\b(?:na|ya|wa|za|kwa|kwenye|ni|je|yangu|yako|yenu|wangu|wako|wenu|zangu|zako|langu|lako"
    r"|hii|hiyo|bado|lakini|sasa|ili|ikiwa|kama|baada|kabla|(?<!-)pesa|simu|malipo|unapaswa"
    r"|ni(?:na|li|me|ta|ki)\w{2,})\b", re.IGNORECASE)


def message_language(message: str) -> Literal["en", "sw"] | None:
    """Return None for a message with common words from both languages, or from neither."""
    english, kiswahili = bool(_ENGLISH.search(message)), bool(_KISWAHILI.search(message))
    if english == kiswahili:
        return None
    return "en" if english else "sw"


def wrong_language(message: str, draft: str) -> bool:
    """True when an English message has a Kiswahili draft, or the reverse."""
    language = message_language(message)
    english, kiswahili = len(_ENGLISH.findall(draft)), len(_KISWAHILI.findall(draft))
    return (language == "en" and kiswahili > english) or (language == "sw" and english > kiswahili)


def draft_risks(draft: str) -> list[ReviewReason]:
    risks: list[ReviewReason] = []
    if _CLAIMS.search(_REPEATED.sub(" ", draft)):
        risks.append("draft_claims_action")
    # A warning becomes a sentence break, so a real request beside it is still found.
    if _REQUESTS.search(_CONTEXT.sub(" ", _WARNING.sub(".", draft))):
        risks.append("draft_requests_secret")
    if _PLACEHOLDER.search(draft):
        risks.append("draft_has_placeholder")
    return risks
