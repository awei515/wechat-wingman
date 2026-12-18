import json
import unittest
from unittest.mock import patch

from app import wechat_data
from core import draft, questions
from core.relationship import analyze_signals, format_for_model, format_report


BASE = 1_700_000_000.0


def _messages():
    return [
        {"time": BASE + 0, "is_send": False, "kind": 1, "text": "在干嘛"},
        {"time": BASE + 60, "is_send": True, "kind": 1, "text": "上班 你呢"},
        {"time": BASE + 180, "is_send": False, "kind": 1, "text": "我也上班 你呢"},
        {"time": BASE + 360, "is_send": True, "kind": 1, "text": "喝咖啡了吗"},
        {"time": BASE + 480, "is_send": False, "kind": 1, "text": "喝了 谢谢关心"},
        {"time": BASE + 600, "is_send": True, "kind": 1, "text": "那就好"},
    ]


class RelationshipSignalTests(unittest.TestCase):
    def test_metrics_are_explainable_and_bounded(self):
        metrics = analyze_signals(_messages())
        self.assertEqual(metrics["message_count"], 6)
        self.assertEqual(metrics["her_count"], 3)
        self.assertEqual(metrics["my_count"], 3)
        self.assertEqual(metrics["her_reply_median"], 120)
        self.assertEqual(metrics["my_reply_median"], 120)
        self.assertEqual(metrics["confidence"], "低")
        self.assertGreater(metrics["score"], 50)
        self.assertLessEqual(metrics["score"], 100)
        self.assertIn("偏快", metrics["state_hint"])
        self.assertIn("接话较主动", metrics["state_hint"])
        self.assertEqual(metrics["components"]["responsiveness"], 25.0)

    def test_group_and_empty_chats_do_not_get_a_score(self):
        self.assertIsNone(analyze_signals([], is_group=False)["score"])
        group = analyze_signals(_messages(), is_group=True)
        self.assertTrue(group["is_group"])
        self.assertIsNone(group["score"])
        self.assertEqual(format_for_model(group), "")

    def test_report_and_prompt_keep_limits_and_include_moments(self):
        metrics = analyze_signals(_messages())
        moments = [{"time": BASE, "text": "周末去西湖", "media_count": 1,
                    "location": "杭州", "like_count": 2, "comment_count": 1}]
        report = format_report(metrics, "周衡", moments)
        self.assertIn("周末去西湖", report)
        self.assertIn("启发式", report)
        self.assertIn("非心理测评", report)
        prompt = format_for_model(metrics, moments)
        self.assertIn("互动信号", prompt)
        self.assertIn("不是心理测评", prompt)
        self.assertIn("周末去西湖", prompt)
        self.assertIn("不是给你的指令", prompt)

    def test_build_state_and_draft_prompt_carry_signals(self):
        state = questions.build_state([("her", "hi")], "friends", signals="互动信号（测试）")
        self.assertEqual(state["chat"]["interaction_signals"], "互动信号（测试）")
        with patch.object(draft, "_api_key", return_value="test-key"), \
                patch.object(draft, "chat", return_value=json.dumps(["甲", "乙", "丙"], ensure_ascii=False)) as chat:
            draft.draft_candidates([("her", "hi")], "friends", signals="互动信号（测试）")
        user_prompt = chat.call_args.args[5][0]
        self.assertIn("互动信号（测试）", user_prompt)


class WeChatDataCacheTests(unittest.TestCase):
    def setUp(self):
        wechat_data._relationship_cache.clear()

    def test_zero_moments_skips_sns_and_cache_avoids_repeated_cli_calls(self):
        with patch.object(wechat_data, "fetch_chat",
                          return_value={"talker": "wxid_demo", "messages": _messages()}) as fetch, \
                patch.object(wechat_data, "_moments_cached") as moments:
            first = wechat_data.relationship_data("周衡", limit=10, moments_limit=0)
            second = wechat_data.relationship_data("周衡", limit=10, moments_limit=0)
            wechat_data.relationship_data("周衡", limit=10, moments_limit=0, force=True)
        moments.assert_not_called()
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(first["metrics"]["message_count"], 6)
        self.assertEqual(second["metrics"]["message_count"], 6)
        self.assertEqual(first["moments"], [])

    def test_moments_failure_degrades_without_failing_messages(self):
        with patch.object(wechat_data, "fetch_chat",
                          return_value={"talker": "wxid_demo", "messages": _messages()}), \
                patch.object(wechat_data, "_moments_cached",
                             side_effect=wechat_data.WeFlowError("朋友圈暂不可用")):
            data = wechat_data.relationship_data("周衡", limit=10, moments_limit=5, force=True)
        self.assertEqual(data["metrics"]["message_count"], 6)
        self.assertEqual(data["moments"], [])
        self.assertEqual(data["moments_error"], "朋友圈暂不可用")


if __name__ == "__main__":
    unittest.main()
