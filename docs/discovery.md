# Discovery note: Dellivery NDR rescue pilot

## Problem
About 18% of cash-on-delivery shipments fail on the first attempt. A 40-person desk in Gurugram calls customers from a spreadsheet, reaches about 35%, and is often too late: the shipment is already marked for return. Each return-to-origin (RTO) costs the brand ₹150–200.

## Users
| User | Needs |
|---|---|
| Customer | To fix the delivery quickly, in their language, without pressure |
| NDR desk (Fatima) | To see every conversation, take over, and handle exceptions |
| Ops head (Ritu) | Rescue numbers and cost per rescued shipment |
| TMS team (Karan) | No duplicate bookings, respect for rate limits |
| Legal and brands | No PII to third-party AI logs, STOP honoured, no promises |

## Current and proposed workflow
**Today:** failed attempt → spreadsheet → phone call → manual TMS update, often too late.

**Pilot:** poll the TMS every 5 minutes → message the customer → understand the reply → read back the action → on "yes", write to the TMS with an idempotency key → show it on the desk console. Silence gets one reminder, then goes to the desk.

## What the sample data says (2,000 events)
| Reason | Share |
|---|---|
| Customer not reachable | 38% |
| Address issue | 23% |
| Future delivery requested | 14% |
| Customer refused | 13% |
| COD not ready | 12% |

Preferred language: Hindi 34%, English 23%, Tamil 13%, **missing 31%**. The desk also reports Hinglish replies, so language is detected from the message.

## Success metrics (4 weeks)
| Metric | Target | How we would measure it |
|---|---|---|
| RTO rate on pilot brands | 31% → below 24% | TMS final statuses, against a baseline |
| Re-attempt success | above 70% | Delivered ÷ re-attempts booked |
| Median time to resolve | under 2 hours | Failed attempt → confirmed write |
| Outreach time | within 30 minutes | Failed attempt → first message |
| Cost per rescued shipment | under ₹10 | All run costs ÷ rescued |

The console currently counts **rescue actions written**, not parcels delivered, and measures time from conversation creation. The first two targets need delivery outcome data the pilot does not yet collect.

## Scope
**In:** re-delivery slot (today to 3 days, no Sunday), address correction with pincode check, COD to prepaid, RTO, opt-out, English, Hindi, Hinglish and Tamil, desk takeover, KPIs.

**Out:** the real WhatsApp API (a WhatsApp-style web chat stands in), voice calls, discounts or refunds, per-brand settings, per-agent logins.

## Key decisions
- **The LLM interprets, code decides.** Rules handle clear messages. The model is called only for unmatched ones and cannot write to the TMS or compose replies.
- **Confirm before writing.** STOP is the exception and acts at once.
- **Never claim success that is not verified.** An unanswered write is marked `unknown` and sent to the desk.

## Risks
| Risk | Mitigation | Still open |
|---|---|---|
| Double booking | Idempotency key, repeated "yes" reuses it | Pending writes are not reconciled after a restart |
| PII reaching the LLM | Address-like messages withheld, phones masked | Names and unusual address text can pass |
| Messaging after STOP | TMS opt-out and chat closed; a hashed-phone block across shipments is built but switched off in the sandbox | Sandbox customers share one phone number, so it must be enabled for real data |
| Misread message | Read-back before any write | Rules were built on templated samples |
| LLM quota or outage | Rules first, template reply on failure | No backup provider |
| TMS failures and limits | Retries, 28 requests a minute per key | Limiter is in memory, so one server process only |

## Cost
LLM spend in testing was about ₹0.03 at assumed list prices, on the free tier. This excludes messaging and hosting, which would dominate in production, so it does not yet prove the ₹10 target.

## Questions for Dellivery
1. Should STOP apply to the customer across all shipments and brands?
2. Which messaging provider, and what does each message cost?
3. What contact hours are allowed? The pilot assumes 9 am to 9 pm IST.
4. How will delivery outcomes reach us for the success metrics?
