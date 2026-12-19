import json
import unittest
from unittest.mock import patch

from core import draft


class DraftTopicsTests(unittest.TestCase):
    def test_topics_use_topic_prompt_and_parse_three(self):
        with patch.object(draft, "_api_key", return_value="k"), \
                patch.object(draft, "chat",
                             return_value=json.dumps(
                                 ["先接住你，周末我也去了趟公园", "哈哈那挺累的，后来有没有顺利到家？", "说到这个，你最近有看什么电影吗？"],
                                 ensure_ascii=False)) as chat:
            cands = draft.draft_topics([("her", "刚下班有点累")], "friends")
        self.assertEqual(len(cands), 3)
        system = chat.call_args.args[4]
        user = chat.call_args.args[5][0]
        self.assertIn("换个话题", system)
        self.assertIn("不要生硬", system)
        self.assertIn("换个话题", user)
        self.assertIn("刚下班有点累", user)

    def test_topics_require_a_candidate(self):
        from core.jev_client import JevError
        with patch.object(draft, "_api_key", return_value="k"), \
                patch.object(draft, "chat", return_value="[]"), \
                self.assertRaises(JevError):
            draft.draft_topics([("her", "hi")], "friends")


if __name__ == "__main__":
    unittest.main()
