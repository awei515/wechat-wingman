# -*- coding: utf-8 -*-
"""设置持久化。密钥约束（见 docs/ARCHITECTURE.md）：只进环境变量/Windows 注册表，绝不落文件；其余设置落 config.json。

key 的持久化走 Windows 用户环境变量（注册表 HKCU\\Environment，跟 setx 写的是同一个地方）。
Jev、独立通用判断、起草密钥分别使用 JEV_API_KEY、JUDGE_API_KEY、LLM_API_KEY。
读的时候先看进程环境，没有就直接读注册表——IDE 启动时把环境快照拿走了，之后再 Run 继承的还是旧环境，
只靠 os.environ 会「保存了下次打开还是没有」。"""
from __future__ import annotations

import ctypes
import json
import os
import re
import sys  # 只为下面这一处：打包后 __file__ 指向临时解包目录，config.json 得放在 exe 旁边才存得住

from core.diagnostics import LOG_LEVELS
from core.providers import (CUSTOM, DRAFT_PROVIDERS, JEV_ENV, JEV_PROVIDERS, JUDGE_ENV,
                            LAYA_ENV, LEGACY, LLM_ENV, VISION_ENV, VISION_PROVIDERS,
                            normalize_laya_timeout)

_ROOT = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
         else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CONFIG = os.path.join(_ROOT, "config.json")
_DEFAULT_RELATIONSHIP = "romantic partners"
_DEFAULT_CONTEXT = 10
_DEFAULT_JEV = "openrouter"
_DEFAULT_DRAFT = "deepseek"
_DEFAULT_JUDGE_MODE = "jev_fallback"
_JUDGE_MODES = ("jev_fallback", "jev_only", "llm_only")
_AUTO_REPLY_SEND_KEYS = ("enter", "ctrl_enter")
WECHAT_IGNORED_CHATS = ("公众号", "订阅号", "服务号")
_SHARED_MEMORY_APPS = {"wechat": "douyin", "douyin": "wechat"}


def _peer_memory_app(app_key: str | None) -> str | None:
    """微信与抖音共用同一个联系人备注时，跨软件读取/同步记忆。"""
    key = (app_key or "wechat").strip().lower()
    return _SHARED_MEMORY_APPS.get(key)


def _read(name: str, default=None):
    """读 config.json 里的一个字段；每次都重新读文件，改设置不用重启进程。"""
    try:
        with open(_CONFIG, encoding="utf-8") as f:
            value = json.load(f).get(name)
    except (OSError, ValueError):
        return default
    return default if value is None else value

def relationship() -> str:
    return str(_read("relationship") or _DEFAULT_RELATIONSHIP)

def relationships(app_key: str | None = None) -> dict[str, str]:
    """每个会话单独设置的关系；key 是「软件:会话名」，只返回当前软件的条目。"""
    app_key = (app_key or "wechat").strip().lower()
    configs = _read("relationships", {})
    if not isinstance(configs, dict):
        return {}
    result: dict[str, str] = {}
    for key, value in configs.items():
        if not isinstance(key, str) or not isinstance(value, str) or not value.strip():
            continue
        raw_app, sep, raw_title = key.partition(":")
        if sep:
            if raw_app.strip().lower() != app_key:
                continue
            title = raw_title
        else:
            if app_key != "wechat":
                continue
            title = key
        title = normalize_chat_title(title)
        if title:
            result[title] = value.strip()
    return result

def relationship_for(title: str, app_key: str | None = None) -> str:
    """会话单独设置的关系优先，没设置时回落到全局默认关系。"""
    name = normalize_chat_title(title or "")
    if name:
        override = relationships(app_key).get(name, "")
        if not override:
            peer = _peer_memory_app(app_key)
            if peer:
                override = relationships(peer).get(name, "")
        if override:
            return override
    return relationship()

def set_relationship(title: str, text: str, app_key: str | None = None) -> None:
    """只更新一个会话的关系；空字符串表示删除单独设置、恢复使用默认关系。"""
    name = normalize_chat_title(title or "")
    if not name:
        return
    app_key = (app_key or "wechat").strip().lower()
    configs = dict(relationships(app_key))
    value = str(text or "").strip()
    if value:
        configs[name] = value
    else:
        configs.pop(name, None)
    all_configs = _read("relationships", {})
    all_configs = dict(all_configs) if isinstance(all_configs, dict) else {}
    # 保留其它软件的设置，只替换本软件的条目。
    for existing in list(all_configs):
        if not isinstance(existing, str):
            all_configs.pop(existing, None)
            continue
        raw_app, sep, _ = existing.partition(":")
        if (raw_app.strip().lower() == app_key) if sep else (app_key == "wechat"):
            all_configs.pop(existing, None)
    for chat_title, relationship_value in configs.items():
        all_configs[_auto_reply_key(chat_title, app_key)] = relationship_value
    peer = _peer_memory_app(app_key)
    if peer:
        peer_key = _auto_reply_key(name, peer)
        if value:
            all_configs[peer_key] = value
        else:
            all_configs.pop(peer_key, None)
        all_configs.pop(name, None)
    save(relationships_value=all_configs)

