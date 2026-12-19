# -*- coding: utf-8 -*-
"""填入按钮的核心逻辑测试；用假的 UIA 控件，不连接真实微信。"""
import unittest
from types import SimpleNamespace
from unittest import mock

from app import wechat_input
from app.overlay import Overlay


class FakePattern:
    def __init__(self, value="", readonly=False, *, fail_read=False, fail_set=False, verify=None):
        self._value = value
        self._readonly = readonly
        self._fail_read = fail_read
        self._fail_set = fail_set
        self._verify = verify
        self.set_calls = []

    def __bool__(self):
        return True

    @property
    def Value(self):
        if self._fail_read:
            raise RuntimeError("read failed")
        return self._value

    @property
    def IsReadOnly(self):
        return self._readonly

    def SetValue(self, value):
        self.set_calls.append(value)
        if self._fail_set:
            raise RuntimeError("set failed")
        self._value = value if self._verify is None else self._verify


class FakeField:
    def __init__(self, name="", pattern=None, *, exists=True, pattern_error=False):
        self.Name = name
        self.pattern = pattern
        self._exists = exists
        self._pattern_error = pattern_error

    def Exists(self, timeout, interval):
        return self._exists

    def GetValuePattern(self):
        if self._pattern_error:
            raise RuntimeError("no pattern")
        return self.pattern


class FakeWindow:
    def __init__(self, field=None, *, exists=True):
        self.field = field
        self._exists = exists
        self.edit_args = None

    def Exists(self, timeout, interval):
        return self._exists

    def EditControl(self, **kwargs):
        self.edit_args = kwargs
        return self.field


class FakeAuto:
    def __init__(self, window):
        self.window = window
        self.window_args = None

    def WindowControl(self, **kwargs):
        self.window_args = kwargs
        return self.window


def make_auto(field, window_exists=True):
    window = FakeWindow(field, exists=window_exists)
    return FakeAuto(window), window


class WechatInputTests(unittest.TestCase):
    def fill(self, auto, text="晚点聊", title="测试会话"):
        with mock.patch.object(wechat_input, "_load_uiautomation", return_value=auto):
            return wechat_input.fill_wechat_input(text, title)

    def test_empty_text_and_missing_title(self):
        auto, _ = make_auto(FakeField("测试会话", FakePattern()))
        self.assertFalse(self.fill(auto, "  ")[0])
        self.assertFalse(self.fill(auto, "hi", "")[0])

    def test_missing_dependency(self):
        with mock.patch.object(wechat_input, "_load_uiautomation", side_effect=ImportError):
            ok, message = wechat_input.fill_wechat_input("hi", "测试会话")
        self.assertFalse(ok)
        self.assertIn("requirements.txt", message)

    def test_missing_window_or_field(self):
        auto, _ = make_auto(FakeField("测试会话", FakePattern()), window_exists=False)
        ok, message = self.fill(auto)
        self.assertFalse(ok)
        self.assertIn("未找到微信窗口", message)

        auto, window = make_auto(FakeField("测试会话", FakePattern(), exists=False))
        ok, message = self.fill(auto)
        self.assertFalse(ok)
        self.assertIn("未找到微信聊天输入框", message)
        self.assertEqual(window.edit_args, {"AutomationId": "chat_input_field"})

    def test_title_mismatch_refuses_before_writing(self):
        pattern = FakePattern("")
        auto, _ = make_auto(FakeField("别人", pattern))
        ok, message = self.fill(auto)
        self.assertFalse(ok)
        self.assertIn("不一致", message)
        self.assertIn("别人", message)
        self.assertIn("测试会话", message)
        self.assertEqual(pattern.set_calls, [])

    def test_empty_current_title_refuses(self):
        auto, _ = make_auto(FakeField("", FakePattern()))
        ok, message = self.fill(auto)
        self.assertFalse(ok)
        self.assertIn("无法确认", message)

    def test_unsupported_or_readonly(self):
        auto, _ = make_auto(FakeField("测试会话", None, pattern_error=True))
        ok, message = self.fill(auto)
        self.assertFalse(ok)
        self.assertIn("不支持直接写入", message)

        auto, _ = make_auto(FakeField("测试会话", FakePattern(readonly=True)))
        ok, message = self.fill(auto)
        self.assertFalse(ok)
        self.assertIn("不可编辑", message)

    def test_appends_to_existing_draft(self):
        pattern = FakePattern("原来的草稿")
        auto, _ = make_auto(FakeField("测试会话", pattern))
        ok, message = self.fill(auto)
        self.assertTrue(ok)
        self.assertEqual(pattern.set_calls, ["原来的草稿\n晚点聊"])
        self.assertIn("请检查后手动发送", message)

    def test_existing_draft_ending_newline_is_not_doubled(self):
        pattern = FakePattern("原来的草稿\n")
        auto, _ = make_auto(FakeField("测试会话", pattern))
        ok, _ = self.fill(auto)
        self.assertTrue(ok)
        self.assertEqual(pattern.set_calls, ["原来的草稿\n晚点聊"])

    def test_blank_existing_draft_not_kept(self):
        pattern = FakePattern("  ")
        auto, _ = make_auto(FakeField("测试会话", pattern))
        ok, _ = self.fill(auto)
        self.assertTrue(ok)
        self.assertEqual(pattern.set_calls, ["晚点聊"])

    def test_read_set_and_verify_failures(self):
        auto, _ = make_auto(FakeField("测试会话", FakePattern("草稿", fail_read=True)))
        ok, message = self.fill(auto)
        self.assertFalse(ok)
        self.assertIn("无法读取", message)

        pattern = FakePattern("草稿", fail_set=True)
        auto, _ = make_auto(FakeField("测试会话", pattern))
        ok, message = self.fill(auto)
        self.assertFalse(ok)
        self.assertIn("写入微信输入框失败", message)

        pattern = FakePattern("草稿", verify="别的结果")
        auto, _ = make_auto(FakeField("测试会话", pattern))
        ok, message = self.fill(auto)
        self.assertFalse(ok)
        self.assertIn("校验不一致", message)


