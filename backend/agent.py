"""State machine: one customer message in, one reply out. Writes happen only after a YES."""
import re
from datetime import timedelta
from rules import classify, parse_slot, parse_address, delivery_date, norm

L = ["en", "hinglish", "hi", "ta"]
T = {k: dict(zip(L, v)) for k, v in {
 "open": ["Hi, delivery of your {brand} order {awb} failed. Tell me a day and time for re-delivery, or what went wrong.",
  "Hi, aapka {brand} order {awb} deliver nahi ho paya. Re-delivery ka din aur time batayein, ya problem batayein.",
  "नमस्ते, आपका {brand} ऑर्डर {awb} डिलीवर नहीं हो पाया। दोबारा डिलीवरी का दिन और समय बताएँ, या समस्या बताएँ।",
  "வணக்கம், உங்கள் {brand} ஆர்டர் {awb} டெலிவரி ஆகவில்லை. மீண்டும் டெலிவரிக்கு நாள், நேரம் அல்லது பிரச்சனையைச் சொல்லுங்கள்."],
 "remind": ["Reminder: your order {awb} is still waiting. Which day and time suit you?",
  "Reminder: aapka order {awb} abhi pending hai. Kaunsa din aur time theek hai?",
  "याद दिलाना: आपका ऑर्डर {awb} अभी बाकी है। कौन सा दिन और समय ठीक है?",
  "நினைவூட்டல்: உங்கள் ஆர்டர் {awb} நிலுவையில் உள்ளது. எந்த நாள், நேரம் வசதி?"],
 "reattempt": ["Re-deliver on {date}, {slot}? Reply YES.", "{date}, {slot} ko re-delivery karein? YES likhein.",
  "{date}, {slot} को दोबारा डिलीवरी करें? हाँ लिखें।", "{date}, {slot} மீண்டும் டெலிவரி செய்யலாமா? ஆம் என்று பதிலளிக்கவும்."],
 "address": ["New address: {addr}. Correct? Reply YES.", "Naya address: {addr}. Sahi hai? YES likhein.",
  "नया पता: {addr}. सही है? हाँ लिखें।", "புதிய முகவரி: {addr}. சரியா? ஆம் என்று பதிலளிக்கவும்."],
 "need": ["Please send your {missing}.", "Kripya apna {missing} bhejein.", "कृपया भेजें: {missing}", "தயவுசெய்து அனுப்பவும்: {missing}"],
 "unserved": ["We can't deliver to pincode {pin}. Please send another pincode.", "Pincode {pin} par delivery nahi hoti. Doosra pincode bhejein.",
  "पिनकोड {pin} पर डिलीवरी नहीं होती। दूसरा पिनकोड भेजें।", "{pin} பின்கோடுக்கு டெலிவரி இல்லை. வேறு பின்கோடு அனுப்பவும்."],
 "prepaid": ["Switch to online payment? We'll send a payment link. Reply YES.", "Online payment kar dein? Payment link aayega. YES likhein.",
  "ऑनलाइन भुगतान करें? पेमेंट लिंक आएगा। हाँ लिखें।", "ஆன்லைனில் செலுத்த மாற்றலாமா? லிங்க் வரும். ஆம் என்று பதிலளிக்கவும்."],
 "rto": ["Cancel the order and return it? Reply YES, or tell me a day to re-deliver.", "Order cancel karke wapas bhej dein? YES likhein, ya re-delivery ka din batayein.",
  "ऑर्डर रद्द करके वापस भेजें? हाँ लिखें, या डिलीवरी का दिन बताएँ।", "ஆர்டரை ரத்து செய்து திருப்பி அனுப்பலாமா? ஆம் என்று பதிலளிக்கவும், அல்லது நாள் சொல்லுங்கள்."],
 "done": ["Done, your request is confirmed.", "Ho gaya, aapki request confirm hai.", "हो गया, आपका अनुरोध पक्का है।", "முடிந்தது, உங்கள் கோரிக்கை உறுதி செய்யப்பட்டது."],
 "checking": ["We've received your request; our delivery team will confirm it.", "Request mil gayi hai; delivery team confirm karegi.",
  "अनुरोध मिल गया है; डिलीवरी टीम पुष्टि करेगी।", "உங்கள் கோரிக்கை கிடைத்தது; டெலிவரி குழு உறுதி செய்யும்."],
 "stop": ["You won't get more messages.", "Ab aapko message nahi aayenge.", "अब आपको संदेश नहीं भेजे जाएँगे।", "இனி செய்திகள் வராது."],
 "stop_hint": ["To stop these messages, reply STOP.", "Message band karne ke liye STOP likhein.",
  "संदेश बंद करने के लिए STOP लिखें।", "செய்திகளை நிறுத்த STOP என்று அனுப்பவும்."],
 "no_ok": ["Okay, nothing changed. Which day and time suit you?", "Theek hai, kuch nahi badla. Kaunsa din aur time theek hai?",
  "ठीक है, कुछ नहीं बदला। कौन सा दिन और समय ठीक है?", "சரி, எதுவும் மாற்றவில்லை. எந்த நாள், நேரம் வசதி?"],
 "handoff": ["I can't arrange exchanges or returns here. I've asked our team to help you.",
  "Exchange ya return main yahan nahi kar sakta. Maine team se madad maangi hai.",
  "एक्सचेंज या रिटर्न मैं यहाँ नहीं कर सकता। मैंने टीम से मदद माँगी है।",
  "பரிமாற்றம், அல்லது திருப்பி அனுப்புதல் இங்கு செய்ய இயலாது. எங்கள் குழுவிடம் உதவி கேட்டுள்ளேன்."],
 "refund": ["I can't promise a refund. I've asked our team to check. I can still arrange re-delivery.",
  "Refund ka vaada nahi kar sakta. Team ko check karne ko kaha hai. Re-delivery abhi bhi ho sakti hai.",
  "रिफ़ंड का वादा नहीं कर सकता। टीम से जाँचने को कहा है। दोबारा डिलीवरी अभी भी हो सकती है।",
  "பணத்தைத் திருப்புவதாக உறுதியளிக்க இயலாது. எங்கள் குழுவிடம் சரிபார்க்கக் கேட்டுள்ளேன். மீண்டும் டெலிவரி ஏற்பாடு செய்யலாம்."],
 "cancelled": ["Your order is cancelled and will be returned. Thank you for letting us know, and have a good day.",
  "Aapka order cancel ho gaya hai aur wapas bheja jayega. Batane ke liye dhanyavaad.",
  "आपका ऑर्डर रद्द हो गया है और वापस भेजा जाएगा। बताने के लिए धन्यवाद।",
  "உங்கள் ஆர்டர் ரத்து செய்யப்பட்டு திருப்பி அனுப்பப்படும். தெரிவித்ததற்கு நன்றி."],
 "not_allowed": ["I can't make that change for this order. I've asked our team to help you.",
  "Is order mein yeh badlav main nahi kar sakta. Maine team se madad maangi hai.",
  "इस ऑर्डर में मैं यह बदलाव नहीं कर सकता। मैंने टीम से मदद माँगी है।",
  "இந்த ஆர்டரில் இந்த மாற்றத்தைச் செய்ய இயலாது. எங்கள் குழுவிடம் உதவி கேட்டுள்ளேன்."],
 "close": ["Sorry for the trouble. Closing this chat.", "Pareshani ke liye sorry. Chat band kar rahe hain.",
  "असुविधा के लिए खेद है। चैट बंद कर रहे हैं।", "சிரமத்திற்கு வருந்துகிறோம். உரையாடலை முடிக்கிறோம்."],
 "no_promise": ["Sorry, I can't offer discounts or refunds. I can help with re-delivery.", "Sorry, discount ya refund nahi de sakta. Re-delivery mein madad kar sakta hoon.",
  "माफ़ कीजिए, छूट या रिफ़ंड नहीं दे सकता। डिलीवरी में मदद कर सकता हूँ।", "மன்னிக்கவும், தள்ளுபடி அல்லது பணத்தைத் திருப்பித் தர இயலாது. டெலிவரிக்கு உதவலாம்."],
 "redirect": ["I can only help with this delivery. Which day and time suit you?", "Main sirf is delivery mein madad kar sakta hoon. Kaunsa din aur time theek hai?",
  "मैं सिर्फ़ इस डिलीवरी में मदद कर सकता हूँ। कौन सा दिन और समय ठीक है?", "இந்த டெலிவரிக்கு மட்டுமே உதவ முடியும். எந்த நாள், நேரம் வசதி?"],
}.items()}