_DEFAULT_TARGET_RELATIONSHIP = "先自然了解，不急着推进；尊重对方节奏和边界"

def target_relationships(app_key: str | None = None) -> dict[str, str]:
    """每个会话单独设置的「目标关系」；只返回当前软件的条目。"""
    app_key = (app_key or "wechat").strip().lower()
    configs = _read("target_relationships", {})
    if not isinstance(configs, dict):
        return {}
    result: dict[str, str] = {}
    for key, value in configs.items():
        if not isinstance(key, str) or not isinstance(value, str) or not value.strip():
            continue
        raw_app, sep, raw_title = key.partition(":")
        if sep:
            if raw_app.strip().lower() != app_key:
                continue
            title = raw_title
        else:
            if app_key != "wechat":
                continue
            title = key
        title = normalize_chat_title(title)
        if title:
            result[title] = value.strip()
    return result

def target_relationship_for(title: str, app_key: str | None = None) -> str:
    """会话单独设置的目标关系优先，没设置时回落到通用默认目标。"""
    name = normalize_chat_title(title or "")
    if name:
        override = target_relationships(app_key).get(name, "")
        if not override:
            peer = _peer_memory_app(app_key)
            if peer:
                override = target_relationships(peer).get(name, "")
        if override:
            return override
    return _DEFAULT_TARGET_RELATIONSHIP

def set_target_relationship(title: str, text: str, app_key: str | None = None) -> None:
    """只更新一个会话的目标关系；空字符串表示删除单独设置、恢复使用默认目标。"""
    name = normalize_chat_title(title or "")
    if not name:
        return
    app_key = (app_key or "wechat").strip().lower()
    configs = dict(target_relationships(app_key))
    value = str(text or "").strip()
    if value:
        configs[name] = value
    else:
        configs.pop(name, None)
    all_configs = _read("target_relationships", {})
    all_configs = dict(all_configs) if isinstance(all_configs, dict) else {}
    for existing in list(all_configs):
        if not isinstance(existing, str):
            all_configs.pop(existing, None)
            continue
        raw_app, sep, _ = existing.partition(":")
        if (raw_app.strip().lower() == app_key) if sep else (app_key == "wechat"):
            all_configs.pop(existing, None)
    for chat_title, goal in configs.items():
        all_configs[_auto_reply_key(chat_title, app_key)] = goal
    peer = _peer_memory_app(app_key)
    if peer:
        peer_key = _auto_reply_key(name, peer)
        if value:
            all_configs[peer_key] = value
        else:
            all_configs.pop(peer_key, None)
        all_configs.pop(name, None)
    save(target_relationships_value=all_configs)

def _key_info_store() -> dict:
    value = _read("key_info", {})
    return dict(value) if isinstance(value, dict) else {}

def _key_info_entry(configs: dict, name: str, app_key: str) -> dict:
    value = configs.get(_auto_reply_key(name, app_key))
    if value is None and app_key == "wechat":
        value = configs.get(name)
    if not isinstance(value, dict):
        # 兼容旧数据：昵称里可能带不可见字符，规范化后按会话名再找一次。
        wanted = normalize_chat_title(name)
        value = {}
        for stored_key, stored_value in configs.items():
            if not isinstance(stored_key, str) or not isinstance(stored_value, dict):
                continue
            raw_app, sep, raw_title = stored_key.partition(":")
            if sep:
                if raw_app.strip().lower() != app_key:
                    continue
                title = raw_title
            else:
                if app_key != "wechat":
                    continue
                title = stored_key
            if normalize_chat_title(title) == wanted:
                value = stored_value
                break
    if not isinstance(value, dict):
        value = {}
    return {field: str(value.get(field) or "").strip() for field in ("age", "birthday", "notes")}

