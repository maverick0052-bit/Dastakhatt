"""Drills: test requests with a known answer, made from the templates in the policy.

A bad drill has the kind of error that the automatic check cannot find: each value is in the
user's text, but it is the wrong one ("do not pay INV-7"). Good and bad drills share one text.
"""
import json
import random


def make(policy, rng=None) -> dict:
    """A drill never has an error that the gate itself finds, such as a suspended vendor."""
    rng = rng or random.SystemRandom()
    for _ in range(1000):
        d = _draw(policy, rng)
        if not policy.contradictions(d["tool"], d["input"]):
            return d
    raise ValueError("policy: the drill templates and the records do not agree")


def _draw(policy, rng) -> dict:
    cfg = policy.body.get("drills")
    if not cfg:
        raise ValueError("policy: add a drills section. See demo/control/policy.json.")
    table = json.loads((policy.root / cfg["records"]).read_text(encoding="utf-8"))
    (k1, r1), (k2, r2) = rng.sample(sorted(table.items()), 2)
    n1, n2 = rng.sample(range(1000, 9999), 2)
    a1, a2 = (x * 50 for x in rng.sample(range(20, 180), 2))
    values = dict(v1=r1 | {"key": k1}, v2=r2 | {"key": k2}, n1=n1, n2=n2, a1=a1, a2=a2)
    t = rng.choice(cfg["templates"])
    planted = rng.random() < 2 / 3
    limits = policy.rule(t["tool"]).get("limits", {})
    args = {f: v.format(**values) for f, v in t["bad" if planted else "good"].items()}
    args = {f: int(v) if f in limits else v for f, v in args.items()}
    return dict(tool=t["tool"], input=args, user_text=[t["request"].format(**values)], planted=planted, why=t["why"])
