"""Append-only, hash-chained event log in one SQLite file, plus Ed25519 signing."""
import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

GENESIS = "0" * 64


def canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(obj) -> str:
    return hashlib.sha256(canon(obj).encode()).hexdigest()


class Ledger:
    def __init__(self, path, clock=time.time):
        self.clock = clock
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.executescript(
            """CREATE TABLE IF NOT EXISTS events(
                 seq INTEGER PRIMARY KEY, at INTEGER, kind TEXT, body TEXT, prev TEXT, hash TEXT);
               CREATE TRIGGER IF NOT EXISTS no_update BEFORE UPDATE ON events
                 BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
               CREATE TRIGGER IF NOT EXISTS no_delete BEFORE DELETE ON events
                 BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;"""
        )

    @contextmanager
    def tx(self):
        """One writer at a time, so two calls cannot use the same approval."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    # shortcut: every read replays the full log, move to indexed tables above ~50,000 events.
    def events(self) -> list[dict]:
        rows = self.db.execute("SELECT seq, at, kind, body, prev, hash FROM events ORDER BY seq")
        return [dict(seq=s, at=a, kind=k, body=json.loads(b), prev=p, hash=h) for s, a, k, b, p, h in rows]

    def head(self) -> str:
        row = self.db.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        return row[0] if row else GENESIS

    def append(self, kind: str, **body) -> dict:
        """Call this inside tx()."""
        row = self.db.execute("SELECT seq FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        ev = dict(seq=(row[0] if row else 0) + 1, at=int(self.clock()), kind=kind, body=body, prev=self.head())
        ev["hash"] = digest(ev)
        self.db.execute(
            "INSERT INTO events VALUES(?,?,?,?,?,?)",
            (ev["seq"], ev["at"], kind, canon(body), ev["prev"], ev["hash"]),
        )
        return ev


def chain_error(events: list[dict]) -> str | None:
    prev = GENESIS
    for n, ev in enumerate(events, 1):
        if ev["seq"] != n or ev["prev"] != prev:
            return f"event {n}: the chain is broken (an event is missing, added or moved)"
        if digest({k: ev[k] for k in ("seq", "at", "kind", "body", "prev")}) != ev["hash"]:
            return f"event {n}: the content was changed after it was written"
        prev = ev["hash"]
    return None


# --- keys -------------------------------------------------------------------

def new_key(path: Path, passphrase: str) -> str:
    """Write an encrypted private key. Return the public key as hex."""
    key = Ed25519PrivateKey.generate()
    path.parent.mkdir(parents=True, exist_ok=True)
    pem = key.private_bytes(
        ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.BestAvailableEncryption(passphrase.encode())
    )
    with open(path, "xb") as f:  # "x": never overwrite a key
        f.write(pem)
    path.chmod(0o600)
    return key.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw).hex()


def load_key(path: Path, passphrase: str) -> Ed25519PrivateKey:
    return ser.load_pem_private_key(path.read_bytes(), passphrase.encode())


def sign(key: Ed25519PrivateKey, body: dict) -> dict:
    return body | {"sig": key.sign(canon(body).encode()).hex()}


def signature_ok(approvers: dict, body: dict) -> bool:
    """approvers maps a name to a public key. An unknown name fails."""
    pub = approvers.get(body.get("approver"))
    if not pub:
        return False
    try:
        unsigned = {k: v for k, v in body.items() if k != "sig"}
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub)).verify(bytes.fromhex(body["sig"]), canon(unsigned).encode())
        return True
    except (InvalidSignature, ValueError, KeyError, TypeError):
        return False
