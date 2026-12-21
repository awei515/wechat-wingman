# -*- coding: utf-8 -*-
"""父进程：悬浮窗与建议生成。

消息只由只读子进程通过 WeFlow 读取；本程序不截图、不 OCR、不移动鼠标、
不激活微信、不自动切换会话、不自动发送。当前白名单会话收到对方新消息后自动
生成回复建议，也可以手动生成；用户自行复制、修改、填入、发送。
"""
import ctypes
import multiprocessing
import os
import queue
import threading
import time
import traceback
from collections import deque

from app import settings, update, wechat_contacts, wechat_data, wechat_input, worker
from app import cn_lookup
from app.message_store import align_messages
from app.overlay import Overlay
from app.version import VERSION
from core.engine import analyze
from core.draft import draft_openers, draft_topics
from core.relationship import format_for_model
from core.keyinfo import extract_key_info, merge_key_info
from core.diagnostics import configure_logging, log_event, log_step, redact_text, shutdown_logging
from core.retry import retry_cancel_guard, retry_notify_guard
from core.weather_context import current_weather_text, infer_weather_location

HISTORY_LIMIT = 120
chats = {}
state = {"chat": "", "busy": False, "rerun": None, "analysis_task": None}
results = queue.Queue()
retry_notices = queue.Queue()
update_result = queue.Queue()
sherlock_results = queue.Queue()
sessions = {}
logging_queue = None
logging_control = None
reader_queue = None
reader_process = None
stop_reader = None
ov = None
_reader_was_error = False
_overlay_titles = []
_sherlock_running = set()
_sherlock_gate = threading.Semaphore(1)
CN_LOOKUP_CACHE_VERSION = 2
_sessions_loaded = False
current_chat_queue = queue.Queue()
_watch_stop = threading.Event()
_watch_thread = None
_current_wechat_title = ""


def chat_of(title):
    return chats.setdefault(title, {
        "history": deque(maxlen=HISTORY_LIMIT),
        "result": None,
        "rev": 0,
        "target": None,
        "senders": [],
        "history_ids": [],
        "latest_id": None,
        "analysis_requested_rev": -1,
        "analysis_block_reason": "",
        "data_signature": None,
    })


def chat_is_ignored(title, raw_title=""):
    return (settings.is_ignored_chat(title, "wechat")
            or bool(raw_title and settings.is_ignored_chat(raw_title, "wechat")))


def chat_in_whitelist(title, raw_title=None):
    """分析白名单：会话在用户勾选的白名单中。"""
    return bool(settings.auto_reply_enabled(title, "wechat")
                or raw_title and settings.auto_reply_enabled(raw_title, "wechat"))


def on_logging_settings_changed():
    configure_logging(logging_queue, enabled=settings.logging_enabled(),
                      level=settings.logging_level(), control=logging_control)


def record_key_info(title, messages):
    """从完整历史里保守地摘录对方关键信息；只补空字段，不覆盖用户填写的内容。"""
    try:
        extracted = extract_key_info(messages)
        if not any(extracted.values()):
            return
        current = settings.key_info_for(title, "wechat")
        merged = merge_key_info(current, extracted)
        if merged != current:
            settings.set_key_info(title, age=merged["age"], birthday=merged["birthday"],
                                  notes=merged["notes"], app_key="wechat")
            log_event("key_info.updated", chat=title, has_age=bool(merged["age"]),
                      has_birthday=bool(merged["birthday"]), has_notes=bool(merged["notes"]))
    except Exception:
        log_event("key_info.extract_failed", level="warning", chat=title, exc_info=True)


def cancel_chat_analysis(title, reason="开始新的分析"):
    chat = chats.get(title)
    if chat is not None:
        log_event("analysis.cancelled", chat=title, revision=chat["rev"], reason=reason)
        chat["rev"] += 1
        chat["result"] = None
        chat["analysis_requested_rev"] = -1
    if state.get("analysis_task") and state["analysis_task"][0] == title:
        state["busy"] = False
        state["analysis_task"] = None
        if ov is not None:
            ov.set_busy(False)
            ov.invalidate_replies()


def sync_history(title, rows, ids=None):
    """rows 为 [(who, sender, text)]；转换后更新某个会话的上下文与界面。"""
    chat = chat_of(title)
    merged = list(rows)[-HISTORY_LIMIT:]
    all_rows = list(rows)
    history = [(who, text, name) for who, name, text in merged]
    if list(chat["history"]) == history and (ids is None or chat["history_ids"] == list(ids)):
        return
    chat["history"] = deque(history, maxlen=HISTORY_LIMIT)
    chat["senders"] = list(dict.fromkeys(
        name for who, _, name in reversed(history) if who == "her" and name))
    if ids is not None:
        chat["history_ids"] = list(ids)[-HISTORY_LIMIT:]
        numeric = [value for value in chat["history_ids"] if isinstance(value, (int, float))]
        chat["latest_id"] = max(numeric) if numeric else None
    elif all_rows:
        chat["history_ids"] = []
    if ov is None:
        return
    ov.replace_history(title, history)
    who = history[-1][0] if history else ""
    pending = 0
    for item in reversed(history):
        if item[0] != "her":
            break
        pending += 1
    ov.set_last_state(title, who, pending)
    ov.set_targets(title, chat["senders"], target_of(title))


def known_wechat_chats():
    """给白名单选择页：WeFlow 会话 + 本次运行见过的会话。"""
    names = set(chats.keys()) | set(sessions.keys())
    try:
        names.update(item["title"] for item in wechat_data.fetch_sessions(limit=200))
    except Exception:
        log_event("whitelist.known_chats_failed", level="warning", exc_info=True)
    cleaned = {settings.normalize_chat_title(name) for name in names if isinstance(name, str)}
    return sorted(name for name in cleaned if name and not chat_is_ignored(name))