FIELDS = [("line1", "house number and street"), ("landmark", "landmark"), ("pincode", "6-digit pincode")]

WORDS = {   # hinglish, hi, ta
 "day": ["din", "दिन", "நாள்"], "morning / afternoon / evening": ["subah / dopahar / shaam", "सुबह / दोपहर / शाम", "காலை / மதியம் / மாலை"],
 "house number and street": ["ghar number aur street", "मकान नंबर और गली", "வீட்டு எண், தெரு"],
 "landmark": ["landmark", "पास की पहचान", "அடையாளம்"], "6-digit pincode": ["6 digit pincode", "6 अंकों का पिनकोड", "6 இலக்க பின்கோடு"],
 "serviceable pincode": ["doosra pincode", "दूसरा पिनकोड", "வேறு பின்கோடு"]}
OPENERS = {
 "address": ["we couldn't find the address. Send house number, street, landmark and pincode.",
   "address nahi mila. Ghar number, street, landmark aur pincode bhejein.", "पता नहीं मिला। मकान नंबर, गली, पहचान और पिनकोड भेजें।",
   "முகவரி கிடைக்கவில்லை. வீட்டு எண், தெரு, அடையாளம், பின்கோடு அனுப்பவும்."],
 "cod": ["cash wasn't ready. Reply PAY ONLINE, or tell me a day and time.", "cash ready nahi tha. PAY ONLINE likhein, ya din aur time batayein.",
   "नकद तैयार नहीं था। PAY ONLINE लिखें, या दिन और समय बताएँ।", "பணம் தயாராக இல்லை. PAY ONLINE என அனுப்பவும், அல்லது நாள், நேரம் சொல்லுங்கள்."],
 "refus": ["the order was not accepted. Still want it? Tell me a day and time, or reply CANCEL.",
   "order accept nahi hua. Chahiye to din aur time batayein, warna CANCEL likhein.",
   "ऑर्डर स्वीकार नहीं हुआ। चाहिए तो दिन और समय बताएँ, वरना CANCEL लिखें।", "ஆர்டர் ஏற்கப்படவில்லை. வேண்டுமெனில் நாள், நேரம் சொல்லுங்கள்; இல்லையெனில் CANCEL."],
 "future": ["you asked for a later delivery. Which day and time?", "aapne baad mein delivery maangi thi. Kaunsa din aur time?",
   "आपने बाद में डिलीवरी माँगी थी। कौन सा दिन और समय?", "நீங்கள் பின்னர் டெலிவரி கேட்டீர்கள். எந்த நாள், நேரம்?"]}
