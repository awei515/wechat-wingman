# -*- coding: utf-8 -*-
"""只读跟随当前微信会话的测试；不访问真实微信/WeFlow。"""
from __future__ import annotations

import queue
import unittest
from unittest import mock

import main


class _FakeOverlay:
    def __init__(self):
        self.followed = []

    def follow_chat(self, title):
        self.followed.append(title)


class _StopAfter:
    def __init__(self, loops):
        self.loops = loops
        self.calls = 0

    def is_set(self):
        return self.calls >= self.loops

    def wait(self, seconds):
        self.calls += 1
        return self.calls >= self.loops


class CurrentChatTests(unittest.TestCase):
    def setUp(self):
        self.fake = _FakeOverlay()
        self._saved = {
            "ov": main.ov, "sessions": main.sessions, "chats": main.chats,
            "_current_wechat_title": main._current_wechat_title,
            "_sessions_loaded": main._sessions_loaded,
        }
        main.ov = self.fake
        main.sessions = {}
        main.chats = {}
        main._current_wechat_title = ""
        main._sessions_loaded = False

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(main, name, value)

    def test_current_whitelisted_chat_is_followed_without_clicking_wechat(self):
        main.sessions = {"Alice": {"title": "Alice", "username": "wxid_alice"}}
        main.on_wechat_current("Alice")
        self.assertEqual(main._current_wechat_title, "Alice")
        self.assertEqual(self.fake.followed, ["Alice"])

    def test_non_whitelisted_chat_is_tracked_but_not_shown(self):
        with mock.patch.object(main.settings, "auto_reply_enabled", return_value=False):
            main.on_wechat_current("Bob")
        self.assertEqual(main._current_wechat_title, "Bob")
        self.assertEqual(self.fake.followed, [])

    def test_empty_title_is_ignored(self):
        main.sessions = {"Alice": {}}
        main.on_wechat_current("   ")
        self.assertEqual(main._current_wechat_title, "")
        self.assertEqual(self.fake.followed, [])

    def test_sessions_loaded_later_still_follows_last_current_chat(self):
        main._current_wechat_title = "Alice"
        with mock.patch.object(main, "chat_in_whitelist", side_effect=lambda t, raw=None: t == "Alice"), \
                mock.patch.object(main, "chat_is_ignored", return_value=False), \
                mock.patch.object(main, "sync_overlay_chats"):
            main.on_sessions([
                {"title": "Alice", "username": "wxid_alice", "kind": "private"},
                {"title": "Bob", "username": "wxid_bob", "kind": "private"},
            ])
        self.assertTrue(main._sessions_loaded)
        self.assertEqual(list(main.sessions), ["Alice"])
        self.assertIn("Alice", main.chats)
        self.assertEqual(self.fake.followed, ["Alice"])

    def test_drain_current_chat_updates_in_order_and_ignores_queue_errors(self):
        new_queue = queue.Queue()
        new_queue.put("Alice")
        new_queue.put("Bob")
        main.sessions = {"Alice": {}}
        with mock.patch.object(main, "current_chat_queue", new_queue):
            main.drain_current_chat()
        self.assertEqual(self.fake.followed, ["Alice"])
        self.assertEqual(main._current_wechat_title, "Bob")
        self.assertTrue(new_queue.empty())

    def test_watcher_emits_only_title_changes(self):
        new_queue = queue.Queue()
        stop = _StopAfter(5)
        with mock.patch.object(main, "current_chat_queue", new_queue), \
                mock.patch.object(main.wechat_input, "current_wechat_chat_title",
                                  side_effect=["Alice", "Alice", "Bob", "", "Alice"]):
            main.current_chat_watch(stop)
        titles = []
        while not new_queue.empty():
            titles.append(new_queue.get_nowait())
        self.assertEqual(titles, ["Alice", "Bob", "Alice"])
        self.assertEqual(stop.calls, 5)


if __name__ == "__main__":
    unittest.main()
