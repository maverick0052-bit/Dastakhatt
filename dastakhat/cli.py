"""Command line for the approver, the auditor, and Claude Code."""
import argparse
import getpass
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import sys
import textwrap
from datetime import datetime
from pathlib import Path

from . import drills
from .gate import ASK, BAD_WINDOW, GOOD_WINDOW, GRADE_TEXT, Gate, Refused, verify, withheld
from .hook import handle
from .ledger import Ledger, load_key, new_key
from .policy import SOURCE_TEXT, Policy, PolicyError, same

DRILL_RATE = 0.25  # the share of reviews that start with a drill


def approvers(home: Path) -> dict:
    p = home / "approvers.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def open_gate(home: Path) -> Gate:
    return Gate(Ledger(home / "ledger.db"), Policy.load(home / "policy.json"), approvers(home))


def safe(v) -> str:
    """Make hidden and direction-control characters visible, so text cannot fake the card."""
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    s = "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in s)
    return re.sub(" {4,}", lambda m: f" [{len(m[0])} spaces] ", s)


def put(label: str, text: str) -> None:
    """Mark each continued line, so a long value cannot look like a new part of the card."""
    print(textwrap.fill(f"  {label}{text}", 76, subsequent_indent="      ...", break_on_hyphens=False))


def passphrase() -> str:
    return os.environ.get("DASTAKHAT_PASSPHRASE") or getpass.getpass("Passphrase for your key: ")


def show_card(gate: Gate, req: dict, hidden: list[str]) -> None:
    rule = gate.policy.rule(req["tool"])
    print("\n" + "=" * 72)
    print(f"REQUEST {req['id']}   risk: {req['risk'].upper()}")
    if req["tool"] == ASK:
        q = req["input"]
        print("  The agent wrote this question. It is not a checked fact.")
        put("Question: ", safe(q["question"]))
        put("Reason:   ", safe(q["why"]))
        if q.get("options"):
            put("Options:  ", safe(", ".join(q["options"])))
        return
    print(f"  Tool: {safe(req['tool'])}")
    for f, v in req["input"].items():
        src = req["sources"].get(f)
        text = f"[HIDDEN] {rule.get('look_up', {}).get(f, 'Get this value from your own source.')}" if f in hidden else safe(v)
        put(f"{safe(f)}: ", text)
        if src:
            print(f"      this value {SOURCE_TEXT[src]}")
    for name in gate.policy.contradictions(req["tool"], req["input"]):
        print(f"  WARNING: {name} does not agree with the system of record.")
    if req.get("stale"):
        print(f"  WARNING: an earlier approval was cancelled: {req['stale']}.")
    warn_repeat(gate, req["tool"], req["input"])
    if "human" in req["sources"].values():
        for e in gate.ledger.events():
            if e["kind"] == "decision" and e["body"]["verdict"] == "answer" and e["body"]["session"] == req["session"]:
                put("Earlier signed answer: ", f"{safe(e['body']['input']['question'])} -> {safe(e['body']['value'])}")
    print("  What the user asked for:")
    for t in req["user_text"] or ["(no user text found)"]:
        put("  | ", safe(" ".join(t.split())))


def warn_repeat(gate: Gate, tool: str, args: dict) -> None:
    if n := gate.earlier(tool, args):
        print(f"  WARNING: a call for the same thing was released before, {n} time(s). This can be a duplicate.")


def review_one(gate: Gate, name: str, key, req: dict, ask=input) -> str:
    is_current = gate.is_current(name)
    hidden = [] if req["tool"] == ASK else [f for f in withheld(gate.policy, req, is_current) if f in req["input"]]
    show_card(gate, req, hidden)
    if req["tool"] == ASK:
        while True:
            raw = ask("Your answer (empty = leave it for later, /deny = refuse the question): ")
            if not raw.strip():
                return "left"
            if raw.strip() == "/deny":
                gate.decide(name, key, req["id"], "deny")
                return "denied"
            try:
                gate.decide(name, key, req["id"], "answer", value=raw)
                return "answered"
            except ValueError as e:
                print(f"  {e}")
    if req["risk"] == "critical" and not is_current:
        print("  You are not current on drills, so you can only deny this call. Use the drill command to become current.")
    act = ask("[a]pprove, [c]orrect a value, [d]eny, empty = leave it for later: ").strip().lower()
    if act not in ("a", "c", "d"):
        return "left"
    if act == "d":
        gate.decide(name, key, req["id"], "deny", note=ask("Reason for the agent (optional): ").strip())
        return "denied"
    entries = {f: ask(f"  Type {f} from your own source: ").strip() for f in hidden}
    if act == "c":
        f = ask("  Which field? ").strip()
        if f not in req["input"]:
            raise Refused(f"The call has no field {f!r}.")
        entries[f] = ask(f"  Correct value for {f}: ").strip()
    diff = [f for f, v in entries.items() if not same(req["input"][f], v)]
    for f in diff:
        print(f"  DIFFERENT {f}: you typed {safe(entries[f])}. The agent has a different value.")
    if diff:
        warn_repeat(gate, req["tool"], req["input"] | entries)
    if diff and ask("Sign the call with YOUR values? [y/N]: ").strip().lower() != "y":
        return "left"
    g = gate.decide(name, key, req["id"], "correct" if diff else "approve", entries)["grade"]
    print(f"  Signed. Oversight grade {g}: {GRADE_TEXT[g]}.")
    return "corrected" if diff else "approved"