def _merge_key_info_entries(primary: dict, secondary: dict) -> dict:
    """以当前软件为主，缺失字段与备注从另一个软件补齐，不覆盖用户填写的内容。"""
    result = {
        "age": primary.get("age") or secondary.get("age") or "",
        "birthday": primary.get("birthday") or secondary.get("birthday") or "",
        "notes": primary.get("notes") or "",
    }
    extra = secondary.get("notes") or ""
    if extra and extra != result["notes"]:
        for part in re.split(r"[；;]", extra):
            part = part.strip()
            if part and part not in result["notes"]:
                result["notes"] = ((result["notes"] + "；") if result["notes"] else "") + part
    result["notes"] = result["notes"][:300]
    return result

def key_info_for(title: str, app_key: str | None = None) -> dict:
    """用户记得的对方关键信息（年龄 / 生日 / 备注）；只对本机当前用户可见。"""
    name = normalize_chat_title(title or "")
    if not name:
        return {"age": "", "birthday": "", "notes": ""}
    app_key = (app_key or "wechat").strip().lower()
    configs = _key_info_store()
    primary = _key_info_entry(configs, name, app_key)
    peer = _peer_memory_app(app_key)
    if peer:
        return _merge_key_info_entries(primary, _key_info_entry(configs, name, peer))
    return primary

def set_key_info(title: str, age: str = "", birthday: str = "", notes: str = "",
                 app_key: str | None = None) -> None:
    """保存单个会话的关键信息；三项都为空时移除这个会话的条目。"""
    name = normalize_chat_title(title or "")
    if not name:
        return
    app_key = (app_key or "wechat").strip().lower()
    configs = _key_info_store()
    # 兼容旧的无前缀微信键，统一迁移到带前缀的新键。
    configs.pop(name, None)
    value = {"age": str(age or "").strip(), "birthday": str(birthday or "").strip(),
             "notes": str(notes or "").strip()}
    keys = [_auto_reply_key(name, app_key)]
    peer = _peer_memory_app(app_key)
    if peer:
        keys.append(_auto_reply_key(name, peer))
    for key in keys:
        configs.pop(key, None)
    if any(value.values()):
        for key in keys:
            configs[key] = dict(value)
    save(key_info_value=configs)

def key_info_gaps(title: str, app_key: str | None = None) -> list[str]:
    """还没有记住的基本项，供回答后向用户追问；不把空白当已知。"""
    info = key_info_for(title, app_key)
    return [label for field, label in (("age", "年龄"), ("birthday", "生日")) if not info[field]]

def weather_enabled() -> bool:
    """生成建议时是否参考对方所在地天气；默认开启。"""
    return bool(_read("weather_enabled", True))


def weather_city() -> str:
    """备用天气城市；对方消息/朋友圈无法识别城市时使用；空字符串表示不查询。"""
    return str(_read("weather_city", "") or "").strip()


def window_size() -> tuple[int, int]:
    """上次拖动保存的助手窗口尺寸；缺失/脏数据回 0，由界面使用默认尺寸。"""
    def one(name):
        try:
            return max(0, int(_read(name, 0) or 0))
        except (TypeError, ValueError):
            return 0
    return one("window_width"), one("window_height")

def context() -> int:
    """参考上下文条数：起草和判断各看最近多少条消息。3~120，缺失/脏数据一律退默认值。"""
    try:
        n = int(_read("context", _DEFAULT_CONTEXT))
    except (TypeError, ValueError):
        return _DEFAULT_CONTEXT
    return max(3, min(120, n))

def style() -> str:
    """用户自己描述的说话风格（可选，自由文本），只喂给起草模型。默认空 = 只照着最近的消息模仿。"""
    return str(_read("style") or "")

def emoji_enabled() -> bool:
    """候选回复、开场和换话题文案是否允许适量使用 emoji，默认开启。"""
    return bool(_read("emoji_enabled", True))

def jev_provider() -> str:
    """判断模型来源：OpenRouter（默认）、TypeSafe 或 OpenAI Decisions。"""
    v = _read("jev_provider")
    return v if v in JEV_PROVIDERS else _DEFAULT_JEV

def jev_model(provider: str | None = None) -> str:
    """判断模型 id；空 = 用该来源的默认模型。"""
    provider = provider or jev_provider()
    field = "laya_model" if provider == "laya" else "jev_model"
    return str(_read(field) or "") or JEV_PROVIDERS[provider].default

def jev_base_url(provider: str | None = None) -> str:
    provider = provider or jev_provider()
    if provider == "laya":
        return str(_read("laya_base_url") or JEV_PROVIDERS[provider].base).strip()
    return str(_read("jev_base_url") or "").strip()

