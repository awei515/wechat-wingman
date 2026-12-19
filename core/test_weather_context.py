# -*- coding: utf-8 -*-
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from core import draft, engine, llm_judge, questions
from core.jev_client import JevError
from core.time_context import with_current_time
from core.weather_context import (
    condition_text,
    current_weather_text,
    infer_weather_location,
    reset_cache,
    weather_from_payload,
)


PAYLOAD = {
    "current_condition": [{
        "temp_C": "-6",
        "FeelsLikeC": "-10",
        "humidity": "50",
        "windspeedKmph": "9",
        "weatherCode": "113",
        "lang_zh": [{"value": "Sunny"}],
    }],
    "nearest_area": [{
        "areaName": [{"value": "Beijing"}],
        "region": [{"value": "Beijing"}],
        "country": [{"value": "China"}],
    }],
    "weather": [{
        "mintempC": "-7",
        "maxtempC": "0",
        "hourly": [{"chanceofrain": "10"}, {"chanceofrain": "30"}],
    }],
}


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.closed = False

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")

    def close(self):
        self.closed = True


class Opener:
    def __init__(self, payload=None, error=None):
        self.payload = payload or PAYLOAD
        self.error = error
        self.calls = []

    def __call__(self, request, timeout):
        self.calls.append((request, timeout))
        if self.error:
            raise self.error
        return FakeResponse(self.payload)


