# -*- coding: utf-8 -*-
"""给模型调用提供对方所在地的天气和当日概况。

天气通过公开的 wttr.in JSON 接口获取，不发送聊天内容、账号或密钥。默认从对方的
聊天消息或朋友圈里识别城市；识别不到时才使用用户在设置中填写的备用城市。不再按
本机网络出口自动定位，避免把自己的出口城市误当成对方所在地。结果只在进程内缓存，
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

# 常见地级及以上城市（含部分直辖县级市和地区）。只用来在“对方的消息/朋友圈”
# 中做保守识别；消息里的城市名必须带位置动词（在/到/回/去/来/住/待…）才算线索。
_CITY_TEXT = """
北京 上海 天津 重庆 香港 澳门 台北 高雄 台中 台南 新北 桃园 基隆 新竹 嘉义
石家庄 唐山 秦皇岛 邯郸 邢台 保定 张家口 承德 沧州 廊坊 衡水
太原 大同 阳泉 长治 晋城 朔州 晋中 运城 忻州 临汾 吕梁
呼和浩特 包头 乌海 赤峰 通辽 鄂尔多斯 呼伦贝尔 巴彦淖尔 乌兰察布 兴安 锡林郭勒 阿拉善
沈阳 大连 鞍山 抚顺 本溪 丹东 锦州 营口 阜新 辽阳 盘锦 铁岭 葫芦岛
长春 吉林 四平 辽源 通化 白山 松原 白城 延边
哈尔滨 齐齐哈尔 鸡西 鹤岗 双鸭山 大庆 伊春 佳木斯 七台河 牡丹江 黑河 绥化 大兴安岭
南京 无锡 徐州 常州 苏州 南通 连云港 淮安 盐城 扬州 镇江 泰州 宿迁
杭州 宁波 温州 嘉兴 湖州 绍兴 金华 衢州 舟山 台州 丽水
合肥 芜湖 蚌埠 淮南 马鞍山 淮北 铜陵 安庆 黄山 滁州 阜阳 宿州 六安 亳州 池州 宣城
福州 厦门 莆田 三明 泉州 漳州 南平 龙岩 宁德
南昌 景德镇 萍乡 九江 新余 鹰潭 赣州 吉安 宜春 抚州 上饶
济南 青岛 淄博 枣庄 东营 烟台 潍坊 济宁 泰安 威海 日照 临沂 德州 聊城 滨州 菏泽
郑州 开封 洛阳 平顶山 安阳 鹤壁 新乡 焦作 濮阳 许昌 漯河 三门峡 南阳 商丘 信阳 周口 驻马店 济源
武汉 黄石 十堰 宜昌 襄阳 鄂州 荆门 孝感 荆州 黄冈 咸宁 随州 恩施 仙桃 潜江 天门 神农架
长沙 株洲 湘潭 衡阳 邵阳 岳阳 常德 张家界 益阳 郴州 永州 怀化 娄底 湘西
广州 韶关 深圳 珠海 汕头 佛山 江门 湛江 茂名 肇庆 惠州 梅州 汕尾 河源 阳江 清远 东莞 中山 潮州 揭阳 云浮
南宁 柳州 桂林 梧州 北海 防城港 钦州 贵港 玉林 百色 贺州 河池 崇左
海口 三亚 三沙 儋州 五指山 琼海 文昌 万宁
成都 自贡 攀枝花 泸州 德阳 绵阳 广元 遂宁 内江 乐山 南充 眉山 宜宾 广安 达州 雅安 巴中 资阳 阿坝 甘孜 凉山
贵阳 六盘水 遵义 安顺 毕节 铜仁 黔西南 黔东南 黔南
昆明 曲靖 玉溪 保山 昭通 丽江 普洱 临沧 楚雄 红河 文山 西双版纳 大理 德宏 怒江 迪庆
拉萨 日喀则 昌都 林芝 山南 那曲
西安 铜川 宝鸡 咸阳 渭南 延安 汉中 榆林 安康 商洛
兰州 嘉峪关 金昌 白银 天水 武威 张掖 平凉 酒泉 庆阳 定西 陇南 临夏 甘南
西宁 海东 海北 黄南 果洛 玉树 海西
银川 石嘴山 吴忠 固原 中卫
乌鲁木齐 克拉玛依 吐鲁番 哈密 昌吉 博尔塔拉 巴音郭楞 阿克苏 克孜勒苏 喀什 和田 伊犁 塔城 阿勒泰
石河子 阿拉尔 图木舒克 五家渠 北屯 铁门关 双河 可克达拉 昆玉
"""
_CITY_NAMES = tuple(dict.fromkeys(_CITY_TEXT.split()))
_LOCATION_CUES = (
    "在", "到", "回", "去", "来", "住", "待", "老家", "来自", "坐标",
    "抵达", "到了", "人在", "现居", "定居", "出差", "旅游", "玩",
)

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


def _city_in_text(text, require_cue: bool = True) -> str:
    """从一段文本中取最后一个城市名；消息文本必须带位置动词才算线索。"""
    value = str(text or "").strip()
    if not value:
        return ""
    found = []
    for city in _CITY_NAMES:
        start = 0
        while True:
            index = value.find(city, start)
            if index < 0:
                break
            if not require_cue or any(
                cue in value[max(0, index - 6):index] for cue in _LOCATION_CUES
            ):
                found.append((index + len(city), city))
            start = index + len(city)
    if not found:
        return ""
    found.sort()
    return found[-1][1]


def infer_weather_location(messages=(), moments=(), is_group: bool = False, notes: str = ""):
    """从对方的聊天消息/朋友圈推断所在地。

    messages 使用内部历史格式 ``(who, sender, text)``；只读取 ``who == "her"`` 的
    消息。群聊不根据成员消息推断（无法确定是对哪个成员），返回空。
    notes 是用户在“关键信息”里填写的备注，只在消息和朋友圈都没有线索时参考。
    返回 ``(city, source)``；没有可靠线索时二者都为空。
    """
    if is_group:
        return "", ""
    for item in reversed(list(messages or [])):
        try:
            who, text = item[0], item[2]
        except (IndexError, TypeError):
            continue
        if who != "her":
            continue
        city = _city_in_text(text, require_cue=True)
        if city:
            return city, "对方消息"
    for moment in list(moments or []):
        if not isinstance(moment, dict):
            continue
        city = _city_in_text(moment.get("location"), require_cue=False)
        if city:
            return city, "对方朋友圈定位"
        city = _city_in_text(moment.get("text"), require_cue=True)
        if city:
            return city, "对方朋友圈"
    city = _city_in_text(notes, require_cue=True)
    if city:
        return city, "你记录的对方关键信息"
    return "", ""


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
    location = str(city or "").strip() or _value(area.get("areaName")) or "查询城市"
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
    if not city:
        raise ValueError("weather city is required")
    path = quote(city, safe="")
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
    if not city:
        return ""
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