class OverlayFillTests(unittest.TestCase):
    def fake_overlay(self, on_fill):
        statuses = []
        fake = SimpleNamespace(
            _busy=False, _current=True, cands=["候选文本"], _shown="测试会话",
            on_fill=on_fill,
            set_status=lambda text, kind=None: statuses.append((text, kind)),
        )
        return fake, statuses

    def test_fill_passes_candidate_and_title_and_reports_success(self):
        calls = []
        fake, statuses = self.fake_overlay(
            lambda text, title: calls.append((text, title)) or (True, "已填入当前输入框。"))
        Overlay._fill(fake, 0)
        self.assertEqual(calls, [("候选文本", "测试会话")])
        self.assertEqual(statuses, [("已填入当前输入框。", "success")])

    def test_fill_reports_refusal_and_exception(self):
        fake, statuses = self.fake_overlay(lambda text, title: (False, "标题不一致。"))
        Overlay._fill(fake, 0)
        self.assertEqual(statuses, [("标题不一致。", "warning")])

        def boom(text, title):
            raise RuntimeError("uia failed")

        fake, statuses = self.fake_overlay(boom)
        Overlay._fill(fake, 0)
        self.assertEqual(statuses[0][1], "error")
        self.assertIn("未能填入", statuses[0][0])

    def test_fill_ignored_when_busy_or_empty(self):
        called = []
        fake, statuses = self.fake_overlay(lambda text, title: called.append(1))
        fake._busy = True
        Overlay._fill(fake, 0)
        fake._busy = False
        Overlay._fill(fake, 5)
        self.assertEqual(called, [])
        self.assertEqual(statuses, [])

    def test_fill_without_callback_is_disabled(self):
        fake, statuses = self.fake_overlay(None)
        Overlay._fill(fake, 0)
        self.assertEqual(statuses[0][1], "warning")
        self.assertIn("没有启用", statuses[0][0])


