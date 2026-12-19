# -*- coding: utf-8 -*-
"""国内公开平台检索：微博、哔哩哔哩。

只由公开账号检索的后台线程调用；不读写配置文件、不打开浏览器，只读取
公开搜索/资料接口。查询词仅使用微信昵称或微信号，不读取聊天正文。
"""
from __future__ import annotations

import http.cookiejar
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

_TIMEOUT = 15.0
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_WEIBO_VISITOR = "https://passport.weibo.com/visitor/genvisitor2"
_WEIBO_PROFILE = "https://weibo.com/ajax/profile/info?screen_name="
_BILI_HOME = "https://www.bilibili.com/"
_BILI_SEARCH = "https://api.bilibili.com/x/web-interface/search/type"
DOMESTIC_SITES = ("微博", "哔哩哔哩")


def is_domestic_result(item) -> bool:
    """公开账号结果是否来自国内平台。"""
    return isinstance(item, dict) and str(item.get("site") or "").strip() in DOMESTIC_SITES


def _norm(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).casefold()


def _open(request, opener=None):
    """打开请求；异常里只保留状态码/通用原因，避免把查询词带进日志。"""
    target = opener.open if opener is not None else urllib.request.urlopen
    try:
        return target(request, timeout=_TIMEOUT)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise RuntimeError("网络连接失败") from exc


def _lookup_weibo(query: str):
    """用匿名访客 cookie 按微博昵称查资料；查不到时返回空列表。"""
    visitor = urllib.request.Request(
        _WEIBO_VISITOR,
        data=urllib.parse.urlencode({
            "cb": "visitor_gray_callback", "tid": "", "from": "weibo",
        }).encode("utf-8"),
        headers={
            "User-Agent": _UA,
            "Referer": "https://weibo.com/",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        },
    )
    with _open(visitor) as response:
        body = response.read().decode("utf-8", "replace")
    match = re.search(r"\{.*\}", body, re.S)
    if not match:
        raise RuntimeError("微博未返回访客凭证")
    try:
        visitor_data = (json.loads(match.group(0)) or {}).get("data") or {}
    except (TypeError, ValueError) as exc:
        raise RuntimeError("微博访客凭证格式异常") from exc
    sub, subp = visitor_data.get("sub"), visitor_data.get("subp")
    if not sub or not subp:
        raise RuntimeError("微博未返回访客凭证")
    profile = urllib.request.Request(
        _WEIBO_PROFILE + urllib.parse.quote(query),
        headers={
            "User-Agent": _UA,
            "Referer": "https://weibo.com/",
            "Accept": "application/json",
            "Cookie": f"SUB={sub}; SUBP={subp}",
        },
    )
    with _open(profile) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))
    data = payload.get("data") if isinstance(payload, dict) else None
    user = (data.get("user") if isinstance(data, dict) else None) or (
        payload.get("user") if isinstance(payload, dict) else None
    )
    if not isinstance(user, dict) or not user:
        return []
    screen_name = str(user.get("screen_name") or "")
    if _norm(screen_name) != _norm(query):
        return []
    idstr = str(user.get("idstr") or user.get("id") or "")
    url = f"https://weibo.com/u/{idstr}" if idstr else "https://weibo.com/n/" + urllib.parse.quote(screen_name)
    return [{"site": "微博", "url": url}]


def _bilibili_opener():
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    home = urllib.request.Request(_BILI_HOME, headers={
        "User-Agent": _UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    with _open(home, opener) as response:
        response.read()
    return opener


def _lookup_bilibili(query: str):
    """匿名搜索 B 站用户，只接受昵称完全一致的账号。"""
    opener = _bilibili_opener()
    params = urllib.parse.urlencode({
        "search_type": "bili_user", "keyword": query, "page": 1,
    })
    request = urllib.request.Request(
        f"{_BILI_SEARCH}?{params}",
        headers={
            "User-Agent": _UA,
            "Referer": "https://search.bilibili.com/",
            "Accept": "application/json",
        },
    )
    with _open(request, opener) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))
    if not isinstance(payload, dict):
        raise RuntimeError("B站接口返回格式异常")
    if payload.get("code") != 0:
        raise RuntimeError(str(payload.get("message") or "B站接口返回错误")[:120])
    data = payload.get("data")
    results = data.get("result") if isinstance(data, dict) else None
    found = []
    for item in results or []:
        if not isinstance(item, dict):
            continue
        if _norm(item.get("uname")) != _norm(query):
            continue
        mid = str(item.get("mid") or "").strip()
        if not mid:
            continue
        found.append({"site": "哔哩哔哩", "url": f"https://space.bilibili.com/{mid}"})
        if len(found) >= 3:
            break
    return found


def lookup(query: str) -> tuple[list[dict], list[str]]:
    """查询微博、B站，返回 ``(结果, 部分失败提示)``。

    使用微信昵称或微信号作为关键词；两个平台都失败时抛异常。这里不打开
    浏览器、不登录账号，也不把查询词作为日志正文输出。
    """
    query = str(query or "").strip()
    if not query:
        raise ValueError("没有可用于检索的昵称或微信号。")
    platforms = (("微博", _lookup_weibo), ("哔哩哔哩", _lookup_bilibili))
    found: list[dict] = []
    warnings: list[str] = []
    succeeded = 0
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="cn-lookup") as pool:
        futures = [(name, pool.submit(fn, query)) for name, fn in platforms]
        for name, future in futures:
            try:
                items = future.result()
                succeeded += 1
            except Exception as exc:
                warnings.append(f"{name}检索失败：{exc}")
                continue
            for item in items or []:
                if item not in found:
                    found.append(item)
    if succeeded == 0:
        raise RuntimeError("；".join(warnings) or "国内平台检索失败。")
    return found, warnings
