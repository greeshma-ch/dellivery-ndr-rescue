# Architecture

## Diagram
```mermaid
flowchart LR
  TMS[(TMS sandbox)]
  P[poller.py] -->|open NDRs| TMS
  P --> DB[(Postgres)]
  C[Customer web chat] --> API[main.py]
  E[Eval hooks] --> API
  O[Ops console] --> API
  API --> A[agent.py state machine]
  A --> R[rules.py]
  A -->|unmatched only| L[llm.py] --> G[Groq]
  A -->|after yes, or STOP| T[tms.py] -->|idempotent writes| TMS
  T --> DB
  API --> DB
```

## Data model
| Table | Key columns | Purpose |
|---|---|---|
| `conversations` | id, awb, encrypted TMS key, key hash, language, reason_code, state, pending_action, reminder_sent, human_takeover, token counts, cost | One chat per shipment |
| `messages` | conversation_id, sender (`agent`, `customer`, `human_ops`), text | Chat history |
| `shipment_events` | awb, conversation_id, event_type, created_at | Timeline |
| `outbox` | idem_key (primary key), tenant, awb, action, payload, version, status | Every TMS write: `pending`, `succeeded`, `failed`, `unknown` |
| `contacts` | conversation_id, tenant, phone_hash (keyed hash), opted | Customer-level opt-out |
| `conversation_brand` | conversation_id, brand | Looks up per-brand settings |

**States:** `OPEN`, `AWAITING_CONFIRM`, `RESOLVED`, `NEEDS_REVIEW`, `OPTED_OUT`, `ABUSE_CLOSED`. Takeover is a separate flag.

## Trade-offs
| Choice | Why | Cost |
|---|---|---|
| Rules first, LLM for the rest | Free, predictable, works within quota | Rules are tuned to the sample phrasing |
| Model only classifies | It cannot promise or write | Replies are templates |
| Read-back before every write (not STOP) | Catches misreadings | One extra message |
| Idempotency key plus outbox | A lost response does not double-book | No automatic reconciliation yet |
| In-memory rate limiter and locks | Simple | One server process only |
| Single FastAPI service with plain HTML | One deploy, no build step | Basic UI |
| Polling, not webhooks | Webhooks drop events | Up to 5 minutes' delay |
| One shared ops token | Enough for a pilot | No per-agent audit trail |

## Privacy
Stored TMS keys are encrypted. Phone numbers are not stored, only a keyed hash for opt-out. Address-like messages are not sent to the LLM and phone numbers are masked; names can still pass. Customer messages, including addresses, are stored unencrypted in Postgres.