class FakeInvokePattern:
    def __init__(self, pattern, *, result=True, fail=False):
        self.pattern = pattern
        self.result = result
        self.fail = fail
        self.calls = []

    def Invoke(self, waitTime=0.5):
        self.calls.append(waitTime)
        if self.fail:
            raise RuntimeError("invoke failed")
        if self.result:
            self.pattern._value = ""
        return self.result


class FakeSendGroup:
    def __init__(self, button=None, *, exists=True):
        self.button = button
        self._exists = exists
        self.button_args = None

    def Exists(self, timeout, interval):
        return self._exists

    def ButtonControl(self, **kwargs):
        self.button_args = kwargs
        return self.button


class FakeSendButton:
    def __init__(self, invoke):
        self.invoke = invoke
        self.IsEnabled = True

    def Exists(self, timeout, interval):
        return True

    def GetInvokePattern(self):
        return self.invoke


class FakeSendWindow(FakeWindow):
    def __init__(self, field, group):
        super().__init__(field)
        self.group = group
        self.group_args = None

    def GroupControl(self, **kwargs):
        self.group_args = kwargs
        return self.group


class WechatSendTests(unittest.TestCase):
    def make_send(self, *, title="测试会话", value="", readonly=False,
                  group_exists=True, button_exists=True, invoke_result=True,
                  invoke_fail=False):
        pattern = FakePattern(value, readonly=readonly)
        self.pattern = pattern
        field = FakeField(title, pattern)
        self.invoke = FakeInvokePattern(pattern, result=invoke_result, fail=invoke_fail)
        button = FakeSendButton(self.invoke)
        self.button = button
        group = FakeSendGroup(button if button_exists else None, exists=group_exists)
        self.group = group
        window = FakeSendWindow(field, group)
        self.window = window
        self.auto = FakeAuto(window)

    def send(self, text="晚点聊", title="测试会话"):
        with mock.patch.object(wechat_input, "_load_uiautomation", return_value=self.auto):
            return wechat_input.send_wechat_message(text, title)

    def test_send_empty_matching_input_and_invoke_button(self):
        self.make_send()
        ok, message = self.send()
        self.assertTrue(ok)
        self.assertIn("已自动发送", message)
        self.assertEqual(self.pattern.set_calls, ["晚点聊"])
        self.assertEqual(self.invoke.calls, [0.3])
        self.assertEqual(self.group.button_args, {"Name": "发送"})
        self.assertEqual(self.window.group_args, {"ClassName": "mmui::ChatInputView"})

    def test_send_refuses_existing_draft_without_overwriting(self):
        self.make_send(value="还没发出去")
        ok, message = self.send()
        self.assertFalse(ok)
        self.assertIn("已有未发送内容", message)
        self.assertEqual(self.pattern.set_calls, [])
        self.assertEqual(self.invoke.calls, [])

    def test_send_refuses_wrong_chat_and_readonly_input(self):
        self.make_send(title="别人")
        ok, message = self.send()
        self.assertFalse(ok)
        self.assertIn("不一致", message)

        self.make_send(readonly=True)
        ok, message = self.send()
        self.assertFalse(ok)
        self.assertIn("不可编辑", message)
        self.assertEqual(self.pattern.set_calls, [])

    def test_send_without_button_leaves_candidate_in_input(self):
        self.make_send(group_exists=False)
        ok, message = self.send()
        self.assertFalse(ok)
        self.assertIn("候选已填入输入框", message)
        self.assertEqual(self.pattern.set_calls, ["晚点聊"])
        self.assertEqual(self.invoke.calls, [])

    def test_send_failure_is_reported(self):
        self.make_send(invoke_result=False)
        ok, message = self.send()
        self.assertFalse(ok)
        self.assertIn("自动发送未成功", message)
        self.assertEqual(self.pattern.set_calls, ["晚点聊"])

        self.make_send(invoke_fail=True)
        ok, message = self.send()
        self.assertFalse(ok)
        self.assertIn("自动发送失败", message)


if __name__ == "__main__":
    unittest.main()
