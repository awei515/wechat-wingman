# -*- coding: utf-8 -*-
"""公开账号检索（仅抖音/快手/微博）的界面、主进程与缓存测试。"""
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import main as app_main
from app import settings
from app.overlay import Overlay


class _Label:
    def __init__(self):
        self.text = ""
        self.visible = True
        self.tooltip = ""
        self.height = None

    def setText(self, text):
        self.text = text

    def setToolTip(self, text):
        self.tooltip = text

    def setFixedHeight(self, height):
        self.height = height

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False


class _Button(_Label):
    def __init__(self):
        super().__init__()
        self.enabled = True

    def setEnabled(self, enabled):
        self.enabled = enabled


class SherlockSettingsTests(unittest.TestCase):
    def test_lookup_is_saved_per_chat_and_can_be_updated_or_cleared(self):
        with tempfile.TemporaryDirectory() as folder:
            config_path = os.path.join(folder, "config.json")
            with open(config_path, "w", encoding="utf-8") as handle:
                json.dump({}, handle)
            with patch.object(settings, "_CONFIG", config_path), \
                    patch.object(settings, "_read_env", return_value=""), \
                    patch.object(settings, "_get_key", return_value=""), \
                    patch.object(settings, "_set_key"), \
                    patch.object(settings, "_notify_env"):
                self.assertTrue(settings.sherlock_auto())
                self.assertIsNone(settings.sherlock_lookup_for("Alice"))
                record = {"status": "done", "username": "Alice", "results": []}
                settings.set_sherlock_lookup("Alice", record)
                self.assertEqual(settings.sherlock_lookup_for("Alice"), record)
                self.assertEqual(settings.sherlock_lookup_for("Bob"), None)
                settings.save(sherlock_auto_on=False)
                self.assertFalse(settings.sherlock_auto())
                self.assertEqual(settings.sherlock_lookup_for("Alice"), record)
                settings.set_sherlock_lookup("Alice", {})
                self.assertIsNone(settings.sherlock_lookup_for("Alice"))


