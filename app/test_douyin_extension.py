# -*- coding: utf-8 -*-
"""Tests for the optional Douyin web extension and its local callback."""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

import main


ROOT = Path(__file__).resolve().parent.parent
EXTENSION = ROOT / "extension" / "douyin-assistant"


class DouyinDraftTests(unittest.TestCase):
    def setUp(self):
        self.settings_patches = {
            "general_judge_config": {
                "provider": "judge-provider",
                "model": "judge-model",
                "base_url": "http://judge",
                "api_key": "judge-key",
            },
            "context": 12,
            "draft_model": "draft-model",
            "draft_provider": "draft-provider",
            "draft_base_url": "http://draft",
            "style": "自然",
            "thinking": False,
            "jev_provider": "jev-provider",
            "jev_model": None,
            "jev_base_url": None,
            "laya_timeout": 45,
            "judge_mode": "rules",
            "emoji_enabled": True,
        }
        self.patchers = []
        for name, value in self.settings_patches.items():
            patcher = mock.patch.object(main.settings, name, return_value=value)
            patcher.start()
            self.patchers.append(patcher)
        self.addCleanup(self._stop_patchers)

    def _stop_patchers(self):
        for patcher in reversed(self.patchers):
            patcher.stop()

    def test_douyin_draft_filters_result_and_passes_visible_messages(self):
        analysis_result = {
            "candidates": ["候选A", "候选B"],
            "best_index": 1,
            "ranking_valid": True,
            "reply_required": False,
            "warnings": ["可能需要冷静一下"],
            "answers": {"hidden": "not for extension"},
        }
        with mock.patch.object(main, "analyze", return_value=analysis_result) as analyze, \
                mock.patch.object(main, "log_event"):
            result = main.douyin_draft([("her", "在吗"), ("me", "在")])
        self.assertEqual(result["candidates"], ["候选A", "候选B"])
        self.assertEqual(result["best_index"], 1)
        self.assertTrue(result["ranking_valid"])
        self.assertFalse(result["reply_required"])
        self.assertEqual(result["warnings"], ["可能需要冷静一下"])
        self.assertNotIn("answers", result)
        args, kwargs = analyze.call_args
        self.assertEqual(args[0], [("her", "在吗"), ("me", "在")])
        self.assertIn("尚未设定关系阶段", args[1])
        self.assertEqual(kwargs["context"], 12)
        self.assertEqual(kwargs["model"], "draft-model")
        self.assertNotIn("reply_to", kwargs)
        self.assertEqual(kwargs["signals"], "")
        self.assertEqual(kwargs["target_relationship"], "")
        self.assertEqual(kwargs["weather"], "")
        self.assertTrue(kwargs["emoji"])

    def test_douyin_draft_uses_longer_context_when_conversation_is_longer(self):
        messages = [("her", "x")] * 20
        with mock.patch.object(main.settings, "context", return_value=10), \
                mock.patch.object(main, "analyze", return_value={"candidates": []}) as analyze, \
                mock.patch.object(main, "log_event"):
            main.douyin_draft(messages)
        self.assertEqual(analyze.call_args.kwargs["context"], 20)

    def test_douyin_opener_uses_openers_and_allows_empty_history(self):
        with mock.patch.object(
                main, "draft_openers", return_value=["开场A", "开场B", "开场C"]) as draft_openers, \
                mock.patch.object(main, "analyze") as analyze, \
                mock.patch.object(main, "log_event"):
            result = main.douyin_draft([], mode="opener")
        analyze.assert_not_called()
        self.assertEqual(result["candidates"], ["开场A", "开场B", "开场C"])
        self.assertEqual(result["best_index"], 0)
        self.assertTrue(result["ranking_valid"])
        self.assertTrue(result["reply_required"])
        args, kwargs = draft_openers.call_args
        self.assertEqual(args[0], [])
        self.assertIn("尚未设定关系阶段", args[1])
        self.assertEqual(kwargs["provider"], "draft-provider")
        self.assertEqual(kwargs["model"], "draft-model")
        self.assertEqual(kwargs["base_url"], "http://draft")
        self.assertEqual(kwargs["timeout"], 30)
        self.assertEqual(kwargs["keep"], 20)
        self.assertEqual(kwargs["style"], "自然")
        self.assertFalse(kwargs["thinking"])
        self.assertEqual(kwargs["signals"], "")
        self.assertEqual(kwargs["target_relationship"], "")
        self.assertEqual(kwargs["weather"], "")
        self.assertTrue(kwargs["emoji"])

    def test_douyin_draft_uses_shared_memory_for_same_remark(self):
        info = {"age": "22", "birthday": "", "notes": "喜欢猫"}
        with mock.patch.object(main, "record_key_info") as record, \
                mock.patch.object(main.settings, "relationship_for", return_value="暧昧中") as rel, \
                mock.patch.object(main.settings, "target_relationship_for", return_value="自然了解") as target, \
                mock.patch.object(main.settings, "key_info_for", return_value=info), \
                mock.patch.object(main.settings, "key_info_gaps", return_value=["生日"]), \
                mock.patch.object(main, "analyze", return_value={
                    "candidates": ["A"], "best_index": 0, "ranking_valid": True,
                    "reply_required": True,
                }) as analyze, \
                mock.patch.object(main, "log_event"):
            result = main.douyin_draft([("her", "在吗"), ("me", "在")], contact=" 管子晗 ")
        self.assertEqual(result["candidates"], ["A"])
        rel.assert_called_once_with("管子晗", "douyin")
        target.assert_called_once_with("管子晗", "douyin")
        record.assert_called_once()
        self.assertEqual(record.call_args.args[0], "管子晗")
        self.assertEqual(record.call_args.args[1], [("her", None, "在吗"), ("me", None, "在")])
        self.assertEqual(record.call_args.kwargs["app_key"], "douyin")
        args, kwargs = analyze.call_args
        self.assertEqual(args[1], "暧昧中")
        self.assertIn("年龄：22", kwargs["signals"])
        self.assertIn("喜欢猫", kwargs["signals"])
        self.assertIn("还不知道：生日", kwargs["signals"])
        self.assertEqual(kwargs["target_relationship"], "自然了解")
        self.assertEqual(kwargs["weather"], "")

    def test_douyin_opener_uses_shared_memory_without_requiring_history(self):
        info = {"age": "", "birthday": "5月20日", "notes": "杭州"}
        with mock.patch.object(main, "record_key_info") as record, \
                mock.patch.object(main.settings, "relationship_for", return_value="朋友"), \
                mock.patch.object(main.settings, "target_relationship_for", return_value="自然了解"), \
                mock.patch.object(main.settings, "key_info_for", return_value=info), \
                mock.patch.object(main.settings, "key_info_gaps", return_value=["年龄"]), \
                mock.patch.object(main, "draft_openers", return_value=["开场"]) as draft_openers, \
                mock.patch.object(main, "log_event"):
            result = main.douyin_draft([], mode="opener", contact="管子晗")
        record.assert_not_called()
        self.assertEqual(result["candidates"], ["开场"])
        args, kwargs = draft_openers.call_args
        self.assertEqual(args[1], "朋友")
        self.assertIn("5月20日", kwargs["signals"])
        self.assertIn("杭州", kwargs["signals"])
        self.assertEqual(kwargs["target_relationship"], "自然了解")
        self.assertEqual(kwargs["weather"], "")

    def test_douyin_draft_raises_and_logs_on_failure(self):
        with mock.patch.object(main, "analyze", side_effect=RuntimeError("boom")), \
                mock.patch.object(main, "log_event") as log_event:
            with self.assertRaises(RuntimeError):
                main.douyin_draft([("her", "hi")])
        self.assertEqual(log_event.call_args.args[0], "douyin.draft_failed")


