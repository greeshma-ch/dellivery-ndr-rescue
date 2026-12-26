"""Background loop: poll open NDRs, send the opener once, one reminder, then hand to the desk."""
import asyncio, logging, os
from datetime import datetime, timedelta, timezone
from agent import say
from tms import TMS, tenant_of

log = logging.getLogger("poller")
IST = timezone(timedelta(hours=5, minutes=30))

def can_send():
    start, end = map(int, os.getenv("SEND_HOURS", "9-21").split("-"))
    return start <= datetime.now(IST).hour < end

async def poll(key, fernet, Session, Conv, Msg, Event):
    tms, page = TMS(key), 1
    while page:
        r = await tms.request("GET", "/v1/ndr", params={"status": "open", "page": page, "per_page": 50})
        if r is None or not r.is_success:
            return log.warning("poll stopped at page %s", page)     # next cycle retries
        body = r.json()
        with Session() as db:
            awbs = [n["awb"] for n in body["data"]]
            seen = {c.awb for c in db.query(Conv.awb).filter(
                Conv.tms_api_key_hash == tenant_of(key), Conv.awb.in_(awbs))}
            for n in body["data"]:
                if n["awb"] in seen: continue
                seen.add(n["awb"])
                lang = n["customer"].get("preferred_language") or "en"
                c = Conv(awb=n["awb"], tms_api_key=fernet.encrypt(key.encode()).decode(),
                         tms_api_key_hash=tenant_of(key), language=lang, reason_code=n["reason_code"])
                db.add(c); db.flush()
                db.add(Msg(conversation_id=c.id, sender="agent",
                           text=say("open", lang, brand=n["brand"], awb=n["awb"])))
                db.add(Event(awb=c.awb, conversation_id=c.id, event_type="OUTBOUND_SENT"))
            db.commit()
        page = body.get("next_page")
        await asyncio.sleep(3)       # leave rate-limit room for customer write-backs

def remind(Session, Conv, Msg, Event):
    cutoff = datetime.utcnow() - timedelta(minutes=int(os.getenv("REMINDER_MIN", "120")))
    with Session() as db:
        replied = db.query(Msg.conversation_id).filter(Msg.sender == "customer")
        quiet = db.query(Conv).filter(Conv.state == "OPEN", Conv.human_takeover.is_(False),
                                      Conv.updated_at < cutoff, Conv.id.not_in(replied))
        for c in quiet.limit(100):
            if not c.reminder_sent:
                c.reminder_sent = True
                db.add(Msg(conversation_id=c.id, sender="agent",
                           text=say("remind", c.language or "en", awb=c.awb)))
                kind = "REMINDER_SENT"
            else:
                c.state, kind = "NEEDS_REVIEW", "NO_RESPONSE_TO_OPS"
            db.add(Event(awb=c.awb, conversation_id=c.id, event_type=kind))
        db.commit()

async def run(fernet, *models):
    while True:
        try:
            if can_send():
                if os.getenv("POLL_API_KEY"):
                    await poll(os.environ["POLL_API_KEY"], fernet, *models)
                remind(*models)
        except Exception as e:                       # type only: no keys or PII in logs
            log.error("poller error: %s", type(e).__name__)
        await asyncio.sleep(int(os.getenv("POLL_SECONDS", "300")))
