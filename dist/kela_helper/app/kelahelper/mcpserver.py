"""A small MCP server (JSON-RPC over HTTP) so Claude can use the helper's functions.

Auth is a bearer token of its own (only a hash is stored), separate from the PIN session.
Tools never return profile values or PDFs; filled forms are downloaded in the app itself.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from pathlib import Path
from typing import Callable

from kelahelper.fsutil import write_private

PROTOCOL = "2025-03-26"


def _file(data_dir: Path) -> Path:
    return Path(data_dir) / "mcp_token.sha256"


def new_token(data_dir: Path) -> str:
    """Create a token (replacing any old one). The plain value is returned once and never stored."""
    token = "kh_" + secrets.token_urlsafe(32)
    write_private(_file(data_dir), hashlib.sha256(token.encode()).hexdigest().encode())
    return token


def has_token(data_dir: Path) -> bool:
    return _file(data_dir).exists()


def token_ok(data_dir: Path, header: str) -> bool:
    f = _file(data_dir)
    if not f.exists() or not header.startswith("Bearer "):
        return False
    got = hashlib.sha256(header[7:].strip().encode()).hexdigest()
    return hmac.compare_digest(got, f.read_text().strip())


Tool = tuple[dict, Callable[[dict], object]]  # (schema, handler)


def handle(msg: dict, tools: dict[str, Tool]) -> dict | None:
    """Answer one JSON-RPC message; None for notifications (no id)."""
    mid, method, params = msg.get("id"), msg.get("method", ""), msg.get("params") or {}
    if mid is None:
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    if method == "initialize":
        return ok({"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                   "serverInfo": {"name": "kela-helper", "version": "0.2"}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": [{"name": n, **schema} for n, (schema, _) in tools.items()]})
    if method == "tools/call":
        name = params.get("name")
        if name not in tools:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {name}"}}
        try:
            out = tools[name][1](params.get("arguments") or {})
            return ok({"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}]})
        except (ValueError, KeyError, OSError) as exc:
            return ok({"isError": True, "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}]})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
