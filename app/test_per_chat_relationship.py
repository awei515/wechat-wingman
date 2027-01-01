import unittest
from unittest.mock import patch

from app import settings


class PerChatRelationshipSettingsTests(unittest.TestCase):
    def test_relationship_for_prefers_per_chat_override_then_default(self):
        config = {
            "relationship": "friends",
            "relationships": {
                "wechat:许扬": "暧昧中",
                "周衡": "老同学",
                "kakaotalk:朋友": "同事",
                "wechat: 空白 ": "   ",
            },
        }
        with patch.object(settings, "_read", side_effect=lambda name, default=None: config.get(name, default)):
            self.assertEqual(settings.relationship_for("许扬"), "暧昧中")
            self.assertEqual(settings.relationship_for(" 周衡 "), "老同学")
            self.assertEqual(settings.relationship_for("林栖"), "friends")
            self.assertEqual(settings.relationship_for("朋友", "kakaotalk"), "同事")
            self.assertEqual(settings.relationship_for("朋友"), "friends")
            self.assertEqual(settings.relationship_for("空白"), "friends")
            self.assertEqual(settings.relationship_for("许扬", "douyin"), "暧昧中")
            self.assertEqual(settings.relationships("wechat"), {"许扬": "暧昧中", "周衡": "老同学"})

    def test_set_relationship_updates_only_one_chat_and_can_clear(self):
        config = {
            "relationship": "friends",
            "relationships": {
                "wechat:许扬": "暧昧中",
                "kakaotalk:朋友": "同事",
            },
        }
        saved = {}

        def fake_save(**kwargs):
            saved.update(kwargs)
            if "relationships_value" in kwargs:
                config["relationships"] = kwargs["relationships_value"]

        def fake_read(name, default=None):
            return config.get(name, default)

        with patch.object(settings, "_read", side_effect=fake_read), \
                patch.object(settings, "save", side_effect=fake_save):
            settings.set_relationship(" 周衡 ", "  刚认识的朋友  ", "wechat")
            self.assertEqual(saved["relationships_value"], {
                "kakaotalk:朋友": "同事",
                "wechat:许扬": "暧昧中",
                "wechat:周衡": "刚认识的朋友",
                "douyin:周衡": "刚认识的朋友",
            })

            settings.set_relationship("许扬", "", "wechat")
            self.assertEqual(saved["relationships_value"], {
                "kakaotalk:朋友": "同事",
                "wechat:周衡": "刚认识的朋友",
                "douyin:周衡": "刚认识的朋友",
            })

    def test_relationship_set_from_douyin_is_readable_on_wechat(self):
        config = {"relationship": "friends", "relationships": {}}

        def fake_read(name, default=None):
            return config.get(name, default)

        def fake_save(**kwargs):
            if "relationships_value" in kwargs:
                config["relationships"] = kwargs["relationships_value"]

        with patch.object(settings, "_read", side_effect=fake_read), \
                patch.object(settings, "save", side_effect=fake_save):
            settings.set_relationship("管子晗", "暧昧中", "douyin")
        self.assertEqual(config["relationships"], {
            "douyin:管子晗": "暧昧中", "wechat:管子晗": "暧昧中",
        })
        with patch.object(settings, "_read", side_effect=fake_read):
            self.assertEqual(settings.relationship_for("管子晗"), "暧昧中")


if __name__ == "__main__":
    unittest.main()
