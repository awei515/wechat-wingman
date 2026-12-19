import json
import unittest
from unittest.mock import patch

from app import cn_lookup


class _Response:
    def __init__(self, payload=b""):
        self.payload = payload

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class CnLookupTests(unittest.TestCase):
    def test_weibo_requires_exact_screen_name_and_builds_profile_link(self):
        calls = []

        def fake_open(request, opener=None):
            calls.append(request.full_url)
            if "genvisitor2" in request.full_url:
                body = "visitor_gray_callback(" + json.dumps({"data": {"sub": "s", "subp": "p"}}) + ");"
                return _Response(body.encode("utf-8"))
            return _Response(_json_bytes({"data": {"user": {"screen_name": "Alice", "idstr": "123"}}}))

        with patch.object(cn_lookup, "_open", side_effect=fake_open):
            found = cn_lookup._lookup_weibo("alice")
        self.assertEqual(found, [{"site": "微博", "url": "https://weibo.com/u/123"}])
        self.assertEqual(len(calls), 2)
        self.assertIn("screen_name=alice", calls[1])

    def test_weibo_no_user_or_name_mismatch_returns_empty(self):
        for payload in (
            {"user": {}, "message": "该昵称当前没有人使用"},
            {"data": {"user": {"screen_name": "SomeoneElse", "idstr": "9"}}},
        ):
            def fake_open(request, opener=None, payload=payload):
                if "genvisitor2" in request.full_url:
                    body = "visitor_gray_callback(" + json.dumps({"data": {"sub": "s", "subp": "p"}}) + ");"
                    return _Response(body.encode("utf-8"))
                return _Response(_json_bytes(payload))

            with patch.object(cn_lookup, "_open", side_effect=fake_open):
                self.assertEqual(cn_lookup._lookup_weibo("alice"), [])

    def test_bilibili_keeps_only_exact_nickname_and_ignores_case_and_spaces(self):
        payload = {
            "code": 0,
            "data": {"result": [
                {"uname": "Alice Fan", "mid": 43},
                {"uname": "alice", "mid": 42},
                {"uname": "Alice", "mid": 44},
            ]},
        }
        with patch.object(cn_lookup, "_bilibili_opener", return_value=object()), \
                patch.object(cn_lookup, "_open", return_value=_Response(_json_bytes(payload))):
            found = cn_lookup._lookup_bilibili("ALICE")
        self.assertEqual(found, [
            {"site": "哔哩哔哩", "url": "https://space.bilibili.com/42"},
            {"site": "哔哩哔哩", "url": "https://space.bilibili.com/44"},
        ])

    def test_bilibili_api_error_is_reported(self):
        with patch.object(cn_lookup, "_bilibili_opener", return_value=object()), \
                patch.object(cn_lookup, "_open",
                             return_value=_Response(_json_bytes({"code": -412, "message": "请求被拦截"}))):
            with self.assertRaisesRegex(RuntimeError, "请求被拦截"):
                cn_lookup._lookup_bilibili("alice")

    def test_lookup_returns_partial_results_with_domestic_warning(self):
        with patch.object(cn_lookup, "_lookup_weibo",
                          return_value=[{"site": "微博", "url": "https://weibo.com/u/1"}]), \
                patch.object(cn_lookup, "_lookup_bilibili", side_effect=RuntimeError("HTTP 412")):
            found, warnings = cn_lookup.lookup("alice")
        self.assertEqual(found, [{"site": "微博", "url": "https://weibo.com/u/1"}])
        self.assertEqual(warnings, ["哔哩哔哩检索失败：HTTP 412"])

    def test_lookup_raises_when_both_platforms_fail(self):
        with patch.object(cn_lookup, "_lookup_weibo", side_effect=RuntimeError("HTTP 403")), \
                patch.object(cn_lookup, "_lookup_bilibili", side_effect=RuntimeError("网络连接失败")):
            with self.assertRaisesRegex(RuntimeError, "微博检索失败"):
                cn_lookup.lookup("alice")

    def test_lookup_rejects_blank_query_without_network(self):
        with patch.object(cn_lookup, "_lookup_weibo") as weibo, \
                patch.object(cn_lookup, "_lookup_bilibili") as bilibili:
            with self.assertRaises(ValueError):
                cn_lookup.lookup("  ")
        weibo.assert_not_called()
        bilibili.assert_not_called()

    def test_http_error_maps_to_status_code_without_query(self):
        import urllib.error

        error = urllib.error.HTTPError("https://example.test/?keyword=secret", 403, "Forbidden", {}, None)
        with patch.object(cn_lookup.urllib.request, "urlopen", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, r"^HTTP 403$"):
                cn_lookup._open(object())


if __name__ == "__main__":
    unittest.main()
