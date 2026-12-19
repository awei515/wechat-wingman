import json
import unittest
from unittest.mock import patch

from core import draft, engine


class EmojiRuleTests(unittest.TestCase):
    def test_all_drafters_default_to_moderate_emoji(self):
        with patch.object(draft, "_api_key", return_value="k"), \
                patch.object(draft, "chat", return_value=json.dumps(
                    ["好呀😊", "听起来不错", "周末一起吧～"], ensure_ascii=False)) as chat:
            draft.draft_candidates([("her", "周末去哪玩")], "friends")
            draft.draft_openers([("her", "最近有点忙")], "friends")
            draft.draft_topics([("her", "刚下班")], "friends")
        for call in chat.call_args_list:
            system = call.args[4]
            self.assertIn(draft.EMOJI_ON_RULE, system)
            self.assertNotIn(draft.EMOJI_OFF_RULE, system)

    def test_emoji_off_rule_is_used_for_all_three_drafters(self):
        with patch.object(draft, "_api_key", return_value="k"), \
                patch.object(draft, "chat", return_value=json.dumps(
                    ["好呀", "听起来不错", "周末一起吧"], ensure_ascii=False)) as chat:
            draft.draft_candidates([("her", "周末去哪玩")], "friends", emoji=False)
            draft.draft_openers([("her", "最近有点忙")], "friends", emoji=False)
            draft.draft_topics([("her", "刚下班")], "friends", emoji=False)
        for call in chat.call_args_list:
            system = call.args[4]
            self.assertIn(draft.EMOJI_OFF_RULE, system)
            self.assertNotIn(draft.EMOJI_ON_RULE, system)

    def test_engine_passes_emoji_setting_to_draft(self):
        answers = {
            "reply_decision": {"type": "choice", "choice": "reply"},
            "true_intent": {"type": "choice", "choice": "small_talk"},
            "she_needs": {"type": "choice", "choice": "connection"},
        }
        with patch.object(engine, "ask_jev", return_value={"answers": answers}), \
                patch.object(engine, "validate_answers", side_effect=lambda value, _q, **_kw: value), \
                patch.object(engine, "draft_candidates", return_value=["好"]) as draft_mock, \
                patch.object(engine, "log_event"):
            result = engine.analyze([("her", "hi")], "friends", judge_mode="jev_only", emoji=False)
        self.assertEqual(result["best_reply"], "好")
        self.assertFalse(draft_mock.call_args.kwargs["emoji"])


if __name__ == "__main__":
    unittest.main()
