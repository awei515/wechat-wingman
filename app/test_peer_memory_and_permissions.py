import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import message_store, settings, wechat_data
from core.keyinfo import extract_key_info, merge_key_info


class KeyInfoExtractionTests(unittest.TestCase):
    def test_extracts_age_birthday_place_and_job(self):
        messages = [
            ("me", None, "你今年多大呀"),
            ("her", None, "我今年21岁"),
            ("her", None, "5月20号生日"),
            ("her", None, "我在杭州工作"),
            ("her", None, "我是设计师"),
        ]
        info = extract_key_info(messages)
        self.assertEqual(info["age"], "21")
        self.assertEqual(info["birthday"], "5月20日")
        self.assertIn("杭州", info["notes"])
        self.assertIn("设计师", info["notes"])

    def test_ignores_my_own_messages_and_merges_new_fields(self):
        info = extract_key_info([("me", None, "我今年30岁，我是程序员"),
                                 ("her", None, "我不太想说这个")])
        self.assertEqual(info, {"age": "", "birthday": "", "notes": ""})
        merged = merge_key_info({"age": "20", "birthday": "", "notes": "杭州"},
                                {"age": "", "birthday": "5月20日", "notes": "设计师"})
        self.assertEqual(merged, {"age": "20", "birthday": "5月20日", "notes": "杭州；设计师"})

    def test_extracts_preferences_without_recording_affection_claims(self):
        info = extract_key_info([
            ("her", None, "我平时喜欢打羽毛球和看电影"),
            ("her", None, "我也喜欢吃火锅"),
            ("her", None, "我喜欢你"),
        ])
        self.assertIn("喜欢打羽毛球和看电影", info["notes"])
        self.assertIn("喜欢吃火锅", info["notes"])
        self.assertNotIn("喜欢你", info["notes"])


class PeerMemorySettingsTests(unittest.TestCase):
    def test_auto_reply_permission_is_independent_from_analysis_whitelist(self):
        config = {
            "auto_reply_chats": {"wechat:甲": {"enabled": True, "send_key": "ctrl_enter",
                                              "confirmed": True}},
            "auto_reply_permissions": {"wechat:甲": False},
        }
        with patch.object(settings, "_read",
                          side_effect=lambda name, default=None: config.get(name, default)):
            current = settings.auto_reply_config("甲", "wechat")
        self.assertTrue(current["enabled"])
        self.assertFalse(current["auto_reply"])
        self.assertEqual(current["send_key"], "ctrl_enter")

    def test_legacy_whitelist_without_permissions_keeps_authorized_state(self):
        config = {"auto_reply_chats": {"甲": True}}
        with patch.object(settings, "_read",
                          side_effect=lambda name, default=None: config.get(name, default)):
            current = settings.auto_reply_config("甲", "wechat")
        self.assertTrue(current["enabled"])
        self.assertTrue(current["auto_reply"])

    def test_set_auto_reply_permission_never_changes_whitelist_enabled(self):
        config = {
            "auto_reply_chats": {"wechat:甲": {"enabled": True, "send_key": "enter",
                                              "confirmed": False}},
            "auto_reply_permissions": {},
        }
        saved = {}

        def fake_save(**kwargs):
            saved.update(kwargs)

        with patch.object(settings, "_read",
                          side_effect=lambda name, default=None: config.get(name, default)), \
                patch.object(settings, "save", side_effect=fake_save):
            settings.set_auto_reply_permission("甲", True, "ctrl_enter", "wechat", confirmed=True)
        self.assertTrue(saved["auto_reply_chats_value"]["wechat:甲"]["enabled"])
        self.assertTrue(saved["auto_reply_permissions_value"]["wechat:甲"])
        self.assertEqual(saved["auto_reply_chats_value"]["wechat:甲"]["send_key"], "ctrl_enter")

    def test_key_info_round_trip_and_missing_fields(self):
        config = {}

        def fake_read(name, default=None):
            return config.get(name, default)

        def fake_save(**kwargs):
            config["key_info"] = kwargs["key_info_value"]

        with patch.object(settings, "_read", side_effect=fake_read), \
                patch.object(settings, "save", side_effect=fake_save):
            settings.set_key_info("甲", "24", "", "喜欢猫", "wechat")
            info = settings.key_info_for("甲", "wechat")
            gaps = settings.key_info_gaps("甲", "wechat")
        self.assertEqual(info["age"], "24")
        self.assertEqual(info["notes"], "喜欢猫")
        self.assertEqual(gaps, ["生日"])


class WeFlowPagingTests(unittest.TestCase):
    def test_fetch_all_chat_uses_offset_until_last_page(self):
        pages = [
            {"success": True, "talker": "wxid_a", "messages": [
                {"localId": 2, "createTime": 20, "isSend": 1, "localType": 1, "content": "B"},
                {"localId": 1, "createTime": 10, "isSend": 0, "localType": 1, "content": "A"},
            ]},
            {"success": True, "talker": "wxid_a", "messages": [
                {"localId": 3, "createTime": 30, "isSend": 0, "localType": 1, "content": "C"},
            ]},
        ]
        calls = []

        def fake_run(args, timeout=45.0):
            calls.append(args)
            return pages[len(calls) - 1]

        with patch.object(wechat_data, "_run_json", side_effect=fake_run):
            data = wechat_data.fetch_all_chat("甲", page_size=2)
        self.assertEqual([item["text"] for item in data["messages"]], ["A", "B", "C"])
        self.assertEqual(calls[0][calls[0].index("-o") + 1], "0")
        self.assertEqual(calls[1][calls[1].index("-o") + 1], "2")


class DeleteLocalHistoryTests(unittest.TestCase):
    def test_delete_conversation_removes_local_records_only(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "messages.sqlite3"
        store = message_store.MessageStore(path)
        self.addCleanup(store.close)
        visible = [("her", None, "你好"), ("me", None, "嗯")]
        store.record_snapshot("wechat", "甲", "甲", visible, (0, 0, 100, 100))
        store.save_archived_history("wechat", "甲", [("her", None, "更早")])
        self.assertTrue(store.history("wechat", "甲"))
        self.assertTrue(store.archived_history("wechat", "甲"))
        self.assertTrue(store.delete_conversation("wechat", "甲"))
        self.assertEqual(store.history("wechat", "甲"), [])
        self.assertEqual(store.archived_history("wechat", "甲"), [])
        self.assertFalse(store.delete_conversation("wechat", "甲"))

    def test_delete_all_removes_every_conversation_and_archive(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = message_store.MessageStore(Path(directory.name) / "messages.sqlite3")
        self.addCleanup(store.close)
        for title in ("甲", "乙"):
            store.record_snapshot("wechat", title, title, [("her", None, "你好")], (0, 0, 100, 100))
            store.save_archived_history("wechat", title, [("her", None, "更早")])
        self.assertEqual(store.delete_all(), 2)
        self.assertEqual(store.delete_all(), 0)
        self.assertEqual(store.conversations("wechat"), [])
        self.assertEqual(store.history("wechat", "甲"), [])
        self.assertEqual(store.archived_history("wechat", "乙"), [])


if __name__ == "__main__":
    unittest.main()
