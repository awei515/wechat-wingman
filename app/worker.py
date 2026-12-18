# -*- coding: utf-8 -*-
"""只读数据读取子进程。

本进程只通过 WeFlow CLI 读取白名单会话的消息和会话元数据，不截图、不 OCR、
不移动鼠标、不激活或操作微信窗口。父进程通过队列接收数据并负责界面分析。
"""
import os
import time
import traceback

from app import settings, wechat_data
from core.diagnostics import configure_logging, log_event, redact_text

DEFAULT_POLL_INTERVAL = 5.0


def _signature(messages):
    if not messages:
        return (0, None)
    tail = tuple(
        (item.get("id"), item.get("time"), item.get("is_send"), str(item.get("text") or "")[:80])
        for item in messages[-3:]
    )
    return (len(messages), tail)


def _message_for_error(error):
    text = redact_text(" ".join(str(error).split())) or type(error).__name__
    lower = text.lower()
    if ("read_failed" in lower or "talker_resolution" in lower
            or "密钥" in text or "key" in lower or "decrypt" in lower):
        return text + "（如果是微信刚升级或刚启动，请先运行 weflow-cli dbkey --scan --save --time-budget 25 后重试）"
    return text


def _whitelist():
    names = []
    for title in settings.whitelist_chats("wechat"):
        if not isinstance(title, str):
            continue
        name = settings.normalize_chat_title(title)
        if name and not settings.is_ignored_chat(name, "wechat") and name not in names:
            names.append(name)
    return names


def run(q, stop_event, log_queue=None, logging_control=None, interval=None):
    """轮询白名单会话；数据变化时向父进程发送只读快照。"""
    if log_queue is not None:
        configure_logging(log_queue, worker=True, enabled=settings.logging_enabled(),
                          level=settings.logging_level(), control=logging_control)
    try:
        poll = float(interval if interval is not None
                     else os.environ.get("WECHAT_WINGMAN_POLL_INTERVAL", DEFAULT_POLL_INTERVAL))
    except (TypeError, ValueError):
        poll = DEFAULT_POLL_INTERVAL
    poll = max(1.0, min(60.0, poll))
    signatures = {}
    last_error = ""
    log_event("reader.started", interval=poll)
    while not stop_event.is_set():
        started = time.monotonic()
        titles = []
        try:
            titles = _whitelist()
        except Exception:
            log_event("reader.whitelist_failed", level="warning", exc_info=True)

        sessions = []
        errors = []
        if titles:
            try:
                by_title = {item["title"]: item for item in wechat_data.fetch_sessions(limit=100)}
                for title in titles:
                    sessions.append(by_title.get(title) or {
                        "title": title, "username": "", "kind": "private",
                        "unread": 0, "summary": "", "time": 0.0,
                    })
            except Exception as error:
                log_event("reader.sessions_failed", level="warning", exc_info=True,
                          error_type=type(error).__name__)
                errors.append(str(error))
                sessions = [{
                    "title": title, "username": "", "kind": "private",
                    "unread": 0, "summary": "", "time": 0.0,
                } for title in titles]
            q.put(("sessions", sessions))

            for title in titles:
                if stop_event.is_set():
                    break
                try:
                    data = wechat_data.fetch_chat(title, limit=120)
                    messages = data.get("messages") or []
                    signature = _signature(messages)
                    if signatures.get(title) != signature:
                        signatures[title] = signature
                        q.put(("chat", title, {
                            "talker": data.get("talker") or title,
                            "messages": messages,
                        }))
                except Exception as error:
                    log_event("reader.chat_failed", level="warning", chat=title,
                              error_type=type(error).__name__)
                    errors.append(f"{title}：{str(error)}")
        else:
            q.put(("sessions", []))

        if errors:
            message = _message_for_error(errors[0])
            if message != last_error:
                q.put(("reader", {"ok": False, "message": message}))
                last_error = message
        elif last_error:
            q.put(("reader", {"ok": True, "message": "只读读取中（WeFlow）"}))
            last_error = ""

        elapsed = time.monotonic() - started
        if elapsed < poll:
            stop_event.wait(poll - elapsed)
    log_event("reader.stopped")
    q.put(("reader_stopped",))