def laya_timeout() -> int:
    return normalize_laya_timeout(_read("laya_timeout_seconds"))

def judge_mode() -> str:
    value = str(_read("judge_mode") or _DEFAULT_JUDGE_MODE)
    return value if value in _JUDGE_MODES else _DEFAULT_JUDGE_MODE

def judge_reuse_draft() -> bool:
    return bool(_read("judge_reuse_draft", True))

def judge_provider() -> str:
    value = _read("judge_provider")
    return value if value in DRAFT_PROVIDERS else _DEFAULT_DRAFT

def judge_model() -> str:
    return str(_read("judge_model") or "") or DRAFT_PROVIDERS[judge_provider()].default

def judge_base_url() -> str:
    return str(_read("judge_base_url") or "") if judge_provider() in CUSTOM else ""

def draft_provider() -> str:
    """起草走哪家（见 core/providers.DRAFT_PROVIDERS）。老配置里的 openrouter/deepseek 照样认。"""
    v = _read("draft_provider")
    return v if v in DRAFT_PROVIDERS else _DEFAULT_DRAFT

def draft_provider_name() -> str:
    return DRAFT_PROVIDERS[draft_provider()].name

def draft_model() -> str:
    """起草模型 id；空 = 用该来源的默认模型（有的来源没有默认，那就得自己选）。"""
    return str(_read("draft_model") or "") or DRAFT_PROVIDERS[draft_provider()].default

def draft_base_url() -> str:
    """自定义来源的 Base URL；其余来源用表里的，这里返回空。"""
    return str(_read("draft_base_url") or "") if draft_provider() in CUSTOM else ""

def media_mode() -> str:
    value = _read("media_mode", "ocr")
    return value if value in ("ocr", "vision", "hybrid") else "ocr"


def vision_upload() -> bool:
    return bool(_read("vision_upload", False))


def vision_provider() -> str:
    value = _read("vision_provider", "sensenova")
    return value if value in VISION_PROVIDERS else "sensenova"


def vision_model() -> str:
    return str(_read("vision_model") or "") or VISION_PROVIDERS[vision_provider()].default


def vision_base_url() -> str:
    return str(_read("vision_base_url") or "") if vision_provider() in CUSTOM else ""


def vision_key() -> str:
    return _get_key(VISION_ENV)


def vision_config() -> dict:
    return {"provider": vision_provider(), "model": vision_model(),
            "base_url": vision_base_url(), "api_key": vision_key(), "mode": media_mode()}


def reply_target() -> bool:
    """群聊指定回复对象：开了才在界面上选回复给谁、才把对象喂给模型。默认关。"""
    return bool(_read("reply_target", False))

def thinking() -> bool:
    """起草时是否开思考模式：慢且贵，默认关。只有 DeepSeek / OpenRouter / Anthropic / Gemini 吃它。"""
    return bool(_read("thinking", False))

def check_update() -> bool:
    """启动时要不要去 GitHub 查一次最新版本号：默认开，只出这一次网，设置里能关。"""
    return bool(_read("check_update", True))

def always_on_top() -> bool:
    """助手窗口是否固定在其他窗口上方。默认开；用户可在标题栏或设置里切换。"""
    return bool(_read("always_on_top", True))

def debug_view() -> bool:
    """调试视图：另开一个窗口实时画识别框。默认关，开了子进程才往队列里送帧。"""
    return bool(_read("debug_view", False))

def logging_enabled() -> bool:
    value = _read("logging_enabled", True)
    return value if isinstance(value, bool) else True

def logging_level() -> str:
    value = str(_read("logging_level", "INFO") or "INFO").strip().upper()
    return value if value in LOG_LEVELS else "INFO"

def auto_switch() -> bool:
    return bool(_read("auto_switch", False))

def only_authorized_switch() -> bool:
    """自动切换时只处理已授权（auto_reply_chats 启用）的会话，不碰其他未读。"""
    return bool(_read("only_authorized_switch", False))

def analysis_enabled() -> bool:
    return bool(_read("analysis_enabled", True))

def send_enabled() -> bool:
    return bool(_read("send_enabled", False))

def message_db_path() -> str:
    return os.path.join(_ROOT, "messages.sqlite3")

def normalize_chat_title(title: str) -> str:
    text = str(title or "")
    for char in ("\u200b", "\u200c", "\u200d", "\ufeff"):
        text = text.replace(char, "")
    return " ".join(text.split())

