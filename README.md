# Dellivery NDR rescue

A chat agent for failed cash-on-delivery shipments, with an ops console. See [docs/discovery.md](docs/discovery.md).

**Live:** https://dellivery-ndr-rescue-im8v.onrender.com

## How it works
```
TMS NDR feed -> poller -> opener by failure reason
customer reply -> rules -> (LLM only if unmatched) -> state machine -> "yes" -> TMS write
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

## Run locally
```
cd backend
pip install -r requirements.txt
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# set FERNET_KEY and OPS_TOKEN, then:
uvicorn main:app --workers 1
```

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
