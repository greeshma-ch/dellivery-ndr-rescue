"""python test_agent.py sample_conversations.jsonl  (full flow, fake TMS)"""
import asyncio, json, os, sys
os.environ["DATABASE_URL"] = "sqlite://"
from datetime import date, timedelta
import httpx
from tms import TMS
import tms as tms_mod
from agent import handle

TODAY, writes = date(2026, 12, 28), []
def fake(req):
    if req.method == "POST":
        writes.append((req.url.path.rsplit("/", 1)[1], json.loads(req.content)))
    return httpx.Response(200, json={"serviceable": True, "data": [{"address": {"city": "Pune"}}]})
ACT = {"reattempt": "reattempt", "address_update": "address", "prepaid": "payment-mode", "rto": "rto", "opt_out": "opt-out"}

async def main():
    async def no_wait(*a, **k): pass
    tms_mod._throttle = no_wait
    t, ok, bad = TMS("k", httpx.MockTransport(fake)), 0, []
    for i, line in enumerate(open(sys.argv[1], encoding="utf-8")):
        c = json.loads(line); g = c["gold"]; writes.clear()
        state, pending, lang = "OPEN", None, "en"
        for turn in c["customer_turns"]:
            _, state, pending, lang = await handle(turn, state, pending, lang, f"A{i}", t, TODAY)
        want = ACT.get(g["action"])
        good = [w[0] for w in writes] == ([want] if want else [])
        if good and want == "reattempt":
            good = writes[0][1]["date"] == str(TODAY + timedelta(g["day_offset"])) and writes[0][1]["slot"] == g["slot"]
        if good and want == "address":
            good = all(writes[0][1][k] == g[k] for k in ("line1", "landmark", "pincode"))
        ok += good
        if not good: bad.append((c["conversation_id"], g["action"], list(writes)))
    print(f"{ok}/{i+1}", bad[:5])
asyncio.run(main())

async def free_form():
    writes.clear()
    t = TMS("k2", httpx.MockTransport(fake)); state, pending, lang = "OPEN", None, "en"
    for turn in ["Please deliver to Flat 4B, Sector 18, Gurugram 122001", "yes", "City Mall", "yes"]:
        reply, state, pending, lang = await handle(turn, state, pending, lang, "F1", t, TODAY)
        print(" ", turn, "->", reply)
    print(writes)
asyncio.run(free_form())

async def unserved():
    def nope(req): return httpx.Response(200, json={"serviceable": False})
    t = TMS("k3", httpx.MockTransport(nope)); state, pending, lang = "OPEN", None, "en"
    for turn in ["The address on the order is wrong, I need to change it",
                 "House 4B, Sector 18, near Metro Gate 2, Gurugram 122001", "yes"]:
        reply, state, pending, lang = await handle(turn, state, pending, lang, "F2", t, TODAY)
        print(" ", turn, "->", reply)
asyncio.run(unserved())
