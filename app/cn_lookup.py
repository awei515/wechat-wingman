# -*- coding: utf-8 -*-
"""国内公开平台检索：抖音、快手、微博。

只由公开账号检索的后台线程调用；不读写配置文件、不打开浏览器，只读取
公开搜索/资料接口。查询词仅使用微信昵称或微信号，不读取聊天正文。
"""
from __future__ import annotations

import html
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
DOMESTIC_SITES = ("抖音", "快手", "微博")


def is_domestic_result(item) -> bool:
    """公开账号结果是否来自国内平台。"""
    return isinstance(item, dict) and str(item.get("site") or "").strip() in DOMESTIC_SITES


def _norm(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).casefold()


def _strip_tags(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _open(request, opener=None):
    """打开请求；异常里只保留状态码/通用原因，避免把查询词带进日志。"""
    target = opener.open if opener is not None else urllib.request.urlopen
    try:
        return target(request, timeout=_TIMEOUT)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise RuntimeError("网络连接失败") from exc


def _fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={
        "User-Agent": _UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept": "text/html,application/xhtml+xml",
    })
    with _open(request) as response:
        return response.read().decode("utf-8", "replace")


def _lookup_weibo_exact(query: str):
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
    return [{"site": "微博", "name": screen_name, "url": url}]


