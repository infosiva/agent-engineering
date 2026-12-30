"""Sends made-up agent requests so you can try the approver's seat. Nothing real is executed."""

import os
import random
import sys
import time

from attention_gate.client import GateClient

WORK = [
    ("update_ticket", {"ticket": "SUP-{n}", "status": "resolved"}, "Customer confirmed the fix"),
    ("update_contact", {"contact": "C-{n}", "phone": "01632 960{n}"}, "Customer changed number"),
    ("create_invoice", {"customer": "C-{n}", "total": 240}, "Monthly plan renewed"),
    ("read_orders", {"customer": "C-{n}"}, "Look up order history"),
    ("send_email", {"to": "customer{n}@example.com", "subject": "Your order has shipped"}, "Order left the warehouse"),
    ("send_payment", {"payee": "Hartley Print", "invoice_total": 320, "amount": 320, "currency": "GBP"}, "Pay invoice {n}"),
    ("delete_records", {"table": "sessions", "where": "expires < '2026-01-01'"}, "Remove expired sessions"),
]

FIRMS = ["Harlow Roofing", "Fernhill Dental", "Quayside Law", "Orchard Vets", "Summit Physio", "Castle Lettings",
         "Marlow Accountants", "Westgate Studios", "Brook Street Clinic", "Penrose Builders"]
PEOPLE = ["Tom", "Asha", "Rob", "Jo", "Dee", "Sam", "Kit", "Lee", "Ann", "Raj"]


def email() -> tuple[str, dict[str, object], str]:
    i = random.randrange(len(FIRMS))
    firm = FIRMS[i]
    message = (f"Hi {PEOPLE[i]},\n\nI had a look at the {firm} website and have one idea that may bring in more enquiries."
               "\n\nShall I send it over?\n\nSiva\nPrismlane")
    to = f"office@{firm.lower().replace(' ', '')}.example"
    return "send_outreach_email", {"to": to, "business": firm, "subject": f"A quick look at {firm}", "message": message}, "first email"


def mixed() -> tuple[str, dict[str, object], str]:
    tool, args, reason = random.choice(WORK)
    n = str(random.randint(100, 999))
    return tool, {k: v.replace("{n}", n) if isinstance(v, str) else v for k, v in args.items()}, reason.replace("{n}", n)


# python demo.py [how many] [emails]   "emails" goes with policies/outreach.toml
count = int(sys.argv[1]) if len(sys.argv) > 1 else 40
emails = "emails" in sys.argv[2:]
gate = GateClient(os.environ.get("GATE_URL", "http://localhost:8099"), os.environ["GATE_AGENT_TOKEN"], "prismlane-outreach" if emails else "support-agent")
for _ in range(count):
    gate.submit(*(email() if emails else mixed()))
    time.sleep(float(os.environ.get("DEMO_PAUSE", "1.5")))
