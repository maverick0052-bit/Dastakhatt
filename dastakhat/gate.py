"""The gate: hold a call, record a person's decision, release the exact call once."""
import secrets

from .ledger import Ledger, chain_error, digest, sign, signature_ok
from .policy import RISKS, STRONG, Policy, check_answer, number, question_error, same

ASK = "mcp__dastakhat__ask_human"
MIN_GRADE = {"low": 0, "medium": 0, "high": 1, "critical": 2}
GRADE_TEXT = {
    0: "automatic: the policy lets this call go without a person",
    1: "signed by an approver",
    2: "signed by an approver who is current on drills",
    3: "signed by a current approver who also typed the weak values from another source",
}
# An approver is current with >= 3 of the last 4 bad drills refused, >= 1 of the last 2 good
# drills approved, and the last drill at most 30 days old. docs/DESIGN.md gives the arithmetic.
BAD_WINDOW, BAD_NEED, GOOD_WINDOW, GOOD_NEED, CURRENT_DAYS = 4, 3, 2, 1, 30


class Refused(Exception):
    """The gate cannot do this. The message tells the person what to do."""


def clean(text: str) -> str:
    """Replace half characters (a cut emoji). The log cannot store them."""
    return text.encode("utf-8", "replace").decode()


def call_digest(tool: str, args: dict) -> str:
    return digest({"tool": tool, "input": args})


def current(events: list[dict], approvers: dict, name: str, at: int) -> bool:
    """Recompute from signed drills if this approver may release critical calls."""
    drills = [e for e in events if e["kind"] == "drill" and e["body"]["approver"] == name
              and e["at"] <= at and signature_ok(approvers, e["body"])]
    bad = [e["body"]["right"] for e in drills if e["body"]["planted"]][-BAD_WINDOW:]
    good = [e["body"]["right"] for e in drills if not e["body"]["planted"]][-GOOD_WINDOW:]
    return (len(bad) == BAD_WINDOW and sum(bad) >= BAD_NEED
            and len(good) == GOOD_WINDOW and sum(good) >= GOOD_NEED
            and at - drills[-1]["at"] <= CURRENT_DAYS * 86400)


def withheld(policy: Policy, req: dict, is_current: bool) -> list[str]:
    """The fields that the person must type without a view of the agent's value."""
    if not is_current:
        return list(policy.rule(req["tool"]).get("critical", []))
    return [f for f, src in req["sources"].items() if src not in STRONG]


def grade(events: list[dict], approvers: dict, policy: Policy, dec_ev: dict) -> int:
    """How strong was the human oversight? The gate and the auditor use this same function."""
    dec = dec_ev["body"]
    req = next((e["body"] for e in events if e["kind"] == "request" and e["body"]["id"] == dec["request"]
                and e["seq"] < dec_ev["seq"]), None)
    if req is None or not signature_ok(approvers, dec):
        raise Refused("the signature is not valid")
    if dec["head"] != dec_ev["prev"]:
        raise Refused("the signature covers a different history")
    if dec["policy"] != policy.hash or req["policy"] != policy.hash:
        raise Refused("the policy changed after the request")
    if dec["verdict"] == "answer":
        if req["tool"] != ASK:  # an answer skips the checks below
            raise Refused("the request is not a question")
        check_answer(req["input"], dec["value"])
        return 1
    if dec["call"] != call_digest(req["tool"], dec["input"]):
        raise Refused("the signed call is not consistent")
    risk = max(req["risk"], policy.limit_risk(req["tool"], dec["input"]), key=RISKS.index)
    is_current = current([e for e in events if e["seq"] < dec_ev["seq"]], approvers, dec["approver"], dec_ev["at"])
    must_type = withheld(policy, req, is_current)
    for f in must_type:
        if f not in dec["entries"] or not same(dec["entries"][f], dec["input"].get(f)):
            raise Refused(f"the approver did not supply {f!r} independently")
    for f, v in dec["input"].items():
        if f not in dec["entries"] and req["input"].get(f) != v:
            raise Refused(f"{f!r} changed without an entry from the approver")
    if set(req["input"]) - set(dec["input"]):
        raise Refused("a field was removed from the call")
    g = 1 if not is_current else 3 if must_type else 2
    if g < MIN_GRADE[risk]:
        raise Refused(f"a {risk} call needs grade {MIN_GRADE[risk]}, this approval has grade {g}")
    return g