def ignored_chats(app_key: str | None = None) -> list[str]:
    configs = _read("ignored_chats", {})
    values = configs.get((app_key or "wechat").strip().lower(), []) if isinstance(configs, dict) else []
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(normalize_chat_title(value) for value in values
                              if isinstance(value, str) and value.strip()))

def is_ignored_chat(title: str, app_key: str | None = None) -> bool:
    """只匹配完整会话名；内置微信入口容忍 OCR 字间空白，不做相似度或子串匹配。"""
    app_key = (app_key or "wechat").strip().lower()
    name = normalize_chat_title(title)
    return (app_key == "wechat" and name.replace(" ", "") in WECHAT_IGNORED_CHATS
            or name in ignored_chats(app_key))

def _auto_reply_key(title: str, app_key: str | None = None) -> str:
    return f"{(app_key or 'wechat').strip().lower()}:{title.strip()}"

def auto_reply_config(title: str, app_key: str | None = None) -> dict:
    """按聊天软件和 OCR 会话名读取配置；enabled 是分析白名单，auto_reply 是独立的自动回复开关。"""
    title = title.strip()
    app_key = (app_key or "wechat").strip().lower()
    configs = _read("auto_reply_chats", {})
    canonical = _auto_reply_key(title, app_key)
    value = configs.get(canonical) if isinstance(configs, dict) and title else None
    if value is None and app_key == "wechat" and isinstance(configs, dict):
        value = configs.get(title)
    if value is True:
        value = {"enabled": True}
    if not isinstance(value, dict):
        value = {}
    permissions = _read("auto_reply_permissions", {})
    permissions = permissions if isinstance(permissions, dict) else {}
    send_key = value.get("send_key")
    if send_key not in _AUTO_REPLY_SEND_KEYS:
        send_key = "enter"
    return {"enabled": bool(value.get("enabled", False)), "send_key": send_key,
            "confirmed": bool(value.get("confirmed", False)),
            # 旧版配置没有这个独立开关：沿用旧的授权状态，避免升级后老会话突然不发；
            # 新加入白名单的会话由 set_whitelist 显式写成关闭。
            "auto_reply": bool(permissions.get(canonical, value.get("enabled", False)))}

def auto_reply_enabled(title: str, app_key: str | None = None) -> bool:
    return auto_reply_config(title, app_key)["enabled"]

def auto_reply_allowed(title: str, app_key: str | None = None) -> bool:
    """该会话是否被用户授权自动发送；与是否加入分析白名单相互独立。"""
    return auto_reply_config(title, app_key)["auto_reply"]

def set_auto_reply(title: str, enabled: bool, send_key: str = "enter", app_key: str | None = None,
                   *, confirmed: bool | None = None) -> None:
    """兼容旧接口：同时更新分析白名单和独立自动回复权限。"""
    title = title.strip()
    if not title:
        return
    configs = _read("auto_reply_chats", {})
    configs = dict(configs) if isinstance(configs, dict) else {}
    permissions = _read("auto_reply_permissions", {})
    permissions = dict(permissions) if isinstance(permissions, dict) else {}
    current = auto_reply_config(title, app_key)
    configs[_auto_reply_key(title, app_key)] = {
        "enabled": bool(enabled),
        "send_key": send_key if send_key in _AUTO_REPLY_SEND_KEYS else "enter",
        "confirmed": current["confirmed"] if confirmed is None else bool(confirmed),
    }
    permissions[_auto_reply_key(title, app_key)] = bool(enabled)
    save(auto_reply_chats_value=configs, auto_reply_permissions_value=permissions)

def set_auto_reply_permission(title: str, allowed: bool, send_key: str | None = None,
                              app_key: str | None = None, *, confirmed: bool | None = None) -> None:
    """只切独立自动回复开关；不改变该会话的分析白名单状态。"""
    title = normalize_chat_title(title)
    if not title:
        return
    current = auto_reply_config(title, app_key)
    key = _auto_reply_key(title, app_key)
    configs = _read("auto_reply_chats", {})
    configs = dict(configs) if isinstance(configs, dict) else {}
    permissions = _read("auto_reply_permissions", {})
    permissions = dict(permissions) if isinstance(permissions, dict) else {}
    # 保留旧键的 enabled，同时把发送键/确认状态写入规范键。
    configs[key] = {
        "enabled": current["enabled"],
        "send_key": send_key if send_key in _AUTO_REPLY_SEND_KEYS else current["send_key"],
        "confirmed": current["confirmed"] if confirmed is None else bool(confirmed),
    }
    permissions[key] = bool(allowed)
    save(auto_reply_chats_value=configs, auto_reply_permissions_value=permissions)