def sync_overlay_chats(titles=None):
    """只在用户界面的会话下拉框里登记白名单会话，不切换微信窗口。"""
    global _overlay_titles
    if ov is None:
        return
    allowed = set(settings.whitelist_chats("wechat"))
    if titles is None:
        titles = list(allowed)
    else:
        titles = [title for title in titles if title in allowed]
    clean = []
    for title in titles:
        if not isinstance(title, str):
            continue
        name = settings.normalize_chat_title(title)
        if name and name not in clean:
            clean.append(name)
    if clean == _overlay_titles:
        return
    _overlay_titles = clean
    if hasattr(ov, "set_chats"):
        ov.set_chats(clean)


def target_of(title):
    """这个会话现在的回复对象：用户挑过且人还在就用它，否则用最近说话的那个。"""
    chat = chat_of(title)
    if chat["target"] in chat["senders"]:
        return chat["target"]
    return chat["senders"][0] if chat["senders"] else None


def key_info_text(title):
    """用户为这个会话记住的关键信息 + 还不知道、可以追问的项。"""
    info = settings.key_info_for(title, "wechat")
    parts = []
    if info["age"]:
        parts.append("年龄：" + info["age"])
    if info["birthday"]:
        parts.append("生日：" + info["birthday"])
    if info["notes"]:
        parts.append("备注：" + info["notes"])
    if parts:
        text = "对方关键信息（用户提供，仅作背景，不要编造）：" + "；".join(parts)
    else:
        text = "对方关键信息：尚未记录，不要猜测。"
    gaps = settings.key_info_gaps(title, "wechat")
    if gaps:
        text += "。还不知道：" + "、".join(gaps) + "（不要猜测或编造）。"
    return text


def full_history(title, live, timeout=20.0):
    """把 WeFlow 的完整历史与本轮只读快照对齐后合并；返回内部格式 (who, sender, text)。"""
    try:
        data = wechat_data.fetch_all_chat(title, timeout=timeout)
    except Exception:
        log_event("analysis.history_unavailable", level="warning", chat=title, exc_info=True)
        return sender_history(live), 0, False
    talker = str(data.get("talker") or "")
    is_group = talker.endswith("@chatroom")
    base = []
    for item in data.get("messages") or []:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        who = "me" if item.get("is_send") else "her"
        sender = (item.get("sender") or None) if (who == "her" and is_group) else None
        base.append((who, sender, text))
    current = sender_history(live)
    if not base:
        return current, 0, is_group
    pairs = align_messages(base, current)
    if not pairs:
        log_event("analysis.history_unusable", level="warning", chat=title,
                  weflow_count=len(base), live_count=len(current))
        return current, len(base), is_group
    last_base, last_live = pairs[-1]
    if last_base == len(base) - 1:
        result = base + current[last_live + 1:]
    else:
        result = base
    log_event("analysis.full_history", chat=title, weflow_count=len(base),
              live_count=len(current), message_count=len(result),
              added_from_live=max(0, len(result) - len(base)), is_group=is_group)
    return result, len(base), is_group


def sender_history(rows):
    """把界面/模型格式 (who, text, name) 转成内部格式 (who, sender, text)。"""
    result = []
    for row in rows or []:
        try:
            who, text = row[0], row[1]
            name = row[2] if len(row) > 2 else None
        except (IndexError, TypeError):
            continue
        result.append((who, name, text))
    return result


def model_history(rows):
    """把内部格式 (who, sender, text) 转成核心模型使用的 (who, text, name)。"""
    result = []
    for row in rows or []:
        try:
            who, sender, text = row[0], row[1], row[2]
        except (IndexError, TypeError):
            continue
        result.append((who, text, sender))
    return result


def weather_for_model(messages=None, moments=(), is_group=False, notes=""):
    """按对方消息/朋友圈城市获取天气；找不到时只用用户明确填写的备用城市。"""
    if not settings.weather_enabled():
        return ""
    city, source = infer_weather_location(
        messages or [], moments or [], is_group=is_group, notes=notes)
    if city:
        weather = current_weather_text(city)
        if weather:
            return (f"对方所在地天气参考（根据{source}识别为{city}，可能有误，"
                    f"仅在自然相关时使用）：{weather}")
        return ""
    fallback = settings.weather_city()
    if fallback:
        weather = current_weather_text(fallback)
        if weather:
            return (f"对方所在地天气参考（未从对方信息识别城市，使用你设置的备用城市："
                    f"{fallback}，不保证与对方一致）：{weather}")
    return ""


