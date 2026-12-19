# -*- coding: utf-8 -*-
"""浅色置顶回复助手：只读 WeFlow、按需生成建议；填入只在用户点击时写入当前输入框。"""
import html
import os
import sys
import threading
import time
from datetime import datetime
from math import isfinite
from types import SimpleNamespace

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSizeGrip, QSizePolicy,
    QStackedWidget, QTextBrowser, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, CardWidget, CheckBox, ComboBox, EditableComboBox, FluentIcon as FIF,
    HyperlinkButton, IndeterminateProgressBar, LineEdit, PasswordLineEdit, PlainTextEdit,
    PrimaryPushButton, PushButton, ScrollArea, SpinBox, SwitchButton, Theme, TransparentToolButton,
    setCustomStyleSheet, setFont, setTheme, setThemeColor,
)

from app import cn_lookup, settings, wechat_data
from app.version import VERSION
from core import jev_client, llm, providers, relationship, style_distill, vision
from core.questions import CHOICE_LABELS, JUDGE_QUESTIONS, build_state
from core.llm_judge import validate_answers
from core.diagnostics import log_event, redact_text, register_secret

_LOG_LINES = 300
_MUTED = "#68776f"
_GREEN = "#18794e"
_RELATIONSHIPS = [
    ("恋人", "romantic partners"), ("朋友", "friends"), ("同事", "colleagues"),
    ("家人", "family"), ("自定义", None),
]
_TARGET_RELATIONSHIPS = [
    ("先自然了解，慢慢熟悉", "先自然了解，慢慢熟悉；不急着推进，尊重对方节奏和边界"),
    ("暧昧中，想自然推进", "在互有好感的前提下自然推进关系，但不施压、不操控、不制造焦虑，尊重对方明确拒绝"),
    ("朋友关系，想进一步了解", "保持朋友间的自然和尊重，先多了解彼此，不越界"),
    ("想约出来见面", "自然表达想见面的意愿，尊重对方的时间与拒绝，不施压"),
    ("处于恋爱关系", "在已确认的恋爱关系中，保持坦诚、尊重与边界感"),
    ("自定义", None),
]
_JUDGE_MODES = [
    ("Jev 优先，失败后通用模型兜底", "jev_fallback"),
    ("仅使用 Jev", "jev_only"),
    ("仅使用通用模型", "llm_only"),
]


_MEDIA_MODES = [("仅本地 OCR，不上传图片", "ocr"), ("视觉模型识别，失败回退 OCR", "vision"),
                ("OCR + 视觉模型互补", "hybrid")]
_LOG_LEVEL_LABELS = [("调试（DEBUG）", "DEBUG"), ("信息（INFO）", "INFO"),
                     ("警告（WARNING）", "WARNING"), ("错误（ERROR）", "ERROR"),
                     ("严重（CRITICAL）", "CRITICAL")]


def _choice(answers, name):
    return CHOICE_LABELS[name].get((answers.get(name) or {}).get("choice"), "暂未判断")