def _bing_search(query: str, suffix: str = "抖音号"):
    """读取 Bing 搜索结果，返回 [(链接, 标题, 摘要)]。"""
    url = "https://cn.bing.com/search?" + urllib.parse.urlencode({
        "q": f"{query} {suffix}", "setlang": "zh-Hans",
    })
    page = _fetch_text(url)
    results = []
    for match in re.finditer(
            r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>\s*</h2>', page, re.S):
        href = html.unescape(match.group(1))
        title = _strip_tags(match.group(2))
        snippet = _strip_tags(page[match.end():match.end() + 600])
        results.append((href, title, snippet))
    return results


def _bing_results(query: str):
    return _bing_search(query, "抖音号")


def _so_results(query: str, suffix: str):
    """读取 360 搜索结果，返回 [(data-mdurl, 标题, 摘要)]。"""
    url = "https://www.so.com/s?" + urllib.parse.urlencode({
        "q": f"{query} {suffix}",
    })
    page = _fetch_text(url)
    results = []
    for match in re.finditer(r'<h3[^>]*>.*?</h3>', page, re.S):
        heading = match.group(0)
        anchor = re.search(
            r'<a[^>]*data-mdurl="([^"]+)"[^>]*>(.*?)</a>', heading, re.S)
        if not anchor:
            continue
        href = html.unescape(anchor.group(1))
        title = _strip_tags(anchor.group(2))
        snippet = _strip_tags(page[match.end():match.end() + 500])
        results.append((href, title, snippet))
    return results


def _display_name(title: str, platform: str) -> str:
    name = re.split(
        rf"\s*[_\-–—|]\s*{re.escape(platform)}", title or "", maxsplit=1)[0]
    name = re.sub(r"\s+", " ", name).strip()
    name = re.sub(
        rf"\s*的?\s*{re.escape(platform)}(?:号)?\s*$", "", name).strip()
    name = re.sub(r"\s*的\s*", "的", name)
    name = re.sub(r"的$", "", name).strip()
    return name[:80]


def _weibo_profile_from_search(query: str):
    """用公开搜索索引补查微博主页，只接受标题含查询词的站内主页链接。"""
    candidates = []
    seen = set()
    results = []
    for suffix in ("微博",):
        results.extend(_bing_search(query, suffix))
        results.extend(_so_results(query, suffix))
    for href, title, _snippet in results:
        if _norm(query) not in _norm(title):
            continue
        profile = re.match(r"https?://(?:www\.)?weibo\.com/u/(\d+)(?:[/?#]|$)", href)
        if profile:
            url = "https://weibo.com/u/" + profile.group(1)
        else:
            profile = re.match(
                r"https?://(?:www\.)?weibo\.com/n/([^/?#]+)", href)
            if profile:
                name = urllib.parse.unquote(profile.group(1))
                url = "https://weibo.com/n/" + urllib.parse.quote(name)
            else:
                profile = re.match(
                    r"https?://(?:www\.)?weibo\.com/([A-Za-z0-9_-]+)(?:[/?#]|$)",
                    href)
                if not profile or profile.group(1).lower() in (
                        "u", "n", "p", "home", "search", "login"):
                    continue
                url = "https://weibo.com/" + profile.group(1)
        if url in seen:
            continue
        seen.add(url)
        name = _display_name(title, "微博")
        if not name:
            name = urllib.parse.unquote(href.rsplit("/", 1)[-1])
        candidates.append({"site": "微博", "name": name, "url": url})
        if len(candidates) >= 3:
            break
    return candidates


def _lookup_weibo(query: str):
    exact = []
    first_error = None
    try:
        exact = _lookup_weibo_exact(query)
    except RuntimeError as exc:
        first_error = exc
    if exact:
        return exact
    try:
        found = _weibo_profile_from_search(query)
    except RuntimeError:
        if first_error is not None:
            raise first_error
        raise
    if found:
        return found
    if first_error is not None:
        raise first_error
    return []


def _lookup_douyin(query: str):
    """通过公开搜索索引查抖音用户主页，只保留标题含查询词的站内主页。"""
    found = []
    seen = set()
    for href, title, _snippet in _bing_results(query):
        match = re.match(r"https://www\.douyin\.com/user/([A-Za-z0-9_-]+)", href)
        if not match or _norm(query) not in _norm(title):
            continue
        url = "https://www.douyin.com/user/" + match.group(1)
        if url in seen:
            continue
        seen.add(url)
        found.append({"site": "抖音", "name": _display_name(title, "抖音"), "url": url})
        if len(found) >= 3:
            return found
    if found:
        return found
    # Bing 没有结果时用 360 兜底。
    for href, title, _snippet in _so_results(query, "抖音号"):
        match = re.match(r"https://www\.douyin\.com/user/([A-Za-z0-9_-]+)", href)
        if not match or _norm(query) not in _norm(title):
            continue
        url = "https://www.douyin.com/user/" + match.group(1)
        if url in seen:
            continue
        seen.add(url)
        found.append({"site": "抖音", "name": _display_name(title, "抖音"), "url": url})
        if len(found) >= 3:
            break
    return found


def _lookup_kuaishou(query: str):
    """通过公开搜索索引查快手主页/直播页（快手站内搜索需要验证码）。"""
    found = []
    seen = set()
    for suffix in ("快手 主页", "快手号"):
        for href, title, _snippet in _so_results(query, suffix):
            if _norm(query) not in _norm(title):
                continue
            profile = re.match(r"https://(?:www\.)?kuaishou\.com/profile/([A-Za-z0-9_-]+)", href)
            live = re.match(r"https://live\.kuaishou\.com/u/([A-Za-z0-9_-]+)", href)
            if profile:
                url = "https://www.kuaishou.com/profile/" + profile.group(1)
            elif live:
                url = "https://live.kuaishou.com/u/" + live.group(1)
            else:
                continue
            if url in seen:
                continue
            seen.add(url)
            found.append({"site": "快手", "name": _display_name(title, "快手"), "url": url})
            if len(found) >= 3:
                return found
        if found:
            return found
    return found


def lookup(query: str) -> tuple[list[dict], list[str]]:
    """查询抖音、快手、微博，返回 ``(结果, 部分失败提示)``。

    使用微信昵称或微信号作为关键词；三个平台都失败时抛异常。这里不打开
    浏览器、不登录账号，也不把查询词作为日志正文输出。
    """
    query = str(query or "").strip()
    if not query:
        raise ValueError("没有可用于检索的昵称或微信号。")
    platforms = (
        ("抖音", _lookup_douyin),
        ("快手", _lookup_kuaishou),
        ("微博", _lookup_weibo),
    )
    found: list[dict] = []
    warnings: list[str] = []
    succeeded = 0
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="cn-lookup") as pool:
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