def analyze_bg(msgs, title, revision, reply_to=None, message_id=None, manual=False):
    """后台线程只跑网络调用，结果丢队列；UI 只在主线程的 tick 里动。"""
    with log_event_guard(title, revision), \
            retry_cancel_guard(lambda: chat_of(title)["rev"] != revision), \
            retry_notify_guard(lambda text: retry_notices.put((title, revision, text))):
        try:
            judge = settings.general_judge_config()
            raw_msgs, flow_count, is_group = full_history(title, msgs)
            record_key_info(title, raw_msgs)
            signals = ""
            moments = []
            try:
                if not is_group:
                    relation = wechat_data.relationship_data(
                        title, limit=500,
                        moments_limit=3 if settings.weather_enabled() else 0,
                        timeout=20.0)
                    signals = format_for_model(relation.get("metrics") or {})
                    moments = relation.get("moments") or []
            except Exception:
                log_event("analysis.signals_unavailable", level="warning", exc_info=True)
            memory = key_info_text(title)
            if memory:
                signals = (signals + "\n\n" + memory).strip() if signals else memory
            analysis_msgs = model_history(raw_msgs)
            context_n = max(settings.context(), len(analysis_msgs))
            notes = (settings.key_info_for(title, "wechat").get("notes") or "")
            weather = weather_for_model(raw_msgs, moments, is_group=is_group, notes=notes)
            with log_step("analysis", message_count=len(analysis_msgs), weflow_messages=flow_count,
                          judge_mode=settings.judge_mode()):
                result = analyze(analysis_msgs, settings.relationship_for(title), context=context_n,
                                 model=settings.draft_model() or None,
                                 provider=settings.draft_provider(),
                                 base_url=settings.draft_base_url() or None,
                                 reply_to=reply_to, style=settings.style(),
                                 thinking=settings.thinking(),
                                 jev_provider=settings.jev_provider(),
                                 jev_model=settings.jev_model() or None,
                                 jev_base_url=settings.jev_base_url() or None,
                                 laya_timeout=settings.laya_timeout(),
                                 judge_mode=settings.judge_mode(),
                                 llm_judge_provider=judge["provider"],
                                 llm_judge_model=judge["model"] or None,
                                 llm_judge_base_url=judge["base_url"] or None,
                                 llm_judge_api_key=judge["api_key"],
                                 signals=signals,
                                 target_relationship=settings.target_relationship_for(title),
                                 weather=weather,
                                 emoji=settings.emoji_enabled())
            if manual:
                result["manual_request"] = True
            log_event("analysis.result_queued", candidate_count=len(result.get("candidates") or []),
                      ranking_valid=result.get("ranking_valid"), reply_required=result.get("reply_required", True),
                      warnings=result.get("warnings"), manual=manual)
            results.put(("ok", result, title, revision))
        except Exception as e:
            log_event("analysis.error_queued", level="error", exc_info=True,
                      error_type=type(e).__name__, http_status=getattr(e, "status", None))
            results.put(("err", redact_text(f"分析失败: {e}"), title, revision))


def opener_bg(title, revision, messages):
    """后台生成主动开场：结合最近聊天、朋友圈、关键信息和目标关系。"""
    with log_event_guard(title, revision), \
            retry_cancel_guard(lambda: chat_of(title)["rev"] != revision):
        try:
            raw_msgs, flow_count, is_group = full_history(title, messages)
            record_key_info(title, raw_msgs)
            signals = ""
            moments = []
            try:
                if not is_group:
                    relation = wechat_data.relationship_data(
                        title, limit=120, moments_limit=3, timeout=20.0)
                    signals = format_for_model(
                        relation.get("metrics") or {},
                        relation.get("moments") or [],
                        relation.get("moments_error") or "",
                    )
                    moments = relation.get("moments") or []
            except Exception:
                log_event("opener.signals_unavailable", level="warning", exc_info=True)
            memory = key_info_text(title)
            if memory:
                signals = (signals + "\n\n" + memory).strip() if signals else memory
            relationship = settings.relationship_for(title)
            goal = settings.target_relationship_for(title)
            analysis_msgs = model_history(raw_msgs)
            notes = (settings.key_info_for(title, "wechat").get("notes") or "")
            weather = weather_for_model(raw_msgs, moments, is_group=is_group, notes=notes)
            candidates = draft_openers(
                analysis_msgs, relationship,
                provider=settings.draft_provider(),
                model=settings.draft_model() or None,
                base_url=settings.draft_base_url() or None,
                timeout=30,
                keep=max(20, settings.context()),
                style=settings.style(),
                thinking=settings.thinking(),
                signals=signals,
                target_relationship=goal,
                weather=weather,
                emoji=settings.emoji_enabled(),
            )
            result = {
                "kind": "opener",
                "candidates": candidates,
                "best_index": 0,
                "scores": [None] * len(candidates),
                "ranking_valid": bool(candidates),
                "reply_required": True,
                "answers": {},
                "reply_to": None,
                "goal": goal or relationship,
                "warnings": [],
            }
            log_event("opener.result_queued", chat=title, candidate_count=len(candidates),
                      message_count=len(analysis_msgs), weflow_messages=flow_count)
            results.put(("opener", result, title, revision))
        except Exception as e:
            log_event("opener.error_queued", level="error", exc_info=True,
                      error_type=type(e).__name__, http_status=getattr(e, "status", None))
            results.put(("err", redact_text(f"开场建议生成失败: {e}"), title, revision))


def topic_bg(title, revision, messages):
    """后台生成换话题建议：先轻轻接住对方，再自然转向新话题。"""
    with log_event_guard(title, revision), \
            retry_cancel_guard(lambda: chat_of(title)["rev"] != revision):
        try:
            raw_msgs, flow_count, is_group = full_history(title, messages)
            record_key_info(title, raw_msgs)
            signals = ""
            moments = []
            try:
                if not is_group:
                    relation = wechat_data.relationship_data(
                        title, limit=120, moments_limit=0, timeout=20.0)
                    signals = format_for_model(relation.get("metrics") or {})
                    moments = relation.get("moments") or []
            except Exception:
                log_event("topic.signals_unavailable", level="warning", exc_info=True)
            memory = key_info_text(title)
            if memory:
                signals = (signals + "\n\n" + memory).strip() if signals else memory
            relationship = settings.relationship_for(title)
            goal = settings.target_relationship_for(title)
            analysis_msgs = model_history(raw_msgs)
            notes = (settings.key_info_for(title, "wechat").get("notes") or "")
            weather = weather_for_model(raw_msgs, moments, is_group=is_group, notes=notes)
            candidates = draft_topics(
                analysis_msgs, relationship,
                provider=settings.draft_provider(),
                model=settings.draft_model() or None,
                base_url=settings.draft_base_url() or None,
                timeout=30,
                keep=max(20, settings.context()),
                style=settings.style(),
                thinking=settings.thinking(),
                signals=signals,
                target_relationship=goal,
                weather=weather,
                emoji=settings.emoji_enabled(),
            )
            result = {
                "kind": "topic",
                "candidates": candidates,
                "best_index": 0,
                "scores": [None] * len(candidates),
                "ranking_valid": bool(candidates),
                "reply_required": True,
                "answers": {},
                "reply_to": None,
                "goal": goal or relationship,
                "warnings": [],
            }
            log_event("topic.result_queued", chat=title, candidate_count=len(candidates),
                      message_count=len(analysis_msgs), weflow_messages=flow_count)
            results.put(("topic", result, title, revision))
        except Exception as e:
            log_event("topic.error_queued", level="error", exc_info=True,
                      error_type=type(e).__name__, http_status=getattr(e, "status", None))
            results.put(("err", redact_text(f"换话题建议生成失败: {e}"), title, revision))


