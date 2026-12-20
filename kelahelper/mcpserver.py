"""A small MCP server (JSON-RPC over HTTP) so Claude can use the helper's functions.

Auth is a bearer token of its own (only a hash is stored), separate from the PIN session.
Tools never return profile values or PDFs; filled forms are downloaded in the app itself.
Arguments are checked against each tool's schema, and errors say what was wrong without
internal details.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Callable

from kelahelper.fsutil import write_private
from kelahelper.vault import Locked

PROTOCOL = "2025-03-26"
MAX_AUTH_FAILURES = 20  # per client per 15 minutes
FAILURE_WINDOW = 900


def server_version() -> str:
    try:
        return version("kelahelper")
    except PackageNotFoundError:
        return "dev"


def _file(data_dir: Path) -> Path:
    return Path(data_dir) / "mcp_token.sha256"


def new_token(data_dir: Path) -> str:
    """Create a token (replacing any old one). The plain value is returned once and never stored."""
    token = "kh_" + secrets.token_urlsafe(32)
    write_private(_file(data_dir), hashlib.sha256(token.encode()).hexdigest().encode())
    return token


def delete_token(data_dir: Path) -> None:
    _file(data_dir).unlink(missing_ok=True)


def has_token(data_dir: Path) -> bool:
    return _file(data_dir).exists()


def bearer(header: str) -> str:
    return header[7:].strip() if header.startswith("Bearer ") else ""


def token_ok(data_dir: Path, header: str) -> bool:
    f = _file(data_dir)
    token = bearer(header)
    if not f.exists() or not token:
        return False
    got = hashlib.sha256(token.encode()).hexdigest()
    return hmac.compare_digest(got, f.read_text().strip())


class AuthLimiter:
    """Wrong tokens per client: after 20 in 15 minutes that client gets 429 until the window passes."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._fails: dict[str, list[float]] = {}

    def _recent(self, client: str) -> list[float]:
        now = self.clock()
        stamps = [t for t in self._fails.get(client, []) if now - t < FAILURE_WINDOW]
        self._fails[client] = stamps
        return stamps

    def blocked(self, client: str) -> bool:
        with self._lock:
            return len(self._recent(client)) >= MAX_AUTH_FAILURES

    def failed(self, client: str) -> int:
        with self._lock:
            stamps = self._recent(client)
            stamps.append(self.clock())
            if len(self._fails) > 1000:  # forget the oldest clients rather than grow without end
                for k in sorted(self._fails, key=lambda k: max(self._fails[k], default=0))[:500]:
                    del self._fails[k]
            return len(stamps)


Tool = tuple[dict, Callable[[dict], object]]  # (schema, handler)


class BadArguments(ValueError):
    pass


def _check(args: dict, schema: dict) -> None:
    """The subset of JSON Schema the tools use: required, enum, string, number, integer, boolean."""
    props = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in args:
            raise BadArguments(f"{name} is required")
    for name, value in args.items():
        spec = props.get(name)
        if spec is None:
            raise BadArguments(f"unknown argument {name}")
        if "enum" in spec and value not in spec["enum"]:
            raise BadArguments(f"{name} must be one of {', '.join(map(str, spec['enum']))}")
        kind = spec.get("type")
        ok = {
            None: True,
            "string": isinstance(value, str) and len(value) <= 200,
            "boolean": isinstance(value, bool),
            "integer": isinstance(value, int) and not isinstance(value, bool),
            "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        }[kind]
        if not ok:
            raise BadArguments(f"{name} must be a {kind}" + (" of at most 200 characters" if kind == "string" else ""))
        if kind in ("integer", "number") and not (spec.get("minimum", -1e12) <= value <= spec.get("maximum", 1e12)):
            raise BadArguments(f"{name} must be between {spec.get('minimum')} and {spec.get('maximum')}")


def _error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def handle(msg: dict, tools: dict[str, Tool]) -> dict | None:
    """Answer one JSON-RPC message; None for notifications (no id)."""
    mid, method, params = msg.get("id"), msg.get("method", ""), msg.get("params")
    if mid is None:
        return None
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return _error(mid, -32602, "params must be an object")

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    if method == "initialize":
        return ok({"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                   "serverInfo": {"name": "kela-helper", "version": server_version()}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": [{"name": n, **schema} for n, (schema, _) in tools.items()]})
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or name not in tools:
            return _error(mid, -32602, "unknown tool")
        args = params.get("arguments")
        args = {} if args is None else args
        try:
            if not isinstance(args, dict):
                raise BadArguments("arguments must be an object")
            _check(args, tools[name][0]["inputSchema"])
            out = tools[name][1](args)
            return ok({"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}]})
        except (BadArguments, ToolError, Locked) as exc:
            return ok({"isError": True, "content": [{"type": "text", "text": str(exc)}]})
        except (ValueError, KeyError, OSError, TypeError, OverflowError):
            return ok({"isError": True, "content": [{"type": "text", "text": "The tool could not finish. Try again, or use the app."}]})
    return _error(mid, -32601, "method not found")


class ToolError(ValueError):
    """A message meant for Claude (says what to do, holds no internal details)."""
