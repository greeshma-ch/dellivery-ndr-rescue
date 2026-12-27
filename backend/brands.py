"""Per-brand tone, allowed actions and languages, from the BRAND_CONFIG env var (JSON).
A brand that isn't listed, or a missing key, means no restriction."""
import json, logging, os
from sqlalchemy import text
from agent import opener
from tms import db

with db.begin() as c:
    c.execute(text("CREATE TABLE IF NOT EXISTS conversation_brand (conversation_id TEXT PRIMARY KEY, brand TEXT)"))

FORMAL = {"en": ("Hi,", "Dear customer,"), "hinglish": ("Hi,", "Namaskar,"),
          "hi": ("नमस्ते,", "प्रिय ग्राहक,"), "ta": ("வணக்கம்,", "அன்புள்ள வாடிக்கையாளரே,")}

def config(brand):
    try:
        return json.loads(os.getenv("BRAND_CONFIG") or "{}").get(brand or "", {})
    except (ValueError, AttributeError):
        logging.getLogger("poller").error("BRAND_CONFIG is not valid JSON, ignoring it")
        return {}

def remember(conversation_id, brand):
    if brand:
        with db.begin() as c:
            c.execute(text("INSERT INTO conversation_brand VALUES (:i,:b)"), dict(i=conversation_id, b=brand))

def brand_of(conversation_id):
    with db.connect() as c:
        row = c.execute(text("SELECT brand FROM conversation_brand WHERE conversation_id=:i"),
                        dict(i=conversation_id)).first()
    return row[0] if row else None

def first_message(brand, reason, lang, awb):
    """Returns (language, opener) after applying the brand's languages and tone."""
    cfg = config(brand)
    if cfg.get("languages") and lang not in cfg["languages"]:
        lang = cfg["languages"][0]
    message = opener(reason, lang, brand or "", awb)
    if cfg.get("tone") == "formal" and lang in FORMAL:
        message = message.replace(*FORMAL[lang], 1)
    return lang, message
