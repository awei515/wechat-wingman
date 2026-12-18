# -*- coding: utf-8 -*-
"""新消息自动生成回复建议的测试；不访问真实微信/WeFlow/模型。"""
from __future__ import annotations

import unittest
from unittest import mock

import main


class _FakeOverlay:
    def __init__(self, current="Alice"):
        self.current = current
        self.calls = []

    def current_chat(self):
        return self.current

    def set_busy(self, busy):
        self.calls.append(("set_busy", busy))

    def set_status(self, text, kind):
        self.calls.append(("set_status", text, kind))

    def invalidate_replies(self):
        self.calls.append(("invalidate_replies",))

    def replace_history(self, *args):
        self.calls.append(("replace_history", args))

    def set_last_state(self, *args):
        self.calls.append(("set_last_state", args))

    def set_targets(self, *args):
        self.calls.append(("set_targets", args))

    def show(self, result):
        self.calls.append(("show", result))

    def after(self, ms, fn):
        self.calls.append(("after", ms))


class AutoAnalyzeTests(unittest.TestCase):
    def setUp(self):
        self.started = []
        started = self.started

        class FakeThread:
            def __init__(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs

            def start(self):
                started.append(self)

        self.fake = _FakeOverlay()
        self._saved = {
            "ov": main.ov, "chats": main.chats, "sessions": main.sessions,
            "state": main.state, "results": main.results,
            "retry_notices": main.retry_notices, "update_result": main.update_result,
            "reader_queue": main.reader_queue,
            "_current_wechat_title": main._current_wechat_title,
        }
        main.ov = self.fake
        main.chats.clear()
        main.sessions = {}
        main.state = {"chat": "", "busy": False, "rerun": None, "analysis_task": None}
        main.results = main.queue.Queue()
        main.retry_notices = main.queue.Queue()
        main.update_result = main.queue.Queue()
        main.reader_queue = main.queue.Queue()
        main._current_wechat_title = "Alice"
        self.patchers = [
            mock.patch.object(main.settings, "analysis_enabled", return_value=True),
            mock.patch.object(main.settings, "auto_reply_enabled", return_value=True),
            mock.patch.object(main.settings, "is_ignored_chat", return_value=False),
            mock.patch.object(main.settings, "models_ready", return_value=True),
            mock.patch.object(main.settings, "normalize_chat_title",
                              side_effect=lambda value: str(value).strip()),
            mock.patch.object(main.settings, "reply_target", return_value=False),
            mock.patch.object(main.threading, "Thread", FakeThread),
        ]
        for patcher in self.patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(main, name, value)

    def _chat_data(self, title="Alice", messages=None):
        messages = messages or [{"id": 1, "text": "hi", "is_send": False}]
        main.on_chat_data(title, {"talker": "wxid_alice", "messages": messages})

    def test_current_whitelisted_chat_auto_generates_for_new_incoming_message(self):
        self._chat_data()
        self.assertTrue(main.maybe_auto_analyze())
        self.assertTrue(main.state["busy"])
        self.assertEqual(main.state["analysis_task"], ("Alice", 1))
        self.assertEqual(main.chats["Alice"]["analysis_requested_rev"], 1)
        self.assertEqual(len(self.started), 1)
        thread = self.started[0]
        self.assertEqual(thread.kwargs.get("target"), main.analyze_bg)
        self.assertEqual(thread.kwargs["args"],
                         ([("her", "hi", None)], "Alice", 1, None, 1, False))
        self.assertIn(("set_busy", True), self.fake.calls)

    def test_auto_analyze_waits_for_the_displayed_chat_to_match_wechat(self):
        self._chat_data()
        main.ov.current = "Bob"
        self.assertFalse(main.maybe_auto_analyze())
        self.assertEqual(self.started, [])

    def test_background_chat_is_not_analyzed_automatically(self):
        main._current_wechat_title = "Alice"
        self._chat_data("Bob")
        self.assertFalse(main.maybe_auto_analyze())
        self.assertEqual(self.started, [])
        self.assertNotIn(("set_busy", True), self.fake.calls)

    def test_last_message_from_me_does_not_trigger_auto_generation(self):
        self._chat_data(messages=[{"id": 1, "text": "在忙", "is_send": True}])
        self.assertFalse(main.maybe_auto_analyze())
        self.assertEqual(self.started, [])

    def test_busy_task_blocks_auto_generation(self):
        self._chat_data()
        main.state["busy"] = True
        main.state["analysis_task"] = ("Bob", 9)
        self.assertFalse(main.maybe_auto_analyze())
        self.assertEqual(self.started, [])

    def test_auto_generation_does_not_repeat_for_the_same_revision(self):
        self._chat_data()
        self.assertTrue(main.maybe_auto_analyze())
        main.state["busy"] = False
        main.state["analysis_task"] = None
        self.assertFalse(main.maybe_auto_analyze())
        self.assertEqual(len(self.started), 1)

        self._chat_data(messages=[
            {"id": 1, "text": "hi", "is_send": False},
            {"id": 2, "text": "还在吗", "is_send": False},
        ])
        self.assertTrue(main.maybe_auto_analyze())
        self.assertEqual(len(self.started), 2)

    def test_tick_triggers_auto_generation(self):
        self._chat_data()
        with mock.patch.object(main, "drain_reader"), \
                mock.patch.object(main, "drain_current_chat"), \
                mock.patch.object(main, "drain_sherlock"), \
                mock.patch.object(main, "drain"):
            main.tick()
        self.assertEqual(len(self.started), 1)
        self.assertTrue(any(call[0] == "after" and call[1] == 100 for call in self.fake.calls))


if __name__ == "__main__":
    unittest.main()