def check_update_bg():
    r = update.check_latest(VERSION)
    if r:
        update_result.put(r)


def start_analyze(title, msgs, manual=False, automatic=False):
    chat = chat_of(title)
    chat["analysis_block_reason"] = ""
    log_event("analysis.requested", chat=title, revision=chat["rev"], message_id=chat["latest_id"],
              message_count=len(msgs), busy=state["busy"], manual=manual)
    if not settings.analysis_enabled():
        chat["analysis_block_reason"] = "生成建议已关闭"
        log_event("analysis.skipped", chat=title, reason=chat["analysis_block_reason"])
        return False
    if chat_is_ignored(title):
        chat["analysis_block_reason"] = "当前会话已忽略，不参与分析"
        log_event("analysis.skipped", chat=title, reason=chat["analysis_block_reason"])
        if ov is not None:
            ov.invalidate_replies()
            ov.set_busy(False)
            ov.set_status("当前会话已忽略，不参与分析", "idle")
        return False
    if not chat_in_whitelist(title):
        chat["analysis_block_reason"] = "当前会话不在分析白名单，不分析"
        log_event("analysis.skipped", chat=title, reason=chat["analysis_block_reason"])
        if ov is not None and title == ov.current_chat():
            ov.show_cached(None)
            ov.invalidate_replies()
            ov.set_busy(False)
            ov.set_status("当前会话不在分析白名单，不分析", "idle")
        return False
    if not settings.models_ready():
        chat["analysis_block_reason"] = "模型配置不完整，请在设置中补全当前判断策略和起草模型配置"
        log_event("analysis.blocked", level="warning", chat=title, reason=chat["analysis_block_reason"],
                  judge_mode=settings.judge_mode(), draft_model=settings.draft_model(),
                  draft_key_present=settings.has_llm_key(), jev_model=settings.jev_model(),
                  jev_key_present=settings.has_jev_key(),
                  judge_model=settings.general_judge_config()["model"])
        if ov is not None:
            ov.set_status(chat["analysis_block_reason"], "warning")
        return False
    chat["auto_request_rev"] = chat["rev"] if automatic else -1
    chat["analysis_requested_rev"] = chat["rev"]
    state["busy"] = True
    state["analysis_task"] = (title, chat["rev"])
    if ov is not None:
        ov.set_busy(True)
    reply_to = target_of(title) if settings.reply_target() else None
    threading.Thread(target=analyze_bg,
                     args=(msgs, title, chat["rev"], reply_to, chat["latest_id"], manual),
                     daemon=True).start()
    return True


def manual_reply(title):
    """用户点「回复」：按当前最后一条对方消息生成一轮建议，不自动发送。"""
    title = str(title or "").strip()
    if not title:
        return False
    if ov is None:
        return False
    if not settings.analysis_enabled():
        ov.set_status("生成建议已关闭，无法生成回复。", "warning")
        return False
    if chat_is_ignored(title):
        ov.set_status("当前会话已忽略，不参与分析。", "idle")
        return False
    if not chat_in_whitelist(title):
        ov.set_status("当前会话不在分析白名单，不生成回复。", "idle")
        return False
    chat = chat_of(title)
    if not chat["history"]:
        ov.set_status("还没有可用的聊天记录；可以先点「发起聊天」生成开场白。", "idle")
        return False
    if chat["history"][-1][0] != "her":
        ov.set_status("对方目前没有新的未回消息；可以点「发起聊天」生成开场白。", "idle")
        return False
    if state["analysis_task"] is not None:
        if state["analysis_task"][0] == title:
            ov.set_status("正在根据当前对话生成建议，请稍候…", "idle")
        else:
            ov.set_status("正在处理另一个会话，请稍候再点「回复」。", "idle")
        return False
    if not settings.models_ready():
        ov.set_status("模型配置不完整，请先在设置中补全当前判断策略和起草模型配置。", "warning")
        return False
    state["rerun"] = None
    ov.set_status("正在根据对方最近的消息生成回复建议…", "busy")
    log_event("reply.manual_requested", chat=title, revision=chat["rev"],
              message_id=chat["latest_id"], message_count=len(chat["history"]))
    started = start_analyze(title, list(chat["history"]), manual=True)
    if not started:
        ov.set_status(chat.get("analysis_block_reason") or "无法生成回复建议", "warning")
    return started


def maybe_auto_analyze():
    """当前微信会话与悬浮窗都在看同一白名单会话时，为新到的对方消息自动生成建议。"""
    if state.get("analysis_task") is not None or state.get("busy"):
        return False
    if ov is None:
        return False
    title = settings.normalize_chat_title(_current_wechat_title or "")
    if not title or ov.current_chat() != title:
        return False
    chat = chats.get(title)
    if not chat or not chat["history"]:
        return False
    if chat["history"][-1][0] != "her":
        return False
    if chat.get("analysis_requested_rev") == chat.get("rev"):
        return False
    if chat_is_ignored(title) or not chat_in_whitelist(title):
        return False
    if not settings.analysis_enabled() or not settings.models_ready():
        return False
    log_event("analysis.auto_requested", chat=title, revision=chat["rev"],
              message_id=chat["latest_id"], message_count=len(chat["history"]))
    return start_analyze(title, list(chat["history"]), manual=False, automatic=True)


