# -*- coding: utf-8 -*-
"""从聊天记录里自动摘录对方的关键信息（年龄、生日、常住地、身份）。

只做保守的规则提取：只读对方（who == "her"）的消息，并结合紧邻的提问。
摘不到的字段宁可留空，交给用户手动补充，不靠猜测补齐。
"""
from __future__ import annotations

import re


_AGE_PATTERNS = [
    re.compile(r"(?:我(?:今年|现在|已经)?|今年|年龄(?:是|[:：])?)\s*(\d{1,2})\s*(?:周岁|岁)"),
    re.compile(r"^\s*(\d{1,2})\s*(?:周岁|岁)?\s*$"),
]
_AGE_HINT = re.compile(r"(?:多大|几岁|年龄|属什么|哪年(?:出生|生))")
_BIRTH_PATTERNS = [
    re.compile(r"生日\s*(?:是|在|[:：])?\s*"
               r"(\d{4}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}\s*[日号]?|\d{1,2}\s*月\s*\d{1,2}\s*[日号]?)"),
    re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]\s*(?:是)?(?:我)?(?:的)?生日"),
    re.compile(r"我(?:是)?(?:在)?\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]\s*(?:出生|生的)"),
]
_BIRTH_HINT = re.compile(r"(?:生日|几月几号生|什么时候生|哪天生)")
_SHORT_DATE = re.compile(r"^\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?\s*$")
_KNOWN_PLACES = (
    "北京 上海 天津 重庆 广东 广州 深圳 浙江 杭州 宁波 江苏 南京 苏州 陕西 西安 "
    "四川 成都 湖北 武汉 湖南 长沙 河南 郑州 山东 济南 青岛 福建 福州 厦门 安徽 合肥 "
    "江西 南昌 河北 石家庄 山西 太原 辽宁 沈阳 大连 吉林 长春 黑龙江 哈尔滨 云南 昆明 "
    "贵州 贵阳 广西 南宁 海南 海口 甘肃 兰州 青海 西宁 宁夏 银川 新疆 乌鲁木齐 西藏 拉萨 "
    "内蒙古 呼和浩特 香港 澳门 台湾 台北"
).split()
_PLACE_RE = re.compile(
    r"我(?:现在|目前|一直)?(?:在|住在|生活在|来自)([^\s，。,.!！?？]{2,12}?)(?=工作|上班|上学|读书|生活|长大|发展|呢|啊|呀|了|，|。|,|$)")
_PLACE_NATIVE_RE = re.compile(r"我(?:是|来自)([^\s，。,.!！?？]{2,8})(?:的|人)")
_JOB_RE = re.compile(
    r"我(?:现在|目前|还是)?(?:是|在读|正在|在做)\s*([^，。,.!！?？]{0,14}?"
    r"(?:学生|研究生|博士|老师|医生|护士|程序员|设计师|会计|律师|销售|运营|工程师|实习|上班族))")
_PREF_RE = re.compile(
    r"我(?:平时|平常|平时也|比较|很|最|也|还|挺)?"
    r"(?:喜欢|爱|爱好是|爱好有|爱好|偏爱)([^，。,.!！?？\n]{1,30})")


def _normalize_birth(text: str) -> str:
    text = text.strip()
    match = re.search(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})", text)
    if match:
        return f"{int(match.group(1))}年{int(match.group(2))}月{int(match.group(3))}日"
    match = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})", text)
    if match:
        return f"{int(match.group(1))}月{int(match.group(2))}日"
    return text


def extract_key_info(messages) -> dict:
    """messages: (who, sender, text) 序列。返回 {'age','birthday','notes'}。"""
    age = ""
    birthday = ""
    notes: list[str] = []
    last_me_question = ""
    for item in messages:
        try:
            who, _name, text = item[0], item[1], item[2]
        except (IndexError, TypeError):
            continue
        text = str(text or "").strip()
        if not text:
            continue
        if who == "me":
            last_me_question = text if (_AGE_HINT.search(text) or _BIRTH_HINT.search(text)) else ""
            continue
        if who != "her":
            continue
        if not age:
            for pattern in _AGE_PATTERNS:
                match = pattern.search(text)
                if match:
                    value = int(match.group(1))
                    if 14 <= value <= 99 and (pattern is not _AGE_PATTERNS[1] or _AGE_HINT.search(last_me_question)):
                        age = str(value)
                        break
            if not age and _AGE_HINT.search(last_me_question):
                # “你多大啊” -> “21” / “今年 21”
                match = re.match(r"^\s*(?:今年)?\s*(\d{1,2})\s*(?:岁)?\s*$", text)
                if match and 14 <= int(match.group(1)) <= 99:
                    age = str(int(match.group(1)))
        if not birthday:
            for pattern in _BIRTH_PATTERNS:
                match = pattern.search(text)
                if match:
                    raw = match.group(1) if match.lastindex == 1 else "月".join(match.groups())
                    birthday = _normalize_birth(raw)
                    break
            if not birthday and _BIRTH_HINT.search(last_me_question):
                match = _SHORT_DATE.match(text)
                if match:
                    birthday = f"{int(match.group(1))}月{int(match.group(2))}日"
        place = ""
        match = _PLACE_RE.search(text)
        if not match:
            match = _PLACE_NATIVE_RE.search(text)
        if match:
            candidate = match.group(1).strip()
            if candidate in _KNOWN_PLACES or any(candidate.startswith(p) for p in _KNOWN_PLACES):
                place = candidate
            elif candidate.endswith(("省", "市", "区", "县", "州")):
                place = candidate
        job = ""
        match = _JOB_RE.search(text)
        if match:
            job = match.group(1).strip()
        preference = ""
        match = _PREF_RE.search(text)
        if match:
            candidate = match.group(1).strip(" 　")
            # “我喜欢你/他/这个”是评价而不是可复用的喜好信息，宁可不记。
            if candidate and not re.match(r"^(?:你|他|她|它|这|那)", candidate):
                preference = "喜欢" + candidate
        for note in (place, job, preference):
            if note and not any(note in old or old in note for old in notes):
                notes.append(note)
        last_me_question = ""
    return {"age": age, "birthday": birthday, "notes": "；".join(notes)[:300]}


def merge_key_info(existing: dict, extracted: dict) -> dict:
    """只补空字段、追加新备注，不覆盖用户手动填的内容。"""
    existing = dict(existing or {})
    extracted = dict(extracted or {})
    result = {
        "age": existing.get("age") or extracted.get("age") or "",
        "birthday": existing.get("birthday") or extracted.get("birthday") or "",
        "notes": existing.get("notes") or "",
    }
    old_notes = result["notes"]
    additions = [part for part in str(extracted.get("notes") or "").split("；")
                 if part and part not in old_notes]
    if additions:
        result["notes"] = "；".join(([old_notes] if old_notes else []) + additions)[:300]
    return result