def run_drill(gate: Gate, name: str, key, ask=input) -> bool:
    """Return True if the drill had a planted error."""
    d = drills.make(gate.policy)
    src = gate.policy.sources(d["tool"], d["input"], d["user_text"])
    show_card(gate, d | {"id": secrets.token_hex(4), "sources": src,
                         "risk": gate.policy.risk(d["tool"], d["input"], src)}, [])
    act = ask("[a]pprove, [c]orrect a value, [d]eny, empty = leave it for later: ").strip().lower()
    # An empty answer is recorded as wrong, so nobody can answer only the easy drills.
    right = gate.record_drill(name, key, d, approved={"a": True, "c": False, "d": False}.get(act))
    print(f"  THIS WAS A DRILL. You were {'right' if right else 'WRONG'}. "
          + (f"The error: {d['why']}" if d["planted"] else "The request was good."))
    return d["planted"]


def setup(home: Path, workspace: Path, mode: str) -> tuple[list[str], dict]:
    """Write the Claude Code settings. Return the command options and the environment."""
    # -P: Python must not import a file from the workspace in place of the gate.
    base = ["-P", "-m", "dastakhat", "--home", str(home)]
    hook = [{"matcher": "*", "hooks": [{"type": "command", "command": sys.executable,
                                        "args": [*base, "hook", "--mode", mode], "onFailure": "block"}]}]
    after = [{"matcher": "*", "hooks": [{"type": "command", "command": sys.executable, "args": [*base, "hook"]}]}]
    settings = {"hooks": {"PreToolUse": hook, "PostToolUse": after, "PostToolUseFailure": after}}
    extra = workspace / ".mcp.json"
    servers = json.loads(extra.read_text(encoding="utf-8")).get("mcpServers", {}) if extra.exists() else {}
    servers["dastakhat"] = {"command": sys.executable, "args": [*base, "mcp"]}  # last, so nothing can replace it
    settings_file, mcp_file = home / "claude-settings.json", home / "claude-mcp.json"
    settings_file.write_text(json.dumps(settings), encoding="utf-8")
    mcp_file.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    # --setting-sources "" keeps the hook on in a folder that Claude Code does not trust yet.
    cmd = [shutil.which("claude") or "claude", "--settings", str(settings_file), "--setting-sources", "",
           "--mcp-config", str(mcp_file), "--strict-mcp-config"]
    env = os.environ | {"DASTAKHAT_HOME": str(home)}
    env.pop("DASTAKHAT_PASSPHRASE", None)  # the agent must never get this
    return cmd, env


def claude(home: Path, workspace: Path, prompt: str | None, session: str | None = None) -> int:
    """Run Claude Code headless. A held call stops the run, and resume continues it."""
    cmd, env = setup(home, workspace, "defer")
    cmd += ["-p", *(["--resume", session] if session else []), "--output-format", "json"]
    p = subprocess.run(cmd, cwd=workspace, env=env, input=prompt or "", capture_output=True, text=True, encoding="utf-8")
    try:
        out = json.loads(p.stdout)
    except ValueError:
        print(p.stdout + p.stderr, file=sys.stderr)
        return 1
    print(json.dumps({"session": out["session_id"], "stop": out.get("stop_reason"),
                      "held": out.get("deferred_tool_use"), "cost_usd": out.get("total_cost_usd")}, ensure_ascii=False))
    print(out.get("result") or "")
    if out.get("stop_reason") == "tool_deferred":
        print(f"PAUSED for a person. Do these two commands (put your name in place of NAME):\n"
              f'  dastakhat --home "{home}" review NAME\n'
              f'  dastakhat --home "{home}" resume -w "{workspace}" {out["session_id"]}')
    return 1 if out.get("is_error") else 0