def fill_reply(text, title):
    """用户点「填入」：只写微信当前会话输入框，不发送、不切会话。"""
    ok, message = wechat_input.fill_wechat_input(text, title)
    log_event("reply.manual_fill", level="info" if ok else "warning",
              chat=title or "", ok=ok, text_length=len(str(text or "")))
    return ok, message


def maybe_auto_send(title, revision, payload):
    """仅对自动触发的回复请求、在用户已授权且微信当前会话完全匹配时发送推荐候选。"""
    chat = chat_of(title)
    if chat.get("auto_request_rev") != revision:
        return None
    chat["auto_request_rev"] = -1
    if payload.get("manual_request") or payload.get("reply_required") is False:
        return None
    if not settings.analysis_enabled():
        return None
    if chat_is_ignored(title) or not chat_in_whitelist(title):
        return None
    if not settings.auto_reply_allowed(title):
        return None
    if ov is None or ov.current_chat() != title:
        return None
    raw = payload.get("candidates") or []
    best = payload.get("best_index", 0)
    if not isinstance(best, int) or isinstance(best, bool) or not 0 <= best < len(raw):
        best = 0
    text = str(raw[best] or "").strip() if raw else ""
    if not text:
        text = next((str(c or "").strip() for c in raw if str(c or "").strip()), "")
    if not text:
        return None
    try:
        ok, message = wechat_input.send_wechat_message(text, title)
    except Exception:
        log_event("reply.auto_send_failed", level="error", exc_info=True, chat=title, revision=revision)
        return {"sent": False, "message": "自动发送失败，请手动检查微信输入框和会话。"}
    log_event("reply.auto_sent", level="info" if ok else "warning",
              chat=title, revision=revision, ok=ok)
    return {"sent": bool(ok), "message": message}


def start_chat(title):
    """用户点「发起聊天」：根据最近聊天、朋友圈、关键信息和目标关系生成主动开场。"""
    title = str(title or "").strip()
    if not title or ov is None:
        return False
    if not settings.analysis_enabled():
        ov.set_status("生成建议已关闭，无法生成开场建议。", "warning")
        return False
    if chat_is_ignored(title):
        ov.set_status("当前会话已忽略，不参与分析。", "idle")
        return False
    if not chat_in_whitelist(title):
        ov.set_status("当前会话不在分析白名单，不分析。", "idle")
        return False
    if state["analysis_task"] is not None:
        if state["analysis_task"][0] == title:
            ov.set_status("正在生成建议，请稍候…", "idle")
        else:
            ov.set_status("正在处理另一个会话，请稍候再点「发起聊天」。", "idle")
        return False
    if not settings.models_ready():
        ov.set_status("模型配置不完整，请先在设置中补全当前判断策略和起草模型配置。", "warning")
        return False
    chat = chat_of(title)
    state["rerun"] = None
    chat["rev"] += 1
    chat["auto_request_rev"] = -1
    state["busy"] = True
    state["analysis_task"] = (title, chat["rev"])
    ov.set_busy(True)
    ov.set_status("正在生成主动开场建议…", "busy")
    log_event("opener.requested", chat=title, revision=chat["rev"],
              message_count=len(chat["history"]), goal=settings.target_relationship_for(title))
    threading.Thread(target=opener_bg, args=(title, chat["rev"], list(chat["history"])), daemon=True).start()
    return True


def start_topic(title):
    """用户点「换个话题」：先接住对方，再生成 3 条自然转向的新话题消息。"""
    title = str(title or "").strip()
    if not title or ov is None:
        return False
    if not settings.analysis_enabled():
        ov.set_status("生成建议已关闭，无法生成换话题建议。", "warning")
        return False
    if chat_is_ignored(title):
        ov.set_status("当前会话已忽略，不参与分析。", "idle")
        return False
    if not chat_in_whitelist(title):
        ov.set_status("当前会话不在分析白名单，不分析。", "idle")
        return False
    if state["analysis_task"] is not None:
        if state["analysis_task"][0] == title:
            ov.set_status("正在生成建议，请稍候…", "idle")
        else:
            ov.set_status("正在处理另一个会话，请稍候再点「换个话题」。", "idle")
        return False
    if not settings.models_ready():
        ov.set_status("模型配置不完整，请先在设置中补全当前判断策略和起草模型配置。", "warning")
        return False
    chat = chat_of(title)
    if not chat["history"]:
        ov.set_status("还没有聊天记录；可以先点「发起聊天」生成开场白。", "idle")
        return False
    state["rerun"] = None
    chat["rev"] += 1
    chat["auto_request_rev"] = -1
    state["busy"] = True
    state["analysis_task"] = (title, chat["rev"])
    ov.set_busy(True)
    ov.set_status("正在想一个自然的新话题…", "busy")
    log_event("topic.requested", chat=title, revision=chat["rev"],
              message_count=len(chat["history"]), goal=settings.target_relationship_for(title))
    threading.Thread(target=topic_bg, args=(title, chat["rev"], list(chat["history"])), daemon=True).start()
    return True


def on_target_change(title, name):
    """用户挑了回复对象：记下来，这个会话里有对方的话就按新对象重跑一次。"""
    chat = chat_of(title)
    chat["target"] = name
    msgs = list(chat["history"])
    if not any(m[0] == "her" for m in msgs):
        return
    if state["busy"]:
        state["rerun"] = (title, msgs)
        if ov is not None:
            ov.set_busy(True)
    else:
        start_analyze(title, msgs)


