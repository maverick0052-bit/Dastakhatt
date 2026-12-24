"""A small MCP server on stdin/stdout, and the ask_human tool."""
import json
import sys

from .gate import ASK, Refused

ASK_SCHEMA = {
    "type": "object",
    "properties": {
        "question": {"type": "string", "description": "One question. Do not suggest an answer."},
        "why": {"type": "string", "description": "What you do not know, and what depends on it."},
        "type": {"type": "string", "enum": ["text", "number", "choice"]},
        "options": {"type": "array", "items": {"type": "string"}, "description": "Only for type choice."},
        "min": {"type": "number"},
        "max": {"type": "number"},
    },
    "required": ["question", "why", "type"],
}
ASK_TEXT = (
    "Ask a person for a fact that you do not have or cannot confirm. The run stops until a person answers. "
    "The answer is checked and signed. Use this tool before you guess a value for a payment or a record."
)


def serve(name: str, tools: dict) -> None:
    """tools maps a tool name to (description, input schema, function of the arguments)."""
    for stream in (sys.stdin, sys.stdout):  # Windows uses a different default
        stream.reconfigure(encoding="utf-8")

    def send(**body):
        print(json.dumps({"jsonrpc": "2.0"} | body), flush=True)

    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            m = json.loads(line)
        except ValueError:
            send(id=None, error={"code": -32700, "message": "The message is not JSON."})
            continue
        if not isinstance(m, dict):
            send(id=None, error={"code": -32600, "message": "The message must be one JSON object."})
            continue
        method, result = m.get("method"), {}
        if "id" not in m:
            continue
        if method == "initialize":
            result = {"protocolVersion": m["params"]["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": name, "version": "0.1.0"}}
        elif method == "tools/list":
            result = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (d, s, _) in tools.items()]}
        elif method == "tools/call":
            try:
                text, bad = tools[m["params"]["name"]][2](m["params"].get("arguments") or {}), False
            except Exception as e:  # the agent must see each failure as a failure
                text, bad = f"{type(e).__name__}: {e}", True
            result = {"content": [{"type": "text", "text": str(text)}], "isError": bad}
        elif method != "ping":
            send(id=m["id"], error={"code": -32601, "message": f"This server does not have the method {method!r}."})
            continue
        send(id=m["id"], result=result)


def guarded(gate, tool: str, effect):
    """Wrap a tool so that it runs only after a recorded release, one time for each release."""
    def run(args):
        rel = gate.claim(tool, args)
        try:
            out = effect(args)
        except Exception as e:
            gate.outcome(rel["seq"], False, e)
            raise
        gate.outcome(rel["seq"], True, out)
        return out
    return run


def ask_server(gate) -> None:
    def ask(args):
        rel = gate.claim(ASK, args)
        dec = next(e["body"] for e in gate.ledger.events() if e["seq"] == rel["body"]["decision"])
        if dec["verdict"] != "answer":
            raise Refused("no signed answer")
        gate.outcome(rel["seq"], True, "answer delivered")
        return json.dumps({"answer": dec["value"], "answered_by": dec["approver"], "signature": "checked", "note": dec["note"]},
                          ensure_ascii=False)
    serve("dastakhat", {"ask_human": (ASK_TEXT, ASK_SCHEMA, ask)})