class SherlockMainTests(unittest.TestCase):
    def setUp(self):
        self.patches = [
            patch.object(app_main.settings, "sherlock_auto", return_value=True),
            patch.object(app_main.settings, "auto_reply_enabled", return_value=True),
            patch.object(app_main.settings, "is_ignored_chat", return_value=False),
            patch.object(app_main.settings, "normalize_chat_title", side_effect=lambda value: value.strip()),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)

        app_main.sessions = {"Alice": {"username": "wxid_alice", "kind": "private"}}
        app_main.sessions["Group"] = {"username": "123@chatroom", "kind": "group"}
        app_main._sherlock_running = set()
        app_main._sessions_loaded = True
        self.started = []
        self.addCleanup(setattr, app_main, "_sessions_loaded", False)

    def _thread_class(self):
        test = self

        class FakeThread:
            def __init__(self, *args, **kwargs):
                self.kwargs = kwargs
                self.started = False

            def start(self):
                self.started = True
                test.started.append(self)

        return FakeThread

    def _saved(self, results=None):
        return {
            "status": "done", "cache_version": 2, "platforms": ["抖音", "快手", "微博"],
            "username": "wxid_alice",
            "queries": [{"label": "微信昵称", "value": "alice"}],
            "results": results or [],
        }

    def test_opening_a_chat_triggers_one_background_lookup(self):
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=None), \
                patch.object(app_main.threading, "Thread", self._thread_class()):
            first = app_main.on_chat_opened("Alice")
            second = app_main.on_chat_opened("Alice")
        self.assertEqual(first, {"status": "searching", "username": "wxid_alice"})
        self.assertEqual(second, first)
        self.assertEqual(len(self.started), 1)
        self.assertTrue(self.started[0].started)
        self.assertEqual(self.started[0].kwargs.get("target"), app_main._sherlock_bg)
        self.assertEqual(self.started[0].kwargs.get("args"), ("Alice", "wxid_alice"))
        self.assertIn("Alice", app_main._sherlock_running)

    def test_saved_result_is_returned_without_searching_again(self):
        saved = self._saved([{"site": "抖音", "name": "Alice", "url": "https://www.douyin.com/user/1"}])
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=saved), \
                patch.object(app_main.threading, "Thread", self._thread_class()):
            self.assertEqual(app_main.on_chat_opened("Alice"), saved)
        self.assertEqual(self.started, [])

    def test_saved_result_with_garbled_url_is_refreshed_once(self):
        saved = self._saved([{"site": "微博", "name": "alice", "url": "https://weibo.com/u/\ufffd"}])
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=saved), \
                patch.object(app_main.threading, "Thread", self._thread_class()):
            state = app_main.on_chat_opened("Alice")
        self.assertEqual(state, {"status": "searching", "username": "wxid_alice"})
        self.assertEqual(len(self.started), 1)

    def test_legacy_display_name_result_is_rerun_once(self):
        legacy = {"status": "done", "username": "Alice", "results": []}
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=legacy), \
                patch.object(app_main.threading, "Thread", self._thread_class()):
            state = app_main.on_chat_opened("Alice")
        self.assertEqual(state, {"status": "searching", "username": "wxid_alice"})
        self.assertEqual(len(self.started), 1)

    def test_legacy_overseas_result_is_rerun_once(self):
        legacy = self._saved([{"site": "GitHub", "url": "https://github.com/alice"}])
        legacy["cache_version"] = 1
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=legacy), \
                patch.object(app_main.threading, "Thread", self._thread_class()):
            state = app_main.on_chat_opened("Alice")
        self.assertEqual(state, {"status": "searching", "username": "wxid_alice"})
        self.assertEqual(len(self.started), 1)

    def test_groups_and_disabled_search_are_skipped(self):
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=None):
            self.assertIsNone(app_main.on_chat_opened("Group"))
            with patch.object(app_main.settings, "sherlock_auto", return_value=False):
                self.assertIsNone(app_main.on_chat_opened("Alice"))

    def test_saved_result_still_shows_when_auto_search_is_off(self):
        existing = self._saved()
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=existing), \
                patch.object(app_main.settings, "sherlock_auto", return_value=False):
            self.assertEqual(app_main.on_chat_opened("Alice"), existing)

    def test_waits_for_session_metadata_before_starting(self):
        app_main._sessions_loaded = False
        app_main.ov = SimpleNamespace(ensure_sherlock=lambda: None)
        self.addCleanup(setattr, app_main, "ov", None)
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=None), \
                patch.object(app_main.threading, "Thread", self._thread_class()):
            self.assertIsNone(app_main.on_chat_opened("Alice"))
        self.assertEqual(self.started, [])
        self.assertFalse(app_main._sessions_loaded)

    def test_manual_retry_ignores_saved_result_and_auto_search_switch(self):
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=self._saved()), \
                patch.object(app_main.settings, "sherlock_auto", return_value=False), \
                patch.object(app_main, "log_event") as log, \
                patch.object(app_main.threading, "Thread", self._thread_class()):
            state = app_main.retry_sherlock("Alice")
        self.assertEqual(state, {"status": "searching", "username": "wxid_alice"})
        self.assertEqual(len(self.started), 1)
        self.assertEqual(self.started[0].kwargs.get("args"), ("Alice", "wxid_alice"))
        log.assert_called_once_with("sherlock.retry", chat="Alice")

    def test_manual_retry_refuses_group_whitelist_and_missing_metadata(self):
        with patch.object(app_main.threading, "Thread", self._thread_class()):
            group = app_main.retry_sherlock("Group")
            self.assertIn("群聊", group["error"])
            with patch.object(app_main.settings, "auto_reply_enabled", return_value=False):
                outsider = app_main.retry_sherlock("Alice")
                self.assertIn("不在分析白名单", outsider["error"])
            app_main._sessions_loaded = False
            waiting = app_main.retry_sherlock("Alice")
            self.assertIn("会话列表尚未读取完成", waiting["error"])
        self.assertEqual(self.started, [])

    def test_manual_retry_deduplicates_while_running(self):
        with patch.object(app_main, "log_event"), \
                patch.object(app_main.threading, "Thread", self._thread_class()):
            first = app_main.retry_sherlock("Alice")
            second = app_main.retry_sherlock("Alice")
        self.assertEqual(first, second)
        self.assertEqual(len(self.started), 1)

    def test_completed_result_is_persisted_and_pushed_to_overlay(self):
        calls = []

        class FakeOverlay:
            def set_sherlock(self, title, record):
                calls.append((title, record))

        app_main.ov = FakeOverlay()
        self.addCleanup(setattr, app_main, "ov", None)
        app_main._sherlock_running = {"Alice"}
        record = {"status": "done", "cache_version": 2, "results": []}
        app_main.sherlock_results.put(("Alice", record))
        with patch.object(app_main.settings, "set_sherlock_lookup") as save:
            app_main.drain_sherlock()
        save.assert_called_once_with("Alice", record, "wechat")
        self.assertEqual(calls, [("Alice", record)])
        self.assertNotIn("Alice", app_main._sherlock_running)


