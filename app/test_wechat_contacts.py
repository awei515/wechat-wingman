# -*- coding: utf-8 -*-
"""WeFlow 联系人库只读解析测试（全部使用临时库，不接触真实聊天数据）。"""
from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import wechat_contacts


def _lock_value(plain: str, secret: str) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    salt = os.urandom(16)
    iv = os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000).derive(
        secret.encode("utf-8"))
    # WeFlow 把 GCM 的 tag 放在密文前面：salt(16) + iv(12) + tag(16) + ciphertext
    encrypted = AESGCM(key).encrypt(iv, plain.encode("utf-8"), None)
    ciphertext, tag = encrypted[:-16], encrypted[-16:]
    return "lock:" + base64.b64encode(salt + iv + tag + ciphertext).decode("ascii")


class WeFlowContactFixture:
    """在临时目录里创建一个用临时密钥加密的 SQLCipher 联系人库与配置。"""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self.db_path = self.root / "contact.db"
        self.config_path = self.root / "config.json"
        self.key_hex = os.urandom(32).hex()
        self.salt_hex = os.urandom(16).hex()
        self._create_db()
        self.config_path.write_text(json.dumps({
            "contactDbPath": str(self.db_path),
            "contactKey": _lock_value(self.key_hex, wechat_contacts._lock_secret()),
            "contactSalt": self.salt_hex,
        }), encoding="utf-8")

    def _create_db(self):
        import sqlcipher3.dbapi2 as sqlcipher

        connection = sqlcipher.connect(str(self.db_path))
        connection.execute("PRAGMA key = \"x'%s%s'\"" % (self.key_hex, self.salt_hex))
        connection.execute(
            "CREATE TABLE contact ("
            "username TEXT, nick_name TEXT, alias TEXT, remark TEXT, delete_flag INTEGER)"
        )
        connection.execute(
            "INSERT INTO contact VALUES (?, ?, ?, ?, ?)",
            ("wxid_alice", "爱丽丝", "alice_gg", "客户备注", 0),
        )
        connection.commit()
        connection.close()


class WeChatContactsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fixture = WeFlowContactFixture(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_lock_value_roundtrip_and_plain_values(self):
        secret = wechat_contacts._lock_secret()
        locked = _lock_value("abc123", secret)
        with mock.patch.object(wechat_contacts, "_lock_secret", return_value=secret):
            self.assertEqual(wechat_contacts.decrypt_lock(locked), "abc123")
        self.assertEqual(wechat_contacts.decrypt_lock("plain"), "plain")
        with self.assertRaises(wechat_contacts.ContactDBError):
            wechat_contacts.decrypt_lock("lock:not-base64")

    def test_identity_queries_use_nickname_and_alias_only_once(self):
        self.assertEqual(
            wechat_contacts.identity_queries("Alice", "alice"),
            [{"label": "微信昵称", "value": "Alice"}],
        )
        self.assertEqual(
            wechat_contacts.identity_queries("  ", "alice_gg"),
            [{"label": "微信号", "value": "alice_gg"}],
        )
        self.assertEqual(wechat_contacts.identity_queries("", ""), [])

    def test_resolve_identity_reads_nickname_and_alias_without_remark(self):
        identity = wechat_contacts.resolve_identity("wxid_alice", self.fixture.config_path)
        self.assertEqual(identity["nick_name"], "爱丽丝")
        self.assertEqual(identity["alias"], "alice_gg")
        self.assertEqual(identity["username"], "wxid_alice")
        self.assertEqual(identity["queries"], [
            {"label": "微信昵称", "value": "爱丽丝"},
            {"label": "微信号", "value": "alice_gg"},
        ])
        self.assertNotIn("客户备注", json.dumps(identity, ensure_ascii=False))

    def test_deleted_or_missing_contact_is_an_error(self):
        with self.assertRaises(wechat_contacts.ContactDBError):
            wechat_contacts.resolve_identity("wxid_nobody", self.fixture.config_path)
        with self.assertRaises(wechat_contacts.ContactDBError):
            wechat_contacts.resolve_identity("", self.fixture.config_path)

    def test_missing_config_or_db_is_an_error(self):
        missing = Path(self._tmp.name) / "missing.json"
        with self.assertRaises(wechat_contacts.ContactDBError):
            wechat_contacts.resolve_identity("wxid_alice", missing)
        data = json.loads(self.fixture.config_path.read_text(encoding="utf-8"))
        data["contactDbPath"] = str(Path(self._tmp.name) / "gone.db")
        self.fixture.config_path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(wechat_contacts.ContactDBError):
            wechat_contacts.resolve_identity("wxid_alice", self.fixture.config_path)


if __name__ == "__main__":
    unittest.main()
