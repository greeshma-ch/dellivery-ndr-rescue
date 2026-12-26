"""python eval_rules.py sample_conversations.jsonl"""
import json, sys, collections
from rules import *

def predict(c):
    turns = c["customer_turns"]
    if not turns: return {"action": "no_reply"}
    action = classify(turns[0])
    if action == "unknown": action = "redirect"
    out = {"action": action}
    if action == "reattempt": out.update(parse_slot(turns[0]))
    if action == "address_update":
        for t in turns:
            if classify(t) != "yes": out.update(parse_address(t))
    return out

total, ok, bad = 0, 0, collections.Counter()
for line in open(sys.argv[1], encoding="utf-8"):
    c = json.loads(line); p = predict(c); total += 1
    keys = [k for k in ("action", "day_offset", "slot", "line1", "landmark", "pincode") if k in c["gold"]]
    wrong = [k for k in keys if p.get(k) != c["gold"][k]]
    ok += not wrong; bad.update(wrong)
print(f"{ok}/{total} correct; wrong fields: {dict(bad)}")
