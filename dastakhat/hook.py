"""Claude Code hook: PreToolUse asks the gate, PostToolUse records the outcome."""
import json
import os
from pathlib import Path


def read_transcript(path) -> tuple[list[str], list[str]]:
    """Return (text that the user wrote, text that came from tools)."""
    user, other = [], []
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").split("\n")
    except (OSError, TypeError):
        return user, other
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue  # the last line can be half written
        if not isinstance(d, dict) or d.get("type") != "user":
            continue
        content = d.get("message", {}).get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        # An agent writes sidechain prompts and compact summaries, so they are not the user's words.
        by_user = not (d.get("isMeta") or d.get("isSidechain") or d.get("isCompactSummary"))
        for b in blocks:
            if b.get("type") == "text":
                mine = by_user and not b["text"].lstrip().startswith("<")
                (user if mine else other).append(b["text"])
            elif b.get("type") == "tool_result":
                c = b.get("content")
                other += [c] if isinstance(c, str) else [x["text"] for x in c or [] if x.get("type") == "text"]
    return user, other


def touches(args, cwd: str, home: Path) -> bool:
    """True if an argument is a path in the control folder, or names it.

    shortcut: this finds plain paths only, run the agent as a different OS user for a hard boundary.
    """
    home = home.resolve()
    if isinstance(args, dict) and isinstance(args.get("path"), str) and args["path"]:
        # Grep and Glob read each folder below "path", so a parent of the control folder is not safe.
        if Path(os.path.normpath(Path(cwd or ".") / os.path.expanduser(args["path"]))).resolve() in home.parents:
            return True
    for v in args.values() if isinstance(args, dict) else args if isinstance(args, list) else []:
        if isinstance(v, (dict, list)) and touches(v, cwd, home):
            return True
        if not isinstance(v, str) or not v:
            continue
        # Windows paths ignore upper and lower case.
        if str(home).casefold() in v.casefold() or home.as_posix().casefold() in v.casefold():
            return True
        if "\n" not in v and len(v) < 1000:
            p = Path(os.path.normpath(Path(cwd or ".") / os.path.expanduser(v))).resolve()
            if p == home or home in p.parents:
                return True
    return False


def handle(event: dict, gate, home: Path, mode: str) -> dict | None:
    tool, args, name = event["tool_name"], event.get("tool_input") or {}, event["hook_event_name"]
    if name in ("PostToolUse", "PostToolUseFailure"):
        ok = name == "PostToolUse"
        gate.outcome_for(event["tool_use_id"], ok, event.get("tool_response" if ok else "error"))
        return None

    def say(decision, reason):
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                       "permissionDecisionReason": reason}}

    if touches(args, event.get("cwd", "."), home):
        reason = "The agent cannot use the Dastakhat control folder."
        gate.blocked(tool, args, reason)
        return say("deny", reason)
    user, other = read_transcript(event.get("transcript_path"))
    res = gate.check(tool, args, event["session_id"], user, other, event.get("tool_use_id"))
    if res["verdict"] == "auto":
        # Built-in tools keep the usual Claude Code permission rules. The policy lists the MCP tools.
        return say("allow", res["reason"]) if tool.startswith("mcp__") else None
    if res["verdict"] == "hold":
        return say(mode, res["reason"])  # "defer" stops a headless run, "deny" tells a chat to wait
    return say(res["verdict"], res["reason"])
