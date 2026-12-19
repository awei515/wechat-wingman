# -*- coding: utf-8 -*-
import unittest
from unittest.mock import mock_open, patch

from app import settings


class WeatherSettingsTests(unittest.TestCase):
    def test_defaults(self):
        with patch.object(settings, "_read", side_effect=lambda name, default=None: default):
            self.assertTrue(settings.weather_enabled())
            self.assertEqual(settings.weather_city(), "")

    def test_reads_configured_values(self):
        config = {"weather_enabled": False, "weather_city": " 北京 "}
        with patch.object(settings, "_read", side_effect=lambda name, default=None: config.get(name, default)):
            self.assertFalse(settings.weather_enabled())
            self.assertEqual(settings.weather_city(), "北京")

    def test_save_persists_switch_and_trimmed_city(self):
        with patch.object(settings, "_read", side_effect=lambda name, default=None: default), \
                patch.object(settings, "_read_env", return_value=""), \
                patch.object(settings, "_get_key", return_value=""), \
                patch.object(settings, "_set_key"), patch.object(settings, "_notify_env"), \
                patch("builtins.open", mock_open()), patch.object(settings.json, "dump") as dump:
            settings.save(weather_enabled_on=False, weather_city_text=" 北京 ")
        data = dump.call_args.args[0]
        self.assertFalse(data["weather_enabled"])
        self.assertEqual(data["weather_city"], "北京")

    def test_save_preserves_city_when_argument_is_none(self):
        config = {"weather_city": "上海", "weather_enabled": False}
        with patch.object(settings, "_read", side_effect=lambda name, default=None: config.get(name, default)), \
                patch.object(settings, "_read_env", return_value=""), \
                patch.object(settings, "_get_key", return_value=""), \
                patch.object(settings, "_set_key"), patch.object(settings, "_notify_env"), \
                patch("builtins.open", mock_open()), patch.object(settings.json, "dump") as dump:
            settings.save(logging_level_text="DEBUG")
        data = dump.call_args.args[0]
        self.assertEqual(data["weather_city"], "上海")
        self.assertFalse(data["weather_enabled"])


if __name__ == "__main__":
    unittest.main()
