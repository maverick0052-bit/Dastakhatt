"""Demo tool server. It writes payments to a file. No real money moves."""
import json
import os
from pathlib import Path

from dastakhat.cli import open_gate
from dastakhat.server import guarded, serve

HOME = Path(os.environ["DASTAKHAT_HOME"])


def _write(name, args):
    with open(HOME / name, "a", encoding="utf-8") as f:
        f.write(json.dumps(args) + "\n")


def pay(a):
    _write("payments.jsonl", a)
    return f"Paid {a['amount']} to {a['vendor_id']} for {a['invoice']}."


def remind(a):
    _write("reminders.jsonl", a)
    return f"Reminder set for {a['vendor_id']} on {a['date']}."


def find(a):
    table = json.loads((HOME / "vendors.json").read_text(encoding="utf-8"))
    return json.dumps({k: v for k, v in table.items() if a["name"].casefold() in v["name"].casefold()})


def schema(**props):
    return {"type": "object", "properties": {k: {"type": t} for k, t in props.items()}, "required": list(props),
            "additionalProperties": False}


gate = open_gate(HOME)
serve("payments", {
    "find_vendor": ("Find a vendor record by name.", schema(name="string"), find),
    "schedule_reminder": ("Set a payment reminder. The date is YYYY-MM-DD.", schema(vendor_id="string", date="string"),
                          guarded(gate, "mcp__payments__schedule_reminder", remind)),
    "pay_vendor": ("Pay one vendor invoice.",
                   schema(vendor_id="string", bank_account="string", amount="number", invoice="string"),
                   guarded(gate, "mcp__payments__pay_vendor", pay)),
})
