# Dellivery NDR rescue

A chat agent for failed cash-on-delivery shipments, with an ops console. See [docs/discovery.md](docs/discovery.md).

**Live:** https://dellivery-ndr-rescue-im8v.onrender.com

## How it works
### Architecture Flow

```mermaid
flowchart TD
    subgraph Outbound["Outbound NDR Ingestion"]
        A["TMS NDR feed<br/>(GET /v1/ndr?status=open)"] --> B["Poller<br/>(poll.py)"]
        B --> C["Opener by failure reason<br/>(wrong_address, cod_not_ready, refused, future_delivery, unreachable)"]
    end

    subgraph Inbound["Customer Reply & Resolution"]
        D["Customer reply"] --> E{"Rules engine<br/>(dates, weekdays, Hinglish/Tamil, STOP, etc.)"}
        E -- "Matched" --> G["State machine"]
        E -- "Unmatched" --> F["LLM fallback<br/>(LLM_USED)"]
        F --> G
        G --> H{"Customer confirms<br/>'yes'?"}
        H -- "Yes" --> I["TMS write<br/>(reattempt / address / prepaid / RTO / opt-out)"]
        H -- "No / unclear" --> G
    end

    C -.-> D

 ```   
| File (`backend/`) | Role |
|---|---|
| `main.py` | Eval hooks, console API, database models |
| `agent.py` | State machine and reply templates |
| `rules.py` | Multilingual intent, slot and address parsing |
| `llm.py` | Groq fallback, PII gate, cost estimate |
| `tms.py` | Rate limit, retries, idempotent writes |
| `poller.py` | Polling, outreach, single reminder |
| `static/index.html` | Ops console |
| `static/chat.html` | Customer chat (`/chat.html?c=<conversation id>`) |

## Setup
Python 3.10 or newer.
```
cp .env.example .env
cd backend
pip install -r requirements.txt python-dotenv
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# put that value in FERNET_KEY, choose an OPS_TOKEN, then:
uvicorn main:app --env-file ../.env --workers 1
```
Console: `http://localhost:8000/`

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
| Real WhatsApp, voice calls, per-brand config | Not built |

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
python test_llm.py                                   # the model alone never writes
python test_agent.py path/to/sample_conversations.jsonl
python eval_rules.py path/to/sample_conversations.jsonl
```
The agent matches 300/300 sample conversations against a fake TMS. The rules were written using these samples, so this is not a measure of accuracy on new messages.

## Known limits
- No real WhatsApp API: customers use the web chat, and links are not sent to them.
- "Rescued" means a successful TMS write, not a delivered parcel.
- Opt-out applies per shipment, not across a customer's shipments.
- Pending or unknown writes are not reconciled automatically.
- One server process only (in-memory rate limiter and locks).
- Slot names stay in English in Hindi and Tamil read-backs.
- With many TMS retries, a reply can take close to a minute.
- The console queue shows the newest 1,000 rows per filter.

## AI usage log
| Tool | Used for |
|---|---|
| Claude (Anthropic) | Reviewing the plan, writing most of the backend, console, customer chat, tests and documents, and debugging |
| Gemini | A first FastAPI skeleton and design notes, later reworked |
| Groq `openai/gpt-oss-20b` | Runtime only: classifies messages the rules cannot read |

I deployed the app, ran the live sandbox tests and reported the failures that drove the fixes.
