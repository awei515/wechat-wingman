import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from core import draft, llm_judge, questions
from core.time_context import current_time_text, with_current_time


class TimeContextTests(unittest.TestCase):
    def test_formats_date_weekday_time_and_offset(self):
        now = datetime(2026, 12, 19, 10, 41, tzinfo=timezone(timedelta(hours=8)))
        text = current_time_text(now)
        self.assertIn("2026-12-19", text)
        self.assertIn("星期六", text)
        self.assertIn("10:41", text)
        self.assertIn("UTC+08:00", text)

    def test_sunday_and_negative_offset(self):
        now = datetime(2026, 12, 20, 23, 5, tzinfo=timezone(timedelta(hours=-5)))
        text = current_time_text(now)
        self.assertIn("星期日", text)
        self.assertIn("UTC-05:00", text)

    def test_with_current_time_prepends_context_and_keeps_rules(self):
        now = datetime(2026, 12, 19, 10, 41, tzinfo=timezone(timedelta(hours=8)))
        system = with_current_time("原始规则", now)
        self.assertTrue(system.startswith(current_time_text(now)))
        self.assertTrue(system.endswith("原始规则"))
        self.assertIn("相对时间", system)
        self.assertIn("不要凭感觉假设日期", system)

    def test_build_state_carries_current_time(self):
        state = questions.build_state([("her", "hi")], "friends")
        text = state["chat"]["current_time"]
        self.assertRegex(text, r"\d{4}-\d{2}-\d{2} 星期[一二三四五六日]")

    def test_draft_candidates_prompt_includes_current_time(self):
        with patch.object(draft, "_api_key", return_value="test-key"), \
                patch.object(draft, "chat",
                             return_value=json.dumps(["甲", "乙", "丙"], ensure_ascii=False)) as chat:
            draft.draft_candidates([("her", "hi")], "friends")
        system = chat.call_args.args[4]
        self.assertIn("当前本地时间：", system)
        self.assertIn("不要凭感觉假设日期", system)

    def test_draft_openers_prompt_includes_current_time(self):
        with patch.object(draft, "_api_key", return_value="test-key"), \
                patch.object(draft, "chat",
                             return_value=json.dumps(["甲", "乙", "丙"], ensure_ascii=False)) as chat:
            draft.draft_openers([("her", "hi")], "friends")
        system = chat.call_args.args[4]
        self.assertIn("当前本地时间：", system)
        self.assertIn("不要凭感觉假设日期", system)

    def test_llm_judge_and_selector_prompts_include_current_time(self):
        question = {"x": {"type": "noul", "instructions": "test"}}
        with patch.object(llm_judge, "chat",
                          return_value='{"answers":{"x":{"type":"noul","noul":0.5}}}') as chat:
            result = llm_judge.ask({"chat": {}}, question, provider="deepseek",
                                   model="deepseek-chat", api_key="judge-key")
        self.assertEqual(result["answers"]["x"]["noul"], 0.5)
        self.assertIn("当前本地时间：", chat.call_args.args[4])

        with patch.object(llm_judge, "chat", return_value="reply_a") as chat:
            llm_judge.select_best({"chat": {}}, ["a", "b"], provider="deepseek",
                                  model="deepseek-chat", api_key="judge-key")
        self.assertIn("当前本地时间：", chat.call_args.args[4])


if __name__ == "__main__":
    unittest.main()