def on_processing_changed():
    log_event("settings.processing_changed", analysis_enabled=settings.analysis_enabled(),
              judge_mode=settings.judge_mode())
    state["rerun"] = None
    state["busy"] = False
    state["analysis_task"] = None
    if ov is not None:
        ov.set_busy(False)
        ov.invalidate_replies()
    for chat in chats.values():
        chat["rev"] += 1
        chat["analysis_requested_rev"] = -1
        chat["result"] = None
    sync_overlay_chats()


def delete_local_chat(title, app_key="wechat"):
    """删除旧版本助手缓存（如果存在）；不碰微信与 WeFlow 原始数据。"""
    try:
        if os.path.exists(settings.message_db_path()):
            import sqlite3
            with sqlite3.connect(settings.message_db_path(), timeout=5) as connection:
                row = connection.execute(
                    "SELECT id FROM conversations WHERE app = ? AND title = ?",
                    (app_key, title)).fetchone()
                if row is not None:
                    cid = row[0]
                    for table in ("message_media", "correction_candidates",
                                  "message_revisions", "message_states"):
                        connection.execute(
                            f"DELETE FROM {table} WHERE message_id IN "
                            "(SELECT id FROM messages WHERE conversation_id = ?)", (cid,))
                    for table in ("history_archive", "ocr_snapshots", "messages"):
                        connection.execute(f"DELETE FROM {table} WHERE conversation_id = ?", (cid,))
                    connection.execute("DELETE FROM conversations WHERE id = ?", (cid,))
        log_event("storage.deleted", chat=title)
    except Exception:
        log_event("storage.delete_failed", level="warning", chat=title, exc_info=True)
    return True


def clear_all_local_history():
    """删除旧版本助手缓存（如果存在）；不碰微信与 WeFlow 原始数据。"""
    try:
        if os.path.exists(settings.message_db_path()):
            import sqlite3
            with sqlite3.connect(settings.message_db_path(), timeout=5) as connection:
                for table in ("message_media", "correction_candidates", "message_revisions",
                              "message_states", "history_archive", "ocr_snapshots",
                              "messages", "conversations"):
                    try:
                        connection.execute(f"DELETE FROM {table}")
                    except sqlite3.OperationalError:
                        continue
        log_event("storage.cleared")
    except Exception:
        log_event("storage.clear_failed", level="warning", exc_info=True)
    return True


def on_chat_data(title, data):
    title = settings.normalize_chat_title(title)
    if not title or chat_is_ignored(title) or not chat_in_whitelist(title):
        return
    messages = data.get("messages") or []
    talker = str(data.get("talker") or title)
    is_group = talker.endswith("@chatroom")
    rows = []
    ids = []
    for item in messages:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        who = "me" if item.get("is_send") else "her"
        sender = (item.get("sender") or None) if (who == "her" and is_group) else None
        rows.append((who, sender, text))
        ids.append(item.get("id"))
    signature = (tuple(ids), tuple(text for _, _, text in rows))
    chat = chat_of(title)
    if chat.get("data_signature") == signature:
        return
    chat["data_signature"] = signature
    chat["rev"] += 1
    chat["result"] = None
    sync_history(title, rows, ids)
    if ov is not None:
        if title == ov.current_chat():
            ov.invalidate_replies()
            ov.set_status("已从 WeFlow 读取到最新消息。", "success")
    log_event("data.chat_updated", chat=title, message_count=len(rows))


def _follow_current_chat():
    """微信当前会话在白名单内时，只切悬浮窗的查看对象，不操作微信。"""
    title = _current_wechat_title
    if not title or title not in sessions or ov is None:
        return
    if hasattr(ov, "follow_chat"):
        ov.follow_chat(title)


def on_wechat_current(title):
    """Watcher 线程只把标题送进队列；这里在主线程更新界面。"""
    global _current_wechat_title
    title = settings.normalize_chat_title(title or "")
    if not title:
        return
    _current_wechat_title = title
    _follow_current_chat()


def drain_current_chat():
    while True:
        try:
            title = current_chat_queue.get_nowait()
        except queue.Empty:
            return
        try:
            on_wechat_current(title)
        except Exception:
            log_event("wechat.current_chat_failed", level="warning", exc_info=True)


def current_chat_watch(stop_event):
    """只读 UIA 控件标题，发现微信切换会话时通知主线程；不激活微信。"""
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass
    last = ""
    while not stop_event.is_set():
        title = wechat_input.current_wechat_chat_title()
        if title:
            if title != last:
                current_chat_queue.put(title)
                last = title
        else:
            last = ""
        stop_event.wait(1.0)


def on_sessions(items):
    global sessions, _sessions_loaded
    _sessions_loaded = True
    sessions = {}
    titles = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        title = settings.normalize_chat_title(item.get("title") or "")
        if not title or chat_is_ignored(title) or not chat_in_whitelist(title):
            continue
        sessions[title] = item
        titles.append(title)
    if ov is not None:
        if titles:
            sync_overlay_chats(titles)
        for title, item in sessions.items():
            if title and title not in chats:
                chat_of(title)
        if hasattr(ov, "ensure_sherlock"):
            ov.ensure_sherlock()
        _follow_current_chat()


def drain_reader():
    global _reader_was_error
    if reader_queue is None:
        return
    while True:
        try:
            event = reader_queue.get_nowait()
        except (queue.Empty, EOFError, OSError, ValueError):
            return
        if not event:
            continue
        kind = event[0]
        if kind == "chat" and len(event) >= 3:
            on_chat_data(event[1], event[2] or {})
        elif kind == "sessions" and len(event) >= 2:
            on_sessions(event[1])
        elif kind == "reader" and len(event) >= 2:
            info = event[1] or {}
            ok = bool(info.get("ok"))
            message = str(info.get("message") or "")
            if not ok and ov is not None:
                ov.set_status("WeFlow 读取失败：" + message, "warning")
                _reader_was_error = True
                log_event("reader.error", level="warning", chat="", message=message)
            elif ok and _reader_was_error and ov is not None:
                ov.set_status("WeFlow 只读读取已恢复", "success")
                _reader_was_error = False
        elif kind in ("reader_stopped", "dead") and ov is not None:
            ov.set_status("WeFlow 只读读取已停止", "warning")


