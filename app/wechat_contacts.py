# -*- coding: utf-8 -*-
"""只读查找 WeFlow 联系人库里的微信昵称和微信号。

WeFlow 的 contact.db 是 SQLCipher 加密库，配置保存在 ``~/.weflow-cli/config.json``。
本模块只做 SELECT，使用只读 URI 打开，不复制或修改原始数据库；读取出的备注
（remark）不参与 Sherlock 查询，仅返回给界面用于显示会话标题映射。
"""
from __future__ import annotations

import base64
import json
import os
import socket
import string
from pathlib import Path

_CONFIG = Path.home() / ".weflow-cli" / "config.json"


class ContactDBError(RuntimeError):
    """联系人库缺失、密钥失效或无法读取。"""


def _sqlcipher():
    try:
        import sqlcipher3.dbapi2 as sqlcipher
    except ImportError as exc:
        raise ContactDBError("缺少 sqlcipher3 依赖，请安装 requirements.txt 后重试。") from exc
    return sqlcipher


def _machine_username() -> str:
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except Exception:
        return os.environ.get("USERNAME") or os.environ.get("USER") or ""


def _lock_secret() -> str:
    """与 WeFlow CLI 相同的本机密钥派生口令。"""
    return f"{socket.gethostname()}-{_machine_username()}-weflow-cli"


def decrypt_lock(value: str) -> str:
    """解密 WeFlow config 中 ``lock:`` 前缀的值；普通值原样返回。"""
    value = str(value or "")
    if not value.startswith("lock:"):
        return value
    try:
        from cryptography.hazmat.backends import default_backend
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

        raw = base64.b64decode(value[5:], validate=True)
        if len(raw) < 45:
            raise ValueError("short lock payload")
        salt, iv, tag, ciphertext = raw[:16], raw[16:28], raw[28:44], raw[44:]
        key = PBKDF2HMAC(
            algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000,
            backend=default_backend(),
        ).derive(_lock_secret().encode("utf-8"))
        return AESGCM(key).decrypt(iv, ciphertext + tag, None).decode("utf-8")
    except Exception as exc:
        raise ContactDBError(
            "无法解密 WeFlow 联系人库密钥；请重新运行 weflow-cli dbkey --scan --save。"
        ) from exc


def _load_config(config_path: str | os.PathLike | None = None) -> dict:
    path = Path(config_path).expanduser() if config_path else _CONFIG
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ContactDBError("未找到 WeFlow 配置，请先运行 weflow-cli dbkey --scan --save。") from exc
    except Exception as exc:
        raise ContactDBError("无法读取 WeFlow 配置。") from exc
    if not isinstance(data, dict):
        raise ContactDBError("WeFlow 配置格式不正确。")
    return data


def _hex(value: str, name: str) -> str:
    text = str(value or "").strip()
    if not text or any(ch not in string.hexdigits for ch in text):
        raise ContactDBError(f"WeFlow 联系人库 {name} 缺失或格式不正确。")
    return text


def _text(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value or "")


def identity_queries(nick_name: str, alias: str) -> list[dict]:
    """返回用于 Sherlock 的目标词；只接受微信昵称和微信号，不用备注。"""
    queries: list[dict] = []
    seen: set[str] = set()
    for label, value in (("微信昵称", nick_name), ("微信号", alias)):
        text = _text(value).strip()
        folded = text.casefold()
        if text and folded not in seen:
            seen.add(folded)
            queries.append({"label": label, "value": text})
    return queries


def resolve_identity(username: str, config_path: str | os.PathLike | None = None) -> dict:
    """按 wxid 读取联系人的昵称与微信号，返回检索词和展示信息。

    任何失败都会抛出 :class:`ContactDBError`；调用方不应回退到会话备注/显示名。
    """
    username = str(username or "").strip()
    if not username:
        raise ContactDBError("无法确定该会话联系人的 wxid。")
    config = _load_config(config_path)
    db_path = Path(str(config.get("contactDbPath") or "")).expanduser()
    if not str(db_path) or not db_path.is_file():
        raise ContactDBError("未找到 WeFlow 联系人库，请重新运行 weflow-cli dbkey --scan --save。")
    key = _hex(decrypt_lock(config.get("contactKey")), "密钥")
    salt = _hex(config.get("contactSalt"), "盐值")
    sqlcipher = _sqlcipher()
    uri = db_path.resolve().as_uri() + "?mode=ro"
    connection = None
    try:
        connection = sqlcipher.connect(uri, uri=True, timeout=2.0)
        connection.execute("PRAGMA key = \"x'%s%s'\"" % (key, salt))
        connection.execute("PRAGMA query_only = ON")
        row = connection.execute(
            "SELECT nick_name, alias FROM contact "
            "WHERE username = ? AND delete_flag = 0 LIMIT 1",
            (username,),
        ).fetchone()
    except Exception as exc:
        raise ContactDBError("无法只读打开 WeFlow 联系人库；请重新运行 weflow-cli dbkey --scan --save。") from exc
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
    if not row:
        raise ContactDBError("WeFlow 联系人库中没有找到这个会话联系人。")
    nick_name, alias = (_text(row[0]).strip(), _text(row[1]).strip())
    queries = identity_queries(nick_name, alias)
    return {
        "username": username,
        "nick_name": nick_name,
        "alias": alias,
        "queries": queries,
    }