def whitelist_chats(app_key: str | None = None) -> list[str]:
    """当前已启用的分析白名单（按会话级 enabled 判断，供界面回显）。"""
    app_key = (app_key or "wechat").strip().lower()
    configs = _read("auto_reply_chats", {})
    if not isinstance(configs, dict):
        return []
    titles: dict[str, None] = {}
    for key, value in configs.items():
        if not isinstance(key, str):
            continue
        raw_app, sep, raw_title = key.partition(":")
        if sep:
            if raw_app.strip().lower() != app_key:
                continue
            title = raw_title
        else:
            if app_key != "wechat":
                continue
            title = key
        enabled = bool(value.get("enabled")) if isinstance(value, dict) else bool(value)
        title = normalize_chat_title(title)
        if enabled and title:
            titles[title] = None
    return list(titles)

def set_whitelist(titles: list[str], app_key: str | None = None) -> None:
    """整体替换某聊天软件的启用白名单；其它软件和已有会话的发送键/确认状态保持不变。"""
    app_key = (app_key or "wechat").strip().lower()
    wanted = {normalize_chat_title(title) for title in titles
              if isinstance(title, str) and title.strip()}
    configs = _read("auto_reply_chats", {})
    configs = dict(configs) if isinstance(configs, dict) else {}
    permissions = _read("auto_reply_permissions", {})
    permissions = dict(permissions) if isinstance(permissions, dict) else {}
    for key, value in list(configs.items()):
        if not isinstance(key, str):
            continue
        raw_app, sep, raw_title = key.partition(":")
        if sep:
            if raw_app.strip().lower() != app_key:
                continue
            title = raw_title
        else:
            if app_key != "wechat":
                continue
            title = key
        if sep and normalize_chat_title(title) in wanted:
            continue
        if isinstance(value, dict):
            entry = dict(value)
            entry["enabled"] = False
        else:
            entry = {"enabled": False, "send_key": "enter", "confirmed": False}
        configs[key] = entry
        permissions[key] = False
    for title in wanted:
        existing = auto_reply_config(title, app_key)
        canonical = _auto_reply_key(title, app_key)
        configs[canonical] = {
            "enabled": True,
            "send_key": existing["send_key"],
            "confirmed": existing["confirmed"],
        }
        if canonical not in permissions:
            permissions[canonical] = bool(existing["auto_reply"])
    save(auto_reply_chats_value=configs, auto_reply_permissions_value=permissions)

def _read_env(env_name: str) -> str:
    """进程环境优先；没有就读注册表并带进进程环境，之后 core/ 里按 os.environ 读就有了。"""
    v = os.environ.get(env_name, "").strip()
    if not v:
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                v = str(winreg.QueryValueEx(k, env_name)[0]).strip()
        except Exception:  # 非 Windows / 没这个值
            v = ""
        if v:
            os.environ[env_name] = v
    return v

def _get_key(env_name: str) -> str:
    """新名字空着就退回老版本按来源存的变量（下次保存会抄进新的）。"""
    legacy = LEGACY.get(env_name)
    return _read_env(env_name) or (_read_env(legacy) if legacy else "")

def _set_key(env_name: str, value: str) -> None:
    """只写进程环境 + HKCU\\Environment，不写任何文件。"""
    os.environ[env_name] = value
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, env_name, 0, winreg.REG_SZ, value)
    except Exception:
        pass  # 非 Windows（本机 Mac 开发）走不到，忽略


def _notify_env() -> None:
    """告诉别的进程环境变量变了。不能用 SendMessageTimeout 对 HWND_BROADCAST：
    它会逐个窗口等回复，超时 5 秒还按窗口数累加，保存按钮在界面线程上就卡死。
    SendNotifyMessage 把消息交出去就返回。"""
    try:
        fn = ctypes.windll.user32.SendNotifyMessageW
        fn.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p)
        fn.restype = ctypes.c_int
        fn(0xFFFF, 0x001A, 0, "Environment")  # HWND_BROADCAST, WM_SETTINGCHANGE
    except Exception:
        pass

def jev_key() -> str:
    """判断那把 key，两家来源共用。"""
    return _get_key(JEV_ENV)

def laya_key() -> str:
    """本地服务鉴权可选，独立保存，不回退到官方 Jev 密钥。"""
    return _get_key(LAYA_ENV)

