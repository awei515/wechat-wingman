import unittest
from unittest.mock import patch

from app import settings


class WhitelistSettingsTests(unittest.TestCase):
    def test_whitelist_chats_reads_enabled_wechat_entries(self):
        config = {
            "auto_reply_chats": {
                "wechat:许扬": {"enabled": True, "send_key": "enter", "confirmed": False},
                "许扬": True,
                "wechat:周衡": {"enabled": False, "send_key": "ctrl_enter", "confirmed": True},
                "kakaotalk:朋友": {"enabled": True},
            }
        }
        with patch.object(settings, "_read", side_effect=lambda name, default=None: config.get(name, default)):
            self.assertEqual(settings.whitelist_chats("wechat"), ["许扬"])
            self.assertEqual(settings.whitelist_chats("kakaotalk"), ["朋友"])

    def test_set_whitelist_replaces_only_wechat_and_preserves_chat_options(self):
        config = {
            "auto_reply_chats": {
                "wechat:许扬": {"enabled": True, "send_key": "ctrl_enter", "confirmed": True},
                "许扬": {"enabled": True, "send_key": "enter", "confirmed": False},
                "wechat:周衡": {"enabled": True, "send_key": "ctrl_enter", "confirmed": True},
                "kakaotalk:朋友": {"enabled": True, "send_key": "enter", "confirmed": False},
            }
        }
        saved = {}

        def fake_save(**kwargs):
            if "auto_reply_chats_value" in kwargs:
                saved["auto_reply_chats"] = kwargs["auto_reply_chats_value"]

        with patch.object(settings, "_read", side_effect=lambda name, default=None: config.get(name, default)), \
                patch.object(settings, "save", side_effect=fake_save):
            settings.set_whitelist([" 许扬 ", "新群", "新群"], "wechat")

        entries = saved["auto_reply_chats"]
        self.assertEqual(entries["wechat:许扬"],
                         {"enabled": True, "send_key": "ctrl_enter", "confirmed": True})
        self.assertTrue(entries["wechat:新群"]["enabled"])
        self.assertEqual(entries["许扬"]["enabled"], False)
        self.assertEqual(entries["wechat:周衡"],
                         {"enabled": False, "send_key": "ctrl_enter", "confirmed": True})
        self.assertEqual(entries["kakaotalk:朋友"]["enabled"], True)

    def test_set_empty_whitelist_disables_all_wechat_entries(self):
        config = {
            "auto_reply_chats": {
                "wechat:许扬": {"enabled": True, "send_key": "ctrl_enter", "confirmed": True},
                "许扬": True,
                "kakaotalk:朋友": {"enabled": True},
            }
        }
        saved = {}

        def fake_save(**kwargs):
            if "auto_reply_chats_value" in kwargs:
                saved["auto_reply_chats"] = kwargs["auto_reply_chats_value"]

        with patch.object(settings, "_read", side_effect=lambda name, default=None: config.get(name, default)), \
                patch.object(settings, "save", side_effect=fake_save):
            settings.set_whitelist([], "wechat")

        entries = saved["auto_reply_chats"]
        self.assertFalse(entries["wechat:许扬"]["enabled"])
        self.assertEqual(entries["wechat:许扬"]["send_key"], "ctrl_enter")
        self.assertFalse(entries["许扬"]["enabled"])
        self.assertTrue(entries["kakaotalk:朋友"]["enabled"])


if __name__ == "__main__":
    unittest.main()
