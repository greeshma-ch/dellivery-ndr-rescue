"""python test_llm.py  (fake model and fake TMS: no key or network needed)"""
import asyncio, json, os
os.environ.update(DATABASE_URL="sqlite://", GROQ_API_KEY="fake")
from datetime import date
import httpx
from tms import TMS
from agent import handle
from llm import interpret, safe_text

def model(answer):
    reply = {"usage": {"prompt_tokens": 100, "completion_tokens": 20},
             "choices": [{"message": {"content": json.dumps(answer)}}]}
    return lambda text: interpret(text, httpx.MockTransport(lambda r: httpx.Response(200, json=reply)))

async def main():
    writes = []
    def fake(req):
        writes.append(req.url.path)
        return httpx.Response(200, json={})
    t = TMS("k", httpx.MockTransport(fake))
    async def run(answer):
        ask = model(answer)
        async def llm(text): return (await ask(text))[0]
        return await handle("come when my shift is over", "OPEN", None, "en", "A1", t, date(2026, 12, 28), llm)
    reply, state, pending, _ = await run({"intent": "reattempt", "day_offset": 1, "slot": "evening"})
    assert state == "AWAITING_CONFIRM" and pending["payload"]["date"] == "2026-12-29" and not writes
    for intent in ("stop", "cancel", "yes", "other"):       # the model alone never writes
        await run({"intent": intent})
    assert not writes
    ask = model({"intent": "reattempt", "day_offset": 1, "slot": "morning"})
    async def llm(text): return (await ask(text))[0]
    reply, *_ = await handle("29th evening", "OPEN", None, "en", "A1", t, date(2026, 12, 28), llm)
    assert "Tue 29 Dec, evening" in reply and not writes      # day from model, slot from rules
    long = "reschedule to 29th evening as I am not available today and tomorrow"
    reply, state, *_ = await handle(long, "OPEN", None, "en", "A1", t, date(2026, 12, 27))
    assert state == "OPEN" and "day" in reply                     # no model: ask, don't guess
    ask = model({"intent": "reattempt", "day_offset": 2, "slot": "evening"})
    async def llm2(text): return (await ask(text))[0]
    reply, state, pending, _ = await handle(long, "OPEN", None, "en", "A1", t, date(2026, 12, 27), llm2)
    assert "Tue 29 Dec, evening" in reply
    reply, state, pending, _ = await handle("No", state, pending, "en", "A1", t, date(2026, 12, 27), llm2)
    assert pending is None and state == "OPEN" and not writes
    assert safe_text("call 98765 43210") == "call [PHONE]" and safe_text("flat 4, MG Road") is None
    print("all passed")
asyncio.run(main())