def has_jev_key() -> bool:
    return bool(jev_key())

def judge_key() -> str:
    return _get_key(JUDGE_ENV)

def has_judge_key() -> bool:
    return bool(judge_key())

def llm_key() -> str:
    """起草那把 key，所有语言模型来源共用。"""
    return _get_key(LLM_ENV)

def has_llm_key() -> bool:
    return bool(llm_key())

def general_judge_config() -> dict:
    if judge_reuse_draft():
        return {"provider": draft_provider(), "model": draft_model(),
                "base_url": draft_base_url(), "api_key": llm_key()}
    return {"provider": judge_provider(), "model": judge_model(),
            "base_url": judge_base_url(), "api_key": judge_key()}

def models_ready() -> bool:
    if not has_llm_key() or not draft_model():
        return False
    mode = judge_mode()
    if jev_provider() == "laya":
        laya_key()  # 从注册表恢复可选的本地鉴权密钥，供 core 请求层读取。
        jev_ready = bool(jev_model() and jev_base_url())
    else:
        jev_ready = has_jev_key() and bool(jev_model())
    generic = general_judge_config()
    generic_ready = bool(generic["api_key"] and generic["model"])
    return ((mode == "jev_only" and jev_ready)
            or (mode == "llm_only" and generic_ready)
            or (mode == "jev_fallback" and jev_ready and generic_ready))

has_key = models_ready

