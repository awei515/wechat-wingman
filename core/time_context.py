# -*- coding: utf-8 -*-
"""给模型调用提供本机当前时间，避免把“今天/明天/星期几”答错。

时间只在本次请求内拼进提示词或 Jev state，不写入配置、日志或聊天记录。
"""
from __future__ import annotations

from datetime import datetime


_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def _local_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now.astimezone() if now.tzinfo is None else now


def _utc_offset(value: datetime) -> str:
    offset = value.strftime("%z")
    if len(offset) == 5 and offset[0] in "+-":
        return f"UTC{offset[:3]}:{offset[3:]}"
    return "本地时间"


def current_time_text(now: datetime | None = None) -> str:
    """返回可直接放进提示词的当前本地日期、星期、时间和 UTC 偏移。"""
    value = _local_now(now)
    return (f"当前本地时间：{value:%Y-%m-%d} {_WEEKDAYS[value.weekday()]} "
            f"{value:%H:%M}（{_utc_offset(value)}）。")


def with_current_time(system: str, now: datetime | None = None, weather: str = "") -> str:
    """在系统提示词前加入当前时间和可选天气；每次调用时现算。

    weather 为空时不提供天气，模型不应凭空猜测天气；时间规则和 system 的位置保持不变。
    """
    lines = [
        current_time_text(now),
        "对话中遇到“今天、昨天、明天、周几、周末”等相对时间，一律以此为基准推断；"
        "不要凭感觉假设日期。",
        "涉及天气、气温、下雨、穿衣或是否适合出门时，以这里提供的天气信息为准；"
        "若天气标注为对方所在地或备用城市，不要把它说成你所在城市的天气，也不要在"
        "不相关时硬提；这里没有天气信息就不要编造。",
    ]
    if weather and str(weather).strip():
        lines.insert(1, str(weather).strip())
    return "\n".join(lines) + f"\n\n{system}"
