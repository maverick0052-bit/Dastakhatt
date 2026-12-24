"""The policy, and the uncertainty check that finds where each value came from."""
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .ledger import digest

RISKS = ["low", "medium", "high", "critical"]
STRONG = {"record", "user", "human"}  # every other source is weak
SOURCE_TEXT = {
    "record": "matches the system of record",
    "user": "is in the user's own request",
    "human": "is in a signed human answer",
    "conflict": "does NOT match the system of record",
    "unverified": "is only in text that the agent read",
    "invented": "is not in any text that the agent received",
}


class PolicyError(ValueError):
    pass


def number(v) -> Decimal | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        d = Decimal(str(v).replace(",", "").strip())
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def _text(v) -> str:
    return " ".join(str(v).split()).casefold()


def same(a, b) -> bool:
    """Numbers compare as numbers. Digit strings (account numbers) compare as text."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        x, y = number(a), number(b)
        return x is not None and x == y
    return _text(a) == _text(b)


def found_in(value, texts) -> bool:
    if value is None:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        want = number(value)
        return any(
            number(tok.rstrip(".,")) == want for t in texts for tok in re.findall(r"(?<![\w.,/-])\d[\d,.]*(?![\w/-])", t)
        )
    needle = _text(value)
    return bool(needle) and any(re.search(rf"(?<![\w.,/-]){re.escape(needle)}(?![\w/-]|[.,]\w)", _text(t)) for t in texts)


class Policy:
    def __init__(self, body: dict, root: Path):
        self.body, self.root, self.hash = body, Path(root), digest(body)
        self.tools = body["tools"]
        for name, r in self.tools.items():
            if r.get("risk") not in RISKS:
                raise PolicyError(f"policy: tool {name!r} needs a risk from {RISKS}")

    @classmethod
    def load(cls, path: Path):
        return cls(json.loads(Path(path).read_text(encoding="utf-8")), Path(path).parent)

    def rule(self, tool: str) -> dict:
        # A tool that is not listed always goes to a person.
        return self.tools.get(tool, {"risk": "high"})

    def shape_error(self, tool: str, args: dict) -> str | None:
        """Each argument must be in the policy, with the correct format. This stops part values and extra text."""
        spec = self.rule(tool).get("args")
        if spec is None:
            return None
        if set(args) != set(spec):
            return f"The call must have exactly these arguments: {', '.join(spec)}."
        for f, pattern in spec.items():
            v = args[f]
            if pattern == "number":
                ok = isinstance(v, (int, float)) and number(v) is not None
            else:
                ok = isinstance(v, str) and re.fullmatch(pattern, v)
            if not ok:
                return f"The value of {f} must have this format: {pattern}."
        return None

    def limit_risk(self, tool: str, args: dict) -> str:
        """The risk from the policy alone: the base risk, or critical above a limit."""
        rule = self.rule(tool)
        for field, limit in rule.get("limits", {}).items():
            n = number(args.get(field))
            if n is None or n > limit:
                return "critical"
        return rule["risk"]

    def _record(self, spec: dict, args: dict):
        table = json.loads((self.root / spec["file"]).read_text(encoding="utf-8"))
        return table.get(str(args.get(spec["key"])), {}).get(spec["field"])

    def facts(self, tool: str, args: dict) -> dict:
        """Read the records that this call depends on, now."""
        rule = self.rule(tool)
        specs = rule.get("records", {}) | rule.get("premises", {})
        return {name: self._record(spec, args) for name, spec in specs.items()}

    def contradictions(self, tool: str, args: dict) -> list[str]:
        rule, facts, bad = self.rule(tool), self.facts(tool, args), []
        for name in rule.get("records", {}):
            if facts[name] is None or not same(facts[name], args.get(name)):
                bad.append(name)
        for name, spec in rule.get("premises", {}).items():
            if facts[name] != spec["must"]:
                bad.append(name)
        return bad

    def sources(self, tool: str, args: dict, user=(), human=(), other=()) -> dict:
        """For each critical field, say where its value came from."""
        rule, facts, out = self.rule(tool), self.facts(tool, args), {}
        for f in rule.get("critical", []):
            v = args.get(f)
            if f in rule.get("records", {}):
                out[f] = "record" if facts[f] is not None and same(facts[f], v) else "conflict"
            elif found_in(v, user):
                out[f] = "user"
            elif found_in(v, human):
                out[f] = "human"
            else:
                out[f] = "unverified" if found_in(v, other) else "invented"
        return out

    def risk(self, tool: str, args: dict, sources: dict) -> str:
        """Uncertainty can increase the risk. It can never decrease it."""
        risk = self.limit_risk(tool, args)
        weak = set(sources.values()) - STRONG
        if weak and RISKS.index(risk) < RISKS.index("high"):
            risk = "high"
        if weak & {"conflict", "invented"}:
            risk = "critical"
        return risk


def question_error(q: dict) -> str | None:
    """Check the agent's question before it goes in the queue."""
    if not all(isinstance(q.get(k), str) and q[k].strip() for k in ("question", "why")):
        return "Give a question and a reason as text."
    if q.get("type") not in ("text", "number", "choice"):
        return "The type must be text, number or choice."
    if any(q.get(k) is not None and not (isinstance(q[k], (int, float)) and number(q[k]) is not None) for k in ("min", "max")):
        return "min and max must be numbers."
    options = q.get("options")
    if options is not None and not (isinstance(options, list) and all(isinstance(o, str) for o in options)):
        return "options must be a list of text values."
    if q["type"] == "choice" and not options:
        return "A choice question needs options."
    return None


def check_answer(q: dict, raw):
    """Check a person's typed answer against the question. Return the clean value."""
    kind = q.get("type", "text")
    if kind == "number":
        n = number(raw)
        if n is None:
            raise ValueError("Enter a number.")
        if q.get("min") is not None and n < number(q["min"]):
            raise ValueError(f"The minimum is {q['min']}.")
        if q.get("max") is not None and n > number(q["max"]):
            raise ValueError(f"The maximum is {q['max']}.")
        return int(n) if n == n.to_integral_value() else float(n)
    text = str(raw).strip()
    if not text:
        raise ValueError("Enter a value.")
    if kind == "choice" and text not in [o.strip() for o in q.get("options", [])]:
        raise ValueError(f"Enter one of: {', '.join(q.get('options', []))}.")
    return text
