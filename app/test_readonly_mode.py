import queue
import unittest
from unittest.mock import patch

import main as app_main
from app import worker


class StopAfter:
    def __init__(self, calls):
        self.calls = calls
        self.count = 0

    def is_set(self):
        self.count += 1
        return self.count >= self.calls

    def wait(self, timeout=None):
        return False


class RecordingOverlay:
    def __init__(self):
        self.current = ""
        self.calls = []

    def current_chat(self):
        return self.current

    def replace_history(self, *args):
        self.calls.append(("replace_history", args))

    def set_last_state(self, *args):
        self.calls.append(("set_last_state", args))

    def set_targets(self, *args):
        self.calls.append(("set_targets", args))

    def set_chats(self, *args):
        self.calls.append(("set_chats", args))

    def set_status(self, *args):
        self.calls.append(("set_status", args))

    def invalidate_replies(self):
        self.calls.append(("invalidate_replies", ()))

    def set_busy(self, *args):
        self.calls.append(("set_busy", args))

    def show_cached(self, *args):
        self.calls.append(("show_cached", args))

    def show(self, *args):
        self.calls.append(("show", args))

    def log(self, *args):
        self.calls.append(("log", args))


class WorkerPollingTests(unittest.TestCase):
    def _run_worker(self, stop_calls, monotonic=None, **patches):
        events = queue.Queue()
        stop = StopAfter(stop_calls)
        with patch.object(worker.time, "monotonic", side_effect=monotonic or [0, 1000]):
            with patch.object(worker.settings, "whitelist_chats", **patches["whitelist"]):
                with patch.object(worker.settings, "normalize_chat_title", side_effect=lambda value: value.strip()):
                    with patch.object(worker.settings, "is_ignored_chat", side_effect=lambda name, app: name == "Ignored"):
                        with patch.object(worker.wechat_data, "fetch_sessions", **patches["sessions"]):
                            with patch.object(worker.wechat_data, "fetch_chat", **patches["chat"]):
                                worker.run(events, stop, interval=1)
        output = []
        while not events.empty():
            output.append(events.get_nowait())
        return output

    def test_only_whitelisted_chats_are_read(self):
        messages = [{"id": 1, "time": 100, "is_send": False, "text": "你好"}]
        out = self._run_worker(
            3,
            whitelist={"return_value": [" Alice ", "Ignored", "Alice"]},
            sessions={"return_value": [{"title": "Alice", "unread": 2}, {"title": "Other"}]},
            chat={"return_value": {"talker": "wxid_alice", "messages": messages}},
        )
        kinds = [event[0] for event in out]
        self.assertEqual(kinds, ["sessions", "chat", "reader_stopped"])
        self.assertEqual(out[0][1][0]["title"], "Alice")
        self.assertEqual(out[0][1][0]["unread"], 2)
        self.assertEqual(out[1][1:], ("Alice", {"talker": "wxid_alice", "messages": messages}))

    def test_unchanged_messages_are_not_resent(self):
        data = {"talker": "wxid_alice", "messages": [{"id": 1, "time": 100, "is_send": False, "text": "你好"}]}
        out = self._run_worker(
            5,
            monotonic=[0, 1000, 0, 1000],
            whitelist={"return_value": ["Alice"]},
            sessions={"return_value": [{"title": "Alice"}]},
            chat={"return_value": data},
        )
        self.assertEqual(sum(1 for event in out if event[0] == "sessions"), 2)
        self.assertEqual(sum(1 for event in out if event[0] == "chat"), 1)

    def test_corrupt_key_failure_is_reported_with_scan_hint(self):
        out = self._run_worker(
            3,
            whitelist={"return_value": ["Alice"]},
            sessions={"side_effect": RuntimeError("READ_FAILED decrypt key")},
            chat={"side_effect": RuntimeError("READ_FAILED decrypt key")},
        )
        readers = [event for event in out if event[0] == "reader"]
        self.assertEqual(len(readers), 1)
        self.assertFalse(readers[0][1]["ok"])
        self.assertIn("dbkey --scan --save", readers[0][1]["message"])