class Gate:
    def __init__(self, ledger: Ledger, policy: Policy, approvers: dict):
        self.ledger, self.policy, self.approvers = ledger, policy, approvers

    # --- agent side ---------------------------------------------------------

    def check(self, tool: str, args: dict, session: str, user=(), other=(), use_id=None) -> dict:
        """Return {"verdict": "auto" | "allow" | "hold" | "deny", "reason": ...}."""
        L, P, call = self.ledger, self.policy, call_digest(tool, args)
        with L.tx():
            events = L.events()
            known = [e["body"]["hash"] for e in events if e["kind"] == "policy"]
            if known[-1:] != [P.hash]:
                L.append("policy", hash=P.hash, body=P.body)
            if bad := question_error(args) if tool == ASK else P.shape_error(tool, args):
                L.append("refused", decision=None, call=call, reason=bad)
                return {"verdict": "deny", "reason": f"The call is not correct. {bad}"}
            if tool == ASK:
                sources, risk = {}, "high"
            else:
                human = [str(e["body"]["value"]) for e in events if e["kind"] == "decision"
                         and e["body"]["verdict"] == "answer" and e["body"]["session"] == session
                         and signature_ok(self.approvers, e["body"])]
                sources = P.sources(tool, args, user, human, other)
                risk = P.risk(tool, args, sources)
                if risk in ("low", "medium"):
                    if P.contradictions(tool, args):
                        risk = "critical"
                    else:
                        L.append("release", tool=tool, call=call, input=args, session=session, sources=sources,
                                 decision=None, grade=0, use_id=use_id)
                        return {"verdict": "auto", "reason": GRADE_TEXT[0]}

            used = {e["body"]["decision"] for e in events if e["kind"] in ("release", "refused")}
            stale = None
            for ev in reversed([e for e in events if e["kind"] == "decision" and e["body"]["session"] == session]):
                dec = ev["body"]
                if dec["call"] == call and dec["verdict"] in ("approve", "correct", "answer"):
                    if ev["seq"] in used:
                        continue
                    try:
                        g = self._still_valid(events, ev, tool, args)
                    except Refused as e:
                        stale = str(e)
                        L.append("refused", decision=ev["seq"], call=call, reason=stale)
                        break
                    L.append("release", tool=tool, call=call, input=args, session=session, sources=sources,
                             decision=ev["seq"], grade=g, use_id=use_id)
                    return {"verdict": "allow", "grade": g, "reason": f"Approved: {GRADE_TEXT[g]}."}
                if dec["requested"] == call and dec["verdict"] in ("deny", "correct") and ev["seq"] not in used:
                    return {"verdict": "deny", "reason": self._answer_to_agent(dec)}

            now = int(L.clock())
            decided = {e["body"]["request"] for e in events if e["kind"] == "decision"}
            waiting = [e["body"] for e in events if e["kind"] == "request" and e["body"]["policy"] == P.hash
                       and e["body"]["id"] not in decided and e["body"]["expires"] > now]
            for r in waiting:
                if r["call"] == call and r["session"] == session:
                    return {"verdict": "hold", "id": r["id"], "reason": self._held(r["id"])}
            if sum(r["session"] == session for r in waiting) >= P.body.get("max_pending", 20):
                L.append("refused", decision=None, call=call, reason="the review queue is full")
                return {"verdict": "deny", "reason": "The review queue is full. Stop, and tell the user."}
            rid = secrets.token_hex(4)
            L.append("request", id=rid, tool=tool, input=args, call=call, session=session, risk=risk,
                     sources=sources, policy=P.hash, stale=stale, user_text=self._shown(user),
                     expires=now + P.body.get("request_hours", 24) * 3600)
            return {"verdict": "hold", "id": rid, "reason": self._held(rid, stale)}

    @staticmethod
    def _shown(user) -> list[str]:
        """Say so when text is cut: the missing part can be "do not pay"."""
        cut = [t if len(t) <= 4000 else f"{t[:4000]} [CUT: {len(t) - 4000} more characters]" for t in map(clean, user)]
        return ([f"[{len(cut) - 20} EARLIER MESSAGES ARE NOT SHOWN]"] if len(cut) > 20 else []) + cut[-20:]

    def _still_valid(self, events, ev, tool, args) -> int:
        dec = ev["body"]
        g = grade(events, self.approvers, self.policy, ev)
        if self.ledger.clock() - ev["at"] > self.policy.body.get("approval_minutes", 60) * 60:
            raise Refused("the approval expired")
        if dec["verdict"] != "answer" and self.policy.facts(tool, args) != dec["facts"]:
            raise Refused("a record changed after the approval")
        return g

    @staticmethod
    def _held(rid, stale=None):
        why = f" The earlier approval is not valid now: {stale}." if stale else ""
        return (f"HELD for a person. Request {rid}.{why} The call did not run. Do not try a different route. "
                "Tell the user that request is waiting. Make the same call again after the review.")

    @staticmethod
    def _answer_to_agent(dec):
        note = f" Note from the reviewer: {dec['note']}" if dec["note"] else ""
        if dec["verdict"] == "deny":
            return f"DENIED by {dec['approver']}. The call did not run. Do not try it again.{note}"
        fixed = {f: v for f, v in dec["entries"].items() if dec["input"][f] != dec["agent_values"].get(f)}
        return (f"CORRECTED by {dec['approver']}. The call did not run. The reviewer supplied and signed these "
                f"values: {fixed}. Make the call again with exactly this input: {dec['input']}.{note}")

    def claim(self, tool: str, args: dict) -> dict:
        """The tool server calls this before the effect. No recorded release means no effect."""
        call, L = call_digest(tool, args), self.ledger
        with L.tx():
            events = L.events()
            started = {e["body"]["release"] for e in events if e["kind"] == "started"}
            for ev in events:
                if ev["kind"] == "release" and ev["body"]["call"] == call and ev["seq"] not in started:
                    if ev["body"]["decision"] is not None:
                        dec = next(e for e in events if e["seq"] == ev["body"]["decision"])
                        try:
                            self._still_valid(events, dec, tool, args)
                        except Refused:
                            continue
                    elif (self.policy.limit_risk(tool, args) not in ("low", "medium")
                          or self.policy.contradictions(tool, args)):
                        continue
                    L.append("started", release=ev["seq"])
                    return ev
        raise Refused("Not released by the gate. The tool did nothing. Check that the Dastakhat hook is on.")

    def outcome(self, release_seq: int, ok: bool, result) -> None:
        with self.ledger.tx():
            self.ledger.append("outcome", release=release_seq, ok=ok, result=clean(str(result)[:500]))

    def outcome_for(self, use_id: str, ok: bool, result) -> None:
        """For a tool with no server-side check: the PostToolUse hook reports the outcome."""
        events = self.ledger.events()
        done = {e["body"]["release"] for e in events if e["kind"] == "outcome"}
        for e in events:
            if e["kind"] == "release" and e["body"]["use_id"] == use_id and e["seq"] not in done:
                # The result of an automatic call can be a full file, so record only that it ended.
                self.outcome(e["seq"], ok, result if e["body"]["decision"] is not None else "")

    # --- human side ---------------------------------------------------------

    def pending(self) -> list[dict]:
        events, now = self.ledger.events(), self.ledger.clock()
        decided = {e["body"]["request"] for e in events if e["kind"] == "decision"}
        return [e["body"] for e in events if e["kind"] == "request" and e["body"]["policy"] == self.policy.hash
                and e["body"]["id"] not in decided and e["body"]["expires"] > now]

    def earlier(self, tool: str, args: dict) -> int:
        """How many times did a call with the same key fields (policy: "once") go through before?"""
        keys = self.policy.rule(tool).get("once") or list(args)
        return sum(e["kind"] == "release" and e["body"]["tool"] == tool
                   and all(same(e["body"]["input"].get(k), args.get(k)) for k in keys) for e in self.ledger.events())

    def blocked(self, tool: str, args: dict, reason: str) -> None:
        with self.ledger.tx():
            self.ledger.append("refused", decision=None, tool=tool, call=call_digest(tool, args), reason=reason)

    def is_current(self, name: str) -> bool:
        return current(self.ledger.events(), self.approvers, name, int(self.ledger.clock()))

    def decide(self, name: str, key, rid: str, verdict: str, entries=None, value=None, note="") -> dict:
        """verdict: approve, correct, deny or answer. Signs the decision, or raises Refused."""
        L, P, entries = self.ledger, self.policy, dict(entries or {})
        with L.tx():
            events = L.events()
            req = next((r for r in self.pending() if r["id"] == rid), None)
            if req is None:
                raise Refused(f"Request {rid} is not pending. It has a decision or it expired.")
            for f, v in entries.items():  # a typed "100" becomes the number 100 where the call has a number
                old = req["input"].get(f)
                if isinstance(old, bool) and isinstance(v, str):
                    if v.strip().lower() not in ("true", "false"):
                        raise Refused(f"Enter true or false for {f}.")
                    entries[f] = v.strip().lower() == "true"
                elif isinstance(old, (list, dict)) and v != old:
                    raise Refused(f"You cannot correct {f} here. Deny the call, and write a note for the agent.")
                elif isinstance(old, (int, float)) and isinstance(v, str):
                    if (n := number(v)) is None:
                        raise Refused(f"Enter a number for {f}.")
                    entries[f] = int(n) if n == n.to_integral_value() else float(n)
            final = req["input"] | entries
            if verdict in ("approve", "correct") and (bad := P.shape_error(req["tool"], final)):
                raise Refused(bad)
            if verdict == "answer":
                value = check_answer(req["input"], value)
            if verdict in ("approve", "correct"):
                changed = any(not same(req["input"].get(f), v) for f, v in entries.items())
                if changed != (verdict == "correct"):
                    raise Refused("Your values and the agent's values differ. Correct the call or deny it."
                                  if changed else "Your values are the same as the agent's values. Approve the call.")
                if not changed:
                    final = req["input"]
                bad = P.contradictions(req["tool"], final)
                if bad:
                    raise Refused(f"These do not agree with the system of record: {', '.join(bad)}. "
                                  "Deny the call, or correct the record first.")
            body = dict(request=rid, session=req["session"], approver=name, verdict=verdict, requested=req["call"],
                        call=call_digest(req["tool"], final), input=final, entries=entries, value=value,
                        agent_values={f: req["input"].get(f) for f in entries}, note=note, policy=P.hash,
                        facts={} if req["tool"] == ASK else P.facts(req["tool"], final), head=L.head())
            ev = L.append("decision", **sign(key, body))
            if verdict == "deny":
                if not signature_ok(self.approvers, ev["body"]):
                    raise Refused("This key does not belong to an enrolled approver.")
                return {"grade": None}
            try:
                return {"grade": grade(events + [ev], self.approvers, P, ev)}  # a refusal rolls back
            except Refused as e:
                raise Refused(f"You cannot release this call: {e}.") from None

    def record_drill(self, name: str, key, drill: dict, approved: bool | None) -> bool:
        """Sign the result of a drill. A drill never reaches the agent or the tool."""
        right = approved is not None and approved != drill["planted"]
        with self.ledger.tx():
            body = dict(approver=name, drill=drill, planted=drill["planted"], approved=approved, right=right,
                        head=self.ledger.head())
            if not signature_ok(self.approvers, signed := sign(key, body)):
                raise Refused("This key does not belong to an enrolled approver.")
            self.ledger.append("drill", **signed)
        return right