def _sherlock_record(identity):
    """按微信昵称、微信号检索抖音、快手、微博公开账号，合并去重。"""
    queries = list(identity.get("queries") or [])
    if not queries:
        raise RuntimeError("该联系人没有可用的微信昵称或微信号，未检索。")
    found = []
    seen = set()
    failures = []
    attempted = 0
    failed_queries = 0

    def merge(items, label, value):
        for item in items or []:
            if not isinstance(item, dict) or not cn_lookup.is_domestic_result(item):
                continue
            site = str(item.get("site") or "")
            name = str(item.get("name") or "")
            url = str(item.get("url") or "")
            if not site or not url or "\ufffd" in site or "\ufffd" in url:
                continue
            key = (site, url)
            if key in seen:
                continue
            seen.add(key)
            found.append({
                "site": site, "name": name, "url": url,
                "via": label, "query": value,
            })

    for query in queries:
        label = str(query.get("label") or "微信昵称")
        value = str(query.get("value") or "").strip()
        if not value:
            continue
        attempted += 1
        query_ok = False
        try:
            items, cn_warnings = cn_lookup.lookup(value)
        except Exception as exc:
            message = redact_text(str(exc) or exc.__class__.__name__)[:200]
            failures.append(f"{label}国内平台检索失败：{message}")
        else:
            query_ok = True
            merge(items, label, value)
            for warning in cn_warnings or []:
                failures.append(f"{label}国内平台：{redact_text(str(warning))[:200]}")
        if not query_ok:
            failed_queries += 1
    if attempted and failed_queries == attempted:
        raise RuntimeError("；".join(failures))
    record = {
        "status": "done",
        "cache_version": CN_LOOKUP_CACHE_VERSION,
        "platforms": list(cn_lookup.DOMESTIC_SITES),
        "username": str(identity.get("username") or ""),
        "identity": {
            "nick_name": str(identity.get("nick_name") or ""),
            "alias": str(identity.get("alias") or ""),
        },
        "queries": queries,
        "results": found,
        "at": time.strftime("%Y-%m-%d %H:%M"),
    }
    if failures:
        record["warnings"] = failures
    return record


def _sherlock_bg(title, username=""):
    """后台线程：解析联系人昵称/微信号并查询抖音/快手/微博，不碰 Qt 或配置文件。"""
    with _sherlock_gate:
        identity = None
        try:
            identity = wechat_contacts.resolve_identity(username)
            record = _sherlock_record(identity)
        except Exception as exc:
            message = redact_text(str(exc) or exc.__class__.__name__)[:300]
            log_event("sherlock.failed", level="warning", chat=title, error=message)
            record = {
                "status": "error",
                "cache_version": CN_LOOKUP_CACHE_VERSION,
                "platforms": list(cn_lookup.DOMESTIC_SITES),
                "username": str(username or title),
                "error": message,
                "at": time.strftime("%Y-%m-%d %H:%M"),
            }
            if isinstance(identity, dict):
                record["queries"] = list(identity.get("queries") or [])
                record["identity"] = {
                    "nick_name": str(identity.get("nick_name") or ""),
                    "alias": str(identity.get("alias") or ""),
                }
        sherlock_results.put((title, record))


def _start_sherlock(title, username):
    """启动后台检索；同一会话同时只运行一个。"""
    if title in _sherlock_running:
        return {"status": "searching", "username": username}
    _sherlock_running.add(title)
    threading.Thread(target=_sherlock_bg, args=(title, username), daemon=True,
                     name="sherlock-lookup").start()
    return {"status": "searching", "username": username}


def on_chat_opened(title):
    """UI 首次打开白名单会话时调用；旧版含海外/B站的结果会重查一次。"""
    title = settings.normalize_chat_title(title or "")
    if not title:
        return None
    if chat_is_ignored(title) or not chat_in_whitelist(title):
        return None
    existing = settings.sherlock_lookup_for(title, "wechat")
    auto = settings.sherlock_auto()
    if existing and _sherlock_cache_current(existing) and (
            existing.get("queries") or not auto):
        return existing
    if not auto:
        return None
    if not _sessions_loaded:
        return None
    item = sessions.get(title) or {}
    username = str(item.get("username") or "")
    if item.get("kind") == "group" or username.endswith("@chatroom"):
        return None
    if not username:
        return None
    return _start_sherlock(title, username)


def _sherlock_cache_has_garbled(record):
    """旧版本把 GBK 输出按 UTF-8 解码，缓存里可能含有乱码；打开时重查一次。"""
    if not isinstance(record, dict):
        return False
    for item in record.get("results") or []:
        if not isinstance(item, dict):
            continue
        if "\ufffd" in str(item.get("url") or "") or "\ufffd" in str(item.get("site") or ""):
            return True
    return False


def _sherlock_cache_current(record):
    """缓存是否来自当前“仅抖音/快手/微博”的检索版本。"""
    return (isinstance(record, dict)
            and record.get("cache_version") == CN_LOOKUP_CACHE_VERSION
            and not _sherlock_cache_has_garbled(record))


def retry_sherlock(title):
    """用户点「重新检索」时调用：忽略自动开关和已有结果，仍只查白名单私聊。"""
    title = settings.normalize_chat_title(title or "")
    if not title:
        return None
    if chat_is_ignored(title) or not chat_in_whitelist(title):
        return {"status": "error", "username": title, "error": "该会话不在分析白名单中，未重新检索。"}
    if not _sessions_loaded:
        return {"status": "error", "username": title, "error": "微信会话列表尚未读取完成，请稍后再试。"}
    item = sessions.get(title) or {}
    username = str(item.get("username") or "")
    if item.get("kind") == "group" or username.endswith("@chatroom"):
        return {"status": "error", "username": username or title, "error": "群聊不进行公开账号检索。"}
    if not username:
        return {"status": "error", "username": title, "error": "WeFlow 还没有该会话的联系人标识，暂时无法重新检索。"}
    log_event("sherlock.retry", chat=title)
    return _start_sherlock(title, username)