class _FitCombo(ComboBox):
    """长名字不撑开窄布局。按钮上按当前宽度省略；条目仍是全文，findText 靠它。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ""
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def setText(self, text):
        self._full = text or ""
        QPushButton.setText(self, self._elide(self._full))
        if self._full and self.text() != self._full:
            self.setToolTip(self._full)

    def minimumSizeHint(self):
        hint = QPushButton.minimumSizeHint(self)
        return QSize(48, hint.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        shown = self._elide(self._full)
        if shown != self.text():
            QPushButton.setText(self, shown)
        if self._full and shown != self._full:
            self.setToolTip(self._full)

    def _elide(self, text):
        # 右侧箭头大约 28px。还没排上版时先按一个窄宽度省略，避免最小宽度被整句名字撑开。
        avail = self.width() - 36 if self.width() > 64 else 120
        return self.fontMetrics().elidedText(text, Qt.ElideRight, max(24, avail))


def _label(text="", size=14, color=None, bold=False, parent=None):
    label = BodyLabel(text, parent)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    setFont(label, size, QFont.DemiBold if bold else QFont.Normal)
    if color:
        qss = f"BodyLabel {{ color: {color}; background: transparent; }}"
        setCustomStyleSheet(label, qss, qss)
    return label


def _tool(icon, title, callback, parent=None):
    button = TransparentToolButton(icon, parent)
    button.setFixedSize(32, 32)
    button.setToolTip(title)
    button.setAccessibleName(title)
    button.clicked.connect(callback)
    return button


class _Surface(CardWidget):
    def __init__(self, parent=None, accent=False):
        self.accent = accent
        super().__init__(parent)
        self.setBorderRadius(12)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def _normalBackgroundColor(self):
        return QColor("#edf7f0" if self.accent else "#ffffff")

    def _hoverBackgroundColor(self):
        return self._normalBackgroundColor()

    def _pressedBackgroundColor(self):
        return self._normalBackgroundColor()


class _Fetched(QObject):
    """取模型列表的后台线程 → 主线程：哪一组（SimpleNamespace）、取回来的模型 id、失败原因（成功是空串）。
    Qt 不让跨线程碰控件，信号是跨线程唯一干净的路。"""
    done = Signal(object, list, str)
    tested = Signal(str)
    jevTested = Signal(object, str)


class _RadarFetched(QObject):
    """关系雷达后台读取完成：会话名、结果字典、失败原因（成功为空）。"""
    done = Signal(str, object, str)


class _StyleDistillFetched(QObject):
    """自我蒸馏后台完成：风格卡、失败原因（成功为空）、使用的本人发言条数。"""
    done = Signal(str, str, int)


class _TitleBar(QWidget):
    """只有标题栏可拖动，选择正文或按按钮不会意外移动窗口。"""
    def __init__(self, parent):
        super().__init__(parent)
        self._drag = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.window().pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag = None
        super().mouseReleaseEvent(event)


class _MainWindow(QWidget):
    """窗口大小变了就叫 Overlay 重新排布；断点没跨过时 _relayout 自己不做事，这里不用防抖。"""
    def __init__(self, relayout):
        super().__init__()
        self._relayout = relayout

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout(event.size().width(), event.size().height())


class _ReplyCard(_Surface):
    def __init__(self, owner, index, recommended=False, number=1, score=None, kind="回复"):
        super().__init__(accent=recommended)
        box = QVBoxLayout(self)
        self.box = box
        box.setSpacing(10)
        top = QHBoxLayout()
        label = (f"推荐{kind}" if recommended else f"{'开场' if kind == '开场' else '备选'} {number}")
        if score is not None:
            label += f" · {round(score * 100)}%"
        top.addWidget(_label(label, 12, _GREEN if recommended else _MUTED, True))
        self.copyButton = _tool(FIF.COPY, "复制这条消息", lambda: owner._copy(index), self)
        self.copyButton.setFixedSize(24, 24)
        top.addWidget(self.copyButton)
        box.addLayout(top)
        self.text = _label(owner.cands[index], 15)
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.text)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.copyTextButton = PushButton("复制", self)
        self.copyTextButton.setAccessibleName(f"复制{'推荐' + kind if recommended else f'{kind} {number}'}")
        self.copyTextButton.setToolTip("复制到剪贴板，由你修改并自行发送")
        self.copyTextButton.clicked.connect(lambda: owner._copy(index))
        bottom.addWidget(self.copyTextButton)
        self.fillButton = (PrimaryPushButton if recommended else PushButton)("填入", self)
        self.fillButton.setAccessibleName(f"填入{'推荐' + kind if recommended else f'{kind} {number}'}")
        self.fillButton.setToolTip("填入微信当前聊天输入框，不发送；需微信当前打开这个会话")
        self.fillButton.clicked.connect(lambda: owner._fill(index))
        bottom.addWidget(self.fillButton)
        box.addLayout(bottom)
        self.set_compact(owner._compact)

    def set_available(self, enabled):
        self.copyTextButton.setEnabled(enabled)
        self.fillButton.setEnabled(enabled)
        self.copyButton.setEnabled(enabled)

    def set_compact(self, compact):
        self.box.setContentsMargins(12, 8, 12, 8) if compact else self.box.setContentsMargins(16, 12, 16, 12)
        self.copyTextButton.setMinimumWidth(64 if compact else 76)
        self.fillButton.setMinimumWidth(64 if compact else 76)


class Overlay:
    def __init__(self, on_target_change=None, result_of=None, on_toggle_debug=None, app_key_of=None,
                 on_processing_change=None, on_logging_change=None, known_chats_of=None,
                 on_delete_local=None, on_generate=None, on_start_chat=None, on_clear_all=None,
                 on_chat_opened=None, on_fill=None, on_sherlock_retry=None, on_start_topic=None):
        """result_of(会话名) → 那个会话上次的结果或 None；切着看别的会话时用它把旧结果放回来。
        on_target_change(会话名, 人名) → 用户在群里挑了回复对象。
        on_toggle_debug(开不开) → 开关调试视图那个独立窗口。
        on_fill(候选文本, 会话标题) → (是否成功, 提示)；用于手动填入当前微信输入框。"""
        self.app = QApplication.instance() or QApplication([])
        setTheme(Theme.LIGHT)
        setThemeColor(_GREEN, save=False)
        self.on_target_change = on_target_change
        self.on_toggle_debug = on_toggle_debug
        self.app_key_of = app_key_of or (lambda: "wechat")
        self.result_of = result_of
        self.on_processing_change = on_processing_change
        self.on_logging_change = on_logging_change
        self.known_chats_of = known_chats_of
        self.on_delete_local = on_delete_local
        self.on_clear_all = on_clear_all
        self.on_generate = on_generate
        self.on_start_chat = on_start_chat
        self.on_start_topic = on_start_topic
        self.on_chat_opened = on_chat_opened
        self.on_fill = on_fill
        self.on_sherlock_retry = on_sherlock_retry
        self._sherlock = {}
        self._resize_ready = False
        self._resize_timer = QTimer(self.win if hasattr(self, "win") else self.app)
        self._radar_busy = False
        self._style_busy = False
        self._radar_cache = {}
        self._radar_back_page = None
        self._radarFetched = _RadarFetched()
        self._radarFetched.done.connect(self._radar_loaded)
        self._styleFetched = _StyleDistillFetched()
        self._styleFetched.done.connect(self._style_distilled)
        self.whitelistChecks = {}
        self._whitelist_back_page = None
        self.cands = []
        self.cards = []
        self._busy = False
        self._current = False
        self._no_reply_reason = ""
        self._compact = None  # 断点模式：None 保证 _relayout 第一次调用必定生效
        self._pageLayouts = []
        self._hintLabels = []
        self.feeds = {}  # {会话名: [排好版的记录]}
        self.counts = {}  # {会话名: 消息条数}
        self.hers = {}  # {会话名: 对方最近一句}
        self.last_who = {}  # {会话名: 最后一条消息的发言人 her/me}
        self.unanswered = {}  # {会话名: 末尾连续对方消息数，用来提醒“还没回”}
        self.targets = {}  # {会话名: ([发言人], 当前回复对象)}
        self._shown = ""  # 界面上正在看的会话（浏览时和上面不一样）
        self._always_on_top = settings.always_on_top()
        self.win = _MainWindow(self._relayout)
        self.win.setObjectName("assistantWindow")
        self.win.setWindowTitle("WeChat Wingman")
        flags = Qt.Window | Qt.FramelessWindowHint
        if self._always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.win.setWindowFlags(flags)
        self.win.setStyleSheet(
            "QWidget#assistantWindow { background: #f5f7f6; border: 1px solid #dce3de; border-radius: 14px; }"
        )
        self.win.setMinimumWidth(320)
        self.win.setMinimumHeight(360)
        outer = QVBoxLayout(self.win)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)
        header = _TitleBar(self.win)
        title = QHBoxLayout(header)
        title.setContentsMargins(18, 12, 10, 10)
        title.setSpacing(8)
        name = _label("AI", 20, "#233c2f", True)
        name.setFixedWidth(40)
        name.setAttribute(Qt.WA_TransparentForMouseEvents)
        title.addWidget(name)
        self.subtitle = _label("WeChat Wingman", 12, _MUTED)
        self.subtitle.setAttribute(Qt.WA_TransparentForMouseEvents)
        title.addWidget(self.subtitle, 1)
        self.topButton = _tool(FIF.PIN if self._always_on_top else FIF.UNPIN,
                               "取消窗口置顶" if self._always_on_top else "窗口置顶",
                               self._toggle_topmost, header)
        title.addWidget(self.topButton)
        self.whitelistButton = _tool(FIF.PEOPLE, "选择分析白名单", self.open_whitelist, header)
        title.addWidget(self.whitelistButton)
        self.settingsButton = _tool(FIF.SETTING, "设置", self.open_settings, header)
        title.addWidget(self.settingsButton)
        title.addWidget(_tool(FIF.REMOVE, "最小化", self.win.showMinimized, header))
        title.addWidget(_tool(FIF.CLOSE, "关闭助手", self.win.close, header))
        outer.addWidget(header)
        self.updateBar = QWidget(self.win)
        update_row = QHBoxLayout(self.updateBar)
        update_row.setContentsMargins(18, 4, 8, 4)
        update_row.setSpacing(8)
        self.updateLabel = _label("", 12, _GREEN, True)
        update_row.addWidget(self.updateLabel, 1)
        self.updateLink = HyperlinkButton("", "去下载", self.updateBar)
        self.updateLink.setFixedHeight(24)
        update_row.addWidget(self.updateLink)
        closeUpdate = TransparentToolButton(FIF.CLOSE, self.updateBar)
        closeUpdate.setFixedSize(20, 20)
        closeUpdate.setToolTip("关闭更新提示")
        closeUpdate.setAccessibleName("关闭更新提示")
        closeUpdate.clicked.connect(lambda: self.updateBar.hide())
        update_row.addWidget(closeUpdate)
        self.updateBar.setFixedHeight(32)
        self.updateBar.hide()
        outer.addWidget(self.updateBar)
        self.pages = QStackedWidget(self.win)
        outer.addWidget(self.pages, 1)
        self._build_home()
        self._build_settings()
        self._build_whitelist()
        self._build_radar()
        self._load_chat_relationship("")
        self._load_chat_target_relationship("")
        self._refresh_memory_reminder()
        footer = QHBoxLayout()
        footer.setContentsMargins(20, 9, 8, 8)
        footer.addWidget(_label(f"WeFlow 只读 · 手动填入不发送 · 不自动切换 · v{VERSION}", 11, _MUTED), 1)
        grip = QSizeGrip(self.win)
        grip.setFixedSize(16, 16)
        footer.addWidget(grip, 0, Qt.AlignBottom)
        outer.addLayout(footer)
        screen = self.app.primaryScreen().availableGeometry()
        self.win.setMinimumHeight(min(360, screen.height() - 32))
        saved_width, saved_height = settings.window_size()
        initial_width = saved_width or 460
        initial_height = saved_height or 860
        initial_width = max(320, min(initial_width, max(320, screen.width() - 32)))
        initial_height = max(360, min(initial_height, max(360, screen.height() - 48)))
        self.win.resize(initial_width, initial_height)
        self.win.move(screen.right() - self.win.width() - 20, screen.top() + 24)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._save_window_size)
        self._relayout(self.win.width(), self.win.height())  # resizeEvent 补不到构造时这一次
        self._resize_ready = True
        self.set_status("WeFlow 只读读取中；选择会话后按需生成建议" if settings.analysis_enabled()
                        else "WeFlow 只读读取中；生成建议已关闭",
                        "idle" if settings.analysis_enabled() and settings.has_key() else "warning")
        self.win.show()

    def _toggle_topmost(self):
        self._set_always_on_top(not self._always_on_top)

    def _on_topmost_changed(self, on):
        self._set_always_on_top(bool(on))

    def _set_always_on_top(self, on):
        """切换窗口置顶；Qt 改窗口标志可能重建原生窗口，所以同时恢复位置。"""
        on = bool(on)
        if on == self._always_on_top:
            self._sync_topmost_ui(on)
            return
        self._always_on_top = on
        was_visible = self.win.isVisible()
        geometry = self.win.geometry()
        self.win.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        if was_visible:
            self.win.setGeometry(geometry)
            self.win.show()
            if on:
                self.win.raise_()
        self._sync_topmost_ui(on)
        try:
            settings.save(always_on_top_on=on)
        except Exception:
            log_event("overlay.topmost_save_failed", level="warning", exc_info=True)
            self.set_status("置顶设置保存失败", "warning")

    def _sync_topmost_ui(self, on):
        title = "取消窗口置顶" if on else "窗口置顶"
        self.topButton.setIcon(FIF.PIN if on else FIF.UNPIN)
        self.topButton.setToolTip(title)
        self.topButton.setAccessibleName(title)
        if hasattr(self, "topSwitch"):
            self.topSwitch.blockSignals(True)
            self.topSwitch.setChecked(on)
            self.topSwitch.blockSignals(False)

    def _scroll_page(self):
        scroll = ScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setAutoFillBackground(False)
        content = QWidget()
        content.setObjectName("pageContent")
        content.setStyleSheet("QWidget#pageContent { background: transparent; }")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 8, 20, 12)
        layout.setSpacing(14)
        scroll.setWidget(content)
        self.pages.addWidget(scroll)
        self._pageLayouts.append(layout)
        return scroll, layout

    def _relayout(self, w, h):
        """宽度跨过断点才重新摆布局（省事）；高度每次都重算，反正只是设个定高。"""
        compact = w < 400
        if compact != self._compact:
            self._compact = compact
            self._apply_compact(compact)
        self.feed.setFixedHeight(max(100, min(240, int(h * 0.25))))
        if self._resize_ready:
            self._resize_timer.start(400)

    def _save_window_size(self):
        if not self._resize_ready or not self.win.isVisible() or self.win.isMinimized():
            return
        w, h = self.win.width(), self.win.height()
        if w < 320 or h < 360:
            return
        try:
            old_w, old_h = settings.window_size()
            if (old_w, old_h) == (w, h):
                return
            settings.save(window_width_value=w, window_height_value=h)
        except Exception:
            log_event("window.size_save_failed", level="warning", exc_info=True)

    def _apply_compact(self, compact):
        """紧凑/常规两套间距和可见性；断点没变时不会被调用。"""
        self.subtitle.setVisible(not compact)
        for label in self._hintLabels:
            label.setVisible(not compact)
        self.referenceNote.setVisible(bool(self.cands) and not compact)
        self._sync_model_fields()
        margins = (12, 8, 12, 12) if compact else (20, 8, 20, 12)
        for layout in self._pageLayouts:
            layout.setContentsMargins(*margins)
        for card in self.cards:
            card.set_compact(compact)

    def _build_home(self):
        self.home, body = self._scroll_page()
        heading = QHBoxLayout()
        heading.addWidget(_label("回复建议", 23, "#24382d", True), 1)
        self.updated = _label("", 11, _MUTED)
        self.updated.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        heading.addWidget(self.updated)
        body.addLayout(heading)
        chat_row = QHBoxLayout()
        chat_row.setSpacing(8)
        prefix = _label("会话", 12, _MUTED)
        prefix.setFixedWidth(56)
        chat_row.addWidget(prefix)
        self.chatBox = _FitCombo()
        self.chatBox.setPlaceholderText("尚未从 WeFlow 读取到会话")
        self.chatBox.setAccessibleName("当前会话")
        self.chatBox.setToolTip("只从 WeFlow 只读读取白名单会话；当前会话有新消息时会自动生成建议，也可按需点「回复」。不会切换微信窗口。")
        self.chatBox.currentIndexChanged.connect(self._on_chat_selected)
        chat_row.addWidget(self.chatBox, 1)
        self.chatFollow = _label("", 11, _MUTED)
        self.chatFollow.setFixedWidth(52)
        self.chatFollow.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        chat_row.addWidget(self.chatFollow)
        body.addLayout(chat_row)
        relation_row = QHBoxLayout()
        relation_row.setSpacing(8)
        relation_prefix = _label("你们的关系", 12, _MUTED)
        relation_prefix.setFixedWidth(72)
        relation_row.addWidget(relation_prefix)
        self.chatRelationBox = ComboBox()
        self.chatRelationBox.setMinimumWidth(0)
        self.chatRelationBox.addItems(["跟随默认"] + [name for name, value in _RELATIONSHIPS])
        self.chatRelationBox.setAccessibleName("当前会话的关系")
        self.chatRelationBox.setToolTip("只对当前会话生效；选择后就记住，不需要去设置页")
        self.chatRelationBox.currentIndexChanged.connect(self._relation_index_changed)
        relation_row.addWidget(self.chatRelationBox, 1)
        self.chatRelationEdit = LineEdit()
        self.chatRelationEdit.setPlaceholderText("自定义关系背景")
        self.chatRelationEdit.setAccessibleName("当前会话的自定义关系")
        self.chatRelationEdit.returnPressed.connect(self._save_chat_relationship)
        relation_row.addWidget(self.chatRelationEdit, 1)
        self.chatRelationSaveButton = PushButton("保存")
        self.chatRelationSaveButton.setAccessibleName("保存当前会话的关系")
        self.chatRelationSaveButton.clicked.connect(self._save_chat_relationship)
        relation_row.addWidget(self.chatRelationSaveButton)
        body.addLayout(relation_row)
        self.chatRelationNote = _label("", 11, _MUTED)
        self.chatRelationNote.setWordWrap(True)
        body.addWidget(self.chatRelationNote)
        target_relation_row = QHBoxLayout()
        target_relation_row.setSpacing(8)
        target_prefix = _label("目标关系", 12, _MUTED)
        target_prefix.setFixedWidth(72)
        target_relation_row.addWidget(target_prefix)
        self.targetRelationBox = ComboBox()
        self.targetRelationBox.setMinimumWidth(0)
        self.targetRelationBox.addItems(["跟随默认"] + [name for name, value in _TARGET_RELATIONSHIPS])
        self.targetRelationBox.setAccessibleName("当前会话的目标关系")
        self.targetRelationBox.setToolTip("我想和这个人往什么方向走；只用于给建议定方向，不代表对方已经同意")
        self.targetRelationBox.currentIndexChanged.connect(self._target_relation_index_changed)
        target_relation_row.addWidget(self.targetRelationBox, 1)
        self.targetRelationEdit = LineEdit()
        self.targetRelationEdit.setPlaceholderText("自定义目标关系")
        self.targetRelationEdit.setAccessibleName("当前会话的自定义目标关系")
        self.targetRelationEdit.returnPressed.connect(self._save_chat_target_relationship)
        target_relation_row.addWidget(self.targetRelationEdit, 1)
        self.targetRelationSaveButton = PushButton("保存")
        self.targetRelationSaveButton.setAccessibleName("保存当前会话的目标关系")
        self.targetRelationSaveButton.clicked.connect(self._save_chat_target_relationship)
        target_relation_row.addWidget(self.targetRelationSaveButton)
        body.addLayout(target_relation_row)
        self.targetRelationNote = _label("", 11, _MUTED)
        self.targetRelationNote.setWordWrap(True)
        body.addWidget(self.targetRelationNote)
        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.replyNowButton = PrimaryPushButton(FIF.CHAT, "回复", self.win)
        self.replyNowButton.setAccessibleName("按对方最近的消息生成回复建议")
        self.replyNowButton.setToolTip("按对方最近的消息重新生成回复建议；仅当开启自动回复且该会话已授权时才会自动发送")
        self.replyNowButton.clicked.connect(self._manual_reply_clicked)
        action_row.addWidget(self.replyNowButton, 1)
        self.startChatButton = PushButton(FIF.SEND, "发起聊天", self.win)
        self.startChatButton.setAccessibleName("生成主动发起聊天的开场白")
        self.startChatButton.setToolTip("结合最近聊天、朋友圈和关键信息，生成 3 条主动开场消息")
        self.startChatButton.clicked.connect(self._manual_start_chat_clicked)
        action_row.addWidget(self.startChatButton, 1)
        body.addLayout(action_row)
        topic_row = QHBoxLayout()
        self.topicButton = PushButton(FIF.CHAT, "换个话题", self.win)
        self.topicButton.setAccessibleName("生成自然换话题的消息")
        self.topicButton.setToolTip(
            "结合当前聊天生成 3 条换个话题的消息：先轻轻接住对方，再自然转向新话题；不会自动发送")
        self.topicButton.clicked.connect(self._manual_topic_clicked)
        topic_row.addWidget(self.topicButton, 1)
        body.addLayout(topic_row)
        self.pendingNote = _label("", 11, _MUTED)
        self.pendingNote.setWordWrap(True)
        self.pendingNote.setAccessibleName("未回复消息提醒")
        self.pendingNote.setObjectName("pendingNote")
        body.addWidget(self.pendingNote)
        processing_row = QHBoxLayout()
        processing_row.addWidget(_label("生成建议", 12, _MUTED))
        self.analysisSwitch = SwitchButton()
        self.analysisSwitch.setOnText("开")
        self.analysisSwitch.setOffText("关")
        self.analysisSwitch.setAccessibleName("生成回复建议")
        self.analysisSwitch.setToolTip("关闭后只在本地读取和保存消息，不调用模型")
        processing_row.addWidget(self.analysisSwitch)
        processing_row.addStretch(1)
        processing_row.addWidget(_label("自动回复", 12, _MUTED))
        self.autoReplySwitch = SwitchButton()
        self.autoReplySwitch.setOnText("开")
        self.autoReplySwitch.setOffText("关")
        self.autoReplySwitch.setAccessibleName("当前会话自动回复")
        self.autoReplySwitch.setToolTip(
            "开启后：对方在白名单会话发来新消息时，若微信当前打开的正是这个会话且输入框为空，"
            "会自动发送本次推荐回复。不切换会话、不激活窗口、不模拟鼠标键盘。")
        processing_row.addWidget(self.autoReplySwitch)
        body.addLayout(processing_row)
        self._render_processing()
        self.analysisSwitch.checkedChanged.connect(self._processing_toggled)
        self.autoReplySwitch.checkedChanged.connect(self._auto_reply_toggled)
        self.readState = _label("WeFlow 只读读取 · 不截图、不保存本地副本", 11, _MUTED)
        self.readState.setWordWrap(True)
        body.addWidget(self.readState)
        self.autoReplyNote = _label("", 11, _MUTED)
        self.autoReplyNote.setWordWrap(True)
        self.autoReplyNote.setAccessibleName("自动回复状态")
        body.addWidget(self.autoReplyNote)
        self.sherlockNote = QTextBrowser()
        self.sherlockNote.setOpenExternalLinks(False)
        self.sherlockNote.setOpenLinks(False)
        self.sherlockNote.setReadOnly(True)
        self.sherlockNote.setFrameShape(QFrame.NoFrame)
        self.sherlockNote.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sherlockNote.setMaximumHeight(230)
        self.sherlockNote.setMinimumHeight(72)
        self.sherlockNote.setStyleSheet(
            f"QTextBrowser {{ background: transparent; border: none; color: {_MUTED}; }}")
        self.sherlockNote.anchorClicked.connect(self._open_sherlock_link)
        self.sherlockNote.setAccessibleName("公开账号检索结果")
        self.sherlockNote.setToolTip("结果较多时可在框内滚动查看；点链接会在浏览器打开，均可能误报。")
        self.sherlockNote.hide()
        body.addWidget(self.sherlockNote)
        self.sherlockActions = QWidget()
        sherlock_action_row = QHBoxLayout(self.sherlockActions)
        sherlock_action_row.setContentsMargins(0, 0, 0, 0)
        sherlock_action_row.addStretch(1)
        self.sherlockRetryButton = PushButton("重新检索")
        self.sherlockRetryButton.setAccessibleName("重新检索公开账号")
        self.sherlockRetryButton.setToolTip("用微信昵称和微信号重新检索主流及国内平台，并覆盖当前结果")
        self.sherlockRetryButton.clicked.connect(self._retry_sherlock)
        sherlock_action_row.addWidget(self.sherlockRetryButton)
        self.sherlockActions.hide()
        body.addWidget(self.sherlockActions)
        self.targetRow = QWidget()  # 只有开了「群聊指定回复对象」且这个会话是群聊才露出来
        target_row = QHBoxLayout(self.targetRow)
        target_row.setContentsMargins(0, 0, 0, 0)
        target_row.setSpacing(8)
        target_prefix = _label("回复对象", 12, _MUTED)
        target_prefix.setFixedWidth(56)
        target_row.addWidget(target_prefix)
        self.targetBox = _FitCombo()
        self.targetBox.setAccessibleName("回复对象")
        self.targetBox.setToolTip("三条候选都按这个人来写；不选就跟着最近说话的那位")
        self.targetBox.currentIndexChanged.connect(self._on_target_selected)
        target_row.addWidget(self.targetBox, 1)
        self.targetRow.hide()
        body.addWidget(self.targetRow)
        self.status = _label("", 12, _MUTED)
        body.addWidget(self.status)
        self.progress = IndeterminateProgressBar()
        self.progress.setFixedHeight(3)
        self.progress.hide()
        body.addWidget(self.progress)
        self.context = QWidget()
        context_box = QVBoxLayout(self.context)
        context_box.setContentsMargins(0, 0, 0, 0)
        context_box.setSpacing(5)
        context_box.addWidget(_label("对方最近说", 11, _MUTED))
        self.latest = _label("", 14, "#42574a")
        self.latest.setTextInteractionFlags(Qt.TextSelectableByMouse)
        context_box.addWidget(self.latest)
        self.context.hide()
        body.addWidget(self.context)

        self.insight = _Surface()
        insight_box = QVBoxLayout(self.insight)
        insight_box.setContentsMargins(14, 12, 14, 12)
        insight_box.setSpacing(7)
        row = QHBoxLayout()
        self.insightTitle = _label("对话参考", 12, _MUTED)
        row.addWidget(self.insightTitle, 1)
        self.tension = _label("", 11)
        self.tension.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.tension)
        insight_box.addLayout(row)
        self.summary = _label("", 14, "#304c3c", True)
        insight_box.addWidget(self.summary)
        self.intent = _label("", 12, _MUTED)
        insight_box.addWidget(self.intent)
        self.insight.setToolTip("根据当前聊天片段推测，可能理解有偏差。紧张度为 0–9 的参考评分。")
        self.insight.hide()
        body.addWidget(self.insight)

        self.empty = _Surface()
        empty_box = QVBoxLayout(self.empty)
        empty_box.setContentsMargins(24, 36, 24, 36)
        empty_box.setSpacing(14)
        symbol = _label("…", 30, _GREEN, True)
        symbol.setAlignment(Qt.AlignCenter)
        empty_box.addWidget(symbol)
        self.emptyTitle = _label("等待对方的新消息", 17, "#304c3c", True)
        self.emptyTitle.setAlignment(Qt.AlignCenter)
        empty_box.addWidget(self.emptyTitle)
        self.emptyHint = _label("保持聊天窗口打开。\n收到新消息后，回复建议会出现在这里。", 13, _MUTED)
        self.emptyHint.setAlignment(Qt.AlignCenter)
        empty_box.addWidget(self.emptyHint)
        self.setupButton = PrimaryPushButton("前往设置")
        self.setupButton.clicked.connect(self.open_settings)
        self.setupButton.setVisible(not settings.has_key())
        empty_box.addWidget(self.setupButton, 0, Qt.AlignHCenter)
        if not settings.has_key():
            self.emptyTitle.setText("先设置，再开始")
            self.emptyHint.setText("配置模型和关系背景，\n让建议更贴近你们的对话。")
        body.addWidget(self.empty)
        self.replyBox = QVBoxLayout()
        self.replyBox.setSpacing(10)
        body.addLayout(self.replyBox)
        self.memoryNote = _label("", 11, _MUTED)
        self.memoryNote.setWordWrap(True)
        self.memoryNote.setAccessibleName("对方关键信息提醒")
        self.memoryNote.hide()
        body.addWidget(self.memoryNote)
        self.referenceNote = _label("AI 建议可能有偏差；助手不会自动发送，复制或填入后请自行检查。", 11, _MUTED)
        self.referenceNote.hide()
        body.addWidget(self.referenceNote)

        history_row = QHBoxLayout()
        history_row.setSpacing(8)
        self.historyButton = PushButton(FIF.HISTORY, "聊天记录")
        self.historyButton.clicked.connect(self._toggle_history)
        self.historyButton.setAccessibleName("展开或收起聊天记录")
        history_row.addWidget(self.historyButton, 1)
        self.radarButton = PushButton(FIF.HEART, "关系雷达")
        self.radarButton.setAccessibleName("打开关系雷达：互动信号和朋友圈")
        self.radarButton.setToolTip("读取本机 WeFlow 里的聊天记录与缓存朋友圈，查看互动信号和回复速度")
        self.radarButton.clicked.connect(self.open_radar)
        history_row.addWidget(self.radarButton, 1)
        self.deleteLocalButton = PushButton(FIF.DELETE, "删除本机记录")
        self.deleteLocalButton.setAccessibleName("删除当前会话的助手本机记录")
        self.deleteLocalButton.setToolTip("只删除助手自己 SQLite 里当前会话的记录，不影响微信和 WeFlow 原始数据")
        self.deleteLocalButton.clicked.connect(self._delete_current_history)
        history_row.addWidget(self.deleteLocalButton, 1)
        body.addLayout(history_row)
        self.feed = PlainTextEdit()
        self.feed.setReadOnly(True)
        self.feed.setPlaceholderText("从 WeFlow 只读读取的聊天内容会显示在这里")
        self.feed.setMaximumBlockCount(_LOG_LINES)
        self.feed.setFixedHeight(160)
        self.feed.hide()
        body.addWidget(self.feed)
        self._history_title()
        body.addStretch(1)

    def _build_settings(self):
        self.settingsPage, body = self._scroll_page()
        heading = QHBoxLayout()
        heading.addWidget(_tool(FIF.RETURN, "返回回复建议", self._back_home))
        heading.addWidget(_label("设置", 23, "#24382d", True), 1)
        body.addLayout(heading)
        body.addWidget(_label(
            "配置默认关系背景、判断和起草用的两个模型。每个会话单独的关系在主页选择会话后设置。", 13, _MUTED))
        preference = _Surface()
        box = QVBoxLayout(preference)
        box.setContentsMargins(16, 16, 16, 18)
        box.setSpacing(12)
        box.addWidget(_label("回复偏好", 16, "#304c3c", True))
        box.addWidget(self._hint("当前会话的关系请在主页选择会话后设置；这里不再放关系选择。"))
        style_label = _label("说话风格与自我蒸馏（可选）", 13)
        box.addWidget(style_label)
        self.styleEdit = PlainTextEdit()
        self.styleEdit.setFixedHeight(96)
        self.styleEdit.setPlaceholderText("例如：话少、不用标点、偶尔用 doge、不说客套话")
        self.styleEdit.setAccessibleName("说话风格")
        style_label.setBuddy(self.styleEdit)
        box.addWidget(self.styleEdit)
        box.addWidget(self._hint(
            "候选本来就照着你最近发的消息模仿；这里可以再补自己的口吻，或用自我蒸馏从白名单会话里"
            "提炼一张风格卡（只取你本人发出的文字，样本会发送给当前起草模型）。"
        ))
        emoji_row = QHBoxLayout()
        emoji_row.addWidget(_label("回复中使用 emoji", 13), 1)
        self.emojiSwitch = SwitchButton()
        self.emojiSwitch.setOnText("开")
        self.emojiSwitch.setOffText("关")
        self.emojiSwitch.setAccessibleName("回复中使用 emoji")
        emoji_row.addWidget(self.emojiSwitch)
        box.addLayout(emoji_row)
        box.addWidget(self._hint(
            "开启后，回复、开场和换话题候选会适量使用常见 emoji（不会每条都加）；"
            "关闭后完全不使用 emoji。"
        ))
        self.distillStyleButton = PushButton("自我蒸馏：从聊天记录提炼我的口吻")
        self.distillStyleButton.setAccessibleName("从白名单会话里提炼我的说话风格")
        self.distillStyleButton.clicked.connect(self._distill_style)
        box.addWidget(self.distillStyleButton)
        self.styleDistillStatus = _label("", 12, _MUTED)
        self.styleDistillStatus.setWordWrap(True)
        self.styleDistillStatus.hide()
        box.addWidget(self.styleDistillStatus)
        context_label = _label("参考上下文", 13)
        box.addWidget(context_label)
        self.contextBox = SpinBox()
        self.contextBox.setRange(3, 120)
        self.contextBox.setAccessibleName("参考的最近消息条数")
        context_label.setBuddy(self.contextBox)
        box.addWidget(self.contextBox)
        box.addWidget(self._hint(
            "生成和判断时看最近这么多条消息。太少会丢上下文，太多会稀释重点；"
            "日常建议 6–12，主动读取过历史后可用 20–60。"
        ))
        target_row = QHBoxLayout()
        target_row.addWidget(_label("群聊指定回复对象", 13), 1)
        self.targetSwitch = SwitchButton()
        self.targetSwitch.setOnText("开")
        self.targetSwitch.setOffText("关")
        self.targetSwitch.setAccessibleName("群聊指定回复对象")
        target_row.addWidget(self.targetSwitch)
        box.addLayout(target_row)
        box.addWidget(self._hint(
            "开了以后群聊里可以选回复给谁，候选会针对 TA 写。关了就正常回复。"
        ))
        box.addWidget(self._hint(
            "助手只通过 WeFlow 只读读取白名单会话，不截图、不移动鼠标、不激活微信、"
            "不自动切换会话、不自动发送；当前会话收到对方新消息时自动生成建议，"
            "也可点「回复」或「发起聊天」；"
            "点「填入」只会写入微信当前会话输入框，不会发送。"
        ))
        topmost_row = QHBoxLayout()
        topmost_row.addWidget(_label("窗口始终置顶", 13), 1)
        self.topSwitch = SwitchButton()
        self.topSwitch.setOnText("开")
        self.topSwitch.setOffText("关")
        self.topSwitch.setAccessibleName("窗口始终置顶")
        self.topSwitch.setToolTip("关闭后助手跟随普通窗口层级，点击其他窗口时会被盖住")
        self.topSwitch.setChecked(self._always_on_top)
        self.topSwitch.checkedChanged.connect(self._on_topmost_changed)
        topmost_row.addWidget(self.topSwitch)
        box.addLayout(topmost_row)
        box.addWidget(self._hint("关闭后助手不再固定在最上层；可以随时从标题栏的图钉按钮重新置顶。"))
        self.openWhitelistButton = PushButton(FIF.PEOPLE, "选择分析白名单")
        self.openWhitelistButton.setAccessibleName("选择自动分析的会话白名单")
        self.openWhitelistButton.clicked.connect(self.open_whitelist)
        box.addWidget(self.openWhitelistButton)
        ignored_label = _label("忽略微信会话（可选，每行一个完整名称）", 13)
        box.addWidget(ignored_label)
        self.ignoredChatsEdit = PlainTextEdit()
        self.ignoredChatsEdit.setFixedHeight(88)
        self.ignoredChatsEdit.setPlaceholderText("例如：某银行服务号\n营销通知群\n文件传输助手")
        self.ignoredChatsEdit.setAccessibleName("忽略微信会话，每行一个完整名称")
        ignored_label.setBuddy(self.ignoredChatsEdit)
        box.addWidget(self.ignoredChatsEdit)
        box.addWidget(self._hint(
            "公众号、订阅号、服务号入口默认忽略。名单中的会话才会被只读读取并用于生成建议；"
            "只匹配完整名称，不影响你在微信里手动浏览。"
        ))
        update_row = QHBoxLayout()
        update_row.addWidget(_label("启动时检查更新", 13), 1)
        self.updateSwitch = SwitchButton()
        self.updateSwitch.setOnText("开")
        self.updateSwitch.setOffText("关")
        self.updateSwitch.setAccessibleName("启动时检查更新")
        update_row.addWidget(self.updateSwitch)
        box.addLayout(update_row)
        box.addWidget(self._hint(
            "只向 GitHub 查最新版本号，不发送任何数据。国内访问 GitHub 慢的话关掉也行。"
        ))
        sherlock_row = QHBoxLayout()
        sherlock_row.addWidget(_label("打开会话时自动检索公开账号（Sherlock + 微博/B站）", 13), 1)
        self.sherlockSwitch = SwitchButton()
        self.sherlockSwitch.setOnText("开")
        self.sherlockSwitch.setOffText("关")
        self.sherlockSwitch.setAccessibleName("打开会话时自动检索公开账号")
        sherlock_row.addWidget(self.sherlockSwitch)
        box.addLayout(sherlock_row)
        box.addWidget(self._hint(
            "每个白名单会话只自动检索一次（可点会话里的「重新检索」再次执行）；群聊会跳过。"
            "Sherlock 只查 11 个主流平台（GitHub、Twitter/X、Instagram、YouTube、Reddit、TikTok、"
            "LinkedIn、Telegram、Pinterest、Threads、Bluesky），另查国内微博和哔哩哔哩；昵称和微信号会发送给这些平台，"
            "结果可能有误报，请自行核对。"
        ))
        weather_row = QHBoxLayout()
        weather_row.addWidget(_label("生成建议时参考对方所在地天气", 13), 1)
        self.weatherSwitch = SwitchButton()
        self.weatherSwitch.setOnText("开")
        self.weatherSwitch.setOffText("关")
        self.weatherSwitch.setAccessibleName("生成建议时参考对方所在地天气")
        weather_row.addWidget(self.weatherSwitch)
        box.addLayout(weather_row)
        weather_city_label = _label("备用天气城市（可选）", 13)
        box.addWidget(weather_city_label)
        self.weatherCityEdit = LineEdit()
        self.weatherCityEdit.setPlaceholderText("对方消息/朋友圈识别不到城市时使用；留空则不参考天气")
        self.weatherCityEdit.setAccessibleName("备用天气城市")
        weather_city_label.setBuddy(self.weatherCityEdit)
        box.addWidget(self.weatherCityEdit)
        box.addWidget(self._hint(
            "优先从对方聊天和朋友圈中的城市线索识别所在地，识别不到时才使用这里填写的"
            "备用城市（留空则不查询天气）；不再按本机网络出口猜测。通过公开服务 wttr.in"
            " 获取当前天气、当天温度和降水概率，只发送识别出的城市名，不发送聊天内容。"
            "天气结果只在内存中缓存约 30 分钟。"
        ))
        debug_row = QHBoxLayout()
        debug_row.addWidget(_label("调试视图", 13), 1)
        self.debugSwitch = SwitchButton()
        self.debugSwitch.setOnText("开")
        self.debugSwitch.setOffText("关")
        self.debugSwitch.setAccessibleName("调试视图")
        self.debugSwitch.checkedChanged.connect(self._debug_toggled)  # 这个开关立刻生效，不等「保存设置」
        debug_row.addWidget(self.debugSwitch)
        box.addLayout(debug_row)
        self.debugSwitch.setToolTip("旧版截屏调试图标已停用；当前版本只读 WeFlow，不截图。")
        logging_row = QHBoxLayout()
        logging_row.addWidget(_label("记录诊断日志", 13), 1)
        self.loggingSwitch = SwitchButton()
        self.loggingSwitch.setOnText("开")
        self.loggingSwitch.setOffText("关")
        self.loggingSwitch.setAccessibleName("记录诊断日志")
        self.loggingSwitch.checkedChanged.connect(self._logging_changed)
        logging_row.addWidget(self.loggingSwitch)
        box.addLayout(logging_row)
        self.loggingLevelBox = ComboBox()
        self.loggingLevelBox.addItems([label for label, _ in _LOG_LEVEL_LABELS])
        self.loggingLevelBox.setAccessibleName("诊断日志级别")
        self.loggingLevelBox.currentIndexChanged.connect(self._logging_changed)
        box.addWidget(self.loggingLevelBox)
        box.addWidget(self._hint(
            "DEBUG 排查细节；INFO 关键运行事件；WARNING 可恢复问题；ERROR 操作失败及异常堆栈；"
            "CRITICAL 未捕获的严重异常。关闭后停止新日志记录，已有日志文件不会删除。"
        ))
        body.addWidget(preference)

        models = _Surface()
        box = QVBoxLayout(models)
        box.setContentsMargins(16, 16, 16, 18)
        box.setSpacing(12)
        box.addWidget(_label("模型", 16, "#304c3c", True))
        self._jev_testing = False
        self._fetched = _Fetched()
        self._fetched.done.connect(self._models_fetched)
        self._fetched.jevTested.connect(self._jev_tested)
        mode_label = _label("判断策略", 13)
        box.addWidget(mode_label)
        self.judgeModeBox = ComboBox()
        self.judgeModeBox.addItems([label for label, _ in _JUDGE_MODES])
        self.judgeModeBox.setAccessibleName("判断策略")
        self.judgeModeBox.currentIndexChanged.connect(self._sync_model_fields)
        mode_label.setBuddy(self.judgeModeBox)
        box.addWidget(self.judgeModeBox)
        box.addWidget(self._hint(
            "推荐 Jev 优先：连接失败、限流或服务过载时由通用模型接管；密钥或地址错误会直接提示。"
        ))
        self.jev = self._model_group(box, "判断 · Jev", "jev", providers.JEV_PROVIDERS)
        self.jevTestButton = PushButton("测试判断接口")
        self.jevTestButton.setAccessibleName("使用内置测试文本验证 Jev 或 Decisions 判断接口")
        self.jevTestButton.clicked.connect(self._test_jev)
        box.addWidget(self.jevTestButton)
        box.addWidget(self._hint(
            "仅发送内置测试文本，不读取聊天；使用当前填写的配置，无需先保存，调用可能产生少量 API 费用。"
        ))
        box.addWidget(self._hint(
            "Jev 或 OpenAI Decisions 负责意图、紧张度和候选排序；仅通用模型模式下不调用。"
            "Decisions 地址填到 /v1 即可，留空用官方地址；目前支持 gpt-6-luna，也可手填后续模型。"
        ))
        reuse_row = QHBoxLayout()
        reuse_row.addWidget(_label("通用判断复用起草配置", 13), 1)
        self.judgeReuseSwitch = SwitchButton()
        self.judgeReuseSwitch.setOnText("复用")
        self.judgeReuseSwitch.setOffText("独立")
        self.judgeReuseSwitch.setAccessibleName("通用判断是否复用起草配置")
        self.judgeReuseSwitch.checkedChanged.connect(self._sync_model_fields)
        reuse_row.addWidget(self.judgeReuseSwitch)
        box.addLayout(reuse_row)
        box.addWidget(self._hint(
            "复用最简单；切到独立后可为判断单独配置来源、模型、地址和 JUDGE_API_KEY。"
        ))
        self.judge = self._model_group(box, "通用判断 · 语言模型", "judge", providers.DRAFT_PROVIDERS)
        box.addWidget(self._hint("按固定结构输出判断与排序，不负责写回复；独立密钥只存系统环境变量。"))
        self.draft = self._model_group(box, "起草 · 语言模型", "draft", providers.DRAFT_PROVIDERS)
        box.addWidget(self._hint(
            "写那三条候选。OpenAI / Anthropic / Gemini 三种接口都走各自官方 SDK。"
            "默认 DeepSeek 官网直连，国内最快。"
        ))
        box.addWidget(_label("图片、视频封面与表情识别", 14))
        self.mediaModeBox = ComboBox()
        self.mediaModeBox.addItems([label for label, _ in _MEDIA_MODES])
        self.mediaModeBox.setAccessibleName("媒体识别方式")
        self.mediaModeBox.setMinimumWidth(0)
        box.addWidget(self.mediaModeBox)
        upload_row = QHBoxLayout()
        upload_row.addWidget(_label("允许目标消息图片上传", 13), 1)
        self.visionUploadSwitch = SwitchButton()
        self.visionUploadSwitch.setOnText("允许")
        self.visionUploadSwitch.setOffText("禁止")
        self.visionUploadSwitch.setAccessibleName("允许目标消息图片发送到视觉模型")
        upload_row.addWidget(self.visionUploadSwitch)
        box.addLayout(upload_row)
        box.addWidget(self._hint(
            "旧版截图/OCR 图片识别设置，当前版本不会截图或读取图片，这些选项不再参与分析。"
        ))
        self.vision = self._model_group(box, "视觉识别 · 独立模型", "vision", providers.VISION_PROVIDERS)
        self.visionTestButton = PushButton("验证图像输入能力")
        self.visionTestButton.setAccessibleName("使用合成图片验证视觉模型")
        self.visionTestButton.clicked.connect(self._test_vision)
        box.addWidget(self.visionTestButton)
        box.addWidget(self._hint("验证只发送程序生成的测试图，不发送微信截图；获取模型列表不等于模型支持识图。"))
        self._fetched.tested.connect(self._vision_tested)
        self.mediaModeBox.currentIndexChanged.connect(self._sync_model_fields)
        self.visionUploadSwitch.checkedChanged.connect(self._sync_model_fields)
        think_row = QHBoxLayout()
        think_row.addWidget(_label("起草时开启思考模式", 13), 1)
        self.thinkingSwitch = SwitchButton()
        self.thinkingSwitch.setOnText("开")
        self.thinkingSwitch.setOffText("关")
        self.thinkingSwitch.setAccessibleName("起草时开启思考模式")
        think_row.addWidget(self.thinkingSwitch)
        box.addLayout(think_row)
        box.addWidget(self._hint(
            "关：秒回，够用。开：模型先想再写，更斟酌但慢好几倍、贵一些。"
            "只有 " + " / ".join(providers.THINKING) + " 认这个开关。"
        ))
        body.addWidget(models)
        self.settingsFeedback = _label("", 13, _GREEN)
        self.settingsFeedback.hide()
        body.addWidget(self.settingsFeedback)
        actions = QHBoxLayout()
        back = PushButton("返回")
        back.clicked.connect(self._back_home)
        actions.addWidget(back)
        actions.addStretch(1)
        self.saveButton = PrimaryPushButton("保存设置")
        self.saveButton.clicked.connect(self._save)
        actions.addWidget(self.saveButton)
        body.addLayout(actions)
        body.addWidget(self._hint("保存后用于下一次生成的回复。"))
        body.addWidget(self._hint("WeChat Wingman 独立维护；问题反馈请使用 awei515/wechat-wingman 的 GitHub Issues。"))
        self.clearAllButton = PushButton(FIF.DELETE, "清空全部本地聊天记录")
        self.clearAllButton.setAccessibleName("清空助手本机保存的全部聊天记录")
        self.clearAllButton.setToolTip("只删除助手本机 SQLite 中的聊天快照与归档，不影响微信/WeFlow 原始数据，也不会清空白名单、关键信息、关系和模型设置")
        self.clearAllButton.clicked.connect(self._clear_all_history)
        body.addWidget(self.clearAllButton)
        body.addStretch(1)
        self._load_settings()

    def _build_whitelist(self):
        self.whitelistPage, body = self._scroll_page()
        heading = QHBoxLayout()
        heading.addWidget(_tool(FIF.RETURN, "返回", self._back_from_whitelist))
        heading.addWidget(_label("分析白名单", 23, "#24382d", True), 1)
        body.addLayout(heading)
        body.addWidget(_label("只有勾选的会话会被 WeFlow 只读读取并可用于分析；不会切换微信窗口。", 13, _MUTED))
        card = _Surface()
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 16, 16, 18)
        box.setSpacing(12)
        box.addWidget(_label("选择要只读读取并分析的微信会话", 16, "#304c3c", True))
        self.whitelistCount = _label("", 12, _MUTED)
        box.addWidget(self.whitelistCount)
        self.whitelistRows = QWidget()
        self.whitelistRowsLayout = QVBoxLayout(self.whitelistRows)
        self.whitelistRowsLayout.setContentsMargins(0, 0, 0, 0)
        self.whitelistRowsLayout.setSpacing(6)
        box.addWidget(self.whitelistRows)
        self.whitelistEmpty = _label("还没有从 WeFlow 读取到会话。可以在下面手动添加会话名。", 12, _MUTED)
        self.whitelistEmpty.setWordWrap(True)
        box.addWidget(self.whitelistEmpty)
        add_row = QHBoxLayout()
        self.whitelistAddEdit = LineEdit()
        self.whitelistAddEdit.setPlaceholderText("手动添加会话名，例如：张三")
        self.whitelistAddEdit.setAccessibleName("手动添加白名单会话名")
        self.whitelistAddEdit.returnPressed.connect(self._add_whitelist_names)
        add_row.addWidget(self.whitelistAddEdit, 1)
        add_button = PushButton("添加")
        add_button.setAccessibleName("添加白名单会话")
        add_button.clicked.connect(self._add_whitelist_names)
        add_row.addWidget(add_button)
        box.addLayout(add_row)
        box.addWidget(self._hint("一次可输入多个名称，用逗号或换行分隔；名称需与微信会话标题一致。"))
        self.whitelistFeedback = _label("", 13, _GREEN)
        self.whitelistFeedback.hide()
        box.addWidget(self.whitelistFeedback)
        self.saveWhitelistButton = PrimaryPushButton("保存白名单")
        self.saveWhitelistButton.setAccessibleName("保存分析白名单")
        self.saveWhitelistButton.clicked.connect(self._save_whitelist)
        box.addWidget(self.saveWhitelistButton)
        body.addWidget(card)
        body.addWidget(self._hint(
            "不在白名单里的会话不会被读取，也不会生成建议；即使在微信里手动打开查看也不会分析。"
        ))
        body.addStretch(1)

    def _known_whitelist_names(self):
        app_key = self.app_key_of()
        names = set(settings.whitelist_chats(app_key))
        if self.known_chats_of:
            try:
                names.update(self.known_chats_of())
            except Exception:
                log_event("whitelist.known_chats_failed", level="warning", exc_info=True)
        if app_key == "wechat":
            for index in range(self.chatBox.count()):
                names.add(self.chatBox.itemText(index))
        cleaned = {settings.normalize_chat_title(name) for name in names
                   if isinstance(name, str) and name.strip()}
        return sorted((name for name in cleaned
                       if not settings.is_ignored_chat(name, app_key)), key=str.casefold)

    def _build_radar(self):
        self.radarPage, body = self._scroll_page()
        heading = QHBoxLayout()
        self.radarBackButton = _tool(FIF.RETURN, "返回回复建议", self._back_from_radar)
        heading.addWidget(self.radarBackButton)
        heading.addWidget(_label("关系雷达", 23, "#24382d", True), 1)
        body.addLayout(heading)
        body.addWidget(_label(
            "从本机 WeFlow 读取真实时间戳的聊天记录和缓存朋友圈，给出可解释的互动信号。", 13, _MUTED))
        card = _Surface()
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 16, 16, 18)
        box.setSpacing(12)
        box.addWidget(_label("选择会话", 14, "#304c3c", True))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.radarChatBox = _FitCombo()
        self.radarChatBox.setAccessibleName("关系雷达会话")
        self.radarChatBox.setMinimumWidth(0)
        self.radarChatBox.currentIndexChanged.connect(self._radar_chat_changed)
        row.addWidget(self.radarChatBox, 1)
        self.radarRefreshButton = PushButton("刷新")
        self.radarRefreshButton.setAccessibleName("刷新关系雷达")
        self.radarRefreshButton.clicked.connect(lambda: self._refresh_radar(force=True))
        row.addWidget(self.radarRefreshButton)
        box.addLayout(row)
        box.addWidget(self._hint("每个会话单独的关系请回到主页，选择会话后在“你们的关系”里设置。"))
        box.addWidget(_label("记住关于 TA 的关键信息（仅本机，不会发出去）", 14, "#304c3c", True))
        memory_row = QHBoxLayout()
        memory_row.setSpacing(8)
        self.radarAgeEdit = LineEdit()
        self.radarAgeEdit.setAccessibleName("对方年龄")
        self.radarAgeEdit.setPlaceholderText("年龄，例如 24")
        memory_row.addWidget(self.radarAgeEdit, 1)
        self.radarBirthdayEdit = LineEdit()
        self.radarBirthdayEdit.setAccessibleName("对方生日")
        self.radarBirthdayEdit.setPlaceholderText("生日，例如 3月14日")
        memory_row.addWidget(self.radarBirthdayEdit, 1)
        box.addLayout(memory_row)
        notes_row = QHBoxLayout()
        notes_row.setSpacing(8)
        self.radarNotesEdit = LineEdit()
        self.radarNotesEdit.setAccessibleName("对方其他关键信息")
        self.radarNotesEdit.setPlaceholderText("其他关键信息，例如职业、城市、忌口、正在忙的事")
        notes_row.addWidget(self.radarNotesEdit, 1)
        self.radarMemorySaveButton = PushButton("保存关键信息")
        self.radarMemorySaveButton.setAccessibleName("保存对方关键信息")
        self.radarMemorySaveButton.clicked.connect(self._save_radar_memory)
        notes_row.addWidget(self.radarMemorySaveButton)
        box.addLayout(notes_row)
        self.radarMemoryStatus = _label("", 12, _MUTED)
        self.radarMemoryStatus.setWordWrap(True)
        box.addWidget(self.radarMemoryStatus)
        box.addWidget(self._hint("只保存你确认过的信息；不知道的项可以留空，聊天时助手会提示向你追问。"))
        self.radarHeadline = _label("选择会话后读取", 16, "#304c3c", True)
        self.radarHeadline.setWordWrap(True)
        box.addWidget(self.radarHeadline)
        self.radarStatus = _label("", 12, _MUTED)
        self.radarStatus.setWordWrap(True)
        box.addWidget(self.radarStatus)
        self.radarReport = PlainTextEdit()
        self.radarReport.setReadOnly(True)
        self.radarReport.setFixedHeight(360)
        self.radarReport.setAccessibleName("关系雷达报告")
        self.radarReport.setPlaceholderText("互动信号、回复速度和朋友圈摘要会显示在这里。")
        box.addWidget(self.radarReport)
        self.radarDeleteButton = PushButton(FIF.DELETE, "删除本机会话记录")
        self.radarDeleteButton.setAccessibleName("删除当前会话的本机助手记录")
        self.radarDeleteButton.setToolTip("只删除助手本机 SQLite 的聊天快照和历史归档，不会删除微信或 WeFlow 原始数据")
        self.radarDeleteButton.clicked.connect(self._delete_local_chat)
        box.addWidget(self.radarDeleteButton)
        body.addWidget(card)
        body.addWidget(self._hint(
            "这只是最近可见样本的启发式互动信号，不是好感定论、心理测评或对方承诺；"
            "朋友圈只读本机 WeFlow 已缓存的内容（看不到仅浏览或隐私内容），读不到也不影响实时回复。"
        ))
        body.addStretch(1)

    def _radar_chat(self):
        return self.radarChatBox.currentText().strip()

    def _set_radar_memory_status(self, text, error=False, saved=False):
        color = "#b42318" if error else (_GREEN if saved else _MUTED)
        qss = f"BodyLabel {{ color: {color}; background: transparent; }}"
        setCustomStyleSheet(self.radarMemoryStatus, qss, qss)
        self.radarMemoryStatus.setText(text)

    def _load_radar_memory(self, chat):
        chat = (chat or "").strip()
        enabled = bool(chat)
        for widget in (self.radarAgeEdit, self.radarBirthdayEdit, self.radarNotesEdit):
            widget.setEnabled(enabled)
            widget.clear()
        self.radarMemorySaveButton.setEnabled(enabled)
        self.radarDeleteButton.setEnabled(enabled)
        if not chat:
            self._set_radar_memory_status("")
            return
        info = settings.key_info_for(chat, self.app_key_of())
        self.radarAgeEdit.setText(info["age"])
        self.radarBirthdayEdit.setText(info["birthday"])
        self.radarNotesEdit.setText(info["notes"])
        gaps = settings.key_info_gaps(chat, self.app_key_of())
        missing = ("、".join(gaps) if gaps else "年龄、生日、其他关键信息") if chat else ""
        self._set_radar_memory_status(f"还不知道：{missing}。分析时会把已保存的信息作为背景。" if info["age"] or info["birthday"] or info["notes"] else "还没有保存关键信息；分析时助手会提示向你追问。")

    def _save_radar_memory(self):
        chat = self._radar_chat()
        if not chat:
            self._set_radar_memory_status("请先选择一个会话。", error=True)
            return
        try:
            settings.set_key_info(chat, self.radarAgeEdit.text().strip(),
                                  self.radarBirthdayEdit.text().strip(),
                                  self.radarNotesEdit.text().strip(), self.app_key_of())
        except Exception:
            log_event("radar.key_info_save_failed", level="error", exc_info=True, chat=chat)
            self._set_radar_memory_status("关键信息保存失败，请检查配置文件是否可写。", error=True)
            return
        self._load_radar_memory(chat)
        self.radarMemoryStatus.setText("已保存；下一轮分析开始生效。")
        self._refresh_memory_reminder()

    def _delete_local_chat(self):
        chat = self._radar_chat()
        if not chat or self.on_delete_local is None:
            return
        if QMessageBox.question(
                self.win, "删除本机会话记录",
                f"只删除助手本机 SQLite 里「{chat}」的聊天快照和历史归档，不会删除微信或 WeFlow 中的原始消息。\n\n确定删除吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if self.on_delete_local(chat, self.app_key_of()):
            self._radar_cache.pop(chat, None)
            self._load_radar_memory(chat)
            self.radarMemoryStatus.setText("已删除该会话的本机助手记录。")
        else:
            self._set_radar_memory_status("删除失败或当前不是微信会话。", error=True)

    def open_radar(self):
        current = self.pages.currentWidget()
        if current is not self.radarPage:
            self._radar_back_page = current
        current_chat = self._shown
        names = list(self._known_whitelist_names())
        if (current_chat and current_chat not in names
                and not settings.is_ignored_chat(current_chat, self.app_key_of())):
            names.insert(0, current_chat)
        active = self._radar_chat()
        self.radarChatBox.blockSignals(True)
        self.radarChatBox.clear()
        self.radarChatBox.addItems(names)
        choice = (active if active in names else current_chat if current_chat in names
                  else names[0] if names else "")
        if choice:
            self.radarChatBox.setCurrentIndex(names.index(choice))
        self.radarChatBox.blockSignals(False)
        self.pages.setCurrentWidget(self.radarPage)
        if choice:
            self._radar_chat_changed()
        else:
            self._load_radar_memory("")
            self.radarHeadline.setText("还没有可读取的会话")
            self.radarStatus.setText("先在 WeFlow 中同步会话、或在分析白名单中手动添加会话名。")
            self.radarReport.clear()

    def _back_from_radar(self):
        target = self._radar_back_page if self._radar_back_page is not None else self.home
        self.pages.setCurrentWidget(target)
        self.settingsButton.setEnabled(target is not self.settingsPage)

    def _radar_chat_changed(self, *_):
        chat = self._radar_chat()
        self._load_radar_memory(chat)
        if not chat:
            self.radarHeadline.setText("还没有可读取的会话")
            self.radarStatus.setText("先在 WeFlow 中同步会话、或在分析白名单中手动添加会话名。")
            self.radarReport.clear()
            return
        hit = self._radar_cache.get(chat)
        if hit is not None and time.time() - hit[0] < 90:
            self._show_radar(hit[1])
            return
        self._refresh_radar()

    def _refresh_radar(self, force=False):
        chat = self._radar_chat()
        if not chat or self._radar_busy:
            return
        if not force:
            hit = self._radar_cache.get(chat)
            if hit is not None and time.time() - hit[0] < 90:
                self._show_radar(hit[1])
                return
        self._radar_busy = True
        self.radarRefreshButton.setEnabled(False)
        self.radarReport.clear()
        self.radarHeadline.setText("正在读取 WeFlow 里的聊天记录和朋友圈…")
        self.radarStatus.setText("首次读取约需几秒；读取的是本机缓存，不会向对方发任何消息。")
        threading.Thread(target=self._radar_worker, args=(chat,), daemon=True).start()

    def _radar_worker(self, chat):
        try:
            data = wechat_data.relationship_data(chat, limit=120, moments_limit=5,
                                                 timeout=20.0, force=True)
            metrics = data.get("metrics") or {}
            report = relationship.format_report(metrics, chat, data.get("moments"),
                                                data.get("moments_error") or "")
            if data.get("is_group"):
                headline = "群聊 · 不计算一对一互动信号"
                status = "群聊不评一对一互动分；以上是可用消息与朋友圈读取结果。"
            elif metrics.get("score") is None:
                headline = "样本不足 · 暂不评分"
                status = f"读到 {metrics.get('message_count', 0)} 条消息，还不足以形成互动信号。"
            else:
                headline = f"互动信号 {metrics['score']}/100 · 置信度 {metrics['confidence']}"
                status = "启发式统计，不是心理测评或对方的确定心意；点「刷新」读取最新缓存。"
            self._radarFetched.done.emit(chat, {"headline": headline, "status": status,
                                                "report": report}, "")
        except Exception as error:
            log_event("radar.fetch_failed", level="warning", exc_info=True, chat=chat)
            self._radarFetched.done.emit(chat, None, str(error) or type(error).__name__)

    def _radar_loaded(self, chat, payload, error):
        self._radar_busy = False
        self.radarRefreshButton.setEnabled(True)
        if chat != self._radar_chat():
            self._radar_chat_changed()
            return
        if error:
            self.radarHeadline.setText("暂时读不到")
            self.radarStatus.setText("读取失败：" + error)
            self.radarReport.setPlainText(
                "无法从 WeFlow 读取这个会话。\n\n请确认 WeFlow CLI 已完成初始化和密钥扫描、微信已登录，"
                "并且能查询该会话。实时聊天采集与回复不受影响。"
            )
            return
        self._radar_cache[chat] = (time.time(), payload)
        self._show_radar(payload)

    def _show_radar(self, payload):
        self.radarHeadline.setText(payload["headline"])
        self.radarStatus.setText(payload["status"])
        self.radarReport.setPlainText(payload["report"])
        self.radarReport.verticalScrollBar().setValue(0)

    def _distill_style(self):
        if self._style_busy:
            return
        titles = list(settings.whitelist_chats("wechat"))
        if not titles:
            self._style_feedback("请先到「分析白名单」勾选至少一个微信会话，再回来提炼；"
                                 "只会读取白名单会话里你本人发出的文字。", error=True)
            return
        titles = titles[:3]
        self._style_busy = True
        self.distillStyleButton.setEnabled(False)
        self.styleDistillStatus.setText("正在读取白名单会话里你本人发的文字并提炼口吻，可能需要几十秒…")
        self.styleDistillStatus.show()
        provider = settings.draft_provider()
        model = settings.draft_model() or None
        base_url = settings.draft_base_url() or None
        key = settings.llm_key()
        manual = self.styleEdit.toPlainText().strip()
        threading.Thread(target=self._style_worker,
                         args=(titles, provider, model, base_url, key, manual), daemon=True).start()

    def _style_worker(self, titles, provider, model, base_url, key, manual):
        try:
            samples = wechat_data.style_samples(titles, limit_per_chat=60, max_chars=9000, timeout=20.0)
            count = len(samples)
            if count < 5:
                self._styleFetched.done.emit(
                    "", "你自己的历史发言太少（至少 5 条），先多聊几句再试。", count)
                return
            style = style_distill.distill_style(
                samples, provider=provider, model=model, base_url=base_url,
                api_key=key, timeout=90, manual_style=manual)
            self._styleFetched.done.emit(style, "", count)
        except Exception as error:
            log_event("style.distill_failed", level="warning", exc_info=True)
            self._styleFetched.done.emit("", str(error) or type(error).__name__, 0)

    def _style_distilled(self, style, error, count):
        self._style_busy = False
        self.distillStyleButton.setEnabled(True)
        if error:
            self._style_feedback("提炼失败：" + error, error=True)
            return
        self.styleEdit.setPlainText(style)
        try:
            settings.save(style_text=style)
        except Exception:
            log_event("style.save_failed", level="error", exc_info=True)
            self._style_feedback(
                f"已根据 {count} 条你的发言提炼出口吻，但自动保存失败，请点击「保存设置」重试。",
                error=True)
            return
        self._style_feedback(
            f"已根据 {count} 条你的本人发言提炼口吻并保存；下一轮回复生效，可继续修改。")

    def _style_feedback(self, text, error=False):
        color = "#b44832" if error else _GREEN
        qss = f"BodyLabel {{ color: {color}; background: transparent; }}"
        setCustomStyleSheet(self.styleDistillStatus, qss, qss)
        self.styleDistillStatus.setText(text)
        self.styleDistillStatus.show()

    def _add_whitelist_checkbox(self, name, checked=False):
        existing = self.whitelistChecks.get(name)
        if existing is not None:
            if checked:
                existing.setChecked(True)
            return existing
        checkbox = CheckBox(name)
        checkbox.setChecked(bool(checked))
        checkbox.setToolTip(name)
        checkbox.setAccessibleName(f"分析白名单：{name}")
        checkbox.toggled.connect(self._refresh_whitelist_count)
        self.whitelistChecks[name] = checkbox
        self.whitelistRowsLayout.addWidget(checkbox)
        self.whitelistEmpty.hide()
        return checkbox

    def _refresh_whitelist_rows(self):
        while self.whitelistRowsLayout.count():
            item = self.whitelistRowsLayout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.whitelistChecks = {}
        app_key = self.app_key_of()
        for name in self._known_whitelist_names():
            self._add_whitelist_checkbox(name, settings.auto_reply_enabled(name, app_key))
        self.whitelistEmpty.setVisible(not self.whitelistChecks)
        self._refresh_whitelist_count()

    def _refresh_whitelist_count(self, *_):
        total = len(self.whitelistChecks)
        selected = sum(1 for checkbox in self.whitelistChecks.values() if checkbox.isChecked())
        self.whitelistCount.setText(f"共 {total} 个会话，已勾选 {selected} 个")

    def _whitelist_feedback(self, text, error=False):
        color = "#b42318" if error else _GREEN
        qss = f"BodyLabel {{ color: {color}; background: transparent; }}"
        setCustomStyleSheet(self.whitelistFeedback, qss, qss)
        self.whitelistFeedback.setText(text)
        self.whitelistFeedback.show()

    def _add_whitelist_names(self):
        app_key = self.app_key_of()
        text = self.whitelistAddEdit.text().replace("，", ",").replace("；", ",").replace(";", ",")
        names = []
        for part in text.splitlines():
            for piece in part.split(","):
                name = settings.normalize_chat_title(piece)
                if name and name not in names:
                    names.append(name)
        if not names:
            self._whitelist_feedback("请输入要加入白名单的会话名。", error=True)
            return
        rejected = [name for name in names if settings.is_ignored_chat(name, app_key)]
        accepted = [name for name in names if name not in rejected]
        for name in accepted:
            self._add_whitelist_checkbox(name, True)
        self.whitelistAddEdit.clear()
        self._refresh_whitelist_count()
        if rejected:
            self._whitelist_feedback("已在忽略名单中，未加入：" + "、".join(rejected), error=True)
        elif accepted:
            self._whitelist_feedback("已添加，点击「保存白名单」后生效。")

    def _save_whitelist(self):
        names = [name for name, checkbox in self.whitelistChecks.items() if checkbox.isChecked()]
        try:
            settings.set_whitelist(names, self.app_key_of())
        except Exception:
            log_event("settings.whitelist_save_failed", level="error", exc_info=True)
            self._whitelist_feedback("白名单保存失败，请检查配置文件是否可写。", error=True)
            return
        if self.on_processing_change:
            self.on_processing_change()
        self._refresh_whitelist_count()
        self._whitelist_feedback("白名单已保存：" + ("、".join(names) if names else "空（不会读取或分析任何会话）"))

    def open_whitelist(self):
        current = self.pages.currentWidget()
        if current is not self.whitelistPage:
            self._whitelist_back_page = current
        self._refresh_whitelist_rows()
        self.whitelistAddEdit.clear()
        self.whitelistFeedback.hide()
        self.pages.setCurrentWidget(self.whitelistPage)

    def _back_from_whitelist(self):
        target = self._whitelist_back_page if self._whitelist_back_page is not None else self.home
        self.pages.setCurrentWidget(target)
        self.settingsButton.setEnabled(target is not self.settingsPage)

    def _hint(self, text):
        """设置页字段下面的灰字说明：记下来，紧凑模式一起隐藏。"""
        label = _label(text, 12, _MUTED)
        self._hintLabels.append(label)
        return label

    def _model_group(self, box, title, kind, table):
        """一组「来源 / 密钥 / 模型」控件，判断和起草各一份。table 是 core/providers.py 里那张表。"""
        key_titles = {"jev": "Jev 判断", "judge": "通用判断", "draft": "起草", "vision": "视觉识别"}
        stored_keys = {"jev": settings.jev_key, "judge": settings.judge_key,
                       "draft": settings.llm_key, "vision": settings.vision_key}
        group = SimpleNamespace(kind=kind, table=table, ids=list(table),
                                keyTitle=key_titles[kind], stored_key=stored_keys[kind],
                                widgets=[], keyProvider=None, baseProvider=None, baseUrls={})
        if kind == "jev":
            group.stored_key = lambda: (settings.laya_key() if self._provider_of(group) == "laya"
                                        else settings.jev_key())
            group.baseUrls = {provider: settings.jev_base_url(provider) or table[provider].base
                              for provider in providers.JEV_CUSTOM}
        heading = QHBoxLayout()
        heading.addWidget(_label(title, 14, "#304c3c", True), 1)
        group.keyState = _label("", 12, _GREEN)
        group.keyState.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        heading.addWidget(group.keyState)
        box.addLayout(heading)
        source_label = _label("来源", 13)
        box.addWidget(source_label)
        group.providerBox = ComboBox()
        group.providerBox.setMinimumWidth(0)  # 选项文字长短不一，别让它撑开设置页
        group.providerBox.addItems([table[i].name for i in group.ids])
        group.providerBox.setAccessibleName(f"{title} 来源")
        source_label.setBuddy(group.providerBox)
        box.addWidget(group.providerBox)
        group.baseLabel = _label("Base URL（留空使用 OpenAI 官方）" if kind == "jev" else "Base URL", 13)
        box.addWidget(group.baseLabel)
        group.baseEdit = LineEdit()
        group.baseEdit.setPlaceholderText("https://你的服务/v1")
        group.baseEdit.setAccessibleName(f"{title}自定义来源 Base URL")
        group.baseLabel.setBuddy(group.baseEdit)
        box.addWidget(group.baseEdit)
        if kind == "jev":
            group.timeoutLabel = _label("Laya 推理超时（60–120 秒）", 13)
            box.addWidget(group.timeoutLabel)
            group.timeoutBox = SpinBox()
            group.timeoutBox.setRange(providers.LAYA_TIMEOUT_MIN, providers.LAYA_TIMEOUT_MAX)
            group.timeoutBox.setSuffix(" 秒")
            group.timeoutBox.setValue(settings.laya_timeout())
            group.timeoutBox.setAccessibleName("Laya 本地推理超时秒数")
            group.timeoutLabel.setBuddy(group.timeoutBox)
            box.addWidget(group.timeoutBox)
        key_label = _label("密钥", 13)
        group.keyLabel = key_label
        box.addWidget(key_label)
        group.keyEdit = PasswordLineEdit()
        group.keyEdit.setAccessibleName(f"{title} API 密钥")
        key_label.setBuddy(group.keyEdit)
        group.keyEdit.returnPressed.connect(self._save)
        box.addWidget(group.keyEdit)
        box.addWidget(self._hint(
            "本地 Laya 需独立启动 HTTP 服务；未启用鉴权可不填 key，模型预设不代表连接成功。"
            "密钥只存系统环境变量，本地与官方密钥独立。" if kind == "jev"
            else "上面选哪家就填哪家的 key；换来源重填一次，只存对应密钥。"))
        model_label = _label("模型", 13)
        box.addWidget(model_label)
        row = QHBoxLayout()
        row.setSpacing(8)
        group.modelBox = EditableComboBox()  # 能选也能手打，接口新出的模型不用等我改代码
        group.modelBox.setMinimumWidth(0)
        group.modelBox.setAccessibleName(f"{title} 模型")
        model_label.setBuddy(group.modelBox)
        row.addWidget(group.modelBox, 1)
        group.fetchButton = PushButton("获取模型")
        group.fetchButton.setAccessibleName(f"获取{title}的可用模型列表")
        group.fetchButton.clicked.connect(lambda: self._fetch_models(group))
        row.addWidget(group.fetchButton)
        box.addLayout(row)
        group.status = _label("", 12, _MUTED)
        box.addWidget(group.status)
        group.providerBox.currentIndexChanged.connect(lambda _: self._provider_changed(group))
        group.widgets = [group.providerBox, group.keyEdit, group.modelBox, group.fetchButton]
        if kind == "jev":
            group.widgets.append(group.timeoutBox)
        if group.baseEdit:
            group.widgets.append(group.baseEdit)
        return group

    @staticmethod
    def _provider_of(group):
        return group.ids[max(0, group.providerBox.currentIndex())]

    def _provider_changed(self, group):
        """换来源：模型框回到这家该有的值（存的就是这家才用存的，否则用它的默认），状态清掉。"""
        provider = self._provider_of(group)
        saved = {"jev": settings.jev_provider, "judge": settings.judge_provider,
                 "draft": settings.draft_provider, "vision": settings.vision_provider}[group.kind]()
        stored = {"jev": settings.jev_model, "judge": settings.judge_model,
                  "draft": settings.draft_model, "vision": settings.vision_model}[group.kind]()
        group.modelBox.clear()
        if group.kind == "jev" and provider == "laya":
            stored = settings.jev_model(provider)
        group.modelBox.setText(stored if provider == saved or provider == "laya" else group.table[provider].default)
        if group.kind == "jev":
            # 切换到本地服务时清掉未保存的官方密钥，地址分别保留在各自来源下。
            if (provider == "laya") != (group.keyProvider == "laya"):
                group.keyEdit.clear()
            group.keyProvider = provider
            if provider in providers.JEV_CUSTOM:
                if group.baseProvider in providers.JEV_CUSTOM:
                    group.baseUrls[group.baseProvider] = group.baseEdit.text()
                group.baseProvider = provider
                group.baseEdit.setText(group.baseUrls[provider])
        group.status.setText("")
        self._sync_model_fields()

    def _sync_model_fields(self, *_):
        """同步三组模型的密钥状态、可用性和自定义地址显隐。"""
        mode = _JUDGE_MODES[max(0, self.judgeModeBox.currentIndex())][1]
        reuse = self.judgeReuseSwitch.isChecked()
        visual = _MEDIA_MODES[max(0, self.mediaModeBox.currentIndex())][1] != "ocr"
        self.visionUploadSwitch.setEnabled(visual)
        active = {"jev": mode != "llm_only", "judge": mode != "jev_only" and not reuse,
                  "draft": True, "vision": visual and self.visionUploadSwitch.isChecked()}
        self.visionTestButton.setEnabled(active["vision"])
        self.jevTestButton.setEnabled(active["jev"] and not self._jev_testing)
        for group in (self.jev, self.judge, self.draft, self.vision):
            provider = self._provider_of(group)
            name = group.table[provider].name
            configured = bool(group.stored_key())
            local = group.kind == "jev" and provider == "laya"
            group.keyLabel.setText("密钥（可选）" if local else "密钥")
            group.fetchButton.setText("模型预设" if local else "获取模型")
            if group.kind == "judge" and mode != "jev_only" and reuse:
                group.keyState.setText("复用起草配置")
            else:
                group.keyState.setText("已配置" if configured else "可不配置" if local else "未配置")
            group.keyEdit.setPlaceholderText(
                "已配置，留空保留" if configured else "未启用鉴权可留空" if local else f"输入 {name} API 密钥")
            for widget in group.widgets:
                widget.setEnabled(active[group.kind])
            if self._compact:
                name = group.providerBox.fontMetrics().elidedText(name, Qt.ElideRight, 180)
            group.providerBox.setText(name)
            if group.baseLabel:
                custom = active[group.kind] and (provider in providers.CUSTOM
                                                  or group.kind == "jev" and provider in providers.JEV_CUSTOM)
                if group.kind == "jev":
                    group.timeoutLabel.setVisible(active["jev"] and local)
                    group.timeoutBox.setVisible(active["jev"] and local)
                    group.baseLabel.setText("服务地址（不含 /v1/systemone）" if local
                                            else "Base URL（留空使用 OpenAI 官方）")
                    group.baseEdit.setPlaceholderText("http://127.0.0.1:8000" if local else "https://你的服务/v1")
                group.baseLabel.setVisible(custom)
                group.baseEdit.setVisible(custom)

    def _fetch_models(self, group):
        """「获取模型」：拿填的 key（没填就拿存的）去问接口，网络调用丢后台线程。"""
        provider = self._provider_of(group)
        custom = provider in providers.CUSTOM
        base = group.baseEdit.text().strip() if custom or provider in providers.JEV_CUSTOM else None
        key = group.keyEdit.text().strip() or group.stored_key()
        if group.kind == "jev" and provider == "laya":
            self._models_fetched(group, jev_client.list_models(provider, key, base_url=base), "")
            return
        if not key:
            group.status.setText("先填密钥")
            return
        if custom and not base:
            group.status.setText("先填 Base URL")
            return
        group.status.setText("获取中…")
        group.fetchButton.setEnabled(False)
        threading.Thread(target=lambda: self._list_models(group, provider, key, base),
                         daemon=True).start()

    def _list_models(self, group, provider, key, base):
        """后台线程：判断走 jev_client，起草按协议走 llm；失败把原因一起送回主线程。"""
        register_secret(key)
        log_event("settings.models_requested", group=group.kind, provider=provider)
        try:
            if group.kind == "jev":
                models = jev_client.list_models(provider, key, base_url=base)
            else:
                spec = group.table[provider]
                models = llm.list_models(spec.protocol, base or spec.base, key, headers=spec.headers)
                if spec.keep:  # 目录里混了别的协议时，只留这条路打得通的
                    models = [m for m in models if spec.keep(m)]
            reason = "" if models else "这个来源没返回任何模型"
        except Exception as exc:  # 线程里漏异常会静默吞掉，按钮就永远停在禁用态
            log_event("settings.models_failed", level="error", exc_info=True, group=group.kind, provider=provider)
            models, reason = [], jev_client.redact_secrets(str(exc).replace(key, "[REDACTED]"))[:120]
        log_event("settings.models_completed", group=group.kind, provider=provider,
                  model_count=len(models), reason=reason)
        self._fetched.done.emit(group, models, reason)

    def _jev_test_config(self):
        provider = self._provider_of(self.jev)
        config = {"provider": provider, "model": self.jev.modelBox.text().strip(),
                  "base_url": self.jev.baseEdit.text().strip() if provider in providers.JEV_CUSTOM else "",
                  "api_key": self.jev.keyEdit.text().strip() or self.jev.stored_key()}
        if provider == "laya":
            config["timeout"] = self.jev.timeoutBox.value()
        return config

    def _test_jev(self):
        if self._jev_testing or not self.jevTestButton.isEnabled():
            return
        config = self._jev_test_config()
        if config["provider"] == "laya" and not config["base_url"]:
            self.jev.status.setText("先填 Laya 服务地址")
            self.jev.baseEdit.setFocus()
            return
        if config["provider"] != "laya" and not config["api_key"]:
            self.jev.status.setText("先填密钥")
            self.jev.keyEdit.setFocus()
            return
        if not config["model"]:
            self.jev.status.setText("先获取并选择一个模型，或手动填写模型")
            self.jev.modelBox.setFocus()
            return
        self._jev_testing = True
        self._sync_model_fields()
        self.jev.status.setText("正在使用内置测试文本验证…")
        threading.Thread(target=self._test_jev_bg, args=(config,), daemon=True).start()

    def _test_jev_bg(self, config):
        register_secret(config["api_key"])
        log_event("settings.jev_test_requested", provider=config["provider"], model=config["model"])
        # 使用固定文本覆盖概率、分类和评分，不进入真实聊天的起草或发送链路。
        state = build_state([("her", "你好，今天一起吃午饭吗？")], "friends")
        questions = {name: JUDGE_QUESTIONS[name] for name in ("literal_question", "true_intent", "danger_level")}
        try:
            result = jev_client.ask(state, questions, provider=config["provider"], model=config["model"],
                                    base_url=config["base_url"] or None, api_key=config["api_key"],
                                    timeout=config.get("timeout", 20), max_retries=1)
            answers = validate_answers(result.get("answers"), questions,
                                       allow_fractional_score=config["provider"] in providers.JEV_FRACTIONAL_SCORE)
            message = (f"判断接口已通过验证：字面概率 {answers['literal_question']['noul']:.0%}，"
                       f"意图 {_choice(answers, 'true_intent')}，紧张度 {answers['danger_level']['score']:g}/9")
            log_event("settings.jev_test_completed", provider=config["provider"], model=config["model"])
        except Exception as exc:
            log_event("settings.jev_test_failed", level="error", exc_info=True,
                      provider=config["provider"], model=config["model"])
            message = "判断接口验证失败：" + redact_text(str(exc))[:160]
        self._fetched.jevTested.emit(config, message)

    def _jev_tested(self, config, message):
        self._jev_testing = False
        self._sync_model_fields()
        # 测试期间配置可能变更，旧请求的成功结果不能用来证明新配置可用。
        self.jev.status.setText(message if config == self._jev_test_config() else "配置已变更，请重新测试当前配置。")

    def _test_vision(self):
        if not self.visionUploadSwitch.isChecked():
            return
        provider = self._provider_of(self.vision)
        config = {"provider": provider, "model": self.vision.modelBox.text().strip(),
                  "base_url": self.vision.baseEdit.text().strip() if provider in providers.CUSTOM else "",
                  "api_key": self.vision.keyEdit.text().strip() or self.vision.stored_key(), "mode": "vision"}
        self.visionTestButton.setEnabled(False)
        self.vision.status.setText("正在使用合成图片验证…")
        threading.Thread(target=self._test_vision_bg, args=(config,), daemon=True).start()

    def _test_vision_bg(self, config):
        from io import BytesIO
        from PIL import Image, ImageDraw

        image = Image.new("RGB", (180, 100), "white")
        ImageDraw.Draw(image).rectangle((40, 20, 140, 80), fill="red")
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        try:
            result = vision.recognize(buffer.getvalue(), "image", "", config)
            message = "图像输入已通过验证：" + result["summary"] if result["status"] == "ready" else "模型未能识别测试图"
        except Exception as exc:
            log_event("settings.vision_test_failed", level="error", exc_info=True)
            message = "图像输入验证失败：" + redact_text(str(exc))[:160]
        self._fetched.tested.emit(message)

    def _vision_tested(self, message):
        self._sync_model_fields()
        self.vision.status.setText(message)

    def _models_fetched(self, group, models, reason):
        """回到主线程：填进下拉框，原来选中的还在列表里就留着。"""
        group.fetchButton.setEnabled(True)
        if not models:
            group.status.setText(reason or "获取失败，检查密钥、网络或 Base URL")
            return
        current = group.modelBox.text().strip()
        group.modelBox.clear()
        group.modelBox.addItems(models)
        if current in models:
            group.modelBox.setCurrentIndex(models.index(current))
        else:
            group.modelBox.setText(current)  # 手打的没在列表里也不清掉
        local = group.kind == "jev" and self._provider_of(group) == "laya"
        group.status.setText("内置模型预设；请点击测试判断接口验证服务" if local else f"共 {len(models)} 个")

    def _set_group(self, group, provider, model):
        """把存下来的来源和模型放回一组控件里；填充不算用户操作，别触发换来源的重置。"""
        group.providerBox.blockSignals(True)
        group.providerBox.setCurrentIndex(group.ids.index(provider))
        group.providerBox.blockSignals(False)
        group.keyEdit.clear()
        group.keyProvider = provider
        group.modelBox.clear()
        group.modelBox.setText(model)
        group.status.setText("")

    def _load_settings(self):
        self.styleEdit.setPlainText(settings.style())
        self.emojiSwitch.setChecked(settings.emoji_enabled())
        self.contextBox.setValue(settings.context())
        self.targetSwitch.setChecked(settings.reply_target())
        mode = settings.judge_mode()
        self.judgeModeBox.setCurrentIndex(next(i for i, (_, value) in enumerate(_JUDGE_MODES)
                                                   if value == mode))
        self.judgeReuseSwitch.setChecked(settings.judge_reuse_draft())
        self._set_group(self.jev, settings.jev_provider(), settings.jev_model())
        self.jev.baseUrls = {provider: settings.jev_base_url(provider) or self.jev.table[provider].base
                             for provider in providers.JEV_CUSTOM}
        self.jev.baseProvider = settings.jev_provider() if settings.jev_provider() in providers.JEV_CUSTOM else None
        self.jev.baseEdit.setText(settings.jev_base_url())
        self.jev.timeoutBox.setValue(settings.laya_timeout())
        self._set_group(self.judge, settings.judge_provider(), settings.judge_model())
        self._set_group(self.draft, settings.draft_provider(), settings.draft_model())
        self.judge.baseEdit.setText(settings.judge_base_url())
        self.draft.baseEdit.setText(settings.draft_base_url())
        self._set_group(self.vision, settings.vision_provider(), settings.vision_model())
        self.vision.baseEdit.setText(settings.vision_base_url())
        self.mediaModeBox.setCurrentIndex(next(i for i, (_, value) in enumerate(_MEDIA_MODES)
                                              if value == settings.media_mode()))
        self.visionUploadSwitch.setChecked(settings.vision_upload())
        self.thinkingSwitch.setChecked(settings.thinking())
        self.ignoredChatsEdit.setPlainText("\n".join(settings.ignored_chats("wechat")))
        self.updateSwitch.setChecked(settings.check_update())
        self.sherlockSwitch.setChecked(settings.sherlock_auto())
        self.weatherSwitch.setChecked(settings.weather_enabled())
        self.weatherCityEdit.setText(settings.weather_city())
        self.set_debug_switch(settings.debug_view())  # 屏蔽信号地拨，别在加载时开关一遍窗口
        self._load_logging_settings()
        self._sync_model_fields()  # 上面屏蔽了信号，这里补一次
        self.settingsFeedback.hide()

    def _load_logging_settings(self):
        logging_switch_blocked = self.loggingSwitch.blockSignals(True)
        logging_level_blocked = self.loggingLevelBox.blockSignals(True)
        self.loggingSwitch.setChecked(settings.logging_enabled())
        self.loggingLevelBox.setCurrentIndex(next(
            i for i, (_, value) in enumerate(_LOG_LEVEL_LABELS) if value == settings.logging_level()))
        self.loggingLevelBox.setEnabled(settings.logging_enabled())
        self.loggingSwitch.blockSignals(logging_switch_blocked)
        self.loggingLevelBox.blockSignals(logging_level_blocked)

    def _save(self):
        previous_media = (settings.media_mode(), settings.vision_upload(), settings.vision_provider(),
                          settings.vision_model(), settings.vision_base_url())
        vision_key_changed = bool(self.vision.keyEdit.text().strip())
        mode = _JUDGE_MODES[max(0, self.judgeModeBox.currentIndex())][1]
        reuse = self.judgeReuseSwitch.isChecked()
        jev_provider = self._provider_of(self.jev)
        judge_provider = self._provider_of(self.judge)
        draft_provider = self._provider_of(self.draft)
        active = [(self.draft, draft_provider)]
        if mode != "llm_only":
            active.append((self.jev, jev_provider))
        if mode != "jev_only" and not reuse:
            active.append((self.judge, judge_provider))
        media_mode = _MEDIA_MODES[max(0, self.mediaModeBox.currentIndex())][1]
        if media_mode != "ocr" and self.visionUploadSwitch.isChecked():
            active.append((self.vision, self._provider_of(self.vision)))
        for group, provider in active:
            name = group.table[provider].name
            if group.baseEdit and provider in providers.CUSTOM and not group.baseEdit.text().strip():
                self._settings_feedback(f"{group.keyTitle}的自定义来源要填 Base URL。", error=True)
                group.baseEdit.setFocus()
                return
            local = group.kind == "jev" and provider == "laya"
            if local and not group.baseEdit.text().strip():
                self._settings_feedback("请先填写 Laya 服务地址。", error=True)
                group.baseEdit.setFocus()
                return
            if not local and not group.keyEdit.text().strip() and not group.stored_key():
                self._settings_feedback(f"请先填写 {group.keyTitle} 的 API 密钥。", error=True)
                group.keyEdit.setFocus()
                return
            if not group.modelBox.text().strip():
                self._settings_feedback(f"{name} 请先获取并选择一个模型。", error=True)
                group.modelBox.setFocus()
                return
        try:
            settings.save(None, self.contextBox.value(),
                          jev_provider_text=jev_provider,
                          jev_key_text=self.jev.keyEdit.text().strip() or None,
                          jev_model_text=self.jev.modelBox.text().strip(),
                          jev_base_url_text=self.jev.baseEdit.text().strip(),
                          laya_timeout_seconds=self.jev.timeoutBox.value(),
                          judge_mode_text=mode,
                          judge_reuse_draft_on=reuse,
                          judge_provider_text=judge_provider,
                          judge_key_text=self.judge.keyEdit.text().strip() or None,
                          judge_model_text=self.judge.modelBox.text().strip(),
                          judge_base_url_text=self.judge.baseEdit.text().strip(),
                          draft_provider_text=draft_provider,
                          llm_key_text=self.draft.keyEdit.text().strip() or None,
                          draft_model_text=self.draft.modelBox.text().strip(),
                          draft_base_url_text=self.draft.baseEdit.text().strip(),
                          media_mode_text=media_mode,
                          vision_upload_on=self.visionUploadSwitch.isChecked(),
                          vision_provider_text=self._provider_of(self.vision),
                          vision_key_text=self.vision.keyEdit.text().strip() or None,
                          vision_model_text=self.vision.modelBox.text().strip(),
                          vision_base_url_text=self.vision.baseEdit.text().strip(),
                          reply_target_on=self.targetSwitch.isChecked(),
                          style_text=self.styleEdit.toPlainText().strip(),
                          emoji_on=self.emojiSwitch.isChecked(),
                          thinking_on=self.thinkingSwitch.isChecked(),
                          check_update_on=self.updateSwitch.isChecked(),
                          sherlock_auto_on=self.sherlockSwitch.isChecked(),
                          weather_enabled_on=self.weatherSwitch.isChecked(),
                          weather_city_text=self.weatherCityEdit.text().strip(),
                          auto_switch_on=False,
                          ignored_chats_value=self.ignoredChatsEdit.toPlainText().splitlines())
        except Exception:
            log_event("settings.save_failed", level="error", exc_info=True)
            self._settings_feedback("保存失败，请检查配置文件是否可写后重试。", error=True)
            return
        current_media = (settings.media_mode(), settings.vision_upload(), settings.vision_provider(),
                         settings.vision_model(), settings.vision_base_url())
        if self.on_processing_change and (previous_media != current_media or vision_key_changed):
            self.on_processing_change()
        self._load_settings()
        self._render_targets()  # 开关刚改过，回到首页时这一行该显该藏得重算一次
        ignored = settings.is_ignored_chat(self._shown, self.app_key_of())
        if ignored:
            self.show_cached(None)
            self.set_busy(False)
            self.set_status("当前会话已忽略，不参与自动处理", "idle")
        self._settings_feedback("设置已保存，将用于下一次回复。")
        self.setupButton.hide()
        if not ignored and not self.cands and not self._busy:
            self._empty_text()
            self.set_status("设置已就绪；当前会话有新消息时会自动生成建议。", "idle")

    def _logging_changed(self, *_):
        enabled = self.loggingSwitch.isChecked()
        level = _LOG_LEVEL_LABELS[max(0, self.loggingLevelBox.currentIndex())][1]
        self.loggingLevelBox.setEnabled(enabled)
        try:
            settings.save(logging_enabled_on=enabled, logging_level_text=level)
            if self.on_logging_change:
                self.on_logging_change()
            self.settingsFeedback.hide()
        except Exception:
            log_event("settings.logging_save_failed", level="error", exc_info=True)
            self._settings_feedback("日志设置保存或应用失败，请检查配置文件和 log 目录是否可写。", error=True)
            self._load_logging_settings()

    def _debug_toggled(self, on):
        """调试视图独立于「保存设置」：拨一下就开窗/收窗，顺手落盘，重启还在。"""
        settings.save(debug_view_on=on)
        if self.on_toggle_debug:
            self.on_toggle_debug(on)

    def set_debug_switch(self, on):
        """调试窗被用户直接关掉时把开关拨回去；屏蔽信号，免得又回调一圈。"""
        self.debugSwitch.blockSignals(True)
        self.debugSwitch.setChecked(on)
        self.debugSwitch.blockSignals(False)

    def _settings_feedback(self, text, error=False):
        color = "#b44832" if error else _GREEN
        qss = f"BodyLabel {{ color: {color}; background: transparent; }}"
        setCustomStyleSheet(self.settingsFeedback, qss, qss)
        self.settingsFeedback.setText(text)
        self.settingsFeedback.show()

    def open_settings(self):
        if self.pages.currentWidget() != self.settingsPage:
            self._load_settings()
        self.pages.setCurrentWidget(self.settingsPage)
        self.settingsButton.setEnabled(False)
        self.jev.keyEdit.setFocus()

    def _back_home(self):
        self.jev.keyEdit.clear()
        self.draft.keyEdit.clear()
        self.pages.setCurrentWidget(self.home)
        self.settingsButton.setEnabled(True)

    def _copy(self, index):
        if self._busy or not self._current or index >= len(self.cands):
            return
        self.app.clipboard().setText(self.cands[index])
        self.set_status("回复已复制，可粘贴并修改。", "success")

    def _fill(self, index):
        if self._busy or not self._current or index >= len(self.cands):
            return
        if not self.on_fill:
            self.set_status("当前版本没有启用填入功能，请先复制再手动粘贴。", "warning")
            return
        try:
            result = self.on_fill(self.cands[index], self._shown)
        except Exception:
            log_event("reply.manual_fill_failed", level="error", exc_info=True,
                      chat=self._shown, candidate_index=index)
            self.set_status("未能填入，请确认微信当前打开了这个会话，或复制后再试。", "error")
            return
        ok, message = result if isinstance(result, tuple) and len(result) == 2 else (bool(result), "")
        if ok:
            self.set_status(str(message or "已填入微信当前输入框，请检查后手动发送。"), "success")
        else:
            self.set_status(str(message or "未能填入，请确认微信当前打开了这个会话，或复制后再试。"), "warning")

    def set_context_value(self, value):
        self.contextBox.setValue(int(value))

    def set_update(self, latest, url):
        """main.py 后台线程查到比当前新的版本才会调这个。只显示版本号和 Release 链接，别的什么都没有。"""
        self.updateLabel.setText(f"有新版本 v{latest}")
        self.updateLink.setUrl(url)
        self.updateBar.show()

    def set_busy(self, busy):
        self._busy = busy
        self.progress.setVisible(busy)
        if busy:
            self.invalidate_replies()
            self.progress.start()
            self.set_status("正在根据新消息整理回复…", "busy")
            if not self.cands:
                self.emptyTitle.setText("正在想一句合适的回复")
                self.emptyHint.setText("正在结合上下文生成建议，稍等一下。")
                self.setupButton.hide()
        else:
            self.progress.stop()
            if not self.cands:
                self._empty_text()
        for card in self.cards:
            card.set_available(self._current and not busy)
        self._refresh_reply_action()

    def _empty_text(self):
        """空态卡片的默认文案，配好没配好两套说法。"""
        if settings.is_ignored_chat(self._shown, self.app_key_of()):
            self.emptyTitle.setText("当前会话已忽略")
            self.emptyHint.setText("不读取、不生成建议、不自动切换、不自动发送。\n你仍可以在微信中手动浏览。")
            self.setupButton.hide()
            return
        if not settings.analysis_enabled():
            self.emptyTitle.setText("生成建议已关闭")
            self.emptyHint.setText("仍会从 WeFlow 只读读取白名单会话。\n需要回复建议时，开启上方的生成建议。")
            self.setupButton.hide()
            return
        if self._no_reply_reason:
            self.emptyTitle.setText("本轮无需回复")
            self.emptyHint.setText(self._no_reply_reason + "\n需要时可以再点「回复」重新生成。")
            self.setupButton.hide()
            return
        configured = settings.has_key()
        self.emptyTitle.setText("新消息自动生成建议" if configured else "先设置，再开始")
        self.emptyHint.setText("对方在白名单会话发来新消息时会自动生成建议，\n"
                               "也可点「回复」「发起聊天」或「换个话题」；自动回复可在上方单独开启。"
                               if configured else "配置模型和关系背景，\n让建议更贴近你们的对话。")
        self.setupButton.setVisible(not configured)

    def invalidate_replies(self):
        self._current = False
        self._no_reply_reason = ""
        if self.cands:
            self.updated.setText("上次建议")
        for card in self.cards:
            card.set_available(False)

    def set_status(self, text, kind="idle"):
        text = redact_text(text)
        current = (self._shown, text, kind)
        if current != getattr(self, "_last_logged_status", None):
            log_event("ui.status", level=kind, chat=self._shown, status=kind, reason=text)
            self._last_logged_status = current
        self.status.setToolTip(text)
        colors = {"idle": _MUTED, "busy": _GREEN, "success": _GREEN,
                  "warning": "#93611d", "error": "#b44832"}
        markers = {"idle": "●", "busy": "●", "success": "✓", "warning": "!", "error": "!"}
        qss = f"BodyLabel {{ color: {colors.get(kind, _MUTED)}; background: transparent; }}"
        setCustomStyleSheet(self.status, qss, qss)
        self.status.setText(f"{markers.get(kind, '●')}  {text}")
        if kind == "error" and self._busy:
            self.set_busy(False)
        if kind == "error" and not self.cands:
            self.emptyTitle.setText("暂时没有可用的回复")
            self.emptyHint.setText("请按上方提示处理。收到新的对方消息后会再次尝试。")
            self.setupButton.setVisible(not settings.has_key())

    def _toggle_history(self):
        self.feed.setVisible(self.feed.isHidden())
        self._history_title()

    def _history_title(self):
        action = "展开" if self.feed.isHidden() else "收起"
        count = self.counts.get(self._shown, 0)
        self.historyButton.setText(f"{action}聊天记录" + (f" · {count}" if count else ""))

    def log(self, line):
        """采集状态行：只进正在看的那个会话，不按会话存。"""
        bar = self.feed.verticalScrollBar()
        follow = self.feed.isHidden() or bar.value() >= bar.maximum() - 4
        self.feed.appendPlainText(line)
        if follow:
            bar.setValue(bar.maximum())

    def log_message(self, who, text, name="", timestamp=None, chat=None):
        """按会话存一份；只有正在看的那个会往显示区里写。"""
        chat = chat or self._shown
        speaker = (name or "对方") if who == "her" else "我"
        timestamp = timestamp or datetime.now().strftime("%H:%M")
        self.counts[chat] = self.counts.get(chat, 0) + 1
        lines = self.feeds.setdefault(chat, [])
        lines.append(f"{timestamp}  {speaker}\n{text}\n")
        del lines[:-_LOG_LINES]
        if who == "her":
            self.hers[chat] = text
        self.last_who[chat] = who
        if who == "her":
            self.unanswered[chat] = self.unanswered.get(chat, 0) + 1
        else:
            self.unanswered[chat] = 0
        self._add_chat(chat)
        if chat != self._shown:
            return
        self.log(lines[-1])
        if who == "her":
            self._show_latest(text)
        self._history_title()
        self._refresh_reply_action()

    def _show_latest(self, text):
        self.latest.setText(text if len(text) <= 120 else text[:120] + "…")
        self.latest.setToolTip(text)
        self.context.show()

    def replace_history(self, title, messages):
        self.feeds[title] = []
        self.counts[title] = 0
        self.hers.pop(title, None)
        self.last_who[title] = ""
        self.unanswered[title] = 0
        if title == self._shown:
            self.feed.clear()
        for who, text, name in messages:
            self.log_message(who, text, name, timestamp="已采集", chat=title)
        if title == self._shown:
            if title not in self.hers:
                self.latest.clear()
                self.context.hide()
            self._history_title()
            self._refresh_reply_action()

    def _render_processing(self):
        self.analysisSwitch.blockSignals(True)
        self.analysisSwitch.setChecked(settings.analysis_enabled())
        self.analysisSwitch.blockSignals(False)

    def _processing_toggled(self, _):
        try:
            settings.save(analysis_enabled_on=self.analysisSwitch.isChecked())
        except Exception:
            log_event("settings.processing_save_failed", level="error", exc_info=True)
            self._render_processing()
            self.set_status("处理模式保存失败，请检查配置文件是否可写。", "error")
            return
        if self.on_processing_change:
            self.on_processing_change()
        self._empty_text()
        self._refresh_reply_action()
        text = ("生成建议已关闭：仍只读读取白名单会话，不调用模型"
                if not self.analysisSwitch.isChecked() else "生成建议已开启：收到新消息会自动生成，也可点「回复」或「发起聊天」")
        self.set_status(text, "success")

    def current_chat(self):
        """界面上正在看的会话（不一定是微信当前开着的那个）。"""
        return self._shown

    def set_chats(self, titles):
        """只读数据源给出的会话列表；不操作微信，也不替用户切换聊天窗口。"""
        titles = [str(title) for title in titles if title]
        current = self._shown
        self.chatBox.blockSignals(True)
        self.chatBox.clear()
        self.chatBox.addItems(titles)
        if current in titles:
            self.chatBox.setCurrentIndex(titles.index(current))
        else:
            self.chatBox.setCurrentIndex(-1)
        self.chatBox.blockSignals(False)
        if current not in titles:
            self._switch_to(titles[0] if titles else "")

    def follow_chat(self, title):
        """微信当前对话框变化时，悬浮窗自动跟随到对应白名单会话。

        只更新界面里的查看对象，不对微信做任何操作，也不触发下拉框的用户选择信号。
        """
        title = str(title or "").strip()
        if not title or title == self._shown:
            return
        index = self.chatBox.findText(title)
        if index < 0:
            return
        self.chatBox.blockSignals(True)
        self.chatBox.setCurrentIndex(index)
        self.chatBox.blockSignals(False)
        self._switch_to(title)

    def _add_chat(self, title):
        """新会话自动进下拉框；addItem 添第一条时会自己选中，别让它触发切换。"""
        if not title or self.chatBox.findText(title) >= 0:
            return
        self.chatBox.blockSignals(True)
        self.chatBox.addItem(title)
        self.chatBox.blockSignals(False)

    def _on_chat_selected(self, index):
        """用户自己挑了一个会话：只换看的内容，微信那边不动。"""
        title = self.chatBox.itemText(index)
        if title and title != self._shown:
            self._switch_to(title)

    def _load_chat_relationship(self, chat):
        """主页当前会话的关系：只对当前会话生效，并可跟随默认。"""
        chat = (chat or "").strip()
        self.chatRelationBox.blockSignals(True)
        self.chatRelationEdit.blockSignals(True)
        available = bool(chat)
        self.chatRelationBox.setEnabled(available)
        self.chatRelationEdit.setEnabled(available)
        self.chatRelationSaveButton.setEnabled(available)
        if not available:
            self.chatRelationBox.setCurrentIndex(0)
            self.chatRelationEdit.clear()
            self.chatRelationEdit.hide()
            self.chatRelationNote.setText("先选择一个会话。")
            self.chatRelationBox.blockSignals(False)
            self.chatRelationEdit.blockSignals(False)
            return
        default = settings.relationship()
        override = settings.relationships(self.app_key_of()).get(
            settings.normalize_chat_title(chat), "")
        if not override:
            self.chatRelationBox.setCurrentIndex(0)
            self.chatRelationEdit.clear()
            self.chatRelationEdit.hide()
            self.chatRelationNote.setText(
                f"当前跟随默认关系：{default or '未设置'}；只改这个会话时在右侧选择。")
        else:
            index = next((i + 1 for i, (_, value) in enumerate(_RELATIONSHIPS)
                          if value == override), len(_RELATIONSHIPS))
            self.chatRelationBox.setCurrentIndex(index)
            custom = index == len(_RELATIONSHIPS)
            self.chatRelationEdit.setVisible(custom)
            self.chatRelationEdit.setText(override if custom else "")
            self.chatRelationNote.setText(f"已单独设置「{chat}」的关系：{override}")
        self.chatRelationBox.blockSignals(False)
        self.chatRelationEdit.blockSignals(False)

    def _relation_index_changed(self, index):
        custom = index == len(_RELATIONSHIPS)
        self.chatRelationEdit.setVisible(custom)
        if custom:
            self.chatRelationEdit.setFocus()
            return
        self._save_chat_relationship()

    def _save_chat_relationship(self):
        chat = self._shown
        if not chat:
            return
        index = self.chatRelationBox.currentIndex()
        if index <= 0:
            value = ""
        else:
            value = _RELATIONSHIPS[index - 1][1]
            if value is None:
                value = self.chatRelationEdit.text().strip()
                if not value:
                    self.chatRelationNote.setText("请填写这个会话的关系背景，或选一个已有选项。")
                    self.chatRelationEdit.setFocus()
                    return
        try:
            settings.set_relationship(chat, value, self.app_key_of())
        except Exception:
            log_event("chat.relationship_save_failed", level="error", exc_info=True, chat=chat)
            self.chatRelationNote.setText("关系保存失败，请检查配置文件是否可写。")
            return
        self._load_chat_relationship(chat)
        if value:
            self.chatRelationNote.setText(f"已保存「{chat}」的关系：{value}")
        else:
            self.chatRelationNote.setText(
                f"已清除单独设置，恢复默认关系：{settings.relationship() or '未设置'}")

    def _load_chat_target_relationship(self, chat):
        """主页当前会话的目标关系：只对当前会话生效，可跟随默认。"""
        chat = (chat or "").strip()
        self.targetRelationBox.blockSignals(True)
        self.targetRelationEdit.blockSignals(True)
        available = bool(chat)
        self.targetRelationBox.setEnabled(available)
        self.targetRelationEdit.setEnabled(available)
        self.targetRelationSaveButton.setEnabled(available)
        if not available:
            self.targetRelationBox.setCurrentIndex(0)
            self.targetRelationEdit.clear()
            self.targetRelationEdit.hide()
            self.targetRelationNote.setText("先选择一个会话。")
            self.targetRelationBox.blockSignals(False)
            self.targetRelationEdit.blockSignals(False)
            return
        default = settings.target_relationship_for("")
        override = settings.target_relationships(self.app_key_of()).get(
            settings.normalize_chat_title(chat), "")
        if not override:
            self.targetRelationBox.setCurrentIndex(0)
            self.targetRelationEdit.clear()
            self.targetRelationEdit.hide()
            self.targetRelationNote.setText(
                f"当前跟随默认目标：{default}；需要更具体时可在右侧为本会话单独设置。")
        else:
            index = next((i + 1 for i, (_, value) in enumerate(_TARGET_RELATIONSHIPS)
                          if value == override), len(_TARGET_RELATIONSHIPS))
            self.targetRelationBox.setCurrentIndex(index)
            custom = index == len(_TARGET_RELATIONSHIPS)
            self.targetRelationEdit.setVisible(custom)
            self.targetRelationEdit.setText(override if custom else "")
            self.targetRelationNote.setText(f"已单独设置「{chat}」的目标关系：{override}")
        self.targetRelationBox.blockSignals(False)
        self.targetRelationEdit.blockSignals(False)

    def _target_relation_index_changed(self, index):
        custom = index == len(_TARGET_RELATIONSHIPS)
        self.targetRelationEdit.setVisible(custom)
        if custom:
            self.targetRelationEdit.setFocus()
            return
        self._save_chat_target_relationship()

    def _save_chat_target_relationship(self):
        chat = self._shown
        if not chat:
            return
        index = self.targetRelationBox.currentIndex()
        if index <= 0:
            value = ""
        else:
            value = _TARGET_RELATIONSHIPS[index - 1][1]
            if value is None:
                value = self.targetRelationEdit.text().strip()
                if not value:
                    self.targetRelationNote.setText("请填写这个会话的目标关系，或选一个已有选项。")
                    self.targetRelationEdit.setFocus()
                    return
        try:
            settings.set_target_relationship(chat, value, self.app_key_of())
        except Exception:
            log_event("chat.target_relationship_save_failed", level="error", exc_info=True, chat=chat)
            self.targetRelationNote.setText("目标关系保存失败，请检查配置文件是否可写。")
            return
        self._load_chat_target_relationship(chat)
        if value:
            self.targetRelationNote.setText(f"已保存「{chat}」的目标关系：{value}")
        else:
            self.targetRelationNote.setText(
                f"已恢复默认目标关系：{settings.target_relationship_for('')}")
        if self.cands:
            self.invalidate_replies()
            self.set_status("目标关系已更新；点「回复」会按新的目标重新生成建议。", "idle")
        self._refresh_reply_action()

    def _delete_current_history(self):
        chat = self._shown
        if not chat or self.on_delete_local is None:
            return
        if QMessageBox.question(
                self.win, "删除本机会话记录",
                f"只删除助手本机 SQLite 里「{chat}」的聊天快照和历史归档，"
                "不会删除微信或 WeFlow 中的原始消息。\n\n确定删除吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if self.on_delete_local(chat, self.app_key_of()):
            self.feeds.pop(chat, None)
            self.hers.pop(chat, None)
            self.last_who.pop(chat, None)
            self.unanswered.pop(chat, None)
            self.feed.clear()
            self.context.hide()
            self._refresh_memory_reminder()
            self.invalidate_replies()
            self.set_status(
                "已删除该会话的旧助手缓存；微信和 WeFlow 原始数据未受影响", "success")
            self._refresh_reply_action()

    def _clear_all_history(self):
        if self.on_clear_all is None:
            return
        if QMessageBox.question(
                self.win, "清空全部本地聊天记录",
                "只删除助手本机 SQLite 中所有聊天记录、历史归档和派生索引，不影响微信或 WeFlow 中的原始消息，"
                "也不会清空白名单、关键信息、关系和模型设置。\n\n确定清空吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if self.on_clear_all():
            self.feeds.clear()
            self.hers.clear()
            self.last_who.clear()
            self.unanswered.clear()
            self.counts.clear()
            self.feed.clear()
            self.context.hide()
            self.invalidate_replies()
            self._refresh_memory_reminder()
            self.set_status("已清空本机全部聊天记录；微信与 WeFlow 的原始数据未受影响", "success")
            self._refresh_reply_action()

    def _manual_reply_clicked(self):
        chat = self._shown
        if not chat or self.on_generate is None:
            self.set_status("回复功能不可用：请重启助手。", "error")
            return
        try:
            self.on_generate(chat)
        except Exception:
            log_event("reply.manual_generate_failed", level="error", exc_info=True, chat=chat)
            self.set_status("生成回复建议失败，请稍后重试。", "error")

    def _manual_start_chat_clicked(self):
        chat = self._shown
        if not chat or self.on_start_chat is None:
            self.set_status("发起聊天功能不可用：请重启助手。", "error")
            return
        try:
            self.on_start_chat(chat)
        except Exception:
            log_event("opener.generate_failed", level="error", exc_info=True, chat=chat)
            self.set_status("生成开场建议失败，请稍后重试。", "error")

    def _manual_topic_clicked(self):
        chat = self._shown
        if not chat or self.on_start_topic is None:
            self.set_status("换话题功能不可用：请重启助手。", "error")
            return
        try:
            self.on_start_topic(chat)
        except Exception:
            log_event("topic.generate_failed", level="error", exc_info=True, chat=chat)
            self.set_status("生成换话题建议失败，请稍后重试。", "error")

    def _auto_reply_toggled(self, checked):
        title = self._shown
        app_key = self.app_key_of()
        if not title:
            self._refresh_reply_action()
            return
        if checked and (not settings.analysis_enabled()
                        or settings.is_ignored_chat(title, app_key)
                        or not settings.auto_reply_enabled(title, app_key)):
            log_event("reply.auto_reply_rejected", chat=title, reason="not_allowed")
            self.set_status("需先开启生成建议并把当前会话加入分析白名单，才能开启自动回复。", "warning")
            self._refresh_reply_action()
            return
        try:
            settings.set_auto_reply_permission(title, bool(checked), app_key=app_key)
        except Exception:
            log_event("reply.auto_reply_save_failed", level="error", exc_info=True, chat=title)
            self.set_status("自动回复设置保存失败，请检查配置文件是否可写。", "error")
            self._refresh_reply_action()
            return
        log_event("reply.auto_reply_toggled", chat=title, allowed=bool(checked))
        self._refresh_reply_action()
        self.set_status(
            "已开启自动回复：只有微信当前打开该会话且输入框为空时才会自动发送推荐回复。"
            if checked else "已关闭自动回复：新消息仍会生成建议，但不会自动发送。", "success")

    def _refresh_reply_action(self):
        """手动回复/发起聊天的可用性，以及“是否有未回消息”的明确提示。"""
        if not hasattr(self, "replyNowButton") or not hasattr(self, "pendingNote"):
            return
        title = self._shown
        app_key = self.app_key_of()
        analysis_on = settings.analysis_enabled()
        ignored = bool(title) and settings.is_ignored_chat(title, app_key)
        whitelisted = bool(title) and settings.auto_reply_enabled(title, app_key)
        can = bool(title) and analysis_on and not ignored and whitelisted
        idle = not self._busy
        who = self.last_who.get(title, "") if title else ""
        pending = self.unanswered.get(title, 0) if title else 0
        self.replyNowButton.setEnabled(can and idle and who == "her")
        self.startChatButton.setEnabled(can and idle)
        if hasattr(self, "topicButton"):
            self.topicButton.setEnabled(can and idle and bool(self.feeds.get(title)))
        allowed = bool(title) and settings.auto_reply_allowed(title, app_key)
        if hasattr(self, "autoReplySwitch"):
            self.autoReplySwitch.blockSignals(True)
            self.autoReplySwitch.setChecked(can and allowed)
            self.autoReplySwitch.blockSignals(False)
            self.autoReplySwitch.setEnabled(can)
            self.autoReplySwitch.setToolTip(
                ("当前会话自动回复：开启后，新消息生成的推荐回复会在微信当前会话且输入框为空时自动发送；"
                 "不切换会话、不激活窗口、不模拟鼠标键盘。")
                if can else "需先开启生成建议并把当前会话加入分析白名单，才能开启自动回复。")
        if hasattr(self, "autoReplyNote"):
            if can and allowed:
                self.autoReplyNote.setText(
                    "自动回复已开启：新消息生成的推荐回复会自动发送；需微信当前打开该会话且输入框为空。")
            elif can:
                self.autoReplyNote.setText("自动回复已关闭：新消息仍会生成建议，但不会自动发送。")
            else:
                self.autoReplyNote.setText("自动回复不可用：需先开启生成建议并加入分析白名单。")
        if not title:
            note, color = "先选择一个会话。", _MUTED
        elif not analysis_on:
            note, color = "生成建议已关闭；开启后才能生成回复或开场。", _MUTED
        elif ignored:
            note, color = "当前会话已忽略，不参与分析。", _MUTED
        elif not whitelisted:
            note, color = "当前会话不在分析白名单：不会自动分析，也不生成回复。", _MUTED
        elif who == "her":
            note = (f"检测到对方有 {pending} 条未回的消息：点「回复」生成建议，"
                    "或点「发起聊天」换个开头；微信当前会话的新消息会自动生成。")
            color = "#93611d"
        elif who == "me":
            note, color = "最后一条是你发的；可以等对方回复，或点「发起聊天」生成开场白。", _MUTED
        else:
            note, color = "还没有聊天记录；可以点「发起聊天」生成开场白。", _MUTED
        self.pendingNote.setText(note)
        qss = f"BodyLabel {{ color: {color}; background: transparent; }}"
        setCustomStyleSheet(self.pendingNote, qss, qss)
        self.replyNowButton.setToolTip(
            ("按对方最近的消息生成回复建议；自动回复已开启，推荐候选会自动发送"
             if can and allowed
             else "按对方最近的消息生成回复建议；不会自动发送")
            if can and who == "her"
            else ("对方目前没有新的未回消息" if can and who != "her"
                  else "当前会话不在分析白名单或生成建议已关闭"))
        self.startChatButton.setToolTip(
            "结合最近聊天、朋友圈和关键信息，生成 3 条主动开场消息" if can
            else "当前会话不在分析白名单或生成建议已关闭")

    def _switch_to(self, title):
        """换正在看的会话：记录、对方最近说、条数、上次的建议一起换过去。"""
        self._shown = title
        self.feed.clear()
        for line in self.feeds.get(title, []):
            self.feed.appendPlainText(line)
        her = self.hers.get(title)
        if her:
            self._show_latest(her)
        else:
            self.context.hide()
        self._history_title()
        self._follow_text()
        self._load_chat_relationship(title)
        self._load_chat_target_relationship(title)
        self._render_targets()
        self._refresh_memory_reminder()
        self.show_cached(self.result_of(title) if self.result_of else None)
        self._refresh_reply_action()
        self._show_sherlock(title)

    def _show_sherlock(self, title):
        """会话第一次被打开时通知主进程开始检索；已查过的直接显示。"""
        state = self._sherlock.get(title)
        if title and state is None and self.on_chat_opened:
            try:
                state = self.on_chat_opened(title)
            except Exception:
                log_event("sherlock.trigger_failed", level="warning", exc_info=True)
                state = {"status": "error", "username": title, "error": "检索启动失败"}
            if state is not None:
                self._sherlock[title] = state
        self._render_sherlock()

    def _retry_sherlock(self):
        """用户手动重新检索当前会话；不受“每个会话只自动检索一次”限制。"""
        title = self._shown
        if not title or not self.on_sherlock_retry:
            return
        try:
            state = self.on_sherlock_retry(title)
        except Exception:
            log_event("sherlock.retry_failed", level="warning", exc_info=True)
            state = {"status": "error", "username": title, "error": "重新检索启动失败"}
        if state is None:
            state = {"status": "error", "username": title, "error": "该会话当前无法重新检索"}
        self._sherlock[title] = state
        self._render_sherlock()

    def ensure_sherlock(self):
        """会话列表/群聊信息到位后补一次触发；已经查过的不会重复。"""
        if self._shown:
            self._show_sherlock(self._shown)

    def set_sherlock(self, title, state):
        """主进程线程完成/失败后回填；只重绘当前会话。"""
        if not title:
            return
        self._sherlock[title] = state if state is not None else {}
        if title == self._shown:
            self._render_sherlock()

    def _open_sherlock_link(self, url):
        parsed = url if isinstance(url, QUrl) else QUrl(str(url or ""))
        if parsed.scheme().lower() not in ("http", "https") or not parsed.host():
            return
        QDesktopServices.openUrl(parsed)

    def _render_sherlock(self):
        title = self._shown
        state = self._sherlock.get(title)
        if not title or not state:
            self.sherlockNote.hide()
            self.sherlockActions.hide()
            return

        def clean(value):
            return str(value or "").replace("\ufffd", "")

        status = state.get("status")
        queries = [
            query for query in (state.get("queries") or [])
            if isinstance(query, dict) and str(query.get("value") or "").strip()
        ]
        query_parts = []
        for query in queries:
            label = html.escape(clean(query.get("label") or "微信昵称"), quote=True)
            value = html.escape(clean(query.get("value") or ""), quote=True)
            query_parts.append(f"{label}「{value}」")
        query_text = "、".join(query_parts)
        username = clean(state.get("username") or title)
        safe_user = html.escape(username, quote=True)
        if status == "searching":
            text = "正在识别微信昵称/微信号并用 Sherlock 与国内平台检索公开账号…"
        elif status == "error":
            error = html.escape(clean(state.get("error") or "未知错误")[:300], quote=True)
            prefix = f"公开账号检索按 {query_text} 失败" if query_text else f"公开账号检索按「{safe_user}」失败"
            text = f"{prefix}：{error}（本会话不会自动重试，可点「重新检索」）"
        else:
            results = state.get("results") or []
            when = html.escape(str(state.get("at") or ""), quote=True)
            basis = f"按 {query_text}" if query_text else f"按旧版会话显示名「{safe_user}」"
            valid = []
            for item in results:
                if not isinstance(item, dict):
                    continue
                raw_site = str(item.get("site") or "")
                raw_url = str(item.get("url") or "")
                if "\ufffd" in raw_site or "\ufffd" in raw_url:
                    continue
                site = clean(raw_site).strip()
                url_text = raw_url.strip()
                via = clean(item.get("via")).strip()
                if not site or not url_text.lower().startswith(("http://", "https://")):
                    continue
                valid.append((item, site, url_text, via))
            # 国内平台置顶；组内保持原有顺序。
            valid.sort(key=lambda entry: 0 if cn_lookup.is_domestic_result(entry[0]) else 1)
            if valid:
                lines = []
                groups = (
                    ("国内平台", [entry for entry in valid if cn_lookup.is_domestic_result(entry[0])]),
                    ("海外平台", [entry for entry in valid if not cn_lookup.is_domestic_result(entry[0])]),
                )
                for group_label, group in groups:
                    if not group:
                        continue
                    if lines:
                        lines.append("")
                    lines.append(f'<b style="color:{_MUTED}">{group_label}</b>')
                    for _, site, raw_url, via in group:
                        url = html.escape(raw_url, quote=True)
                        via_text = f"（{html.escape(via, quote=True)}）" if via else ""
                        lines.append(
                            f'• {html.escape(site, quote=True)}{via_text}：'
                            f'<a href="{url}">{url}</a>')
                text = (f"公开账号检索 {basis}找到 {len(valid)} 个账号线索"
                        f"（可能误报，请点开核对，可在结果框内滚动查看）：<br>" + "<br>".join(lines))
            elif results:
                text = (f"公开账号检索 {basis}完成：旧结果中含乱码，已隐藏；"
                        "请点「重新检索」获取干净结果。")
            else:
                text = f"公开账号检索 {basis}完成：未发现公开账号线索。"
            warnings = [clean(item) for item in (state.get("warnings") or []) if item]
            if warnings:
                warning = html.escape("；".join(warnings)[:300], quote=True)
                text += f'<br><span style="color:{_MUTED}">部分检索未完成：{warning}</span>'
            if when:
                text += f'<br><span style="color:{_MUTED}">检索于 {when} · 已检索过的会话不会自动重复，可点「重新检索」</span>'
        self.sherlockNote.setText(text)
        self.sherlockNote.setToolTip(
            "只用微信昵称和微信号查询国内平台与海外平台（不用备注）；"
            "结果较多时可在框内滚动查看；昵称或微信号也可能被他人使用，结果可能误报。"
        )
        self.sherlockNote.show()
        scrollbar = getattr(self.sherlockNote, "verticalScrollBar", None)
        if callable(scrollbar):
            scrollbar().setValue(0)
        self.sherlockRetryButton.setEnabled(status != "searching")
        self.sherlockRetryButton.setText("检索中…" if status == "searching" else "重新检索")
        if self.on_sherlock_retry:
            self.sherlockActions.show()
        else:
            self.sherlockActions.hide()

    def _refresh_memory_reminder(self):
        app_key = self.app_key_of()
        title = self._shown
        if not title or app_key != "wechat" or settings.is_ignored_chat(title, app_key):
            self.memoryNote.hide()
            return
        info = settings.key_info_for(title, app_key)
        known = []
        if info["age"]:
            known.append("年龄：" + info["age"])
        if info["birthday"]:
            known.append("生日：" + info["birthday"])
        if info["notes"]:
            known.append("其他：" + info["notes"])
        gaps = settings.key_info_gaps(title, app_key)
        pieces = []
        if known:
            pieces.append("已记住 " + "；".join(known))
        if gaps:
            pieces.append("还不知道 TA 的" + "、".join(gaps) + "；聊天时可能自然问起，也可在“关系雷达”里补充")
        if not pieces:
            pieces.append("已记录关键信息；会随聊天记录自动更新，也可在“关系雷达”里修改")
        self.memoryNote.setText(" · ".join(pieces))
        self.memoryNote.show()

    def set_targets(self, chat, senders, current):
        """某个会话的发言人名单（最近的在前）和当前回复对象；正看着它才重画。"""
        self.targets[chat] = (list(senders), current)
        if chat == self._shown:
            self._render_targets()

    def set_last_state(self, chat, who, pending_count):
        """同步某个会话最后一条的发言人和末尾连续对方消息数（用于未回提醒）。"""
        if not chat:
            return
        self.last_who[chat] = who or ""
        self.unanswered[chat] = int(pending_count or 0)
        if chat == self._shown:
            self._refresh_reply_action()

    def _render_targets(self):
        """开关关着、或这个会话没有发言人（单聊），这一行就不出现。
        重填下拉框时屏蔽信号，别把自己的填充当成用户挑的。"""
        senders, current = self.targets.get(self._shown, ([], None))
        visible = bool(senders) and settings.reply_target()
        self.targetRow.setVisible(visible)
        if not visible:
            return
        self.targetBox.blockSignals(True)
        self.targetBox.clear()
        self.targetBox.addItems(senders)
        self.targetBox.setCurrentIndex(senders.index(current) if current in senders else 0)
        self.targetBox.blockSignals(False)

    def _on_target_selected(self, index):
        """用户挑了回复对象。浏览别的会话时改的就是那个会话的对象——记录、候选也都按会话走，口径一致。"""
        name = self.targetBox.itemText(index)
        if not name:
            return
        senders, _ = self.targets.get(self._shown, ([], None))
        self.targets[self._shown] = (senders, name)
        self.set_status(f"按「{name}」重新生成…", "busy")
        if self.on_target_change:
            self.on_target_change(self._shown, name)

    def _follow_text(self):
        self.chatFollow.setText("")

    def show_cached(self, result):
        """把某个会话上次的结果放回界面；没有就回到空态。填入前主进程会核对微信
        当前会话与界面当前会话，不一致就拒绝，避免串会话。"""
        ignored = settings.is_ignored_chat(self._shown, self.app_key_of())
        if result and not ignored:
            self.show(result)
        else:
            self._no_reply_reason = ""
            self.cands = []
            self._clear_cards()
            self.insight.hide()
            self.referenceNote.hide()
            self.empty.show()
            self.updated.setText("")
            self._empty_text()
        if ignored:
            self.context.hide()
            self.targetRow.hide()
            self.set_status("当前会话已忽略，不参与自动处理", "idle")
        elif not self._shown:
            self.set_status("请先在会话列表选择要查看的会话。", "idle")

    def show(self, result):
        """按推荐顺序展示，按钮始终绑定 candidates 的原始索引。"""
        if settings.is_ignored_chat(self._shown, self.app_key_of()):
            self.show_cached(None)
            self.set_busy(False)
            return
        opener = result.get("kind") == "opener"
        topic = result.get("kind") == "topic"
        no_reply = result.get("reply_required") is False and not opener and not topic
        self._no_reply_reason = (redact_text(result.get("no_reply_reason") or "对方已结束话题，本轮无需回复")
                                 if no_reply else "")
        self.cands = [] if no_reply else result["candidates"]
        self.set_busy(False)
        self._current = bool(self.cands)
        self._clear_cards()
        ranking_valid = bool(result.get("ranking_valid", True))
        best = result.get("best_index", 0)
        if best not in range(len(self.cands)):
            best = 0
            ranking_valid = False
        raw_scores = result.get("scores") or []
        scores = [raw_scores[i] if i < len(raw_scores) else None for i in range(len(self.cands))]
        if not any(scores):
            scores = [None] * len(self.cands)
        order = (sorted(range(len(self.cands)), key=lambda i: (i != best, -(scores[i] or 0), i))
                 if ranking_valid else list(range(len(self.cands))))
        for position, index in enumerate(order):
            card = _ReplyCard(self, index, recommended=ranking_valid and index == best,
                              number=position + 1, score=scores[index],
                              kind="开场" if opener else "话题" if topic else "回复")
            self.replyBox.addWidget(card)
            self.cards.append(card)
        reply_to = result.get("reply_to")
        self.insightTitle.setText(
            "主动开场 · 结合最近聊天与朋友圈" if opener
            else "换个话题 · 先接住对方再轻轻转向" if topic
            else f"对话参考 · 回复给 {reply_to}" if reply_to else "对话参考")
        answers = result.get("answers") or {}
        self.summary.setText(
            "建议：本轮无需回复" if no_reply
            else ("开场目标：" + (result.get("goal") or "自然开启对话，不突兀、不施压"))
            if opener else ("话题目标：" + (result.get("goal") or "先接住对方，再自然换个方向"))
            if topic else "建议：" + _choice(answers, "best_action"))
        self.intent.setVisible(not opener and not topic)
        self.tension.setVisible(not opener and not topic)
        self.intent.setText("可能意图 · " + _choice(answers, "true_intent") +
                            "\n可能需要 · " + _choice(answers, "she_needs"))
        score = (answers.get("danger_level") or {}).get("score")
        valid_score = isinstance(score, (int, float)) and isfinite(score) and 0 <= score <= 9
        self.tension.setText(f"紧张度 {score:.0f}/9" if valid_score else "紧张度待判断")
        color = "#996819" if valid_score and score >= 3 else _MUTED
        if valid_score and score >= 6:
            color = "#b44832"
        qss = f"BodyLabel {{ color: {color}; background: transparent; }}"
        setCustomStyleSheet(self.tension, qss, qss)
        self.empty.setVisible(not self.cands)
        self.insight.setVisible(bool(self.cands) or no_reply)
        self.referenceNote.setVisible((bool(self.cands) or no_reply) and not self._compact)
        self.updated.setText(datetime.now().strftime("%H:%M") + " 更新")
        warnings = result.get("warnings") or []
        auto = result.get("auto_reply") or {}
        if no_reply:
            self.set_status(self._no_reply_reason, "success")
        elif (opener or topic) and self.cands:
            self.set_status(
                "已生成主动开场建议，选一条复制或填入后自行发送" if opener
                else "已生成换话题建议：先轻轻接住对方，再自然转向；选一条复制或填入后自行发送",
                "success")
        elif self.cands and auto.get("sent"):
            self.set_status(auto.get("message") or "已自动发送推荐回复。", "success")
        elif self.cands and auto.get("message"):
            self.set_status(auto["message"], "warning")
        elif self.cands and not ranking_valid:
            self.set_status("排序不可用，第一条候选将作为默认选项", "warning")
        elif self.cands and result.get("fallback_used"):
            self.set_status("Jev 暂时不可用，本次已由通用判断模型接管", "warning")
        elif self.cands:
            self.set_status("建议已更新，选一句适合你的回复", "success")
        else:
            self.set_status("未生成可用回复，请等待下一条新消息。", "error")
        if warnings:
            self.log("[模型降级] " + "；".join(warnings))
        self._refresh_reply_action()

    def _clear_cards(self):
        for card in self.cards:
            self.replyBox.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.cards = []

    def after(self, ms, fn):
        QTimer.singleShot(ms, fn)

    def run(self):
        self.app.exec()
