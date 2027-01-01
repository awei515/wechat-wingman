# -*- coding: utf-8 -*-
"""Local-only HTTP bridge for the optional Douyin web private-message extension.

The bridge binds to loopback and exposes exactly one write endpoint.  Requests
must carry a custom header that browser pages cannot add without a successful
CORS preflight; CORS is only granted to extension origins.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

CLIENT_HEADER = "X-Wingman-Client"
CLIENT_VALUE = "douyin-extension"
MAX_BODY_BYTES = 512 * 1024
MAX_MESSAGES = 120
MAX_MESSAGE_CHARS = 2000
MAX_CONTACT_CHARS = 80


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, draft_callback):
        self.draft_callback = draft_callback
        self.draft_lock = threading.Lock()
        super().__init__(address, BridgeHandler)


class BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "WeChatWingmanBridge/1.0"

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        return

    def _extension_origin(self):
        origin = (self.headers.get("Origin") or "").strip()
        return origin if origin.startswith("chrome-extension://") else None

    def _send_json(self, status, payload, cors_origin=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cors_origin:
            self.send_header("Access-Control-Allow-Origin", cors_origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        origin = self._extension_origin()
        if not origin:
            self._send_json(403, {"ok": False, "error": "forbidden"})
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", f"Content-Type, {CLIENT_HEADER}")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if urlparse(self.path).path != "/health":
            self._send_json(404, {"ok": False, "error": "not_found"})
            return
        self._send_json(200, {"ok": True, "service": "wechat-wingman"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/douyin/draft":
            self._send_json(404, {"ok": False, "error": "not_found"})
            return
        if self.headers.get(CLIENT_HEADER) != CLIENT_VALUE:
            self._send_json(403, {"ok": False, "error": "forbidden"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json(400, {"ok": False, "error": "invalid_content_length"})
            return
        if length <= 0:
            self._send_json(400, {"ok": False, "error": "empty_body"})
            return
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"ok": False, "error": "body_too_large"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("invalid payload")
            mode = payload.get("mode", "reply")
            if mode not in ("reply", "opener"):
                self._send_json(400, {"ok": False, "error": "invalid_mode"})
                return
            messages = _clean_messages(payload, allow_empty=(mode == "opener"))
            contact = _clean_contact(payload)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            self._send_json(400, {"ok": False, "error": "invalid_messages"})
            return
        try:
            with self.server.draft_lock:
                result = self.server.draft_callback(messages, mode=mode, contact=contact)
        except Exception:
            self._send_json(500, {"ok": False, "error": "draft_failed"})
            return
        if not isinstance(result, dict):
            self._send_json(500, {"ok": False, "error": "draft_failed"})
            return
        allowed = {
            "candidates": list(result.get("candidates") or []),
            "best_index": result.get("best_index", 0),
            "ranking_valid": bool(result.get("ranking_valid")),
            "reply_required": bool(result.get("reply_required", True)),
            "warnings": list(result.get("warnings") or []),
        }
        self._send_json(200, {"ok": True, **allowed}, cors_origin=self._extension_origin())


def _clean_messages(payload, allow_empty=False):
    if not isinstance(payload, dict):
        raise ValueError("invalid payload")
    raw = payload.get("messages")
    if not isinstance(raw, list) or (not raw and not allow_empty):
        raise ValueError("messages required")
    cleaned = []
    for item in raw[-MAX_MESSAGES:]:
        if not isinstance(item, dict):
            raise ValueError("invalid message")
        sender = item.get("from")
        text = item.get("text")
        if sender not in ("her", "me") or not isinstance(text, str):
            raise ValueError("invalid message")
        text = text.strip()
        if not text:
            continue
        cleaned.append((sender, text[:MAX_MESSAGE_CHARS]))
    if not cleaned and not allow_empty:
        raise ValueError("messages required")
    return cleaned


def _clean_contact(payload):
    contact = payload.get("contact", "")
    if contact is None:
        return ""
    if not isinstance(contact, str):
        raise ValueError("invalid contact")
    contact = contact.replace("\u200b", "").replace("\u200c", "")
    contact = contact.replace("\u200d", "").replace("\ufeff", "")
    return " ".join(contact.split())[:MAX_CONTACT_CHARS]


def start_bridge(draft_callback, host="127.0.0.1", port=18765):
    """Start the loopback bridge in a daemon thread and return the server."""
    server = BridgeServer((host, port), draft_callback)
    thread = threading.Thread(target=server.serve_forever, name="wingman-douyin-bridge", daemon=True)
    thread.start()
    return server
