import os
import hashlib
import asyncio
import secrets
import json
import logging
import uuid
from collections import defaultdict
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from cryptography.fernet import Fernet
from sqlalchemy import text, Column, String, Text, Integer, Float, Boolean, DateTime
from sqlalchemy.orm import declarative_base, sessionmaker

from agent import handle, say
import brands
import contacts
from llm import cost_inr, interpret
from rules import classify
from poller import run
from tms import TMS, db as engine, tenant_of   # one engine, one tenant hash, one outbox

if os.getenv("RENDER") and engine.url.get_backend_name() == "sqlite":
    raise RuntimeError("Set DATABASE_URL: SQLite is wiped on restart")

# Off unless the env var is set to true
ENABLE_EVAL_HOOKS = os.getenv("ENABLE_EVAL_HOOKS", "false").lower() == "true"
fernet = Fernet(os.environ["FERNET_KEY"])   # fails at startup if missing

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


class Conversation(Base):
    __tablename__ = "conversations"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    awb = Column(String, index=True, nullable=False)
    tms_api_key = Column(Text, nullable=False)          # Fernet-encrypted; never log
    tms_api_key_hash = Column(String, index=True, nullable=False)
    language = Column(String, nullable=True)            # Detected if missing in NDR event
    reason_code = Column(String, nullable=True)
    state = Column(String, default="OPEN")              # OPEN|AWAITING_CONFIRM|RESOLVED|OPTED_OUT|ABUSE_CLOSED|HUMAN_TAKEOVER|NEEDS_REVIEW
    expected_input = Column(String, default="general")  # slot|address|confirmation|general
    reminder_sent = Column(Boolean, default=False)
    human_takeover = Column(Boolean, default=False)
    pending_action = Column(Text, nullable=True)        # JSON string awaiting read-back confirmation
    prompt_tokens = Column(Integer, default=0)
    completion_tokens = Column(Integer, default=0)
    estimated_cost_inr = Column(Float, default=0.0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Message(Base):
    __tablename__ = "messages"
    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String, index=True, nullable=False)
    sender = Column(String, nullable=False)             # agent|customer|human_ops
    text = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class ShipmentEvent(Base):
    __tablename__ = "shipment_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    awb = Column(String, index=True, nullable=False)
    conversation_id = Column(String, index=True, nullable=True)
    event_type = Column(String, nullable=False)
    detail_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    logging.getLogger("poller").info("database backend: %s", engine.url.get_backend_name())
    task = asyncio.create_task(run(fernet, SessionLocal, Conversation, Message, ShipmentEvent))
    yield
    task.cancel()


app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)


