"""python test_flow.py  (full API flow with a fake TMS)"""
import asyncio, os, tempfile
from cryptography.fernet import Fernet
path = tempfile.mkdtemp() + "/t.db"
os.environ.update(DATABASE_URL="sqlite:///" + path, FERNET_KEY=Fernet.generate_key().decode(),
                  OPS_TOKEN="t", ENABLE_EVAL_HOOKS="true", SEND_HOURS="0-0", GROQ_API_KEY="", CUSTOMER_OPT_OUT="true")
import httpx, tms
def fake(req):
    awb = req.url.params.get("awb") or "P1"
    phone = "9000000001" if awb in ("A1", "A2", "P1") else "9000000002"
    ndr = {"awb": awb, "brand": "B", "reason_code": "unreachable", "customer": {"phone": phone}}
    return httpx.Response(200, json={"data": [ndr], "next_page": None})
init = tms.TMS.__init__
tms.TMS.__init__ = lambda self, k, **kw: init(self, k, httpx.MockTransport(fake))
from fastapi.testclient import TestClient
import main, poller

H = {"x-ops-token": "t"}
with TestClient(main.app) as c:
    start = lambda awb: c.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "k"}).json()
    say = lambda i, t: c.post(f"/api/eval/conversations/{i}/messages", json={"text": t}).json()["messages"]
    events = lambda i: str(c.get(f"/api/ops/conversations/{i}", headers=H).json())
    a, b, other = (start(x)["conversation_id"] for x in ("A1", "A2", "Z9"))
    say(other, "cancel my order")
    assert "cancelled" in say(other, "yes")[0]["text"] and "TMS rto: succeeded" in events(other)
    c.post(f"/api/ops/conversations/{a}/takeover", headers=H, json={"on": True})
    assert say(a, "hello") == [] and say(a, "STOP")            # STOP works during takeover
    assert "TMS opt-out: succeeded" in events(a) and "Opted out: same customer" in events(b)
    assert say(b, "tomorrow evening") == [] and start("A2")["messages"] == []
    asyncio.run(poller.poll("k", main.fernet, main.SessionLocal, main.Conversation, main.Message, main.ShipmentEvent))
    with main.SessionLocal() as db:
        polled = db.query(main.Conversation).filter_by(awb="P1").one()
        assert polled.state == "OPTED_OUT" and not db.query(main.Message).filter_by(conversation_id=polled.id).count()
    os.environ["CUSTOMER_OPT_OUT"] = "false"              # default: only the stopped shipment
    assert start("A2")["messages"]
    os.environ["BRAND_CONFIG"] = '{"B":{"tone":"formal","allowed_actions":["reattempt"],"languages":["hi"]}}'
    fresh = start("Z8")
    assert "प्रिय ग्राहक" in fresh["messages"][0]["text"]              # language and tone
    j = fresh["conversation_id"]
    say(j, "cancel my order"); say(j, "yes")                        # action not allowed: no write
    assert "TMS rto" not in events(j) and "NEEDS_REVIEW" in events(j)
print("all passed")
