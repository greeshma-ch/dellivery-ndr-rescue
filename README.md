# Dellivery NDR rescue

A chat agent for failed cash-on-delivery shipments, with an ops console. See [docs/discovery.md](docs/discovery.md).

**Live:** https://dellivery-ndr-rescue-im8v.onrender.com

## The parts of the application
**1. Poller** (`backend/poller.py`). Every 5 minutes it reads open failed deliveries from the TMS, starts one chat per new shipment with a message matching the failure reason, sends one reminder if there is no reply, then hands the chat to the desk. It sends only within contact hours.

**2. Customer chat** (`backend/static/chat.html`). A WhatsApp-style web page where the customer replies. Open it from the console, or at `/chat.html?c=<conversation id>`.

**3. Agent** (`backend/agent.py`, `rules.py`). Works out what the customer wants: new slot, new address, pay online, cancel or stop. It reads the action back and writes only after "yes". STOP acts at once. Exchanges, returns and refunds are flagged for a person.

**4. LLM fallback** (`backend/llm.py`). Used when the rules cannot read a message, or cannot tell which day is meant. It returns an intent, day and slot. It cannot reply or write. If it is unavailable, the agent asks the customer again.

**5. TMS client** (`backend/tms.py`). Handles the 30-requests-a-minute limit, retries, and an idempotency key on every write so a lost response does not book twice.

**6. Ops console** (`backend/static/index.html`). The desk's screen: KPIs, a searchable and filterable queue, each chat with its timeline, takeover, and manual replies.

**7. API and database** (`backend/main.py`). Eval hooks, chat and console routes, and four tables. See [ARCHITECTURE.md](ARCHITECTURE.md).

## Architectural Flow
```mermaid
flowchart LR
    subgraph Out["Outbound"]
        A["TMS NDR feed"] --> B["Poller"] --> C["Opener<br/>(by reason)"]
    end

    subgraph In["Inbound"]
        D["Customer reply"] --> E{"Rules"}
        E -- "match" --> G["State machine"]
        E -- "miss" --> F["LLM"] --> G
        G --> H{"'yes'?"}
        H -- "yes" --> I["TMS write"]
        H -- "no" --> G
    end

    C -.-> D
 ```
 
## Run it on your machine
You need Python 3.10 or newer and Git. Commands are for bash; Windows PowerShell differences are noted.

**1. Get the code**
```
git clone <your-repo-url>
cd <repo-folder>
cp .env.example .env
pip install -r backend/requirements.txt python-dotenv
```

**2. Create the keys and tokens.** Put each value after its name in `.env`.

| Name | How to get it |
|---|---|
| `FERNET_KEY` (required) | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `OPS_TOKEN` (required) | `python -c "import secrets; print(secrets.token_urlsafe(24))"` You type this into the console. |
| `POLL_API_KEY` (optional) | A TMS sandbox key, see step 3. Without it, polling is off. |
| `GROQ_API_KEY` (optional) | Sign in at https://console.groq.com, open **API Keys**, create one. Without it, the agent uses rules only. |
| `DATABASE_URL` | Keep the SQLite default, or paste a Postgres string, for example from https://neon.tech |

**3. Create a TMS sandbox key**

bash:
```
curl -X POST https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants -H "Content-Type: application/json" -d '{"name":"local-test"}'
```
PowerShell:
```
Invoke-RestMethod -Method Post https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants -ContentType "application/json" -Body '{"name":"local-test"}'
```
Copy the key from the response.

**4. Start the app**
```
cd backend
uvicorn main:app --env-file ../.env --workers 1
```
Open `http://localhost:8000/` and enter your `OPS_TOKEN`.

**5. Try it.** With `POLL_API_KEY` set and the time between 9 am and 9 pm IST (or `SEND_HOURS=0-24`), chats appear in the console. Open one, click **Open customer chat**, send "tomorrow evening", then "yes". A new sandbox key has many open shipments, so loading takes a few minutes.