class EvalStartRequest(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessageRequest(BaseModel):
    text: str


class EvalReplyMessage(BaseModel):
    text: str


class EvalStartResponse(BaseModel):
    conversation_id: str
    messages: List[EvalReplyMessage]


class EvalMessageResponse(BaseModel):
    messages: List[EvalReplyMessage]


IST = timezone(timedelta(hours=5, minutes=30))
chat_locks = defaultdict(asyncio.Lock)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/eval/conversations", response_model=EvalStartResponse)
async def eval_start_conversation(req: EvalStartRequest):
    if not ENABLE_EVAL_HOOKS:
        raise HTTPException(status_code=404, detail="Eval hooks disabled")

    db = SessionLocal()
    try:
        conv = Conversation(
            awb=req.awb,
            tms_api_key=fernet.encrypt(req.tms_api_key.encode()).decode(),
            tms_api_key_hash=tenant_of(req.tms_api_key),
        )
        db.add(conv)
        db.commit()
        db.refresh(conv)

        r = await TMS(req.tms_api_key).request("GET", "/v1/ndr", params={"awb": req.awb})
        ndr = r.json()["data"][0] if r is not None and r.is_success and r.json()["data"] else {}
        conv.language = ndr.get("customer", {}).get("preferred_language") or "en"
        conv.reason_code = ndr.get("reason_code")
        conv.language, opener = brands.first_message(ndr.get("brand"), conv.reason_code, conv.language, req.awb)
        phone = ndr.get("customer", {}).get("phone")
        blocked = contacts.is_opted_out(conv.tms_api_key_hash, phone)
        if blocked:
            conv.state = "OPTED_OUT"
            db.add(ShipmentEvent(awb=req.awb, conversation_id=conv.id, event_type="Not contacted: customer opted out"))
        else:
            db.add(Message(conversation_id=conv.id, sender="agent", text=opener))
            db.add(ShipmentEvent(awb=req.awb, conversation_id=conv.id, event_type="OUTBOUND_SENT"))
        db.commit()
        contacts.link(conv.id, conv.tms_api_key_hash, phone, blocked)
        brands.remember(conv.id, ndr.get("brand"))

        return EvalStartResponse(
            conversation_id=conv.id,
            messages=[] if blocked else [EvalReplyMessage(text=opener)],
        )
    finally:
        db.close()


@app.post("/api/eval/conversations/{conv_id}/messages", response_model=EvalMessageResponse)
async def eval_handle_message(conv_id: str, req: EvalMessageRequest):
    if not ENABLE_EVAL_HOOKS:
        raise HTTPException(status_code=404, detail="Eval hooks disabled")
    return await handle_customer(conv_id, req)


async def handle_customer(conv_id: str, req: EvalMessageRequest):
    async with chat_locks[conv_id]:           # two quick messages can't both write
        db = SessionLocal()
        try:
            conv = db.query(Conversation).filter(Conversation.id == conv_id).first()
            if not conv:
                raise HTTPException(status_code=404, detail="Conversation not found")
            db.add(Message(conversation_id=conv.id, sender="customer", text=req.text))
            db.add(ShipmentEvent(awb=conv.awb, conversation_id=conv.id, event_type="CUSTOMER_REPLIED"))
            db.commit()

            if conv.state == "OPTED_OUT" or (classify(req.text) != "opt_out" and (
                    conv.human_takeover or conv.state in ("ABUSE_CLOSED", "HUMAN_TAKEOVER"))):
                return EvalMessageResponse(messages=[])

            tms = TMS(fernet.decrypt(conv.tms_api_key.encode()).decode())
            pending = json.loads(conv.pending_action) if conv.pending_action else None
            write = tms.write
            async def logged_write(awb, action, payload):
                status = await write(awb, action, payload)
                db.add(ShipmentEvent(awb=awb, conversation_id=conv.id, event_type=f"TMS {action}: {status}"))
                return status
            tms.write = logged_write
            async def ask(message):                      # records tokens and cost
                found, p, c = await interpret(message)
                conv.prompt_tokens = (conv.prompt_tokens or 0) + p
                conv.completion_tokens = (conv.completion_tokens or 0) + c
                conv.estimated_cost_inr = (conv.estimated_cost_inr or 0) + cost_inr(p, c)
                if p:
                    db.add(ShipmentEvent(awb=conv.awb, conversation_id=conv.id, event_type="LLM_USED"))
                return found

            rules_for = brands.config(brands.brand_of(conv.id))
            reply, state, pending, lang = await handle(
                req.text, conv.state, pending, conv.language or "en", conv.awb, tms,
                datetime.now(IST).date(), ask, rules_for.get("languages"))
            allowed = rules_for.get("allowed_actions")          # opt-out is never restricted
            if allowed is not None and pending and pending.get("action") and pending["action"] not in allowed:
                reply, state, pending = say("not_allowed", lang), "NEEDS_REVIEW", None
            conv.state, conv.language = state, lang
            conv.pending_action = json.dumps(pending, ensure_ascii=False) if pending else None
            db.add(Message(conversation_id=conv.id, sender="agent", text=reply))
            db.add(ShipmentEvent(awb=conv.awb, conversation_id=conv.id, event_type=f"STATE_{state}"))
            db.commit()
            if state == "OPTED_OUT":                  # covers the customer's other shipments
                for other in db.query(Conversation).filter(Conversation.id.in_(contacts.opt_out(conv.id))):
                    other.state, other.pending_action = "OPTED_OUT", None
                    db.add(ShipmentEvent(awb=other.awb, conversation_id=other.id,
                                         event_type="Opted out: same customer"))
                db.commit()
            return EvalMessageResponse(messages=[EvalReplyMessage(text=reply)])
        finally:
            db.close()


# ---------- Customer chat: the unguessable conversation id is the link's secret ----------
@app.get("/api/chat/{conv_id}")
def chat_history(conv_id: str):
    with SessionLocal() as db:
        if not db.get(Conversation, conv_id):
            raise HTTPException(status_code=404)
        msgs = db.query(Message).filter_by(conversation_id=conv_id).order_by(Message.id)
        return {"messages": [{"mine": m.sender == "customer", "text": m.text,
                              "at": m.created_at.isoformat() + "Z"} for m in msgs]}


@app.post("/api/chat/{conv_id}")
async def chat_send(conv_id: str, req: EvalMessageRequest):
    if not req.text.strip() or len(req.text) > 500:
        raise HTTPException(status_code=422, detail="Message must be 1 to 500 characters")
    await handle_customer(conv_id, req)
    return {"ok": True}


# ---------- Ops console API ----------
OPS_TOKEN = os.environ["OPS_TOKEN"]


def ops_auth(x_ops_token: str = Header("")):
    if not secrets.compare_digest(x_ops_token.encode(), OPS_TOKEN.encode()):
        raise HTTPException(status_code=401, detail="Bad token")


ops = [Depends(ops_auth)]


class Takeover(BaseModel):
    on: bool


def row(c):                                   # never expose the tenant key
    return {"id": c.id, "awb": c.awb, "state": c.state, "language": c.language,
            "reason": c.reason_code, "takeover": c.human_takeover, "updated": c.updated_at.isoformat() + "Z"}


@app.get("/api/ops/overview", dependencies=ops)
def overview(state: str = "ALL", q: str = ""):
    with SessionLocal() as db:
        convs = db.query(Conversation).order_by(Conversation.created_at.desc()).all()
        replied = {m.conversation_id for m in db.query(Message).filter(Message.sender == "customer")}
        with engine.connect() as c:
            writes = c.execute(text("SELECT tenant, awb, action, status FROM outbox")).all()
        done = lambda *a: len({(w.tenant, w.awb) for w in writes if w.status == "succeeded" and w.action in a})
        born = {c.id: c.created_at for c in convs}
        mins = sorted((e.created_at - born[e.conversation_id]).total_seconds() / 60
                      for e in db.query(ShipmentEvent).filter_by(event_type="STATE_RESOLVED")
                      if e.conversation_id in born)
        rescued = done("reattempt", "address", "payment-mode")
        kpis = {"Contacted": len({c.awb for c in convs}),
                "Resolved": sum(c.state == "RESOLVED" for c in convs),
                "Rescued % of replies": f"{min(100, round(100 * rescued / len(replied))) if replied else 0}%",
                "Median time to resolve": ("<1 min" if mins[len(mins) // 2] < 1 else f"{mins[len(mins) // 2]:.0f} min") if mins else "-",
                "Reply rate": f"{100 * len(replied) / len(convs) if convs else 0:.1f}%",
                "Rescued AWBs": rescued,
                "RTO AWBs": done("rto"),
                "Needs review": sum(c.state == "NEEDS_REVIEW" for c in convs),
                "Opted out": sum(c.state == "OPTED_OUT" for c in convs),
                "Unverified writes": sum(w.status in ("unknown", "pending") for w in writes),
                "LLM cost": f"₹{sum(c.estimated_cost_inr or 0 for c in convs):.4f}",
                "LLM cost per rescue": f"₹{sum(c.estimated_cost_inr or 0 for c in convs) / rescued:.4f}" if rescued else "-"}
        shown = db.query(Conversation)                 # filter in the DB, then limit
        if state == "HUMAN":
            shown = shown.filter(Conversation.human_takeover.is_(True))
        elif state != "ALL":
            shown = shown.filter(Conversation.state == state)
        term = q.strip()[:40]
        if term:
            shown = shown.filter(Conversation.awb.icontains(term, autoescape=True)
                                 | Conversation.language.icontains(term, autoescape=True))
        shown = shown.order_by(Conversation.created_at.desc()).limit(1000)
        return {"kpis": kpis, "conversations": [row(c) for c in shown]}


@app.get("/api/ops/conversations/{conv_id}", dependencies=ops)
def detail(conv_id: str):
    with SessionLocal() as db:
        conv = db.get(Conversation, conv_id)
        if not conv:
            raise HTTPException(status_code=404)
        items = [{"at": m.created_at, "who": m.sender, "text": m.text}
                 for m in db.query(Message).filter_by(conversation_id=conv_id)]
        items += [{"at": e.created_at, "who": "event", "text": e.event_type}
                  for e in db.query(ShipmentEvent).filter_by(conversation_id=conv_id)]
        return {**row(conv), "timeline": sorted(items, key=lambda i: i["at"])}


@app.post("/api/ops/conversations/{conv_id}/takeover", dependencies=ops)
async def takeover(conv_id: str, body: Takeover):
    async with chat_locks[conv_id]:
        with SessionLocal() as db:
            conv = db.get(Conversation, conv_id)
            if not conv:
                raise HTTPException(status_code=404)
            conv.human_takeover, conv.pending_action = body.on, None
            db.add(ShipmentEvent(awb=conv.awb, conversation_id=conv_id,
                                 event_type="HUMAN_TAKEOVER" if body.on else "AGENT_RESUMED"))
            db.commit()
            return row(conv)


@app.post("/api/ops/conversations/{conv_id}/reply", dependencies=ops)
def ops_reply(conv_id: str, body: EvalMessageRequest):
    with SessionLocal() as db:
        conv = db.get(Conversation, conv_id)
        if not conv or not conv.human_takeover or conv.state == "OPTED_OUT":
            raise HTTPException(status_code=409, detail="Take over first; opted-out customers can't be messaged")
        db.add(Message(conversation_id=conv_id, sender="human_ops", text=body.text))
        db.commit()
        return {"ok": True}


# Serve built React app from backend/static when present (single deploy, zero CORS)
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
if os.path.isdir(STATIC_DIR):
    root = Path(STATIC_DIR).resolve()

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = (root / full_path).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():   # no ../ escapes
            return FileResponse(candidate)
        return FileResponse(root / "index.html")
