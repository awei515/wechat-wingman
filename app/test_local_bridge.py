# -*- coding: utf-8 -*-
"""Loopback bridge tests for the optional Douyin browser extension."""
from __future__ import annotations

import http.client
import json
import unittest

from app import local_bridge


class LocalBridgeTests(unittest.TestCase):
    def setUp(self):
        self.received = None
        self.mode = None
        self.contact = None
        self.fail_callback = False

        def callback(messages, mode="reply", contact=""):
            self.received = messages
            self.mode = mode
            self.contact = contact
            if self.fail_callback:
                raise RuntimeError("boom")
            return {
                "candidates": ["候选一", "候选二"],
                "best_index": 0,
                "ranking_valid": True,
                "reply_required": True,
                "warnings": ["仅参考"],
                "private_extra": "should not be returned",
            }

        self.server = local_bridge.start_bridge(callback, port=0)
        self.port = self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, payload=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        request_headers = dict(headers or {})
        if body is not None:
            request_headers.setdefault("Content-Type", "application/json")
        try:
            connection.request(method, path, body=body, headers=request_headers)
            response = connection.getresponse()
            raw = response.read()
            result = json.loads(raw.decode("utf-8")) if raw else {}
            return response.status, result, response.getheader("Access-Control-Allow-Origin")
        finally:
            connection.close()

    def post_messages(self, messages, headers=None, mode=None, contact=None):
        request_headers = {"X-Wingman-Client": "douyin-extension"}
        if headers:
            request_headers.update(headers)
        payload = {"messages": messages}
        if mode is not None:
            payload["mode"] = mode
        if contact is not None:
            payload["contact"] = contact
        return self.request("POST", "/api/douyin/draft", payload, request_headers)

    def test_health(self):
        status, payload, _ = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])

    def test_rejects_missing_extension_header(self):
        status, payload, _ = self.request(
            "POST", "/api/douyin/draft", {"messages": [{"from": "her", "text": "hi"}]})
        self.assertEqual(status, 403)
        self.assertFalse(payload["ok"])
        self.assertIsNone(self.received)

    def test_preflight_only_allows_chrome_extension_origin(self):
        status, _, origin = self.request(
            "OPTIONS", "/api/douyin/draft",
            headers={
                "Origin": "https://example.com",
                "Access-Control-Request-Method": "POST",
            })
        self.assertEqual(status, 403)
        self.assertIsNone(origin)
        status, _, origin = self.request(
            "OPTIONS", "/api/douyin/draft",
            headers={
                "Origin": "chrome-extension://test-extension",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-wingman-client",
            })
        self.assertEqual(status, 204)
        self.assertEqual(origin, "chrome-extension://test-extension")

    def test_draft_roundtrip_preserves_order_and_public_fields(self):
        status, payload, origin = self.post_messages(
            [{"from": "her", "text": "在吗"}, {"from": "me", "text": "在"}],
            {"Origin": "chrome-extension://test-extension"})
        self.assertEqual(status, 200)
        self.assertEqual(origin, "chrome-extension://test-extension")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["candidates"], ["候选一", "候选二"])
        self.assertEqual(payload["warnings"], ["仅参考"])
        self.assertNotIn("private_extra", payload)
        self.assertEqual(self.received, [("her", "在吗"), ("me", "在")])
        self.assertEqual(self.mode, "reply")
        self.assertEqual(self.contact, "")

    def test_contact_remark_is_passed_and_normalized(self):
        status, payload, _ = self.post_messages(
            [{"from": "her", "text": "在吗"}], contact="  管子\u200b晗  ")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(self.contact, "管子晗")

    def test_rejects_invalid_contact(self):
        status, payload, _ = self.post_messages(
            [{"from": "her", "text": "在吗"}], contact=123)
        self.assertEqual(status, 400)
        self.assertEqual(payload, {"ok": False, "error": "invalid_messages"})
        self.assertIsNone(self.received)

    def test_opener_mode_allows_empty_history_and_passes_mode(self):
        status, payload, _ = self.post_messages([], mode="opener")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(self.mode, "opener")
        self.assertEqual(self.received, [])

    def test_rejects_unknown_mode(self):
        status, payload, _ = self.post_messages(
            [{"from": "her", "text": "hi"}], mode="other")
        self.assertEqual(status, 400)
        self.assertEqual(payload, {"ok": False, "error": "invalid_mode"})
        self.assertIsNone(self.received)

    def test_rejects_empty_or_invalid_messages(self):
        status, payload, _ = self.post_messages([])
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        status, payload, _ = self.post_messages([{"from": "other", "text": "x"}])
        self.assertEqual(status, 400)
        status, payload, _ = self.post_messages([{"from": "her", "text": "   "}])
        self.assertEqual(status, 400)

    def test_keeps_only_latest_messages_and_truncates_long_text(self):
        messages = [{"from": "her", "text": str(i)} for i in range(local_bridge.MAX_MESSAGES + 1)]
        messages[-1]["text"] = "x" * 2500
        status, payload, _ = self.post_messages(messages)
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(len(self.received), local_bridge.MAX_MESSAGES)
        self.assertEqual(self.received[0], ("her", "1"))
        self.assertEqual(len(self.received[-1][1]), local_bridge.MAX_MESSAGE_CHARS)

    def test_callback_exception_returns_safe_failure(self):
        self.fail_callback = True
        status, payload, _ = self.post_messages([{"from": "her", "text": "hi"}])
        self.assertEqual(status, 500)
        self.assertEqual(payload, {"ok": False, "error": "draft_failed"})


if __name__ == "__main__":
    unittest.main()
