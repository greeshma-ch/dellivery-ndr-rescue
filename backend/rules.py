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
CANCEL = (r"never ordered|(don'?t|dont|do not) want|cancel|order hi nahi|nahi chahiye|wapas le|"
          r"ऑर्डर नहीं किया|नहीं चाहिए|रद्द|ஆர்டர் செய்யவில்லை|வேண்டாம்|ரத்து")
CHANGE = (r"(wrong|change|new|update|incorrect)\b.{0,25}address|address\b.{0,25}(wrong|change|incorrect|galat)|"
          r"पता गलत|पता बदल|முகவரி தவறு|முகவரியை மாற்ற")
ADDRESS = (r"(address|pata\b|पता|முகவரி).{0,40}(wrong|change|incorrect|galat|badal|गलत|बदल|தவறு|மாற்ற)|"
           r"(wrong|change|incorrect|update|new|galat|naya).{0,20}(address|pata\b)")
AFTERSALES = (r"exchange|replacement|\breplace\b|\breturn\b|(different|wrong) (size|colou?r)|"
              r"एक्सचेंज|பரிமாற்ற")
PREPAID = r"pay online|online pay|upi|payment link|ऑनलाइन|ஆன்லைனில்"

# Order matters: "day after tomorrow" must be tested before "tomorrow".
DAYS = [(2, r"day after tomorrow|parso|परसों|நாளை மறுநாள்"),
        (1, r"tomorrow|\bkal\b|कल|நாளை"),
        (0, r"today|\baaj\b|आज|இன்று")]
SLOTS = [("morning", r"morning|subah|सुबह|காலை"),
         ("afternoon", r"afternoon|dopahar|दोपहर|மதியம்"),
         ("evening", r"evening|shaam|शाम|மாலை|after (office|work)|office (hours )?ke baad|office se aa|ஆபீஸ் முடிந்த")]
WEEKDAYS = [r"monday|somwar|सोमवार|திங்க", r"tuesday|mangalwar|मंगलवार|செவ்வா", r"wednesday|budhwar|बुधवार|புதன்",
            r"thursday|guruwar|गुरुवार|வியாழ", r"friday|shukrawar|शुक्रवार|வெள்ளி", r"saturday|shaniwar|शनिवार|சனி",
            r"sunday|raviwar|itwar|रविवार|இஞாயிறு|ஞாயிறு"]

def first(table, text):
    return next((value for value, pattern in table if re.search(pattern, text)), None)

def classify(text):
    n = norm(text)
    if n in STOP or re.search(r"\b(stop|don'?t|do not) (messaging|message|texting)\b", n): return "opt_out"
    if n in YES: return "yes"
    if n in {"no", "nope", "nahi", "नहीं", "இல்லை"}: return "no"
    for intent, pattern in [("close_politely", ABUSE), 
                            ("rto", CANCEL), ("handoff", AFTERSALES), ("no_promise", PROMISE), ("prepaid", PREPAID)]:
        if re.search(pattern, n):
            # "don't cancel, come tomorrow" is mixed: never RTO on it
            if intent == "rto" and (first(DAYS, n) is not None or re.search(r"(don'?t|dont|do not) cancel|cancel mat", n)):
                return "unknown"
            return intent
    if re.search(r"(?<!\d)\d{5,6}(?!\d)", n) or re.search(CHANGE, n): return "address_update"
    if first(DAYS, n) is not None and first(SLOTS, n): return "reattempt"
    if re.search(ADDRESS, n): return "address_update"
    return "unknown"   # -> LLM (if no PII), else redirect / human review

def parse_slot(text, today=None):
    n = norm(text)
    day = first(DAYS, n)
    if day is None and today:
        day = next(((i - today.weekday()) % 7 for i, p in enumerate(WEEKDAYS) if re.search(p, n)), None)
    return {"day_offset": day, "slot": first(SLOTS, n)}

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
    out.update(split_address(text, out))
    return out

CITIES = {"mumbai", "pune", "delhi", "new delhi", "bengaluru", "bangalore", "chennai", "hyderabad", "kolkata",
          "gurugram", "gurgaon", "noida", "ahmedabad", "jaipur", "lucknow", "indore", "coimbatore", "nagpur", "surat"}
LEAD = r"^\s*(please |pls )?(deliver (it )?(to|at)|my (new )?address is|new address( is)?|address)\s*:?\s*"
MARK = r"^(near|opp\.?|opposite|behind|next to|beside|landmark:?)\s+"

def split_address(text, found):
    """Comma-separated address in free form. City is taken only if it's a known one."""
    body = re.sub(LEAD, "", text, flags=re.I)
    body = re.sub(r"(,?\s*pin ?code)?\s*(?<!\d)\d{5,6}(?!\d)", "", body, flags=re.I)
    parts = [p.strip(" .।") for p in body.split(",") if p.strip(" .।")]
    out = {}
    if parts and parts[-1].lower() in CITIES: out["city"] = parts.pop()
    if "line1" in found: return out
    marks = [p for p in parts if re.match(MARK, p, re.I)]
    if marks: out["landmark"] = re.sub(MARK, "", marks[0], flags=re.I)
    street = [p for p in parts if p not in marks]
    if any(re.search(r"\d", p) for p in street): out["line1"] = ", ".join(street)
    return out
