# -*- coding: utf-8 -*-
"""把用户选中的候选写入微信当前会话的输入框；自动回复时只走 UIA 按钮 Invoke。

只使用 Windows UI Automation 直接修改微信输入框控件（chat_input_field）。填入仍然
不发送；自动回复是在输入框原本为空、会话标题完全匹配时写入候选并 Invoke「发送」按钮。
不截图、不模拟鼠标键盘、不激活窗口、不切换会话，也不碰聊天记录。
写入/发送前都会核对微信当前会话标题与悬浮窗正在查看的会话标题，避免串会话。
"""
from __future__ import annotations

WECHAT_WINDOW_TITLE = "微信"
INPUT_AUTOMATION_ID = "chat_input_field"
SEND_GROUP_CLASS = "mmui::ChatInputView"
SEND_BUTTON_NAME = "发送"


def _load_uiautomation():
    """延迟导入，让没有安装依赖的环境仍能启动应用并显示复制功能。"""
    import uiautomation as auto
    return auto


def _combined_draft(existing: str, text: str) -> str:
    """保留微信输入框已有草稿，另起一行追加候选文本。"""
    if not existing.strip():
        return text
    separator = "" if existing.endswith(("\n", "\r")) else "\n"
    return existing + separator + text


def current_wechat_chat_title() -> str:
    """只读微信当前会话标题；不激活、不点击、不写入。

    输入框控件的 Name 在微信 4.x 中就是当前会话标题。找不到微信或输入框时返回
    空字符串，调用方应保持上一次识别的结果。
    """
    try:
        auto = _load_uiautomation()
        window = auto.WindowControl(searchDepth=1, Name=WECHAT_WINDOW_TITLE)
        if not window.Exists(1, 0.1):
            return ""
        field = window.EditControl(AutomationId=INPUT_AUTOMATION_ID)
        if not field.Exists(1, 0.1):
            return ""
        return str(getattr(field, "Name", "") or "").strip()
    except Exception:
        return ""


def fill_wechat_input(text: str, expected_title: str) -> tuple[bool, str]:
    """把 text 写入微信输入框，返回 (是否成功, 界面提示)。

    expected_title 是悬浮窗当前展示的会话标题。只有微信当前会话标题与之完全
    一致时才写入，避免把候选填到另一个聊天。任何失败都不修改输入框。
    """
    text = str(text or "")
    expected_title = str(expected_title or "").strip()
    if not text.strip():
        return False, "候选内容为空，未填入。"
    if not expected_title:
        return False, "当前没有选中的会话，未填入。"
    try:
        auto = _load_uiautomation()
    except ImportError:
        return False, "缺少 UI Automation 依赖，请先安装 requirements.txt 后重启应用。"

    try:
        window = auto.WindowControl(searchDepth=1, Name=WECHAT_WINDOW_TITLE)
        if not window.Exists(2, 0.2):
            return False, "未找到微信窗口，请先打开微信并进入目标会话。"
        field = window.EditControl(AutomationId=INPUT_AUTOMATION_ID)
        if not field.Exists(2, 0.2):
            return False, "未找到微信聊天输入框，请确认微信已打开聊天窗口。"
        current_title = str(getattr(field, "Name", "") or "").strip()
        if not current_title:
            return False, "无法确认微信当前会话，未填入。请先在微信打开目标会话。"
        if current_title != expected_title:
            return False, (
                f"微信当前打开的是「{current_title}」，与选中的「{expected_title}」不一致，未填入。"
                "请先在微信切换到该会话，或复制后手动粘贴。"
            )
        try:
            pattern = field.GetValuePattern()
        except Exception:
            return False, "当前微信版本不支持直接写入输入框，请复制后手动粘贴。"
        if pattern is None:
            return False, "当前微信版本不支持直接写入输入框，请复制后手动粘贴。"
        if getattr(pattern, "IsReadOnly", False):
            return False, "微信输入框当前不可编辑，未填入。"
        try:
            existing = str(pattern.Value or "")
        except Exception:
            return False, "无法读取微信输入框当前内容，未填入。请复制后手动粘贴。"
        combined = _combined_draft(existing, text)
        try:
            pattern.SetValue(combined)
            written = str(pattern.Value or "")
        except Exception:
            return False, "写入微信输入框失败，未修改内容。请复制后手动粘贴。"
        if written != combined:
            return False, "输入框内容校验不一致，未确认填入。请检查微信输入框后再发送。"
    except Exception:
        return False, "无法连接微信窗口，未填入。请确认微信正在运行后重试，或复制后手动粘贴。"
    return True, "已填入微信当前输入框，请检查后手动发送。"