class WeatherContextTests(unittest.TestCase):
    def setUp(self):
        reset_cache()

    def test_condition_code_is_localized(self):
        self.assertEqual(condition_text(113), "晴")
        self.assertEqual(condition_text("149"), "烟霾")
        self.assertEqual(condition_text(999, "Unknown"), "Unknown")

    def test_payload_formats_weather_and_day_summary(self):
        text = weather_from_payload(PAYLOAD, city="北京")
        self.assertIn("当前天气（wttr.in，北京）：晴", text)
        self.assertIn("气温 -6°C", text)
        self.assertIn("体感 -10°C", text)
        self.assertIn("湿度 50%", text)
        self.assertIn("风速 9 km/h", text)
        self.assertIn("当天 -7°C~0°C", text)
        self.assertIn("降水概率最高 30%", text)

    def test_payload_uses_area_name_when_city_missing(self):
        text = weather_from_payload(PAYLOAD)
        self.assertIn("当前天气（wttr.in，Beijing）：晴", text)

    def test_fetch_encodes_city_and_uses_timeout(self):
        opener = Opener()
        text = current_weather_text("北京", timeout=3, opener=opener)
        self.assertIn("北京", text)
        request, timeout = opener.calls[0]
        self.assertEqual(timeout, 3)
        self.assertEqual(
            request.full_url,
            "https://wttr.in/%E5%8C%97%E4%BA%AC?format=j1&lang=zh",
        )

    def test_empty_city_does_not_query_auto_location(self):
        opener = Opener()
        self.assertEqual(current_weather_text("", opener=opener), "")
        self.assertEqual(opener.calls, [])

    def test_infer_city_from_other_party_message(self):
        messages = [
            ("her", None, "马上到成都东"),
            ("me", None, "我在上海等你"),
            ("her", None, "电竞的人来成都都吃"),
        ]
        self.assertEqual(infer_weather_location(messages), ("成都", "对方消息"))
        self.assertEqual(
            infer_weather_location([("her", None, "我不是 但我在杭州挺久了")]),
            ("杭州", "对方消息"),
        )

    def test_city_in_message_requires_location_cue(self):
        self.assertEqual(infer_weather_location([("her", None, "我喜欢北京烤鸭")]), ("", ""))
        self.assertEqual(
            infer_weather_location([("her", None, "我在北京烤鸭店")]),
            ("北京", "对方消息"),
        )

    def test_inference_ignores_user_messages_and_groups(self):
        self.assertEqual(infer_weather_location([("me", None, "我在上海")]), ("", ""))
        self.assertEqual(
            infer_weather_location([("her", None, "我在成都")], is_group=True),
            ("", ""),
        )

    def test_inference_falls_back_to_moments_location_then_text(self):
        self.assertEqual(
            infer_weather_location(
                [("her", None, "今天好累")],
                [{"text": "周末愉快", "location": "杭州市西湖区"}],
            ),
            ("杭州", "对方朋友圈定位"),
        )
        self.assertEqual(
            infer_weather_location(
                [],
                [{"text": "出差到苏州", "location": ""}],
            ),
            ("苏州", "对方朋友圈"),
        )

    def test_inference_uses_key_info_notes_last(self):
        self.assertEqual(
            infer_weather_location(
                [("her", None, "今天好累")],
                [{"text": "周末愉快", "location": ""}],
                notes="对方在成都工作，平时喜欢火锅",
            ),
            ("成都", "你记录的对方关键信息"),
        )
        self.assertEqual(
            infer_weather_location(
                [("her", None, "马上到杭州")],
                notes="对方在成都工作",
            ),
            ("杭州", "对方消息"),
        )

    def test_success_is_cached(self):
        opener = Opener()
        first = current_weather_text("北京", opener=opener)
        second = current_weather_text("北京", opener=opener)
        self.assertEqual(first, second)
        self.assertEqual(len(opener.calls), 1)
        reset_cache()
        current_weather_text("北京", opener=opener)
        self.assertEqual(len(opener.calls), 2)

    def test_failure_returns_empty_and_is_cached(self):
        opener = Opener(error=OSError("offline"))
        self.assertEqual(current_weather_text("北京", opener=opener), "")
        self.assertEqual(current_weather_text("北京", opener=opener), "")
        self.assertEqual(len(opener.calls), 1)

    def test_prompt_includes_weather_and_refuses_to_invent_it(self):
        now = datetime(2026, 12, 19, 10, 41, tzinfo=timezone(timedelta(hours=8)))
        weather = "当前天气（wttr.in，北京）：晴，气温 -6°C。"
        system = with_current_time("原始规则", now, weather=weather)
        self.assertIn(weather, system)
        self.assertIn("没有天气信息就不要编造", system)
        self.assertTrue(system.endswith("原始规则"))
        without = with_current_time("原始规则", now)
        self.assertNotIn(weather, without)
        self.assertIn("没有天气信息就不要编造", without)

    def test_build_state_carries_weather_only_when_present(self):
        state = questions.build_state([("her", "hi")], "friends", weather="当前天气：晴")
        self.assertEqual(state["chat"]["weather"], "当前天气：晴")
        state = questions.build_state([("her", "hi")], "friends")
        self.assertNotIn("weather", state["chat"])

    def test_draft_and_opener_prompts_receive_weather(self):
        weather = "当前天气（wttr.in，北京）：晴。"
        with patch.object(draft, "_api_key", return_value="k"), \
                patch.object(draft, "chat",
                             return_value=json.dumps(["甲", "乙", "丙"], ensure_ascii=False)) as chat:
            draft.draft_candidates([("her", "hi")], "friends", weather=weather)
        self.assertIn(weather, chat.call_args.args[4])
        with patch.object(draft, "_api_key", return_value="k"), \
                patch.object(draft, "chat",
                             return_value=json.dumps(["甲", "乙", "丙"], ensure_ascii=False)) as chat:
            draft.draft_openers([("her", "hi")], "friends", weather=weather)
        self.assertIn(weather, chat.call_args.args[4])

    def test_llm_judge_uses_weather_from_state(self):
        state = {"chat": {"weather": "当前天气（wttr.in，北京）：晴。"}}
        question = {"x": {"type": "noul", "instructions": "test"}}
        with patch.object(llm_judge, "chat",
                          return_value='{"answers":{"x":{"type":"noul","noul":0.5}}}') as chat:
            llm_judge.ask(state, question, provider="deepseek",
                          model="deepseek-chat", api_key="judge-key")
        self.assertIn("当前天气（wttr.in，北京）：晴。", chat.call_args.args[4])
        with patch.object(llm_judge, "chat", return_value="reply_a") as chat:
            llm_judge.select_best(state, ["a", "b"], provider="deepseek",
                                  model="deepseek-chat", api_key="judge-key")
        self.assertIn("当前天气（wttr.in，北京）：晴。", chat.call_args.args[4])

    def test_engine_passes_weather_into_judge_state(self):
        with patch.object(engine, "build_state", wraps=engine.build_state) as build_state, \
                patch.object(engine, "ask_jev", side_effect=JevError("stop", 401)):
            with self.assertRaises(JevError):
                engine.analyze([("her", "hi")], "friends", weather="当前天气：晴")
        self.assertEqual(build_state.call_args.kwargs["weather"], "当前天气：晴")


if __name__ == "__main__":
    unittest.main()
