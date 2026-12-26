"""python test_tms.py  (fake TMS that applies a write, then loses the response)"""
import asyncio, os
os.environ["DATABASE_URL"] = "sqlite://"
import httpx
from tms import TMS

applied, drops = {}, [0]
def fake(req):
    applied.setdefault(req.headers["Idempotency-Key"], req.content)   # server-side dedupe
    if drops[0]:
        drops[0] -= 1
        raise httpx.ReadTimeout("lost", request=req)
    return httpx.Response(200, json={})

async def main():
    t = TMS("k1", httpx.MockTransport(fake), backoff=0)
    a, b = {"date": "2026-12-28", "slot": "morning"}, {"date": "2026-12-29", "slot": "evening"}
    drops[0] = 1
    assert await t.write("AWB1", "reattempt", a) == "succeeded" and len(applied) == 1
    assert await t.write("AWB1", "reattempt", a) == "succeeded" and len(applied) == 1
    drops[0] = 5
    assert await t.write("AWB2", "reattempt", a) == "unknown" and len(applied) == 2
    assert await t.write("AWB2", "reattempt", a) == "succeeded" and len(applied) == 2
    await t.write("AWB1", "reattempt", b); await t.write("AWB1", "reattempt", a)
    assert len(applied) == 4
    print("all passed")
asyncio.run(main())