def save(relationship_text: str | None = None, context_n: int | None = None, *,
         jev_provider_text: str | None = None, jev_key_text: str | None = None,
         jev_model_text: str | None = None, jev_base_url_text: str | None = None,
         laya_timeout_seconds: int | None = None, judge_mode_text: str | None = None,
         judge_reuse_draft_on: bool | None = None, judge_provider_text: str | None = None,
         judge_key_text: str | None = None, judge_model_text: str | None = None,
         judge_base_url_text: str | None = None, draft_provider_text: str | None = None,
         llm_key_text: str | None = None, draft_model_text: str | None = None,
         draft_base_url_text: str | None = None, reply_target_on: bool | None = None,
         style_text: str | None = None, emoji_on: bool | None = None,
         thinking_on: bool | None = None,
         check_update_on: bool | None = None, debug_view_on: bool | None = None,
         logging_enabled_on: bool | None = None, logging_level_text: str | None = None,
         always_on_top_on: bool | None = None,
         auto_switch_on: bool | None = None, only_authorized_switch_on: bool | None = None,
         auto_reply_chats_value: dict | None = None,
         auto_reply_permissions_value: dict | None = None,
         ignored_chats_value: list[str] | None = None,
         analysis_enabled_on: bool | None = None, send_enabled_on: bool | None = None,
         media_mode_text: str | None = None, vision_upload_on: bool | None = None,
         vision_provider_text: str | None = None, vision_key_text: str | None = None,
         vision_model_text: str | None = None, vision_base_url_text: str | None = None,
         relationships_value: dict | None = None, key_info_value: dict | None = None,
         target_relationships_value: dict | None = None,
         weather_enabled_on: bool | None = None, weather_city_text: str | None = None,
         window_width_value: int | None = None, window_height_value: int | None = None) -> None:
    """每个参数为空/None = 保留当前值。密钥只写进程环境 + HKCU\\Environment。"""
    jev = jev_provider_text if jev_provider_text in JEV_PROVIDERS else jev_provider()
    judge = judge_provider_text if judge_provider_text in DRAFT_PROVIDERS else judge_provider()
    draft = draft_provider_text if draft_provider_text in DRAFT_PROVIDERS else draft_provider()
    # 没重填就把老变量里的值抄进新名字，迁移一次性做完（_get_key 已经退回读过老的了）
    wrote_key = False
    for env, typed in ((LAYA_ENV if jev == "laya" else JEV_ENV, jev_key_text), (JUDGE_ENV, judge_key_text),
                       (LLM_ENV, llm_key_text), (VISION_ENV, vision_key_text)):
        value = typed or ("" if _read_env(env) else _get_key(env))
        if value:
            _set_key(env, value)
            wrote_key = True
    if wrote_key:
        _notify_env()
    n = context() if context_n is None else max(3, min(120, int(context_n)))
    # 空串 = 清掉，None = 原样留着（读原始字段，别读补过默认值的那个）
    keep = lambda new, name: str(_read(name) or "") if new is None else str(new).strip()
    flag = lambda new, now: now() if new is None else bool(new)
    ignored = _read("ignored_chats", {})
    ignored = dict(ignored) if isinstance(ignored, dict) else {}
    key_info = _read("key_info", {})
    key_info = dict(key_info) if isinstance(key_info, dict) else {}
    if ignored_chats_value is not None:
        ignored["wechat"] = list(dict.fromkeys(normalize_chat_title(value) for value in ignored_chats_value
                                              if isinstance(value, str) and value.strip()))
    # 整个 dict 必须在 open(..., "w") **之前**拼好：open 一上来就把文件截断，
    # 之后再 _read() 读到的是空文件，None 那几项就不是「保留」而是被清空了。
    data = {
        # 关系为空 = 只改别的开关（调试视图那种单项保存），别把它写没了
        "relationship": relationship_text or relationship(),
        "relationships": (dict(_read("relationships", {})) if relationships_value is None
                          else dict(relationships_value)),
        "target_relationships": (dict(_read("target_relationships", {})) if target_relationships_value is None
                                 else dict(target_relationships_value)),
        "context": n,
        "style": keep(style_text, "style"),
        "emoji_enabled": flag(emoji_on, emoji_enabled),
        "jev_provider": jev,
        "jev_model": keep(jev_model_text if jev != "laya" else None, "jev_model"),
        "jev_base_url": keep(jev_base_url_text if jev != "laya" else None, "jev_base_url"),
        "laya_model": keep(jev_model_text if jev == "laya" else None, "laya_model"),
        "laya_base_url": keep(jev_base_url_text if jev == "laya" else None, "laya_base_url"),
        "laya_timeout_seconds": (laya_timeout() if laya_timeout_seconds is None
                                 else normalize_laya_timeout(laya_timeout_seconds)),
        "judge_mode": (judge_mode_text if judge_mode_text in _JUDGE_MODES else judge_mode()),
        "judge_reuse_draft": flag(judge_reuse_draft_on, judge_reuse_draft),
        "judge_provider": judge, "judge_model": keep(judge_model_text, "judge_model"),
        "judge_base_url": keep(judge_base_url_text, "judge_base_url"),
        "draft_provider": draft, "draft_model": keep(draft_model_text, "draft_model"),
        "draft_base_url": keep(draft_base_url_text, "draft_base_url"),
        "media_mode": media_mode_text if media_mode_text in ("ocr", "vision", "hybrid") else media_mode(),
        "vision_upload": flag(vision_upload_on, vision_upload),
        "vision_provider": vision_provider_text if vision_provider_text in VISION_PROVIDERS else vision_provider(),
        "vision_model": keep(vision_model_text, "vision_model"),
        "vision_base_url": keep(vision_base_url_text, "vision_base_url"),
        "reply_target": flag(reply_target_on, reply_target),
        "thinking": flag(thinking_on, thinking),
        "check_update": flag(check_update_on, check_update),
        "debug_view": flag(debug_view_on, debug_view),
        "logging_enabled": flag(logging_enabled_on, logging_enabled),
        "logging_level": (logging_level_text.strip().upper()
                          if isinstance(logging_level_text, str) and logging_level_text.strip().upper() in LOG_LEVELS
                          else logging_level()),
        "always_on_top": flag(always_on_top_on, always_on_top),
        "auto_switch": flag(auto_switch_on, auto_switch),
        "only_authorized_switch": flag(only_authorized_switch_on, only_authorized_switch),
        "analysis_enabled": flag(analysis_enabled_on, analysis_enabled),
        "send_enabled": flag(send_enabled_on, send_enabled),
        "ignored_chats": ignored,
        "auto_reply_chats": (_read("auto_reply_chats", {}) if auto_reply_chats_value is None
                              else auto_reply_chats_value),
        "auto_reply_permissions": (_read("auto_reply_permissions", {}) if auto_reply_permissions_value is None
                                  else auto_reply_permissions_value),
        "key_info": key_info if key_info_value is None else dict(key_info_value),
        "weather_enabled": flag(weather_enabled_on, weather_enabled),
        "weather_city": (str(_read("weather_city", "") or "").strip()
                         if weather_city_text is None else str(weather_city_text).strip()[:60]),
        "window_width": int(_read("window_width", 0) or 0) if window_width_value is None else max(320, min(1600, int(window_width_value))),
        "window_height": int(_read("window_height", 0) or 0) if window_height_value is None else max(400, min(1600, int(window_height_value))),
    }
    with open(_CONFIG, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
