# -*- coding: utf-8 -*-
"""自动回复发送守卫与 drain 集成测试；不访问真实微信。"""
import queue
import unittest
from unittest import mock

import main


class _FakeOverlay:
    def __init__(self, current="Alice"):
        self.current = current
        self.shown = []
        self.busy = []

    def current_chat(self):
        return self.current

    def show(self, payload):
        self.shown.append(payload)

    def set_busy(self, value):
        self.busy.append(value)


class AutoReplySendTests(unittest.TestCase):
    def setUp(self):
        self._saved = {
            "ov": main.ov, "chats": main.chats, "results": main.results,
            "state": main.state, "retry_notices": main.retry_notices,
        }
        self.fake = _FakeOverlay()
        main.ov = self.fake
        main.chats.clear()
        main.results = queue.Queue()
        main.retry_notices = queue.Queue()
        main.state = {"chat": "", "busy": False, "rerun": None, "analysis_task": None}
        self.send = mock.patch.object(main.wechat_input, "send_wechat_message",
                                      return_value=(True, "已自动发送推荐回复。")).start()
        self.addCleanup(mock.patch.stopall)
        self.patchers = [
            mock.patch.object(main.settings, "analysis_enabled", return_value=True),
            mock.patch.object(main.settings, "auto_reply_enabled", return_value=True),
            mock.patch.object(main.settings, "is_ignored_chat", return_value=False),
            mock.patch.object(main.settings, "auto_reply_allowed", return_value=True),
            mock.patch.object(main, "log_event"),
        ]
        for patcher in self.patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(main, name, value)

    def test_sends_best_candidate_when_authorized_and_current(self):
        main.chats["Alice"] = {"rev": 4, "auto_request_rev": 4}
        payload = {"candidates": ["候选一", "候选二"], "best_index": 1}
        result = main.maybe_auto_send("Alice", 4, payload)
        self.assertEqual(result, {"sent": True, "message": "已自动发送推荐回复。"})
        self.send.assert_called_once_with("候选二", "Alice")
        self.assertEqual(main.chats["Alice"]["auto_request_rev"], -1)

    def test_never_sends_without_permission_or_for_manual_request(self):
        main.chats["Alice"] = {"rev": 4, "auto_request_rev": 4}
        with mock.patch.object(main.settings, "auto_reply_allowed", return_value=False):
            self.assertIsNone(main.maybe_auto_send("Alice", 4, {"candidates": ["候选一"]}))
        self.send.assert_not_called()

        main.chats["Alice"] = {"rev": 4, "auto_request_rev": 4}
        self.assertIsNone(main.maybe_auto_send(
            "Alice", 4, {"candidates": ["候选一"], "manual_request": True}))
        self.send.assert_not_called()

        main.chats["Alice"] = {"rev": 4, "auto_request_rev": 4}
        self.fake.current = "Bob"
        self.assertIsNone(main.maybe_auto_send("Alice", 4, {"candidates": ["候选一"]}))
        self.send.assert_not_called()

    def test_drain_auto_replies_and_shows_result(self):
        main.chats["Alice"] = {"rev": 5, "auto_request_rev": 5}
        main.state["analysis_task"] = ("Alice", 5)
        main.state["busy"] = True
        payload = {"candidates": ["候选一"], "best_index": 0, "manual_request": False}
        main.results.put(("ok", payload, "Alice", 5))
        main.drain()
        self.send.assert_called_once_with("候选一", "Alice")
        self.assertEqual(self.fake.busy, [False])
        self.assertEqual(self.fake.shown[-1]["auto_reply"]["sent"], True)
        self.assertEqual(main.state["analysis_task"], None)


if __name__ == "__main__":
    unittest.main()
