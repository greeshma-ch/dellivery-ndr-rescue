"""Background loop: poll open NDRs, send the opener once, one reminder, then hand to the desk."""
import asyncio, logging, os
from datetime import datetime, timedelta, timezone
import contacts
from agent import say
import brands
from tms import TMS, tenant_of

log = logging.getLogger("poller")
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)   # request lines are noise here
IST = timezone(timedelta(hours=5, minutes=30))

def can_send():
    start, end = map(int, os.getenv("SEND_HOURS", "9-21").split("-"))
    return start <= datetime.now(IST).hour < end

async def poll(key, fernet, Session, Conv, Msg, Event):
    tms, page = TMS(key), 1
    log.info("poll start, tenant %s", tenant_of(key)[:8])
    while page:
        r = await tms.request("GET", "/v1/ndr", params={"status": "open", "page": page, "per_page": 50})
        if r is None or not r.is_success:
            return log.warning("poll stopped at page %s, status %s", page,      # next cycle retries
                               r.status_code if r is not None else "no response")
        body = r.json()
        log.info("page %s: %s open NDRs", page, len(body["data"]))
        added, skipped, links, named = [], [], [], []
        with Session() as db:
            awbs = [n["awb"] for n in body["data"]]
            seen = {c.awb for c in db.query(Conv.awb).filter(
                Conv.tms_api_key_hash == tenant_of(key), Conv.awb.in_(awbs))}
            for n in body["data"]:
                if n["awb"] in seen:
                    skipped.append(n["awb"]); continue
                try:                              # one bad record must not drop the page
                    lang = n["customer"].get("preferred_language") or "en"
                    lang, opener = brands.first_message(n.get("brand"), n.get("reason_code"), lang, n["awb"])
                except (KeyError, AttributeError, TypeError) as e:
                    log.error("bad NDR %s: %s", n.get("awb"), type(e).__name__); continue
                seen.add(n["awb"]); added.append(n["awb"])
                c = Conv(awb=n["awb"], tms_api_key=fernet.encrypt(key.encode()).decode(),
                         tms_api_key_hash=tenant_of(key), language=lang, reason_code=n.get("reason_code"))
                db.add(c); db.flush()
                phone = n["customer"].get("phone")
                if contacts.is_opted_out(tenant_of(key), phone):
                    c.state = "OPTED_OUT"
                    db.add(Event(awb=c.awb, conversation_id=c.id, event_type="Not contacted: customer opted out"))
                else:
                    db.add(Msg(conversation_id=c.id, sender="agent", text=opener))
                    db.add(Event(awb=c.awb, conversation_id=c.id, event_type="OUTBOUND_SENT"))
                links.append((c.id, tenant_of(key), phone, c.state == "OPTED_OUT"))
                named.append((c.id, n.get("brand")))
            db.commit()
            for item in links: contacts.link(*item)      # after commit, so no write lock clash
            for item in named: brands.remember(*item)
        log.info("inserted %s; already tracked %s", added, skipped)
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
        key = os.getenv("POLL_API_KEY", "").strip()   # a pasted newline breaks the auth header
        if not can_send():
            log.info("outside SEND_HOURS, skipping cycle")
        else:
            if not key:
                log.warning("POLL_API_KEY not set")
            else:
                try:
                    await poll(key, fernet, *models)
                except Exception as e:                # type only: no keys or PII in logs
                    log.error("poll error: %s", type(e).__name__)
            try:
                remind(*models)
            except Exception as e:
                log.error("reminder error: %s", type(e).__name__)
        await asyncio.sleep(int(os.getenv("POLL_SECONDS", "300")))