def drain_sherlock():
    """主线程消费后台结果：落盘一次，并刷新对应会话。"""
    while True:
        try:
            title, record = sherlock_results.get_nowait()
        except queue.Empty:
            return
        _sherlock_running.discard(title)
        try:
            settings.set_sherlock_lookup(title, record, "wechat")
        except Exception:
            log_event("sherlock.persist_failed", level="warning", chat=title, exc_info=True)
        if ov is not None:
            ov.set_sherlock(title, record)


def drain():
    while True:
        try:
            item = results.get_nowait()
        except queue.Empty:
            break
        try:
            kind, payload, title, revision = item
        except (TypeError, ValueError):
            continue
        chat = chat_of(title)
        task = state.get("analysis_task")
        finished = task is not None and task == (title, revision)
        if finished:
            state["busy"] = False
            state["analysis_task"] = None
            if ov is not None:
                ov.set_busy(False)
        if kind in ("ok", "opener", "topic"):
            if chat["rev"] != revision:
                log_event("analysis.stale_result", chat=title, revision=revision, current=chat["rev"])
                continue
            chat["result"] = payload
            chat["analysis_requested_rev"] = revision
            if kind == "ok" and not payload.get("manual_request"):
                auto = maybe_auto_send(title, revision, payload)
                if auto is not None:
                    payload["auto_reply"] = auto
            if ov is not None and title == ov.current_chat() and not chat_is_ignored(title):
                ov.show(payload)
            if payload.get("manual_request"):
                log_event("analysis.manual_result", chat=title, revision=revision,
                          candidate_count=len(payload.get("candidates") or []))
        else:
            if ov is not None and title == ov.current_chat():
                reason = redact_text(payload)
                ov.set_status(reason, "error")
                ov.log(reason)
    while True:
        try:
            text = retry_notices.get_nowait()
        except queue.Empty:
            break
        if ov is not None and text and text[0] == ov.current_chat():
            ov.set_status(str(text[2]), "warning")


def tick():
    try:
        drain_reader()
        drain_current_chat()
        drain_sherlock()
        drain()
        while True:
            try:
                latest, url = update_result.get_nowait()
                if ov is not None:
                    ov.set_update(latest, url)
            except queue.Empty:
                break
        maybe_auto_analyze()
    except Exception:
        log_event("ui.tick_failed", level="error", exc_info=True)
        traceback.print_exc()
    if ov is not None:
        ov.after(100, tick)


def log_event_guard(title, revision):
    from core.diagnostics import log_context
    return log_context(chat=title, revision=revision)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    logging_queue = multiprocessing.Queue()
    logging_control = multiprocessing.Value("i", 0)
    log_directory = configure_logging(logging_queue, enabled=settings.logging_enabled(),
                                      level=settings.logging_level(), control=logging_control)
    log_event("application.started", version=VERSION, log_directory=log_directory,
              analysis_enabled=settings.analysis_enabled())
    from PySide6.QtCore import qInstallMessageHandler, QtMsgType

    def qt_message_handler(kind, context, message):
        level = ("critical" if kind == QtMsgType.QtFatalMsg else "error"
                 if kind == QtMsgType.QtCriticalMsg else "warning"
                 if kind == QtMsgType.QtWarningMsg else "info")
        log_event("qt.message", level=level, message=message,
                  source=context.file, line=context.line)

    qInstallMessageHandler(qt_message_handler)
    ctypes.windll.user32.SetProcessDPIAware()
    reader_queue = multiprocessing.Queue()
    stop_reader = multiprocessing.Event()
    ov = Overlay(on_target_change=on_target_change,
                 app_key_of=lambda: "wechat",
                 result_of=lambda t: chats.get(t, {}).get("result"),
                 on_processing_change=on_processing_changed,
                 on_logging_change=on_logging_settings_changed,
                 known_chats_of=known_wechat_chats,
                 on_delete_local=delete_local_chat,
                 on_generate=manual_reply, on_start_chat=start_chat, on_start_topic=start_topic,
                 on_fill=fill_reply,
                 on_clear_all=clear_all_local_history,
                 on_chat_opened=on_chat_opened,
                 on_sherlock_retry=retry_sherlock)
    sync_overlay_chats()
    if settings.analysis_enabled() and not settings.models_ready():
        ov.set_status("请先在设置中补全当前判断策略和起草模型配置；只读读取不受影响", "warning")
        ov.after(0, ov.open_settings)
    if settings.check_update() and update.parse_version(VERSION):
        threading.Thread(target=check_update_bg, daemon=True).start()
    reader_process = multiprocessing.Process(
        target=worker.run, args=(reader_queue, stop_reader),
        kwargs={"log_queue": logging_queue, "logging_control": logging_control},
        name="weflow-reader", daemon=True)
    reader_process.start()
    _watch_thread = threading.Thread(target=current_chat_watch, args=(_watch_stop,),
                                     daemon=True, name="wechat-current-chat")
    _watch_thread.start()
    ov.after(100, tick)
    try:
        ov.run()
    finally:
        _watch_stop.set()
        stop_reader.set()
        if reader_process is not None:
            reader_process.join(timeout=5)
            if reader_process.is_alive():
                reader_process.terminate()
                reader_process.join(timeout=2)
        log_event("application.stopped")
        shutdown_logging()
        logging_queue.close()
        logging_queue.join_thread()