class DouyinExtensionAssetTests(unittest.TestCase):
    def test_manifest_loads_as_mv3_and_has_expected_permissions(self):
        manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(manifest["content_scripts"][0]["matches"], ["https://www.douyin.com/*"])
        self.assertEqual(manifest["background"]["service_worker"], "background.js")
        self.assertIn("http://127.0.0.1:18765/*", manifest["host_permissions"])
        self.assertIn("storage", manifest.get("permissions", []))
        for path in manifest["icons"].values():
            self.assertTrue((EXTENSION / path).is_file(), path)
        for path in manifest["content_scripts"][0]["js"]:
            self.assertTrue((EXTENSION / path).is_file(), path)

    def test_content_script_targets_private_chat_with_opt_in_auto_send(self):
        content = (EXTENSION / "content.js").read_text(encoding="utf-8")
        background = (EXTENSION / "background.js").read_text(encoding="utf-8")
        self.assertIn("msg-item-content", content)
        self.assertIn("data-slate-editor", content)
        self.assertIn("填入输入框", content)
        self.assertNotIn("不会自动发送", content)
        self.assertIn("自动发送", content)
        self.assertIn("自动回复", content)
        self.assertIn("maybeAutoReply", content)
        self.assertIn("wingmanDouyinPrefs", content)
        self.assertIn("chrome.storage.local", content)
        self.assertIn("messageMsgInputpublishBtn", content)
        self.assertIn("clickControl", content)
        self.assertIn("curConversation", content)
        self.assertIn("split(/\\n+/)[0]", content)
        self.assertNotIn("button.click();", content)
        self.assertIn("data-act=\"autosend\"", content)
        self.assertIn("data-act=\"autoreply\"", content)
        self.assertIn("data-act=\"autoreplyall\"", content)
        self.assertIn("autoReplyAll", content)
        self.assertIn("maybeGlobalAutoReply", content)
        self.assertIn("switchToConversation", content)
        self.assertIn("snapshotConversations", content)
        self.assertIn("conversationUnread", content)
        self.assertIn("data-e2e=\"conversation-item\"", content)
        self.assertIn("主动开场", content)
        self.assertIn("wingman.opener", content)
        self.assertIn("loadHistory", content)
        self.assertIn("翻历史", content)
        self.assertIn("contact", content)
        self.assertNotIn("KeyboardEvent", content)
        self.assertIn("X-Wingman-Client", background)
        self.assertIn("douyin-extension", background)
        self.assertIn("wingman.opener", background)
        self.assertIn("contact", background)


if __name__ == "__main__":
    unittest.main()
