# -*- coding: utf-8 -*-
"""主动向上滚动读取当前会话历史，结束后滚回底部。

只在用户明确点击“读取历史”时运行。读取的仍然只是屏幕可见气泡，不抓聊天数据库、
不安装钩子；滚动期间要求微信保持前台，用户切走就停止，避免把滚轮事件发到别的窗口。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import time

from app.capture import chat_area
from app.message_store import align_messages
from app.ocr import read_title, similar

u32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
MOUSEEVENTF_WHEEL = 0x0800
SCROLL_NOTCHES = 5
MAX_PAGES = 40
MAX_SECONDS = 75


class HistoryError(Exception):
    pass


def _foreground(hwnd):
    return u32.GetForegroundWindow() == hwnd


def _origin(cap, hwnd):
    rect = w.RECT()
    if getattr(cap, "_mode", "") == "wgc" and dwmapi.DwmGetWindowAttribute(
            hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
        return rect.left, rect.top
    if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise HistoryError("无法获取聊天窗口位置")
    return rect.left, rect.top


def _point_owner(hwnd, x, y):
    u32.WindowFromPoint.argtypes = [w.POINT]
    u32.WindowFromPoint.restype = w.HWND
    u32.GetAncestor.argtypes = [w.HWND, ctypes.c_uint]
    u32.GetAncestor.restype = w.HWND
    found = u32.WindowFromPoint(w.POINT(int(x), int(y)))
    if not found:
        return None
    return u32.GetAncestor(found, 2) or found


def _scroll_point(cap, hwnd, area):
    """在消息区里找一个确实属于目标聊天窗口、且没被悬浮窗遮住的点。"""
    left, top = _origin(cap, hwnd)
    x0, y0, x1, y1 = area[:4]
    for fy in (0.55, 0.35, 0.75):
        for fx in (0.55, 0.35, 0.75, 0.2, 0.85):
            px = int(left + x0 + (x1 - x0) * fx)
            py = int(top + y0 + (y1 - y0) * fy)
            if _point_owner(hwnd, px, py) == hwnd:
                return px, py
    raise HistoryError("聊天区被其他窗口遮住，无法滚动读取")


def _wheel(hwnd, px, py, notches):
    for _ in range(abs(notches)):
        if not _foreground(hwnd):
            raise HistoryError("微信不在前台，已停止读取历史")
        u32.SetPhysicalCursorPos(px, py)
        u32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, 120 if notches > 0 else -120, 0)
        time.sleep(0.025)


def _capture(cap, hwnd, reader, app, expected_title, timeout=3.0):
    deadline = time.monotonic() + timeout
    full = None
    while time.monotonic() < deadline:
        full = cap.snapshot()
        if full is not None:
            break
        time.sleep(0.1)
    if full is None:
        raise HistoryError("暂时拿不到聊天画面")
    if not _foreground(hwnd):
        raise HistoryError("微信不在前台，已停止读取历史")
    scale = max(1.0, (u32.GetDpiForWindow(hwnd) or 96) / 96.0)
    area = chat_area(full, header_h=int(round(60 * scale)))
    if area is None:
        raise HistoryError("无法定位聊天消息区")
    x0, y0, x1, y1, bg, y_pane = area
    title = read_title(full[y_pane:y0, x0:x1], app)
    if not title or not similar(title, expected_title):
        raise HistoryError("会话标题发生变化，已停止读取历史")
    lines = reader.read(full[y0:y1, x0:x1], bg)
    visible = [(who, name, text) for who, name, text, _ in lines]
    return visible, area


def _older(page, collected):
    """page 是更靠上的一屏；返回它在 collected 之前、没有重叠的旧消息。"""
    aligned = align_messages(page, collected)
    if not aligned:
        return None
    return page[:aligned[0][0]]


def read_history(cap, hwnd, reader, app, expected_title, store, progress=None):
    """向上翻页读取，返回 (归档消息, 本次扫描到的消息数, 页数, 是否达到上限, 警告)。"""
    if not _foreground(hwnd):
        raise HistoryError("微信不在前台，无法读取历史")
    old_cursor = w.POINT()
    u32.GetPhysicalCursorPos(ctypes.byref(old_cursor))
    started = time.monotonic()
    pages = 0
    up_notches = 0
    warning = ""
    collected = []
    try:
        first, area = _capture(cap, hwnd, reader, app, expected_title)
        pages = 1
        if not first:
            raise HistoryError("当前消息区没有识别到文字")
        collected = first
        px, py = _scroll_point(cap, hwnd, area)
        if progress:
            progress(pages, len(collected))
        stopped = False
        stale = 0
        while pages < MAX_PAGES and time.monotonic() - started < MAX_SECONDS:
            _wheel(hwnd, px, py, SCROLL_NOTCHES)
            up_notches += SCROLL_NOTCHES
            time.sleep(0.75)
            page, next_area = _capture(cap, hwnd, reader, app, expected_title)
            pages += 1
            if next_area[:4] != area[:4]:
                area = next_area
                px, py = _scroll_point(cap, hwnd, area)
            new_older = _older(page, collected)
            if new_older is None:
                warning = "滚动后的内容与上一屏无法衔接，已停止"
                stopped = True
                break
            if new_older:
                collected = new_older + collected
                stale = 0
                if progress:
                    progress(pages, len(collected))
            else:
                stale += 1
                if stale >= 2:
                    stopped = True
                    break
        else:
            stopped = True
            warning = "已达到本次读取上限"
        if pages >= MAX_PAGES or time.monotonic() - started >= MAX_SECONDS:
            stopped = True
            warning = warning or "已达到本次读取上限"
        if not collected:
            raise HistoryError("没有读取到历史消息")
        live = store.context(app.key, expected_title, limit=200)["history"]
        live = [(who, sender, text) for who, sender, text in live]
        aligned = align_messages(collected, live)
        if not aligned:
            raise HistoryError("读取内容与本地记录对不上，未保存历史")
        prefix = collected[:aligned[0][0]]
        existing = store.archived_history(app.key, expected_title)
        if prefix and (not existing or len(prefix) >= len(existing)):
            saved = store.save_archived_history(app.key, expected_title, prefix)
        else:
            saved = existing
        return saved, len(collected), pages, stopped, warning
    finally:
        try:
            if _foreground(hwnd) and up_notches:
                # 方向相反滚回底部；即使页数估算有误差，也让下一次正常采集从底部继续。
                _wheel(hwnd, px if "px" in locals() else 0, py if "py" in locals() else 0, -up_notches)
                time.sleep(0.35)
        except Exception:
            pass
        try:
            u32.SetPhysicalCursorPos(old_cursor.x, old_cursor.y)
        except Exception:
            pass