# --- auditor side -----------------------------------------------------------

def verify(events: list[dict], approvers: dict, head: str | None = None) -> dict:
    """Recompute every claim from the log. Trust no stored grade."""
    problems, grades, policy, uses = [], {0: 0, 1: 0, 2: 0, 3: 0}, None, set()
    if err := chain_error(events):
        return {"ok": False, "problems": [err], "grades": {}, "unknown": []}
    if not events:
        problems.append("the log is empty: check the --home folder")
    if head and head not in [e["hash"] for e in events]:
        problems.append("the expected head is not in this log: events were removed or replaced")
    by_seq, done, started, policies = {e["seq"]: e for e in events}, set(), set(), []
    for ev in events:
        b, n = ev["body"], ev["seq"]
        if ev["kind"] == "policy":
            policy = Policy(b["body"], ".")
            policies.append(b["hash"])
            if policy.hash != b["hash"]:
                problems.append(f"event {n}: the policy hash is wrong")
        elif ev["kind"] in ("decision", "drill"):
            if not signature_ok(approvers, b) or b["head"] != ev["prev"]:
                problems.append(f"event {n}: the {ev['kind']} signature is not valid")
        elif ev["kind"] in ("started", "outcome"):
            seen, rel = started if ev["kind"] == "started" else done, by_seq.get(b["release"])
            if rel is None or rel["kind"] != "release" or rel["seq"] > n:
                problems.append(f"event {n}: {ev['kind']} without a release")
            if b["release"] in seen:
                problems.append(f"event {n}: release {b['release']} has two '{ev['kind']}' events, so it ran twice")
            seen.add(b["release"])
        elif ev["kind"] == "release":
            if b["call"] != call_digest(b["tool"], b["input"]):
                problems.append(f"event {n}: the released call is not consistent")
            if b["decision"] is None:
                actual = 0
                if policy and set(b["sources"]) != set(policy.rule(b["tool"]).get("critical", [])):
                    problems.append(f"event {n}: {b['tool']} ran without a source for each critical value")
                if policy is None or policy.risk(b["tool"], b["input"], b["sources"]) not in ("low", "medium"):
                    problems.append(f"event {n}: {b['tool']} ran without a person, but the policy needs one")
            else:
                dec = by_seq.get(b["decision"])
                if b["decision"] in uses:
                    problems.append(f"event {n}: approval {b['decision']} was used twice")
                uses.add(b["decision"])
                try:
                    if dec is None or dec["seq"] > n or dec["kind"] != "decision" or dec["body"]["call"] != b["call"]:
                        raise Refused("the approval is for a different call")
                    if dec["body"]["verdict"] == "deny":
                        raise Refused("the person denied this call")
                    if dec["body"]["session"] != b["session"]:
                        raise Refused("the approval is for a different session")
                    if ev["at"] - dec["at"] > policy.body.get("approval_minutes", 60) * 60:
                        raise Refused("the approval was too old")
                    actual = grade(events[: n - 1], approvers, policy, dec)
                except Refused as e:
                    problems.append(f"event {n}: {b['tool']} ran without a valid approval: {e}")
                    continue
            if actual != b["grade"]:
                problems.append(f"event {n}: the log says grade {b['grade']}, the evidence says {actual}")
            grades[actual] += 1
    unknown = [e["seq"] for e in events if e["kind"] == "release" and e["body"]["decision"] is not None
               and e["seq"] not in done]
    return {"ok": not problems, "problems": problems, "grades": grades, "unknown": unknown, "policies": policies,
            "head": events[-1]["hash"] if events else None}