class MainReadOnlyTests(unittest.TestCase):
    def setUp(self):
        self.patches = [
            patch.object(app_main.settings, "auto_reply_enabled", return_value=True),
            patch.object(app_main.settings, "is_ignored_chat", return_value=False),
            patch.object(app_main.settings, "analysis_enabled", return_value=True),
            patch.object(app_main.settings, "models_ready", return_value=True),
            patch.object(app_main.settings, "reply_target", return_value=False),
            patch.object(app_main.settings, "normalize_chat_title", side_effect=lambda value: value.strip()),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.overlay = RecordingOverlay()
        self.overlay.current = "Alice"
        app_main.ov = self.overlay
        app_main.chats.clear()
        app_main.sessions = {}
        app_main._overlay_titles = []
        app_main._reader_was_error = False
        app_main.results = queue.Queue()
        app_main.retry_notices = queue.Queue()
        app_main.update_result = queue.Queue()
        app_main.reader_queue = queue.Queue()
        app_main.state = {"chat": "", "busy": False, "rerun": None, "analysis_task": None}

    def tearDown(self):
        app_main.ov = None
        app_main.chats.clear()

    def test_overlay_chat_list_contains_only_whitelisted_titles(self):
        with patch.object(app_main.settings, "whitelist_chats", return_value=["Alice", "Bob"]):
            with patch.object(app_main.settings, "normalize_chat_title", side_effect=lambda value: value.strip()):
                app_main.sync_overlay_chats(["Alice", "Eve"])
        self.assertEqual(self.overlay.calls, [("set_chats", (["Alice"],))])

    def test_session_sync_never_switches_or_reads_the_wechat_window(self):
        with patch.object(app_main.settings, "whitelist_chats", return_value=["Alice"]):
            with patch.object(app_main.settings, "auto_reply_enabled",
                              side_effect=lambda title, app=None: title == "Alice"):
                with patch.object(app_main.settings, "normalize_chat_title", side_effect=lambda value: value.strip()):
                    app_main.on_sessions([{"title": "Alice", "unread": 3}, {"title": "Bob", "unread": 1}])
        self.assertEqual(self.overlay.calls, [("set_chats", (["Alice"],))])
        self.assertIn("Alice", app_main.chats)
        self.assertNotIn("Bob", app_main.chats)

    def test_chat_data_updates_only_the_selected_conversation_context(self):
        app_main.on_chat_data("Alice", {
            "talker": "wxid_alice",
            "messages": [
                {"id": 1, "text": "hi", "is_send": False},
                {"id": 2, "text": "hello", "is_send": True},
                {"id": 3, "text": "   ", "is_send": False},
            ],
        })
        chat = app_main.chats["Alice"]
        self.assertEqual(list(chat["history"]), [("her", "hi", None), ("me", "hello", None)])
        self.assertEqual(chat["rev"], 1)
        history_calls = [call for call in self.overlay.calls if call[0] == "replace_history"]
        self.assertEqual(history_calls, [("replace_history", ("Alice", [("her", "hi", None), ("me", "hello", None)]))])
        self.assertNotIn(("show", ()), [call[:2] for call in self.overlay.calls])

    def test_duplicate_chat_data_is_ignored(self):
        data = {"talker": "wxid_alice", "messages": [{"id": 1, "text": "hi", "is_send": False}]}
        app_main.on_chat_data("Alice", data)
        app_main.on_chat_data("Alice", data)
        self.assertEqual(app_main.chats["Alice"]["rev"], 1)
        self.assertEqual(sum(1 for call in self.overlay.calls if call[0] == "replace_history"), 1)

    def test_messages_from_chats_outside_whitelist_are_not_stored(self):
        with patch.object(app_main.settings, "auto_reply_enabled", return_value=False):
            app_main.on_chat_data("Alice", {"messages": [{"id": 1, "text": "hi", "is_send": False}]})
        self.assertNotIn("Alice", app_main.chats)

    def test_manual_reply_requires_an_incoming_message(self):
        app_main.sync_history("Alice", [("her", None, "hi"), ("me", None, "hello")])
        with patch.object(app_main, "start_analyze") as start:
            self.assertFalse(app_main.manual_reply("Alice"))
        start.assert_not_called()
        self.assertTrue(any(call[0] == "set_status" for call in self.overlay.calls))

    def test_manual_reply_starts_only_a_background_generation(self):
        app_main.sync_history("Alice", [("her", None, "hi")])
        started = []

        class FakeThread:
            def __init__(self, *args, **kwargs):
                started.append((args, kwargs))

            def start(self):
                started.append("start")

        with patch.object(app_main, "threading") as threading:
            threading.Thread = FakeThread
            self.assertTrue(app_main.manual_reply("Alice"))
        self.assertEqual(started, [((), {"target": app_main.analyze_bg,
                                        "args": ([("her", "hi", None)], "Alice", 0, None, None, True),
                                        "daemon": True}), "start"])
        self.assertTrue(app_main.state["busy"])
        self.assertEqual(app_main.state["analysis_task"], ("Alice", 0))
        self.assertFalse(any(call[0] == "show" for call in self.overlay.calls))

    def test_analysis_blocked_outside_whitelist(self):
        app_main.sync_history("Alice", [("her", None, "hi")])
        with patch.object(app_main.settings, "auto_reply_enabled", return_value=False):
            self.assertFalse(app_main.start_analyze("Alice", list(app_main.chats["Alice"]["history"])))
        self.assertIn("白名单", app_main.chats["Alice"]["analysis_block_reason"])

    def test_stale_result_cannot_replace_a_newer_chat_revision(self):
        chat = app_main.chat_of("Alice")
        chat["rev"] = 2
        app_main.state["analysis_task"] = ("Alice", 1)
        app_main.state["busy"] = True
        app_main.results.put(("ok", {"candidates": [{"text": "late"}]}, "Alice", 1))
        app_main.drain()
        self.assertIsNone(chat["result"])
        self.assertFalse(any(call[0] == "show" for call in self.overlay.calls))

    def test_reader_error_and_recovery_are_reported(self):
        app_main.reader_queue.put(("reader", {"ok": False, "message": "READ_FAILED"}))
        app_main.drain_reader()
        app_main.reader_queue.put(("reader", {"ok": True, "message": "ok"}))
        app_main.drain_reader()
        statuses = [call[1] for call in self.overlay.calls if call[0] == "set_status"]
        self.assertIn("warning", [status[1] for status in statuses])
        self.assertIn("success", [status[1] for status in statuses])

    def test_changing_reply_target_while_busy_queues_rerun(self):
        app_main.sync_history("Alice", [("her", None, "hi")])
        app_main.state["busy"] = True
        app_main.on_target_change("Alice", "Bob")
        self.assertEqual(app_main.chats["Alice"]["target"], "Bob")
        self.assertIsNotNone(app_main.state["rerun"])


class MainFullHistoryTests(unittest.TestCase):
    def test_full_history_merges_live_messages_after_the_last_matching_message(self):
        data = {"talker": "wxid_alice", "messages": [
            {"is_send": False, "text": "a"},
            {"is_send": True, "text": "b"},
        ]}
        live = [("her", "a", None), ("me", "b", None), ("her", "c", None)]
        with patch.object(app_main.wechat_data, "fetch_all_chat", return_value=data):
            rows, count, is_group = app_main.full_history("Alice", live)
        self.assertFalse(is_group)
        self.assertEqual(count, 2)
        self.assertEqual(rows, [("her", None, "a"), ("me", None, "b"), ("her", None, "c")])

    def test_full_history_falls_back_to_live_messages_when_weflow_fails(self):
        live = [("her", "a", None)]
        with patch.object(app_main.wechat_data, "fetch_all_chat", side_effect=RuntimeError("unavailable")):
            rows, count, is_group = app_main.full_history("Alice", live)
        self.assertEqual(rows, [("her", None, "a")])
        self.assertEqual(count, 0)
        self.assertFalse(is_group)

    def test_sender_and_model_history_convert_between_internal_and_model_formats(self):
        live = [("her", "a", None), ("her", "b", "Alice")]
        internal = app_main.sender_history(live)
        self.assertEqual(internal, [("her", None, "a"), ("her", "Alice", "b")])
        self.assertEqual(
            app_main.model_history(internal),
            [("her", "a", None), ("her", "b", "Alice")],
        )


if __name__ == "__main__":
    unittest.main()
