"""Customer-level opt-out. Stores a keyed hash of the phone number, never the number."""
import hashlib, hmac, os, re
from sqlalchemy import text
from tms import db

with db.begin() as c:
    c.execute(text("""CREATE TABLE IF NOT EXISTS contacts (
        conversation_id TEXT PRIMARY KEY, tenant TEXT, phone_hash TEXT, opted INTEGER)"""))

def enabled():
    """Off by default: the sandbox gives every test customer the same phone number."""
    return os.getenv("CUSTOMER_OPT_OUT", "false").lower() == "true"

def phone_hash(phone):
    digits = re.sub(r"\D", "", str(phone or ""))[-10:]
    if len(digits) < 10: return None
    return hmac.new(os.environ["FERNET_KEY"].encode(), digits.encode(), hashlib.sha256).hexdigest()

def is_opted_out(tenant, phone):
    h = phone_hash(phone)
    if not h or not enabled(): return False
    with db.connect() as c:
        return c.execute(text("SELECT 1 FROM contacts WHERE tenant=:t AND phone_hash=:h AND opted=1"),
                         dict(t=tenant, h=h)).first() is not None

def link(conversation_id, tenant, phone, opted=False):
    h = phone_hash(phone)
    if not h: return
    with db.begin() as c:
        c.execute(text("INSERT INTO contacts VALUES (:i,:t,:h,:o)"),
                  dict(i=conversation_id, t=tenant, h=h, o=int(opted)))

def opt_out(conversation_id):
    """Marks the customer and returns the ids of their other conversations."""
    with db.begin() as c:
        row = c.execute(text("SELECT tenant, phone_hash FROM contacts WHERE conversation_id=:i"),
                        dict(i=conversation_id)).first()
        if not row: return []
        who = dict(t=row.tenant, h=row.phone_hash)
        c.execute(text("UPDATE contacts SET opted=1 WHERE tenant=:t AND phone_hash=:h"), who)
        ids = c.execute(text("SELECT conversation_id FROM contacts WHERE tenant=:t AND phone_hash=:h"), who)
        return [r[0] for r in ids if r[0] != conversation_id] if enabled() else []
