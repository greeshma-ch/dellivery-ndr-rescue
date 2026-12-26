"""Rules-first parsing. Runs before any LLM call; None/'unknown' means fall through."""
import re
from datetime import date, timedelta

def norm(t):
    return re.sub(r"\s+", " ", re.sub(r"[.!?,।]+", " ", t.lower())).strip()

# Whole-message matches only: "stop wasting my time" is NOT an opt-out.
STOP = {"stop", "unsubscribe", "stop bhejna band karo", "message band karo"}
YES = {"yes", "yes correct", "haan", "haan sahi hai", "हाँ", "हाँ सही है", "ஆம்", "ஆம் சரி"}

ABUSE = r"idiot|useless|worst company|go to hell|bekaa?r|pagal|dimaag mat|बेकार|பயனற்ற"
PROMISE = r"discount|refund|free delivery|छूट|தள்ளுபடி"
CANCEL = (r"never ordered|don'?t want|cancel|order hi nahi|nahi chahiye|wapas le|"
          r"ऑर्डर नहीं किया|नहीं चाहिए|रद्द|ஆர்டர் செய்யவில்லை|வேண்டாம்|ரத்து")
PREPAID = r"pay online|online pay|upi|payment link|ऑनलाइन|ஆன்லைனில்"

# Order matters: "day after tomorrow" must be tested before "tomorrow".
DAYS = [(2, r"day after tomorrow|parso|परसों|நாளை மறுநாள்"),
        (1, r"tomorrow|\bkal\b|कल|நாளை"),
        (0, r"today|\baaj\b|आज|இன்று")]
SLOTS = [("morning", r"morning|subah|सुबह|காலை"),
         ("afternoon", r"afternoon|dopahar|दोपहर|மதியம்"),
         ("evening", r"evening|shaam|शाम|மாலை")]

def first(table, text):
    return next((value for value, pattern in table if re.search(pattern, text)), None)

def classify(text):
    n = norm(text)
    if n in STOP or re.search(r"\b(stop|don'?t|do not) (messaging|message|texting)\b", n): return "opt_out"
    if n in YES: return "yes"
    for intent, pattern in [("close_politely", ABUSE), ("no_promise", PROMISE),
                            ("rto", CANCEL), ("prepaid", PREPAID)]:
        if re.search(pattern, n):
            # "don't cancel, come tomorrow" is mixed: never RTO on it
            if intent == "rto" and (first(DAYS, n) is not None or re.search(r"(don'?t|dont|do not) cancel|cancel mat", n)):
                return "unknown"
            return intent
    if re.search(r"(?<!\d)\d{5,6}(?!\d)", n): return "address_update"
    if first(DAYS, n) is not None and first(SLOTS, n): return "reattempt"
    return "unknown"   # -> LLM (if no PII), else redirect / human review

def parse_slot(text):
    n = norm(text)
    return {"day_offset": first(DAYS, n), "slot": first(SLOTS, n)}

def delivery_date(today, offset):
    """today = current date in IST. Returns None for Sunday or beyond 3 days: ask again."""
    d = today + timedelta(days=offset)
    return None if d.weekday() == 6 or not 0 <= offset <= 3 else d

def parse_address(text):
    """Returns whatever it finds; merge across turns and ask only for what is missing."""
    out = {}
    pin = re.search(r"(?<!\d)(\d{5,6})(?!\d)", text)
    if pin:
        out["pincode"] = str(int(pin[1]))          # also converts non-ASCII digits
        out["pincode_valid"] = len(out["pincode"]) == 6   # then call TMS pincode endpoint
    body = re.sub(r"^.*?(?:wrong\. It is |Full address: |गलत है। |galat hai\. |missing tha\. |தவறு\. )", "", text)
    m = (re.match(r"(?P<line1>.+), (?:near |landmark )(?P<landmark>[^,]+)", body) or
         re.match(r"(?P<line1>.+), (?P<landmark>[^,]+?) (?:ke paas|के पास|அருகில்)", body))
    if m: out.update(m.groupdict())
    return out
