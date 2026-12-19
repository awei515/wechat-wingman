# -*- coding: utf-8 -*-
"""对方所在地天气与内部历史格式转换的测试；不访问真实微信/WeFlow/模型。"""
from __future__ import annotations

import unittest
from unittest.mock import patch

import main


class WeatherForModelTests(unittest.TestCase):
    def test_uses_other_party_city_from_message(self):
        with patch.object(main.settings, "weather_enabled", return_value=True), \
                patch.object(main.settings, "weather_city", return_value=""), \
                patch.object(main, "current_weather_text",
                             return_value="当前天气（wttr.in，成都）：晴。") as weather:
            text = main.weather_for_model([("her", None, "马上到成都东")])
        self.assertIn("对方所在地天气参考", text)
        self.assertIn("成都", text)
        self.assertIn("对方消息", text)
        weather.assert_called_once_with("成都")

    def test_does_not_use_user_message_city_or_automatic_ip_location(self):
        with patch.object(main.settings, "weather_enabled", return_value=True), \
                patch.object(main.settings, "weather_city", return_value=""), \
                patch.object(main, "current_weather_text") as weather:
            self.assertEqual(main.weather_for_model([("me", None, "我在上海")]), "")
        weather.assert_not_called()

    def test_uses_explicit_fallback_city_when_no_clue(self):
        with patch.object(main.settings, "weather_enabled", return_value=True), \
                patch.object(main.settings, "weather_city", return_value="北京"), \
                patch.object(main, "current_weather_text",
                             return_value="当前天气（wttr.in，北京）：晴。") as weather:
            text = main.weather_for_model([("her", None, "今天好累")])
        self.assertIn("备用城市：北京", text)
        weather.assert_called_once_with("北京")

    def test_uses_moment_location(self):
        with patch.object(main.settings, "weather_enabled", return_value=True), \
                patch.object(main.settings, "weather_city", return_value=""), \
                patch.object(main, "current_weather_text",
                             return_value="当前天气（wttr.in，杭州）：多云。") as weather:
            text = main.weather_for_model(
                [("her", None, "今天好累")],
                [{"text": "周末愉快", "location": "杭州市西湖区"}],
            )
        self.assertIn("杭州", text)
        self.assertIn("对方朋友圈定位", text)
        weather.assert_called_once_with("杭州")


class AnalyzeHistoryFormatTests(unittest.TestCase):
    def setUp(self):
        self._chats = main.chats
        self._results = main.results
        main.chats = {}
        from queue import Queue
        main.results = Queue()

    def tearDown(self):
        main.chats = self._chats
        main.results = self._results

    def test_analyze_receives_model_format_and_other_party_weather(self):
        raw = [("her", None, "马上到成都东")]
        with patch.object(main, "full_history", return_value=(raw, 1, False)), \
                patch.object(main, "record_key_info"), \
                patch.object(main.wechat_data, "relationship_data",
                             return_value={"metrics": {}, "moments": []}), \
                patch.object(main, "current_weather_text",
                             return_value="当前天气（wttr.in，成都）：晴。") as weather, \
                patch.object(main.settings, "weather_enabled", return_value=True), \
                patch.object(main.settings, "weather_city", return_value=""), \
                patch.object(main.settings, "general_judge_config",
                             return_value={"provider": "deepseek", "model": "",
                                           "base_url": "", "api_key": ""}), \
                patch.object(main, "analyze",
                             return_value={"candidates": [], "warnings": []}) as analyze:
            main.analyze_bg([("her", "马上到成都东", None)], "Alice", 0)
        self.assertEqual(analyze.call_args.args[0], [("her", "马上到成都东", None)])
        self.assertIn("成都", analyze.call_args.kwargs["weather"])
        weather.assert_called_once_with("成都")
        self.assertEqual(main.results.get_nowait()[0], "ok")


if __name__ == "__main__":
    unittest.main()