class SherlockMainRecordTests(unittest.TestCase):
    def _identity(self, alias="alice_gg"):
        queries = [{"label": "微信昵称", "value": "alice"}]
        if alias:
            queries.append({"label": "微信号", "value": alias})
        return {
            "username": "wxid_alice", "nick_name": "alice", "alias": alias,
            "queries": queries,
        }

    def test_merges_nickname_and_alias_results_and_labels_source(self):
        responses = {
            "alice": ([{"site": "抖音", "name": "Alice", "url": "https://www.douyin.com/user/1"}], []),
            "alice_gg": ([
                {"site": "抖音", "name": "Alice", "url": "https://www.douyin.com/user/1"},
                {"site": "快手", "name": "Alice", "url": "https://www.kuaishou.com/profile/2"},
            ], []),
        }
        with patch.object(app_main.cn_lookup, "lookup", side_effect=lambda value: responses[value]):
            record = app_main._sherlock_record(self._identity())
        self.assertEqual(record["status"], "done")
        self.assertEqual(record["cache_version"], 2)
        self.assertEqual(record["platforms"], ["抖音", "快手", "微博"])
        self.assertEqual(record["queries"], self._identity()["queries"])
        self.assertEqual(record["results"], [
            {"site": "抖音", "name": "Alice", "url": "https://www.douyin.com/user/1",
             "via": "微信昵称", "query": "alice"},
            {"site": "快手", "name": "Alice", "url": "https://www.kuaishou.com/profile/2",
             "via": "微信号", "query": "alice_gg"},
        ])

    def test_partial_failure_keeps_results_and_all_failure_raises(self):
        with patch.object(app_main.cn_lookup, "lookup",
                          side_effect=[RuntimeError("timeout"),
                                       ([{"site": "微博", "name": "alice",
                                          "url": "https://weibo.com/u/1"}], [])]):
            record = app_main._sherlock_record(self._identity())
        self.assertEqual(record["results"][0]["via"], "微信号")
        self.assertIn("微信昵称国内平台检索失败", record["warnings"][0])
        with patch.object(app_main.cn_lookup, "lookup",
                          side_effect=[RuntimeError("a"), RuntimeError("b")]):
            with self.assertRaisesRegex(RuntimeError, "微信号国内平台检索失败"):
                app_main._sherlock_record(self._identity())

    def test_filters_non_domestic_results_returned_by_lookup(self):
        found = [
            {"site": "GitHub", "url": "https://github.com/alice"},
            {"site": "抖音", "name": "Alice", "url": "https://www.douyin.com/user/1"},
            {"site": "微博", "name": "Alice", "url": "https://weibo.com/u/1"},
        ]
        with patch.object(app_main.cn_lookup, "lookup", return_value=(found, [])):
            record = app_main._sherlock_record(self._identity(alias=""))
        self.assertEqual([item["site"] for item in record["results"]], ["抖音", "微博"])

    def test_partial_platform_warning_is_kept(self):
        with patch.object(app_main.cn_lookup, "lookup",
                          return_value=([], ["快手检索失败：HTTP 412"])):
            record = app_main._sherlock_record(self._identity(alias=""))
        self.assertEqual(record["status"], "done")
        self.assertEqual(record["results"], [])
        self.assertIn("快手检索失败", record["warnings"][0])

    def test_empty_identity_does_not_fall_back_to_remark_or_display_name(self):
        with patch.object(app_main.cn_lookup, "lookup") as lookup:
            with self.assertRaisesRegex(RuntimeError, "没有可用的微信昵称或微信号"):
                app_main._sherlock_record({"username": "wxid_alice", "nick_name": "", "alias": "", "queries": []})
        lookup.assert_not_called()