def send_wechat_message(text: str, expected_title: str) -> tuple[bool, str]:
    """自动回复：仅在微信当前会话匹配且输入框为空时写入候选并 Invoke 发送。

    不切换会话、不激活窗口、不模拟鼠标键盘；输入框已有草稿时直接拒绝，绝不覆盖。
    如果写入后找不到发送按钮或 Invoke 失败，候选会留在输入框里，由用户手动检查发送。
    """
    text = str(text or "")
    expected_title = str(expected_title or "").strip()
    if not text.strip():
        return False, "候选内容为空，未自动发送。"
    if not expected_title:
        return False, "当前没有选中的会话，未自动发送。"
    try:
        auto = _load_uiautomation()
    except ImportError:
        return False, "缺少 UI Automation 依赖，未自动发送。"

    try:
        window = auto.WindowControl(searchDepth=1, Name=WECHAT_WINDOW_TITLE)
        if not window.Exists(2, 0.2):
            return False, "未找到微信窗口，未自动发送。请先打开微信并进入目标会话。"
        field = window.EditControl(AutomationId=INPUT_AUTOMATION_ID)
        if not field.Exists(2, 0.2):
            return False, "未找到微信聊天输入框，未自动发送。请确认微信已打开聊天窗口。"
        current_title = str(getattr(field, "Name", "") or "").strip()
        if not current_title:
            return False, "无法确认微信当前会话，未自动发送。请先在微信打开目标会话。"
        if current_title != expected_title:
            return False, (
                f"微信当前打开的是「{current_title}」，与选中的「{expected_title}」不一致，"
                "未自动发送。"
            )
        try:
            pattern = field.GetValuePattern()
        except Exception:
            return False, "当前微信版本不支持直接写入输入框，未自动发送。"
        if pattern is None:
            return False, "当前微信版本不支持直接写入输入框，未自动发送。"
        if getattr(pattern, "IsReadOnly", False):
            return False, "微信输入框当前不可编辑，未自动发送。"
        try:
            existing = str(pattern.Value or "")
        except Exception:
            return False, "无法读取微信输入框当前内容，未自动发送。"
        if existing.strip():
            return False, "微信输入框已有未发送内容，未自动发送。"
        try:
            pattern.SetValue(text)
            written = str(pattern.Value or "")
        except Exception:
            return False, "写入微信输入框失败，未自动发送。"
        if written != text:
            return False, "输入框内容校验不一致，未自动发送。请检查微信输入框后再发送。"
        try:
            group = window.GroupControl(ClassName=SEND_GROUP_CLASS)
            if not group.Exists(2, 0.2):
                return False, "未找到微信发送按钮，候选已填入输入框，请检查后手动发送。"
            button = group.ButtonControl(Name=SEND_BUTTON_NAME)
            if not button.Exists(2, 0.2):
                return False, "未找到微信发送按钮，候选已填入输入框，请检查后手动发送。"
            if not getattr(button, "IsEnabled", True):
                return False, "微信发送按钮当前不可用，候选已填入输入框，请检查后手动发送。"
            invoke = button.GetInvokePattern()
            if invoke is None:
                return False, "当前微信版本不支持按钮发送，候选已填入输入框，请检查后手动发送。"
            sent = bool(invoke.Invoke(waitTime=0.3))
        except Exception:
            return False, "自动发送失败，候选已填入输入框，请检查后手动发送。"
        if not sent:
            return False, "自动发送未成功，候选已填入输入框，请检查后手动发送。"
        try:
            if str(pattern.Value or "").strip():
                return False, "自动发送后输入框仍有内容，请检查是否发送成功。"
        except Exception:
            pass
    except Exception:
        return False, "无法连接微信窗口，未自动发送。请确认微信正在运行后重试。"
    return True, "已自动发送推荐回复。"
