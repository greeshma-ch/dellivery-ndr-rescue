"""TMS client + outbox. One rate limiter per tenant key; writes are safe to retry."""
import asyncio, hashlib, json, os, re, time
from collections import defaultdict, deque
import httpx
from sqlalchemy import create_engine, text

BASE = os.getenv("TMS_URL", "https://d2fx6o52qv8n2b.cloudfront.net")
url = os.getenv("DATABASE_URL", "sqlite:///local.db")
url = re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", url)   # Neon string works as pasted
db = create_engine(url, pool_pre_ping=True)
with db.begin() as c:
    c.execute(text("""CREATE TABLE IF NOT EXISTS outbox (
        idem_key TEXT PRIMARY KEY, tenant TEXT, awb TEXT, action TEXT,
        payload TEXT, version INTEGER, status TEXT, detail TEXT)"""))

_calls = defaultdict(deque)          # in memory: run ONE worker process
_locks = defaultdict(asyncio.Lock)

def tenant_of(api_key):
    return hashlib.sha256(api_key.encode()).hexdigest()

async def _throttle(tenant, limit=28, window=60):
    async with _locks[tenant]:
        q = _calls[tenant]
        while True:
            now = time.monotonic()
            while q and now - q[0] >= window: q.popleft()
            if len(q) < limit: break
            await asyncio.sleep(window - (now - q[0]))
        q.append(time.monotonic())

class TMS:
    def __init__(self, api_key, transport=None, backoff=0.5):
        self.tenant, self.backoff = tenant_of(api_key), backoff
        self.http = httpx.AsyncClient(base_url=BASE, timeout=8, transport=transport,
                                      headers={"Authorization": f"Bearer {api_key}"})

    async def request(self, method, path, tries=5, **kw):
        """Returns the response, or None if we never got a usable one."""
        for i in range(tries):
            await _throttle(self.tenant)
            wait = self.backoff * 2 ** i
            try:
                r = await self.http.request(method, path, **kw)
                if r.status_code == 429:
                    wait = float(r.headers.get("Retry-After", wait))
                elif r.status_code < 500:
                    return r
            except httpx.TransportError:
                pass
            if i < tries - 1: await asyncio.sleep(wait)
        return None

    async def write(self, awb, action, payload):
        """action: reattempt | address | payment-mode | rto | opt-out.
        Returns succeeded | failed (TMS rejected it) | unknown (never say 'confirmed')."""
        body = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        with db.begin() as c:
            last = c.execute(text("""SELECT idem_key, payload, version, status FROM outbox
                WHERE tenant=:t AND awb=:a AND action=:x ORDER BY version DESC LIMIT 1"""),
                dict(t=self.tenant, a=awb, x=action)).first()
            if last and last.payload == body:        # repeated "yes": same key
                if last.status == "succeeded": return "succeeded"
                key = last.idem_key
            else:                                    # new intent, incl. A -> B -> A
                v = last.version + 1 if last else 1
                key = hashlib.sha256(f"{self.tenant}:{awb}:{action}:{v}:{body}".encode()).hexdigest()
                c.execute(text("""INSERT INTO outbox VALUES
                    (:k,:t,:a,:x,:p,:v,'pending',NULL)"""),
                    dict(k=key, t=self.tenant, a=awb, x=action, p=body, v=v))
        r = await self.request("POST", f"/v1/shipments/{awb}/{action}", json=payload,
                               headers={"Idempotency-Key": key})
        status = "unknown" if r is None else "succeeded" if r.is_success else "failed"
        with db.begin() as c:
            c.execute(text("UPDATE outbox SET status=:s, detail=:d WHERE idem_key=:k"),
                      dict(s=status, d=r.text[:500] if r is not None and not r.is_success else None, k=key))
        return status
