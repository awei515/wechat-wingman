# -*- coding: utf-8 -*-
"""只读适配器：从本机 WeFlow CLI 取真实消息时间、朋友圈缓存和本人发言样本。

WeFlow CLI 是外部工具，路径可通过 WEFLOW_CLI 覆盖；本模块不写微信数据库。
任何失败都以 WeFlowError 抛给调用方，调用方决定是否降级；本模块不截图、不操作微信。
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import threading
import time

from core.diagnostics import log_event, redact_text
from core.relationship import analyze_signals

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_moments_cache: dict[str, tuple[float, list[dict]]] = {}
_moments_lock = threading.Lock()
_moments_ttl = 300.0
_relationship_cache: dict[tuple[str, int, int], tuple[float, dict]] = {}
_relationship_lock = threading.Lock()

_KIND_LABELS = {
    3: "[图片]",
    34: "[语音]",
    43: "[视频]",
    47: "[表情]",
    49: "[卡片/文件]",
    10000: "[系统消息]",
    10002: "[系统消息]",
}


class WeFlowError(RuntimeError):
    """The local WeFlow CLI is missing, failed, or returned invalid data."""


def _wrapper() -> str:
    explicit = os.environ.get("WEFLOW_CLI", "").strip()
    if explicit:
        if not os.path.isfile(explicit):
            raise WeFlowError(f"找不到 WEFLOW_CLI 指定的程序：{explicit}")
        return explicit
    candidates = [os.path.join(os.path.expanduser("~"), ".weflow-cli", "weflow.cmd")]
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        candidates.append(os.path.join(local, ".weflow-cli", "weflow.cmd"))
    for name in ("weflow-cli", "weflow"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    raise WeFlowError("找不到 WeFlow CLI。请确认已执行 weflow-cli 安装，或设置环境变量 WEFLOW_CLI。")


def _extract_json(text: str):
    cleaned = _ANSI_RE.sub("", text or "").strip()
    if not cleaned:
        return None
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char not in "{[":
            continue
        try:
            value, _ = decoder.raw_decode(cleaned[index:])
            return value
        except json.JSONDecodeError:
            continue
    return None


def _run_json(args: list[str], timeout: float = 45.0):
    wrapper = _wrapper()
    command = [wrapper, *args]
    if os.name == "nt" and wrapper.lower().endswith((".cmd", ".bat")):
        command = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", wrapper, *args]
    env = os.environ.copy()
    env["NO_COLOR"] = "1"
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            creationflags=_CREATE_NO_WINDOW,
        )
    except FileNotFoundError as error:
        raise WeFlowError("找不到 WeFlow CLI 或其运行时。") from error
    except subprocess.TimeoutExpired as error:
        raise WeFlowError("读取本机微信数据超时。") from error
    except OSError as error:
        raise WeFlowError(f"无法启动 WeFlow CLI：{error}") from error

    output = (completed.stdout or "").strip()
    if not output and completed.stderr:
        output = completed.stderr.strip()
    data = _extract_json(output)
    if data is None:
        detail = output.splitlines()[-1] if output else f"退出码 {completed.returncode}"
        raise WeFlowError("WeFlow CLI 返回了无法解析的结果：" + redact_text(detail)[:180])
    if isinstance(data, dict) and data.get("success") is False:
        message = data.get("error") or data.get("message") or "未知错误"
        raise WeFlowError(str(message))
    if completed.returncode != 0 and not (isinstance(data, dict) and data.get("success") is True):
        raise WeFlowError("WeFlow CLI 执行失败：" + redact_text(output.splitlines()[-1] if output else "")[:180])
    return data


def _message_text(message: dict, kind: int) -> str:
    parsed = message.get("parsedContent")
    content = message.get("content")
    text = parsed if parsed not in (None, "") else content
    text = str(text or "").strip()
    if kind != 1:
        if not text or text.lstrip().startswith("<") or len(text) > 600:
            return _KIND_LABELS.get(kind, "[非文本消息]")
    elif not text:
        return ""
    return " ".join(text.split())[:2000]


def _normalise_message(message: dict) -> dict | None:
    if not isinstance(message, dict):
        return None
    try:
        when = float(message.get("createTime") or 0)
    except (TypeError, ValueError):
        when = 0.0
    try:
        kind = int(message.get("localType") or 1)
    except (TypeError, ValueError):
        kind = 1
    sent = message.get("isSend")
    if isinstance(sent, str):
        sent = sent.strip().lower() in ("1", "true", "yes")
    return {
        "id": message.get("localId"),
        "time": when,
        "is_send": bool(sent),
        "kind": kind,
        "text": _message_text(message, kind),
        "sender": str(message.get("senderDisplay") or message.get("senderUsername") or ""),
    }


def _normalise_messages(messages: list) -> list[dict]:
    result: list[dict] = []
    for message in messages or []:
        item = _normalise_message(message)
        if item is not None:
            result.append(item)
    result.sort(key=lambda item: (item["time"], item["id"] if isinstance(item["id"], (int, float)) else 0))
    return result


def fetch_chat(title: str, limit: int = 120, timeout: float = 45.0) -> dict:
    """Return {"talker": wxid, "messages": [...oldest→newest]} for a chat title."""
    name = str(title or "").strip()
    if not name:
        raise WeFlowError("会话名为空。")
    count = max(1, min(int(limit), 5000))
    data = _run_json(["messages", name, "-n", str(count), "--json", "--non-interactive"], timeout=timeout)
    if not isinstance(data, dict) or data.get("success") is False:
        raise WeFlowError("WeFlow 没有返回可用消息。")
    return {
        "talker": str(data.get("talker") or name),
        "messages": _normalise_messages(data.get("messages") or []),
    }


def fetch_sessions(limit: int = 100, timeout: float = 45.0) -> list[dict]:
    """Return local-only session metadata from WeFlow (never mutates WeChat)."""
    count = max(1, min(int(limit), 200))
    data = _run_json(["sessions", "-n", str(count), "--json"], timeout=timeout)
    if not isinstance(data, dict):
        raise WeFlowError("WeFlow 没有返回可用的会话列表。")
    result: list[dict] = []
    for item in data.get("sessions") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("displayName") or item.get("username") or "").strip()
        if not name:
            continue
        try:
            unread = int(item.get("unreadCount") or 0)
        except (TypeError, ValueError):
            unread = 0
        try:
            stamp = float(item.get("sortTimestamp") or item.get("lastTimestamp") or 0)
        except (TypeError, ValueError):
            stamp = 0.0
        username = str(item.get("username") or "")
        result.append({
            "title": name,
            "username": username,
            "kind": "group" if username.endswith("@chatroom") else "private",
            "unread": max(0, unread),
            "summary": " ".join(str(item.get("summary") or "").split())[:120],
            "time": stamp,
        })
    return result


def fetch_messages(title: str, limit: int = 120, timeout: float = 45.0) -> list[dict]:
    return fetch_chat(title, limit=limit, timeout=timeout)["messages"]


def fetch_all_chat(title: str, timeout: float = 60.0, page_size: int = 5000,
                   max_pages: int = 20) -> dict:
    """Page through WeFlow messages with --offset so long conversations are not cut at 5000."""
    name = str(title or "").strip()
    if not name:
        raise WeFlowError("会话名为空。")
    page_size = max(1, min(int(page_size), 5000))
    talker = ""
    messages = []
    for page in range(max_pages):
        data = _run_json(["messages", name, "-n", str(page_size), "-o", str(page * page_size),
                          "--json", "--non-interactive"], timeout=timeout)
        if not isinstance(data, dict) or data.get("success") is False:
            raise WeFlowError("WeFlow 没有返回可用消息。")
        if not talker:
            talker = str(data.get("talker") or "")
        batch = data.get("messages") or []
        messages.extend(batch)
        if len(batch) < page_size:
            break
    return {"talker": talker or name, "messages": _normalise_messages(messages),
            "pages": page + 1}


def fetch_moments(username: str, limit: int = 6, timeout: float = 45.0) -> list[dict]:
    """Return recent Moments for a wxid from WeFlow's local cache."""
    user = str(username or "").strip()
    if not user:
        return []
    count = max(1, min(int(limit), 30))
    if int(limit) <= 0:
        return []
    data = _run_json(["sns", "timeline", "-u", user, "-n", str(count), "--with-comments", "--json"], timeout=timeout)
    if not isinstance(data, dict) or data.get("success") is False:
        raise WeFlowError("WeFlow 没有返回可用朋友圈数据。")
    result = []
    for moment in data.get("timeline") or []:
        if not isinstance(moment, dict):
            continue
        try:
            when = float(moment.get("create_time") or 0)
        except (TypeError, ValueError):
            when = 0.0
        likes = moment.get("like_count")
        if likes in (None, ""):
            likes = len(moment.get("likes") or [])
        comments = moment.get("comment_count")
        if comments in (None, ""):
            comments = len(moment.get("comments") or [])
        try:
            media_count = int(moment.get("media_count") or len(moment.get("media") or []))
        except (TypeError, ValueError):
            media_count = 0
        result.append({
            "time": when,
            "text": str(moment.get("content") or "").strip(),
            "media_count": media_count,
            "location": str(moment.get("location") or "").strip(),
            "like_count": int(likes or 0),
            "comment_count": int(comments or 0),
            "nickname": str(moment.get("nickname") or "").strip(),
        })
    result.sort(key=lambda item: item["time"], reverse=True)
    return result


