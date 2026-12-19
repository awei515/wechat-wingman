# -*- coding: utf-8 -*-
"""给模型调用提供当前天气和当日概况。

天气通过公开的 wttr.in JSON 接口获取，不发送聊天内容、账号或密钥。城市留空时由
wttr.in 按网络出口定位；如果用户设置了城市，则按城市名查询。结果只在进程内缓存，
不写入磁盘。天气获取失败时返回空字符串，提示词仍然可以使用日期和时间。
"""
from __future__ import annotations

import json
import threading
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

try:
    from .diagnostics import log_event
except ImportError:
    from diagnostics import log_event


WEATHER_TTL_SECONDS = 30 * 60
WEATHER_FAILURE_TTL_SECONDS = 5 * 60
WEATHER_TIMEOUT_SECONDS = 8.0
WEATHER_URL = "https://wttr.in/{city}?format=j1&lang=zh"

_CACHE = {}
_CACHE_LOCK = threading.Lock()

# wttr.in / WorldWeatherOnline weatherCode -> 中文天气现象。
_CONDITIONS = {
    113: "晴",
    116: "多云",
    119: "阴",
    122: "阴",
    143: "薄雾",
    149: "烟霾",
    176: "局部有雨",
    179: "局部有雪",
    182: "局部雨夹雪",
    185: "局部冻毛毛雨",
    200: "局部雷雨",
    227: "吹雪",
    230: "暴风雪",
    248: "雾",
    260: "冻雾",
    263: "局部毛毛雨",
    266: "毛毛雨",
    281: "冻毛毛雨",
    284: "强冻毛毛雨",
    293: "局部小雨",
    296: "小雨",
    299: "局部中雨",
    302: "中雨",
    305: "局部大雨",
    308: "大雨",
    311: "局部冻雨",
    314: "冻雨",
    317: "局部雨夹雪",
    320: "雨夹雪",
    323: "局部小雪",
    326: "小雪",
    329: "局部中雪",
    332: "中雪",
    335: "局部大雪",
    338: "大雪",
    350: "冰粒",
    353: "小阵雨",
    356: "中到大阵雨",
    359: "暴雨",
    362: "局部雨夹雪阵雨",
    365: "雨夹雪阵雨",
    368: "局部阵雪",
    371: "阵雪",
    374: "局部冰粒阵雨",
    377: "冰粒阵雨",
    386: "局部雷阵雨",
    389: "雷阵雨",
    392: "局部雷雪",
    395: "雷雪",
}


def reset_cache() -> None:
    """清空天气缓存（测试和手动刷新时使用）。"""
    with _CACHE_LOCK:
        _CACHE.clear()


def _value(items, default: str = "") -> str:
    """wttr.in 的很多字段是 [{"value": "..."}] 形式。"""
    try:
        item = items[0]
        if isinstance(item, dict):
            return str(item.get("value", default))
        return str(item)
    except (TypeError, KeyError, IndexError):
        return default


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else round(number, 1)


def _temperature(value) -> str:
    number = _number(value)
    if number is None:
        return ""
    return f"{number}°C"


def condition_text(code, fallback: str = "") -> str:
    """把 wttr.in 的 weatherCode 转成中文天气现象。"""
    try:
        key = int(code)
    except (TypeError, ValueError):
        key = None
    if key in _CONDITIONS:
        return _CONDITIONS[key]
    return str(fallback or "天气状况未知").strip()


def _day_precipitation(day: dict) -> tuple[int, int]:
    rain = 0
    snow = 0
    for hour in day.get("hourly") or []:
        if not isinstance(hour, dict):
            continue
        for key, target in (("chanceofrain", "rain"), ("chanceofsnow", "snow")):
            number = _number(hour.get(key))
            if number is None:
                continue
            if target == "rain":
                rain = max(rain, int(number))
            else:
                snow = max(snow, int(number))
    return rain, snow


def weather_from_payload(payload: dict, city: str = "") -> str:
    """把 wttr.in JSON 转成一行可直接放进提示词的天气摘要。

    不做网络请求，方便单测；payload 不符合预期时返回空字符串。
    """
    if not isinstance(payload, dict):
        return ""
    try:
        current = (payload.get("current_condition") or [])[0]
    except (IndexError, TypeError):
        return ""
    if not isinstance(current, dict):
        return ""

    area = ((payload.get("nearest_area") or [{}])[0] or {}) if isinstance(payload.get("nearest_area"), list) else {}
    location = str(city or "").strip() or _value(area.get("areaName")) or "当前位置"
    condition = condition_text(
        current.get("weatherCode"),
        _value(current.get("lang_zh")) or _value(current.get("weatherDesc")),
    )
    temp = _temperature(current.get("temp_C"))
    feels = _temperature(current.get("FeelsLikeC"))
    humidity = _number(current.get("humidity"))
    wind = _number(current.get("windspeedKmph"))

    parts = [f"当前天气（wttr.in，{location}）：{condition}"]
    if temp:
        parts.append(f"气温 {temp}")
    if feels and feels != temp:
        parts.append(f"体感 {feels}")
    if humidity is not None:
        parts.append(f"湿度 {int(round(humidity))}%")
    if wind is not None:
        parts.append(f"风速 {wind} km/h")

    today = (payload.get("weather") or [])
    if today and isinstance(today[0], dict):
        day = today[0]
        low, high = _temperature(day.get("mintempC")), _temperature(day.get("maxtempC"))
        if low and high:
            parts.append(f"当天 {low}~{high}")
        rain, snow = _day_precipitation(day)
        if rain or snow:
            chance = f"降水概率最高 {max(rain, snow)}%"
            parts.append(chance)
    return "，".join(parts) + "。"


def fetch_weather_text(city: str = "", timeout: float = WEATHER_TIMEOUT_SECONDS, opener=None) -> str:
    """请求 wttr.in 并格式化天气；异常直接抛给调用方。"""
    city = str(city or "").strip()
    path = quote(city, safe="") if city else ""
    url = WEATHER_URL.format(city=path)
    request = Request(url, headers={
        "User-Agent": "WeChatWingman/weather",
        "Accept": "application/json",
    })
    if opener is None:
        response = urlopen(request, timeout=timeout)
    else:
        response = opener(request, timeout=timeout)
    try:
        body = response.read()
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()
    if isinstance(body, bytes):
        body = body.decode("utf-8", errors="replace")
    payload = json.loads(body)
    return weather_from_payload(payload, city=city)


def current_weather_text(city: str = "", timeout: float = WEATHER_TIMEOUT_SECONDS, opener=None) -> str:
    """返回带缓存的当前天气文本；失败时返回空字符串，不阻塞调用方流程。"""
    city = str(city or "").strip()
    key = city.casefold()
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached and cached[0] > now:
            return cached[1]
        try:
            text = fetch_weather_text(city, timeout=timeout, opener=opener).strip()
        except Exception as error:
            log_event("weather.unavailable", level="warning", city=city or "auto",
                      error_type=type(error).__name__)
            text = ""
        ttl = WEATHER_TTL_SECONDS if text else WEATHER_FAILURE_TTL_SECONDS
        _CACHE[key] = (now + ttl, text)
        return text
