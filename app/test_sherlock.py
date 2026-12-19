import json
import os
import queue
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import main as app_main
from app import settings, sherlock_lookup
from app.overlay import Overlay


class _Label:
    def __init__(self):
        self.text = ""
        self.visible = True
        self.tooltip = ""

    def setText(self, text):
        self.text = text

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def setToolTip(self, text):
        self.tooltip = text


class _Button(_Label):
    def __init__(self):
        super().__init__()
        self.enabled = True

    def setEnabled(self, enabled):
        self.enabled = enabled


class SherlockParserTests(unittest.TestCase):
    def test_parse_found_ignores_noise_and_deduplicates(self):
        stdout = (
            "[*] Checking username alice on:\n"
            "[+] GitHub: https://github.com/alice\n"
            "\x1b[1m[+] GitHub: https://github.com/alice\x1b[0m\n"
            "[+] Reddit: https://www.reddit.com/user/alice\n"
            "[-] Twitter: :(\n"
            "[*] Search completed with 2 results\n"
        )
        self.assertEqual(sherlock_lookup.parse_found(stdout), [
            {"site": "GitHub", "url": "https://github.com/alice"},
            {"site": "Reddit", "url": "https://www.reddit.com/user/alice"},
        ])

    def test_lookup_passes_username_and_requires_completion_marker(self):
        completed = subprocess.CompletedProcess(
            [], 0, stdout="[+] GitHub: https://github.com/alice\n[*] Search completed with 1 results\n",
            stderr="")
        with patch.object(sherlock_lookup, "_command_prefix", return_value=["sherlock"]), \
                patch.object(sherlock_lookup.subprocess, "run", return_value=completed) as run:
            found = sherlock_lookup.lookup("alice")
        self.assertEqual(found, [{"site": "GitHub", "url": "https://github.com/alice"}])
        command = run.call_args.args[0]
        self.assertEqual(command[:2], ["sherlock", "--print-found"])
        self.assertIn("--no-color", command)
        self.assertEqual(command[-1], "alice")
        self.assertEqual(command[command.index("--timeout") + 1], "5")

    def test_lookup_raises_when_sherlock_did_not_finish(self):
        completed = subprocess.CompletedProcess([], 1, stdout="", stderr="network is unreachable")
        with patch.object(sherlock_lookup, "_command_prefix", return_value=["sherlock"]), \
                patch.object(sherlock_lookup.subprocess, "run", return_value=completed):
            with self.assertRaisesRegex(RuntimeError, "network is unreachable"):
                sherlock_lookup.lookup("alice")

    def test_lookup_limits_to_mainstream_platforms(self):
        completed = subprocess.CompletedProcess([], 0, stdout="[*] Search completed\n", stderr="")
        with patch.object(sherlock_lookup, "_command_prefix", return_value=["sherlock"]), \
                patch.object(sherlock_lookup.subprocess, "run", return_value=completed) as run:
            sherlock_lookup.lookup("alice")
        command = run.call_args.args[0]
        passed_sites = [
            command[index + 1]
            for index, value in enumerate(command)
            if value == "--site"
        ]
        self.assertEqual(passed_sites, list(sherlock_lookup.MAINSTREAM_SITES))
        self.assertIn("GitHub", passed_sites)
        self.assertIn("Twitter", passed_sites)
        self.assertNotIn("Facebook", passed_sites)
        self.assertEqual(len(passed_sites), len(set(passed_sites)))

    def test_lookup_decodes_windows_gbk_output_without_replacement_chars(self):
        raw = "[+] 微博: https://weibo.com/u/123\n[*] Search completed with 1 results\n".encode("gbk")
        completed = subprocess.CompletedProcess([], 0, stdout=raw, stderr=b"")
        with patch.object(sherlock_lookup, "_command_prefix", return_value=["sherlock"]), \
                patch.object(sherlock_lookup.subprocess, "run", return_value=completed) as run:
            found = sherlock_lookup.lookup("测试")
        self.assertEqual(found, [{"site": "微博", "url": "https://weibo.com/u/123"}])
        self.assertNotIn("encoding", run.call_args.kwargs)
        self.assertEqual(run.call_args.kwargs["env"]["PYTHONIOENCODING"], "utf-8")

    def test_parse_found_ignores_replacement_characters(self):
        stdout = (
            "[+] Reddit: https://www.reddit.com/user/\ufffd\n"
            "[+] GitHub: https://github.com/alice\n"
            "[*] Search completed with 2 results\n"
        )
        self.assertEqual(sherlock_lookup.parse_found(stdout), [
            {"site": "GitHub", "url": "https://github.com/alice"},
        ])

    def test_lookup_rejects_blank_name_and_timeout(self):
        with self.assertRaises(ValueError):
            sherlock_lookup.lookup("  ")
        with patch.object(sherlock_lookup, "_command_prefix", return_value=["sherlock"]), \
                patch.object(sherlock_lookup.subprocess, "run",
                             side_effect=subprocess.TimeoutExpired(["sherlock"], 1)):
            with self.assertRaises(TimeoutError):
                sherlock_lookup.lookup("alice", overall_timeout=1)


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
        class FakeThread:
            def __init__(self, *args, **kwargs):
                self.kwargs = kwargs
                self.started = False

            def start(self):
                self.started = True
                self_test.started.append(self)

        self_test = self
        return FakeThread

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
        saved = {
            "status": "done", "username": "wxid_alice",
            "queries": [{"label": "微信昵称", "value": "alice"}],
            "results": [{"site": "GitHub", "url": "https://github.com/alice"}],
        }
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=saved), \
                patch.object(app_main.threading, "Thread", self._thread_class()):
            self.assertEqual(app_main.on_chat_opened("Alice"), saved)
        self.assertEqual(self.started, [])

    def test_saved_result_with_garbled_url_is_refreshed_once(self):
        saved = {
            "status": "done", "username": "wxid_alice",
            "queries": [{"label": "微信昵称", "value": "alice"}],
            "results": [{"site": "Reddit", "url": "https://www.reddit.com/user/\ufffd"}],
        }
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

    def test_groups_and_disabled_search_are_skipped(self):
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=None):
            self.assertIsNone(app_main.on_chat_opened("Group"))
            with patch.object(app_main.settings, "sherlock_auto", return_value=False):
                self.assertIsNone(app_main.on_chat_opened("Alice"))

    def test_saved_result_still_shows_when_auto_search_is_off(self):
        existing = {"status": "done", "username": "Alice", "results": []}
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
        saved = {
            "status": "done", "username": "wxid_alice",
            "queries": [{"label": "微信昵称", "value": "alice"}],
            "results": [{"site": "GitHub", "url": "https://github.com/alice"}],
        }
        with patch.object(app_main.settings, "sherlock_lookup_for", return_value=saved), \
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
        app_main.sherlock_results.put(("Alice", {"status": "done", "results": []}))
        with patch.object(app_main.settings, "set_sherlock_lookup") as save:
            app_main.drain_sherlock()
        save.assert_called_once_with("Alice", {"status": "done", "results": []}, "wechat")
        self.assertEqual(calls, [("Alice", {"status": "done", "results": []})])
        self.assertNotIn("Alice", app_main._sherlock_running)