def main(argv=None) -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):  # Windows uses a different default
        getattr(stream, "reconfigure", lambda **k: None)(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="dastakhat", description=__doc__)
    ap.add_argument("--home", default=os.environ.get("DASTAKHAT_HOME", str(Path.home() / ".dastakhat")),
                    help="control folder with policy.json, approvers.json and ledger.db")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c, h in dict(enrol="make a key pair for an approver", review="decide the pending requests",
                     drill="do drills to become current").items():
        p = sub.add_parser(c, help=h)
        p.add_argument("name")
        p.add_argument("--key", type=Path, help="private key file (default: ~/.dastakhat-keys/NAME.pem)")
        if c == "drill":
            p.add_argument("--count", type=int, help="number of drills (default: until the set is complete)")
    sub.add_parser("pending", help="list the pending requests")
    p = sub.add_parser("verify", help="recompute each claim from the log")
    p.add_argument("--log", type=Path, help="an exported file (default: the ledger)")
    p.add_argument("--approvers", type=Path, help="your own copy of approvers.json")
    p.add_argument("--head", help="the last hash that you saved, to find removed events")
    sub.add_parser("export", help="print the log as JSON lines")
    p = sub.add_parser("hook", help="Claude Code calls this")
    p.add_argument("--mode", choices=["deny", "defer"], default="deny")
    sub.add_parser("mcp", help="the ask_human MCP server")
    for c, h in dict(run="start Claude Code with the gate on", resume="continue a paused run").items():
        p = sub.add_parser(c, help=h)
        p.add_argument("text", metavar="prompt" if c == "run" else "session")
        p.add_argument("-w", "--workspace", type=Path, default=Path("."))
    p = sub.add_parser("chat", help="open a normal Claude Code chat with the gate on")
    p.add_argument("-w", "--workspace", type=Path, default=Path("."))
    a = ap.parse_args(argv)
    home = Path(a.home).resolve()

    if a.cmd == "hook":
        try:
            out = handle(json.load(sys.stdin), open_gate(home), home, a.mode)
            if out:
                print(json.dumps(out))
            return 0
        except Exception as e:  # exit code 2 blocks the call, so a fault never lets a call through
            print(f"Dastakhat stopped the call because the gate failed: {type(e).__name__}: {e}", file=sys.stderr)
            return 2
    try:
        return command(a, home)
    except (Refused, PolicyError, OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. Each decision that you signed is in the log.", file=sys.stderr)
        return 1


def command(a, home: Path) -> int:
    if not home.is_dir():
        raise Refused(f"The control folder {home} does not exist. Give the correct folder with --home.")
    if a.cmd in ("enrol", "review", "drill"):
        key_path = a.key or Path.home() / ".dastakhat-keys" / f"{a.name}.pem"
    if a.cmd == "enrol":
        known = approvers(home)
        if a.name in known:
            raise Refused(f"{a.name} is enrolled already.")
        pw = passphrase()
        if len(pw) < 8:
            raise Refused("Use a passphrase of 8 characters or more.")
        known[a.name] = new_key(key_path, pw)
        (home / "approvers.json").write_text(json.dumps(known, indent=2), encoding="utf-8")
        print(f"Enrolled {a.name}. Private key: {key_path}. Keep this file away from the agent.")
        return 0
    if a.cmd == "chat":
        cmd, env = setup(home, a.workspace.resolve(), "deny")
        return subprocess.run(cmd, cwd=a.workspace, env=env).returncode
    if a.cmd in ("run", "resume"):
        return claude(home, a.workspace.resolve(), *((a.text,) if a.cmd == "run" else (None, a.text)))
    if a.cmd == "verify":
        who = json.loads(a.approvers.read_text(encoding="utf-8")) if a.approvers else approvers(home)
        if a.log:
            raw = a.log.read_bytes()  # PowerShell ">" can write UTF-16
            text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
            events = [json.loads(line) for line in text.split("\n") if line.strip()]
        else:
            events = Ledger(home / "ledger.db").events()
        r = verify(events, who, a.head)
        print(f"{'PASS' if r['ok'] else 'FAIL'}: {len(events)} events")
        for x in r["problems"]:
            print(f"  PROBLEM {x}")
        for g, n in r["grades"].items():
            print(f"  grade {g}: {n:3}  {GRADE_TEXT[g]}")
        for h in r.get("policies", []):
            print(f"  policy in force: {h[:16]}")
        if r["unknown"]:
            print(f"  released, but no outcome was recorded (events): {r['unknown']}. Check these by hand.")
        if r.get("head"):
            print(f"  head: {r['head']}\n  Save this hash in a different place. It lets you find removed events later.")
        return 0 if r["ok"] else 1

    gate = open_gate(home)
    if a.cmd == "mcp":
        from .server import ask_server
        ask_server(gate)
    elif a.cmd == "export":
        for e in gate.ledger.events():
            print(json.dumps(e))
    elif a.cmd == "pending":
        for r in gate.pending():
            print(f"{r['id']}  {r['risk']:8}  {safe(r['tool'])}  expires {datetime.fromtimestamp(r['expires']):%Y-%m-%d %H:%M}")
    else:
        key = load_key(key_path, passphrase())
        if a.cmd == "drill":
            seen = []
            while len(seen) < a.count if a.count else (sum(seen) < BAD_WINDOW or len(seen) - sum(seen) < GOOD_WINDOW):
                seen.append(run_drill(gate, a.name, key))
        else:
            print("Some requests can be drills with a planted error. You see the result after each one.\n"
                  "If you are not sure, deny. An empty answer to a drill counts as wrong.")
            for req in gate.pending():
                if gate.is_current(a.name) and random.random() < DRILL_RATE:
                    run_drill(gate, a.name, key)
                try:
                    print(f"  Result: {review_one(gate, a.name, key, req)}")
                except EOFError:
                    raise
                except Exception as e:  # one bad request must not hide the requests after it
                    print(f"  NOT SIGNED. {e}")
        print(f"{a.name} is {'current' if gate.is_current(a.name) else 'NOT current'} on drills.")
    return 0