## Test logins
- **Ops console:** one shared token, provided privately with the submission. It is not stored in this repo.
- **Customer chat:** no login. Use "Open customer chat" in the console.
- **TMS sandbox key:** create your own with `POST /v1/sandbox/tenants`.

## Feature status
| Feature | Status |
|---|---|
| Eval hooks | Working |
| Retries, rate limit, pagination, idempotent writes | Working |
| Reschedule, address, prepaid, RTO, STOP | Verified on the sandbox |
| English, Hindi, Hinglish, Tamil | Working; slot names stay English in Hindi and Tamil |
| One reminder, then handoff to ops | Working |
| Ops console, takeover, KPIs, customer web chat | Working |
| LLM fallback (Groq) | Working; no backup provider |
| Exchange, return, refund | Flagged for a person, never promised |
| Per-brand tone, actions and languages | Working, via `BRAND_CONFIG` |
| Real WhatsApp, voice calls | Not built |

## Environment variables
| Name | Purpose | Default |
|---|---|---|
| `FERNET_KEY` | Encrypts stored TMS keys | required |
| `OPS_TOKEN` | Console access | required |
| `DATABASE_URL` | Postgres connection string | local SQLite |
| `ENABLE_EVAL_HOOKS` | Turns on `/api/eval/...` | `false` |
| `POLL_API_KEY` | Tenant to poll | polling off |
| `GROQ_API_KEY` | LLM fallback | LLM off |
| `LLM_MODEL` | Groq model | `openai/gpt-oss-20b` |
| `SEND_HOURS` | Contact hours, IST | `9-21` |
| `REMINDER_MIN` | Minutes before reminder, and again before handoff | `120` |
| `POLL_SECONDS` | Poll interval | `300` |

## Eval hooks
- `POST /api/eval/conversations` with `{"awb", "tms_api_key"}` returns `conversation_id` and `messages`.
- `POST /api/eval/conversations/{id}/messages` with `{"text"}` returns `messages`.

## Tests
```
python test_tms.py                                   # lost responses do not double-book
python test_flow.py                                  # opt-out, takeover, cancel, timeline
python test_llm.py                                   # the model alone never writes
python test_agent.py path/to/sample_conversations.jsonl
python eval_rules.py path/to/sample_conversations.jsonl
```
The agent matches 300/300 sample conversations against a fake TMS. The rules were written using these samples, so this is not a measure of accuracy on new messages.

## Per-brand settings
Set `BRAND_CONFIG` to JSON keyed by the TMS brand name. Unlisted brands have no restrictions.
```
{"Wakefit": {"tone": "formal", "languages": ["en", "hi"], "allowed_actions": ["reattempt", "address", "payment-mode", "rto"]}}
```
`tone: formal` changes the opening greeting. `languages` limits reply languages (`en`, `hi`, `hinglish`, `ta`), the first being the fallback. A disallowed action goes to the desk with no TMS write. Opt-out is always allowed. Chats created before this feature use the defaults.

## Known limits
- No real WhatsApp API: customers use the web chat, and links are not sent to them.
- "Rescued" means a successful TMS write, not a delivered parcel.
- STOP applies to one shipment by default. `CUSTOMER_OPT_OUT=true` blocks the customer's other shipments by hashed phone number. It is off because sandbox customers share one number.
- Pending or unknown writes are not reconciled automatically.
- One server process only (in-memory rate limiter and locks).
- Slot names stay in English in Hindi and Tamil read-backs.
- With many TMS retries, a reply can take close to a minute.
- The console queue shows the newest 1,000 rows per filter.
- The console is single-client for this pilot. Per-tenant views and logins would come next.

## AI usage log
| Tool | Used for |
|---|---|
| Claude (Anthropic) | Reviewing the plan, writing most of the backend, console, customer chat, tests and documents, and debugging |
| Gemini | A first FastAPI skeleton and design notes, later reworked |
| Groq `openai/gpt-oss-20b` | Runtime only: classifies messages the rules cannot read |

I deployed the app, ran the live sandbox tests and reported the failures that drove the fixes.