HELLO = ["Hi, about your {brand} order {awb}: ", "Hi, aapke {brand} order {awb} ke liye: ",
         "नमस्ते, आपके {brand} ऑर्डर {awb} के बारे में: ", "வணக்கம், உங்கள் {brand} ஆர்டர் {awb}: "]

def opener(reason, lang, brand, awb):
    r, i = (reason or "").lower(), L.index(lang) if lang in L else 0
    kind = next((k for k in OPENERS if k in r), None)
    return HELLO[i].format(brand=brand, awb=awb) + OPENERS[kind][i] if kind else say("open", lang, brand=brand, awb=awb)

def say(key, lang, **kw):
    if key == "need" and lang == "en" and kw["missing"] == "day":
        kw["missing"] = "preferred day, for example Tuesday"
    if key == "need" and lang in L[1:]:
        kw["missing"] = ", ".join(WORDS.get(w, [w] * 3)[L.index(lang) - 1] for w in kw["missing"].split(", "))
    return T[key].get(lang, T[key]["en"]).format(**kw)

def detect(text, current):
    if re.search(r"[\u0900-\u097f]", text): return "hi"
    if re.search(r"[\u0b80-\u0bff]", text): return "ta"
    if re.search(r"\b(hai|haan|nahi|karo|kar|mujhe|aana|ke|ko)\b", text.lower()): return "hinglish"
    if re.search(r"\b(the|please|my|i|want|deliver|can)\b", text.lower()): return "en"
    return current