class SherlockOverlayTests(unittest.TestCase):
    def _overlay(self):
        fake = SimpleNamespace(
            _shown="Alice", _sherlock={}, sherlockNote=_Label(),
            sherlockActions=_Label(), sherlockRetryButton=_Button(),
            on_chat_opened=lambda title: {"status": "searching", "username": title},
            on_sherlock_retry=lambda title: {"status": "searching", "username": "wxid_alice"},
        )
        fake._render_sherlock = lambda: Overlay._render_sherlock(fake)
        return fake

    def test_opening_once_then_rendering_compact_domestic_results(self):
        fake = self._overlay()
        Overlay._show_sherlock(fake, "Alice")
        self.assertIn("正在检索抖音/快手/微博公开账号", fake.sherlockNote.text)
        fake.on_chat_opened = lambda title: self.fail("must not trigger a second time")
        Overlay._show_sherlock(fake, "Alice")
        fake._sherlock["Alice"] = {
            "status": "done", "cache_version": 2, "username": "wxid_alice",
            "queries": [
                {"label": "微信昵称", "value": "Alice<script>"},
                {"label": "微信号", "value": "alice_gg"},
            ],
            "results": [
                {"site": "抖音", "name": "Alice & Co", "url": "https://www.douyin.com/user/1", "via": "微信昵称"},
                {"site": "微博", "name": "Alice", "url": "https://weibo.com/u/2?x=1&y=2", "via": "微信号"},
                {"site": "GitHub", "name": "Alice", "url": "https://github.com/alice", "via": "微信昵称"},
            ],
            "at": "2026-12-21 10:00",
        }
        fake._render_sherlock()
        text = fake.sherlockNote.text
        self.assertIn("公开账号线索 2 条", text)
        self.assertIn("Alice &amp; Co", text)
        self.assertIn("https://www.douyin.com/user/1", text)
        self.assertIn("https://weibo.com/u/2?x=1&amp;y=2", text)
        self.assertNotIn("GitHub", text)
        self.assertIn("微信昵称「Alice<script>」", fake.sherlockNote.tooltip)
        self.assertIn("微信号「alice_gg」", fake.sherlockNote.tooltip)
        self.assertIn("可能误报", fake.sherlockNote.tooltip)
        self.assertLessEqual(fake.sherlockNote.height, 96)
        self.assertTrue(fake.sherlockNote.visible)

    def test_error_and_empty_results_are_visible(self):
        fake = self._overlay()
        fake._sherlock["Alice"] = {
            "status": "error", "username": "wxid_alice", "error": "network down",
            "queries": [{"label": "微信昵称", "value": "alice"}],
        }
        fake._render_sherlock()
        self.assertIn("network down", fake.sherlockNote.text)
        self.assertIn("不会自动重试", fake.sherlockNote.text)
        fake._sherlock["Alice"] = {"status": "done", "username": "Alice", "results": [], "queries": []}
        fake._render_sherlock()
        self.assertIn("未发现抖音/快手/微博的公开账号线索", fake.sherlockNote.text)

    def test_overseas_legacy_results_are_hidden(self):
        fake = self._overlay()
        fake._sherlock["Alice"] = {
            "status": "done", "cache_version": 1, "username": "wxid_alice",
            "queries": [{"label": "微信昵称", "value": "alice"}],
            "results": [
                {"site": "GitHub", "url": "https://github.com/alice", "via": "微信昵称"},
                {"site": "微博", "name": "alice", "url": "https://weibo.com/u/1", "via": "微信昵称"},
            ],
        }
        fake._render_sherlock()
        self.assertIn("公开账号线索 1 条", fake.sherlockNote.text)
        self.assertNotIn("GitHub", fake.sherlockNote.text)
        self.assertIn("weibo.com/u/1", fake.sherlockNote.text)

    def test_garbled_cached_results_are_hidden_and_not_counted(self):
        fake = self._overlay()
        fake._sherlock["Alice"] = {
            "status": "done", "cache_version": 2, "username": "wxid_alice",
            "queries": [{"label": "微信昵称", "value": "alice"}],
            "results": [
                {"site": "微博", "name": "alice", "url": "https://weibo.com/u/\ufffd", "via": "微信昵称"},
                {"site": "抖音", "name": "alice", "url": "https://www.douyin.com/user/1", "via": "微信昵称"},
            ],
        }
        fake._render_sherlock()
        self.assertNotIn("\ufffd", fake.sherlockNote.text)
        self.assertIn("公开账号线索 1 条", fake.sherlockNote.text)
        fake._sherlock["Alice"]["results"] = [
            {"site": "微博", "name": "alice", "url": "https://weibo.com/u/\ufffd", "via": "微信昵称"},
        ]
        fake._render_sherlock()
        self.assertIn("未发现抖音/快手/微博的公开账号线索", fake.sherlockNote.text)

    def test_retry_button_reruns_lookup_and_disables_while_searching(self):
        fake = self._overlay()
        calls = []

        def retry(title):
            calls.append(title)
            return {"status": "searching", "username": "wxid_alice"}

        fake.on_sherlock_retry = retry
        fake._sherlock["Alice"] = {
            "status": "error", "username": "wxid_alice", "error": "network down",
            "queries": [{"label": "微信昵称", "value": "alice"}],
        }
        fake._render_sherlock()
        self.assertTrue(fake.sherlockActions.visible)
        self.assertTrue(fake.sherlockRetryButton.enabled)
        self.assertEqual(fake.sherlockRetryButton.text, "重新检索")
        Overlay._retry_sherlock(fake)
        self.assertEqual(calls, ["Alice"])
        self.assertEqual(fake._sherlock["Alice"], {"status": "searching", "username": "wxid_alice"})
        self.assertFalse(fake.sherlockRetryButton.enabled)
        self.assertEqual(fake.sherlockRetryButton.text, "检索中…")
        self.assertIn("正在检索抖音/快手/微博公开账号", fake.sherlockNote.text)

    def test_retry_failure_is_shown_and_button_hidden_without_state_or_callback(self):
        fake = self._overlay()

        def broken(title):
            raise RuntimeError("boom")

        fake.on_sherlock_retry = broken
        fake._sherlock["Alice"] = {"status": "error", "username": "wxid_alice", "error": "network down"}
        Overlay._retry_sherlock(fake)
        self.assertIn("重新检索启动失败", fake._sherlock["Alice"]["error"])
        self.assertIn("重新检索启动失败", fake.sherlockNote.text)
        fake.on_sherlock_retry = lambda title: None
        Overlay._retry_sherlock(fake)
        self.assertIn("该会话当前无法重新检索", fake.sherlockNote.text)
        fake._sherlock = {}
        Overlay._render_sherlock(fake)
        self.assertFalse(fake.sherlockActions.visible)
        fake._sherlock["Alice"] = {"status": "done", "username": "wxid_alice", "results": []}
        fake.on_sherlock_retry = None
        Overlay._render_sherlock(fake)
        self.assertFalse(fake.sherlockActions.visible)


if __name__ == "__main__":
    unittest.main()