class SherlockMainRecordTests(unittest.TestCase):
    def test_merges_nickname_and_alias_results_and_labels_source(self):
        identity = {
            "username": "wxid_alice", "nick_name": "alice", "alias": "alice_gg",
            "queries": [
                {"label": "微信昵称", "value": "alice"},
                {"label": "微信号", "value": "alice_gg"},
            ],
        }
        responses = {
            "alice": [{"site": "GitHub", "url": "https://github.com/alice"}],
            "alice_gg": [
                {"site": "GitHub", "url": "https://github.com/alice"},
                {"site": "Reddit", "url": "https://reddit.com/user/alice_gg"},
            ],
        }
        with patch.object(app_main.sherlock_lookup, "lookup", side_effect=lambda value: responses[value]), \
                patch.object(app_main.cn_lookup, "lookup", return_value=([], [])):
            record = app_main._sherlock_record(identity)
        self.assertEqual(record["status"], "done")
        self.assertEqual(record["queries"], identity["queries"])
        self.assertEqual(record["results"], [
            {"site": "GitHub", "url": "https://github.com/alice", "via": "微信昵称", "query": "alice"},
            {"site": "Reddit", "url": "https://reddit.com/user/alice_gg", "via": "微信号", "query": "alice_gg"},
        ])

    def test_partial_failure_keeps_results_and_all_failure_raises(self):
        identity = {
            "username": "wxid_alice", "nick_name": "alice", "alias": "alice_gg",
            "queries": [
                {"label": "微信昵称", "value": "alice"},
                {"label": "微信号", "value": "alice_gg"},
            ],
        }
        with patch.object(app_main.sherlock_lookup, "lookup",
                          side_effect=[RuntimeError("timeout"), [{"site": "GitHub", "url": "https://github.com/a"}]]), \
                patch.object(app_main.cn_lookup, "lookup", return_value=([], [])):
            record = app_main._sherlock_record(identity)
        self.assertEqual(record["results"][0]["via"], "微信号")
        self.assertIn("微信昵称检索失败", record["warnings"][0])
        with patch.object(app_main.sherlock_lookup, "lookup",
                          side_effect=[RuntimeError("a"), RuntimeError("b")]), \
                patch.object(app_main.cn_lookup, "lookup",
                             side_effect=[RuntimeError("c"), RuntimeError("d")]):
            with self.assertRaisesRegex(RuntimeError, "微信号检索失败"):
                app_main._sherlock_record(identity)

    def test_domestic_results_are_merged_and_partial_failure_is_kept(self):
        identity = {
            "username": "wxid_alice", "nick_name": "alice", "alias": "",
            "queries": [{"label": "微信昵称", "value": "alice"}],
        }
        domestic = [
            {"site": "微博", "url": "https://weibo.com/u/123"},
            {"site": "哔哩哔哩", "url": "https://space.bilibili.com/42"},
        ]
        with patch.object(app_main.sherlock_lookup, "lookup", return_value=[
            {"site": "GitHub", "url": "https://github.com/alice"},
        ]), patch.object(app_main.cn_lookup, "lookup",
                         return_value=(domestic, ["微博检索失败：网络连接失败"])):
            record = app_main._sherlock_record(identity)
        self.assertEqual([item["site"] for item in record["results"]],
                         ["微博", "哔哩哔哩", "GitHub"])
        self.assertEqual(record["results"][0]["via"], "微信昵称")
        self.assertEqual(record["results"][0]["query"], "alice")
        self.assertIn("国内平台", record["warnings"][0])

    def test_domestic_failure_keeps_sherlock_results(self):
        identity = {
            "username": "wxid_alice", "nick_name": "alice", "alias": "",
            "queries": [{"label": "微信昵称", "value": "alice"}],
        }
        with patch.object(app_main.sherlock_lookup, "lookup", return_value=[
            {"site": "GitHub", "url": "https://github.com/alice"},
        ]), patch.object(app_main.cn_lookup, "lookup", side_effect=RuntimeError("国内站不可用")):
            record = app_main._sherlock_record(identity)
        self.assertEqual(record["status"], "done")
        self.assertEqual(record["results"][0]["site"], "GitHub")
        self.assertIn("国内平台检索失败", record["warnings"][0])

    def test_empty_identity_does_not_fall_back_to_remark_or_display_name(self):
        with patch.object(app_main.sherlock_lookup, "lookup") as lookup, \
                patch.object(app_main.cn_lookup, "lookup") as cn_lookup_mock:
            with self.assertRaisesRegex(RuntimeError, "没有可用的微信昵称或微信号"):
                app_main._sherlock_record({"username": "wxid_alice", "nick_name": "", "alias": "", "queries": []})
        lookup.assert_not_called()
        cn_lookup_mock.assert_not_called()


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

    def test_opening_once_then_rendering_results_with_escaped_links(self):
        fake = self._overlay()
        Overlay._show_sherlock(fake, "Alice")
        self.assertIn("正在识别微信昵称/微信号并用 Sherlock", fake.sherlockNote.text)
        fake.on_chat_opened = lambda title: self.fail("must not trigger a second time")
        Overlay._show_sherlock(fake, "Alice")
        fake._sherlock["Alice"] = {
            "status": "done", "username": "wxid_alice",
            "queries": [
                {"label": "微信昵称", "value": "Alice<script>"},
                {"label": "微信号", "value": "alice_gg"},
            ],
            "results": [{"site": "GitHub", "url": "https://github.com/a?x=1&y=2", "via": "微信昵称"}],
            "at": "2026-12-18 18:00",
        }
        fake._render_sherlock()
        self.assertIn("Alice&lt;script&gt;", fake.sherlockNote.text)
        self.assertIn("微信昵称", fake.sherlockNote.text)
        self.assertIn("微信号", fake.sherlockNote.text)
        self.assertIn("（微信昵称）", fake.sherlockNote.text)
        self.assertIn("https://github.com/a?x=1&amp;y=2", fake.sherlockNote.text)
        self.assertIn("可能误报", fake.sherlockNote.text)
        self.assertTrue(fake.sherlockNote.visible)

    def test_legacy_display_name_record_is_labelled_as_old_format(self):
        fake = self._overlay()
        fake._sherlock["Alice"] = {
            "status": "done", "username": "Alice<script>", "results": [],
        }
        fake._render_sherlock()
        self.assertIn("旧版会话显示名", fake.sherlockNote.text)
        self.assertIn("Alice&lt;script&gt;", fake.sherlockNote.text)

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
        self.assertIn("未发现公开账号线索", fake.sherlockNote.text)

    def test_domestic_results_render_first_and_all_results_are_shown(self):
        fake = self._overlay()
        results = [
            {"site": "GitHub", "url": "https://github.com/alice", "via": "微信昵称"},
            {"site": "微博", "url": "https://weibo.com/u/123", "via": "微信昵称"},
            {"site": "哔哩哔哩", "url": "https://space.bilibili.com/42", "via": "微信号"},
        ]
        results += [
            {"site": f"Site{i}", "url": f"https://example.com/{i}", "via": "微信昵称"}
            for i in range(10)
        ]
        fake._sherlock["Alice"] = {
            "status": "done", "username": "wxid_alice",
            "queries": [{"label": "微信昵称", "value": "alice"}],
            "results": results,
        }
        fake._render_sherlock()
        text = fake.sherlockNote.text
        self.assertIn("国内平台", text)
        self.assertIn("海外平台", text)
        self.assertLess(text.index("微博"), text.index("GitHub"))
        self.assertLess(text.index("哔哩哔哩"), text.index("GitHub"))
        self.assertLess(text.index("国内平台"), text.index("海外平台"))
        self.assertIn("找到 13 个", text)
        self.assertIn("Site9", text)
        self.assertNotIn("另有", text)

    def test_garbled_cached_results_are_hidden_and_not_counted(self):
        fake = self._overlay()
        fake._sherlock["Alice"] = {
            "status": "done", "username": "wxid_alice",
            "queries": [{"label": "微信昵称", "value": "alice"}],
            "results": [
                {"site": "Reddit", "url": "https://www.reddit.com/user/\ufffd", "via": "微信昵称"},
                {"site": "GitHub", "url": "https://github.com/alice", "via": "微信昵称"},
            ],
        }
        fake._render_sherlock()
        text = fake.sherlockNote.text
        self.assertNotIn("reddit", text.lower())
        self.assertNotIn("\ufffd", text)
        self.assertIn("找到 1 个", text)
        fake._sherlock["Alice"]["results"] = [
            {"site": "Reddit", "url": "https://www.reddit.com/user/\ufffd", "via": "微信昵称"},
        ]
        fake._render_sherlock()
        self.assertIn("旧结果中含乱码", fake.sherlockNote.text)
        self.assertNotIn("\ufffd", fake.sherlockNote.text)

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
        self.assertIn("正在识别微信昵称/微信号并用 Sherlock", fake.sherlockNote.text)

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