async def serviceable(tms, pin):
    r = await tms.request("GET", f"/v1/pincodes/{pin}")
    if r is not None and r.status_code == 404: return False
    if r is None or not r.is_success: return None
    return r.json().get("serviceable")     # VERIFY this field against the sandbox

async def handle(text, state, pending, lang, awb, tms, today, llm=None, languages=None):
    """pending is a dict or None. Returns (reply, state, pending, lang)."""
    lang, intent = detect(text, lang), classify(text)
    if languages and lang not in languages: lang = languages[0]
    slot = parse_slot(text, today)
    collecting = (pending or {}).get("action") == "address" and "parts" in (pending or {})
    stop_hint = False
    if intent == "no":
        return say("no_ok", lang), "OPEN", None, lang
    ruled_out = re.search(r"(\bnot\b|n't\b|\bcannot\b|\bcant\b).{0,25}(available|free|home|today|tomorrow)|"
                          r"(today|tomorrow|aaj|kal|आज|कल).{0,15}(\bnahi\b|नहीं)|(இன்று|நாளை).{0,20}(முடியாது|இல்லை)", text, re.I)
    dated = re.search(r"\b\d{1,2}(st|nd|rd|th)\b(?! (floor|cross|main|phase|block|stage))", text, re.I)
    if (ruled_out or dated) and intent in ("reattempt", "unknown") and not collecting:
        intent, slot = "unknown", {"day_offset": None, "slot": slot["slot"]}   # model decides the day
    if intent == "unknown" and not collecting and {"line1", "landmark"} <= parse_address(text).keys():
        intent = "address_update"
    if intent == "unknown" and not collecting and "," in text and re.search(
            r"\b(nagar|road|street|sector|colony|marg|lane|flat|house|plot|near)\b|गली|தெரு", text, re.I):
        intent = "address_update"
    known = any(v is not None for v in slot.values())
    half = known and None in slot.values() and len(text.split()) > 1 and (pending or {}).get("day") is None   # e.g. "29th evening"
    if llm and intent == "unknown" and not collecting and (not known or half):
        found = await llm(text)
        if found and known:                    # model only fills the gap; rule values win
            if found["intent"] == "reattempt":
                slot = {k: v if v is not None else found[k] for k, v in slot.items()}
        elif found:
            intent = {"cancel": "rto", "prepaid": "prepaid", "address_change": "address_update",
                      "abuse": "close_politely", "discount": "no_promise", "reattempt": "reattempt"}.get(found["intent"], "unknown")
            stop_hint = found["intent"] == "stop"     # opting out needs the customer's own STOP
            if intent == "reattempt":
                slot = {"day_offset": found["day_offset"], "slot": found["slot"]}
                if slot == {"day_offset": None, "slot": None}: intent = "unknown"
    def out(key, state="OPEN", pend=None, **kw):
        return say(key, lang, **kw), state, pend, lang

    if stop_hint: return out("stop_hint", state, pending)
    if intent == "opt_out":
        ok = await tms.write(awb, "opt-out", {}) == "succeeded"
        return out("stop", "OPTED_OUT", None if ok else {"retry_opt_out": True})
    if intent == "close_politely": return out("close", "ABUSE_CLOSED")
    if intent == "no_promise":
        if re.search(r"refund|रिफ|பணத்தைத்", text, re.I):        # no promise, but a person should look
            return out("refund", "NEEDS_REVIEW")
        return out("no_promise", state, pending)
    if intent == "handoff": return out("handoff", "NEEDS_REVIEW")      # a person decides; no TMS write

    if intent == "yes":
        if pending and "parts" in pending:          # "yes" while details are still missing
            need = [n for k, n in FIELDS if not pending["parts"].get(k)] or [
                "serviceable pincode" if pending["parts"].get("pincode_valid") else "6-digit pincode"]
            return out("need", state, pending, missing=", ".join(need))
        if not pending or "payload" not in pending: return out("redirect", state, pending)
        result = await tms.write(awb, pending["action"], pending["payload"])
        return out("cancelled" if pending["action"] == "rto" else "done", "RESOLVED") if result == "succeeded" else out("checking", "NEEDS_REVIEW")
    if intent == "rto":
        return out("rto", "AWAITING_CONFIRM", {"action": "rto", "payload": {"reason": "customer cancelled"}})
    if intent == "prepaid":
        return out("prepaid", "AWAITING_CONFIRM", {"action": "payment-mode", "payload": {"mode": "prepaid"}})

    old = pending or {}
    if intent == "address_update" or (collecting and intent == "unknown"):
        have, new = old.get("parts", {}), parse_address(text)
        gaps = [k for k, _ in FIELDS[:2] if not have.get(k)]
        if have and len(gaps) == 1 and not new:     # a bare answer to the one thing we asked for
            new = {gaps[0]: re.sub(r"^(near|landmark:?)\s+", "", text.strip(" ."), flags=re.I)}
        parts = {**have, **new}
        pend = {"action": "address", "parts": parts, "tries": old.get("tries", 0) + 1}
        missing = [n for k, n in FIELDS if not parts.get(k)]
        if parts.get("pincode") and not parts.get("pincode_valid"): missing.append("6-digit pincode")
        ok = None
        if not missing:
            ok = await serviceable(tms, parts["pincode"])
            if ok is False:                  # forget it, so it is asked for again
                bad = pend["parts"].pop("pincode")
                return out("unserved", "OPEN", pend, pin=bad)
        if missing:
            if pend["tries"] >= 4: return out("checking", "NEEDS_REVIEW")
            return out("need", "OPEN", pend, missing=", ".join(missing))
        r = await tms.request("GET", "/v1/ndr", params={"awb": awb})
        city = r.json()["data"][0]["address"]["city"] if r is not None and r.is_success and r.json()["data"] else None
        if ok is None or not city: return out("checking", "NEEDS_REVIEW")
        city = parts.get("city") or city         # a city the customer typed beats the old one
        payload = {k: parts[k] for k in ("line1", "landmark", "pincode")} | {"city": city}
        return out("address", "AWAITING_CONFIRM", {"action": "address", "payload": payload},
                   addr=", ".join(payload.values()))

    day, part = slot["day_offset"], slot["slot"]
    if day is None: day = old.get("day")
    part = part or old.get("part")
    if intent in ("reattempt", "unknown") and (slot["day_offset"] is not None or slot["slot"]):
        if day is None or not part:
            return out("need", "OPEN", {"day": day, "part": part}, missing="day" if day is None else "morning / afternoon / evening")
        date = delivery_date(today, day)
        if date is None:                      # Sunday or out of range: offer the next working day
            date = today + timedelta(days=day + 1)
            if date.weekday() == 6: date += timedelta(days=1)
            if (date - today).days > 3: return out("redirect")
        payload = {"date": date.isoformat(), "slot": part, "note": "confirmed by customer on chat"}
        return out("reattempt", "AWAITING_CONFIRM", {"action": "reattempt", "payload": payload},
                   date=date.strftime("%a %d %b"), slot=part)
    return out("redirect", state, pending)