def _moments_cached(talker: str, limit: int = 5, timeout: float = 45.0) -> list[dict]:
    now = time.time()
    with _moments_lock:
        hit = _moments_cache.get(talker)
    if hit is not None and now - hit[0] < _moments_ttl:
        return list(hit[1])[:limit]
    moments = fetch_moments(talker, limit=limit, timeout=timeout)
    with _moments_lock:
        _moments_cache[talker] = (now, moments)
    return moments


def moments_for_chat(title: str, limit: int = 5, timeout: float = 45.0) -> list[dict]:
    chat = fetch_chat(title, limit=1, timeout=timeout)
    talker = chat["talker"]
    if talker.endswith("@chatroom"):
        return []
    return _moments_cached(talker, limit=limit, timeout=timeout)


def relationship_data(title: str, limit: int = 120, moments_limit: int = 5,
                      timeout: float = 45.0, force: bool = False,
                      cache_ttl: float = 60.0) -> dict:
    """Fetch messages + moments and compute relationship signals for one chat."""
    name = str(title or "").strip()
    key = (name, int(limit), int(moments_limit))
    if not force:
        with _relationship_lock:
            hit = _relationship_cache.get(key)
        if hit is not None and time.time() - hit[0] < cache_ttl:
            return copy.deepcopy(hit[1])
    chat = fetch_chat(title, limit=limit, timeout=timeout)
    talker = chat["talker"]
    is_group = talker.endswith("@chatroom")
    metrics = analyze_signals(chat["messages"], is_group=is_group)
    moments: list[dict] = []
    moments_error = ""
    if not is_group and int(moments_limit) > 0:
        try:
            moments = _moments_cached(talker, limit=moments_limit, timeout=timeout)
        except WeFlowError as error:
            moments_error = str(error)
    result = {"talker": talker, "is_group": is_group, "messages": chat["messages"],
              "metrics": metrics, "moments": moments, "moments_error": moments_error}
    with _relationship_lock:
        _relationship_cache[key] = (time.time(), copy.deepcopy(result))
        if len(_relationship_cache) > 64:
            cutoff = time.time() - cache_ttl
            for stale in [k for k, (stamp, _) in _relationship_cache.items() if stamp < cutoff]:
                _relationship_cache.pop(stale, None)
    return result


def style_samples(titles: list[str], limit_per_chat: int = 80, max_chars: int = 9000,
                  timeout: float = 45.0) -> list[str]:
    """Collect the user's own text messages from the chosen chats for style distillation."""
    samples: list[str] = []
    used = 0
    seen_titles: set[str] = set()
    for title in titles or []:
        name = str(title or "").strip()
        if not name or name in seen_titles:
            continue
        seen_titles.add(name)
        try:
            chat = fetch_chat(name, limit=limit_per_chat, timeout=timeout)
        except WeFlowError as error:
            log_event("weflow.style_samples_failed", level="debug", chat=name, error=str(error))
            continue
        for message in chat["messages"]:
            if not message["is_send"] or message["kind"] != 1:
                continue
            text = message["text"].strip()
            if len(text) < 2 or len(text) > 200:
                continue
            if used + len(text) > max_chars:
                return samples
            samples.append(text)
            used += len(text)
    return samples
