import os
import hashlib
import asyncio
import json
import uuid
from collections import defaultdict
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from cryptography.fernet import Fernet
from sqlalchemy import Column, String, Text, Integer, Float, Boolean, DateTime
from sqlalchemy.orm import declarative_base, sessionmaker

from agent import handle, say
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
    yield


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
        opener = say("open", conv.language, brand=ndr.get("brand", ""), awb=req.awb)
        db.add(Message(conversation_id=conv.id, sender="agent", text=opener))
        db.add(ShipmentEvent(awb=req.awb, conversation_id=conv.id, event_type="OUTBOUND_SENT"))
        db.commit()

        return EvalStartResponse(
            conversation_id=conv.id,
            messages=[EvalReplyMessage(text=opener)],
        )
    finally:
        db.close()


@app.post("/api/eval/conversations/{conv_id}/messages", response_model=EvalMessageResponse)
async def eval_handle_message(conv_id: str, req: EvalMessageRequest):
    if not ENABLE_EVAL_HOOKS:
        raise HTTPException(status_code=404, detail="Eval hooks disabled")

    async with chat_locks[conv_id]:           # two quick messages can't both write
        db = SessionLocal()
        try:
            conv = db.query(Conversation).filter(Conversation.id == conv_id).first()
            if not conv:
                raise HTTPException(status_code=404, detail="Conversation not found")
            db.add(Message(conversation_id=conv.id, sender="customer", text=req.text))
            db.add(ShipmentEvent(awb=conv.awb, conversation_id=conv.id, event_type="CUSTOMER_REPLIED"))
            db.commit()

            if conv.human_takeover or conv.state in ("OPTED_OUT", "ABUSE_CLOSED", "HUMAN_TAKEOVER"):
                return EvalMessageResponse(messages=[])

            tms = TMS(fernet.decrypt(conv.tms_api_key.encode()).decode())
            pending = json.loads(conv.pending_action) if conv.pending_action else None
            reply, state, pending, lang = await handle(
                req.text, conv.state, pending, conv.language or "en", conv.awb, tms,
                datetime.now(IST).date())
            conv.state, conv.language = state, lang
            conv.pending_action = json.dumps(pending, ensure_ascii=False) if pending else None
            db.add(Message(conversation_id=conv.id, sender="agent", text=reply))
            db.add(ShipmentEvent(awb=conv.awb, conversation_id=conv.id, event_type=f"STATE_{state}"))
            db.commit()
            return EvalMessageResponse(messages=[EvalReplyMessage(text=reply)])
        finally:
            db.close()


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
