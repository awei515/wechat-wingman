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
        self.assertEqual(found, [{"site": "微博", "name": "Alice", "url": "https://weibo.com/u/123"}])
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

            with patch.object(cn_lookup, "_open", side_effect=fake_open), \
                    patch.object(cn_lookup, "_weibo_profile_from_search", return_value=[]):
                self.assertEqual(cn_lookup._lookup_weibo("alice"), [])

    def test_weibo_search_fallback_finds_profile_and_cleans_name(self):
        with patch.object(cn_lookup, "_lookup_weibo_exact", return_value=[]), \
                patch.object(cn_lookup, "_bing_search", return_value=[
                    ("https://weibo.com/u/123", "罗永浩 的 微博", ""),
                ]), \
                patch.object(cn_lookup, "_so_results", return_value=[]):
            found = cn_lookup._lookup_weibo("罗永浩")
        self.assertEqual(found, [{"site": "微博", "name": "罗永浩", "url": "https://weibo.com/u/123"}])

    def test_douyin_uses_bing_and_keeps_only_user_profiles(self):
        with patch.object(cn_lookup, "_bing_results", return_value=[
            ("https://www.douyin.com/user/MS4wLjABAAAA", "罗永浩的十字路口 - 抖音", ""),
            ("https://www.douyin.com/video/123", "罗永浩 - 抖音", ""),
        ]):
            found = cn_lookup._lookup_douyin("罗永浩")
        self.assertEqual(found, [{
            "site": "抖音", "name": "罗永浩的十字路口",
            "url": "https://www.douyin.com/user/MS4wLjABAAAA",
        }])

    def test_douyin_falls_back_to_so_when_bing_has_no_match(self):
        with patch.object(cn_lookup, "_bing_results", return_value=[]), \
                patch.object(cn_lookup, "_so_results", return_value=[
                    ("https://www.douyin.com/user/abc", "罗永浩 - 抖音", ""),
                ]) as so:
            found = cn_lookup._lookup_douyin("罗永浩")
        so.assert_called_once_with("罗永浩", "抖音号")
        self.assertEqual(found[0]["url"], "https://www.douyin.com/user/abc")

    def test_kuaishou_reads_so_profile_and_live_links(self):
        with patch.object(cn_lookup, "_so_results", return_value=[
            ("https://www.kuaishou.com/profile/abc", "辛巴 - 快手", ""),
            ("https://live.kuaishou.com/u/xyz", "初瑞雪( 辛巴 818)- 快手 直播", ""),
            ("https://www.kuaishou.com/short-video/1", "辛巴 - 快手", ""),
        ]):
            found = cn_lookup._lookup_kuaishou("辛巴")
        self.assertEqual([item["url"] for item in found], [
            "https://www.kuaishou.com/profile/abc",
            "https://live.kuaishou.com/u/xyz",
        ])

    def test_lookup_returns_partial_results_with_domestic_warning(self):
        with patch.object(cn_lookup, "_lookup_weibo",
                          return_value=[{"site": "微博", "name": "alice", "url": "https://weibo.com/u/1"}]), \
                patch.object(cn_lookup, "_lookup_douyin", return_value=[]), \
                patch.object(cn_lookup, "_lookup_kuaishou", side_effect=RuntimeError("HTTP 412")):
            found, warnings = cn_lookup.lookup("alice")
        self.assertEqual(found, [{"site": "微博", "name": "alice", "url": "https://weibo.com/u/1"}])
        self.assertEqual(warnings, ["快手检索失败：HTTP 412"])

    def test_lookup_raises_when_all_platforms_fail(self):
        with patch.object(cn_lookup, "_lookup_douyin", side_effect=RuntimeError("超时")), \
                patch.object(cn_lookup, "_lookup_kuaishou", side_effect=RuntimeError("网络连接失败")), \
                patch.object(cn_lookup, "_lookup_weibo", side_effect=RuntimeError("HTTP 403")):
            with self.assertRaisesRegex(RuntimeError, "微博检索失败"):
                cn_lookup.lookup("alice")

    def test_lookup_rejects_blank_query_without_network(self):
        with patch.object(cn_lookup, "_lookup_douyin") as douyin, \
                patch.object(cn_lookup, "_lookup_kuaishou") as kuaishou, \
                patch.object(cn_lookup, "_lookup_weibo") as weibo:
            with self.assertRaises(ValueError):
                cn_lookup.lookup("  ")
        douyin.assert_not_called()
        kuaishou.assert_not_called()
        weibo.assert_not_called()

    def test_display_name_cleans_search_title_noise(self):
        self.assertEqual(cn_lookup._display_name("罗永浩 的十字路口 - 抖音", "抖音"), "罗永浩的十字路口")
        self.assertEqual(cn_lookup._display_name("初瑞雪( 辛巴 818)- 快手 直播", "快手"), "初瑞雪( 辛巴 818)")

    def test_http_error_maps_to_status_code_without_query(self):
        import urllib.error

        error = urllib.error.HTTPError("https://example.test/?keyword=secret", 403, "Forbidden", {}, None)
        with patch.object(cn_lookup.urllib.request, "urlopen", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, r"^HTTP 403$"):
                cn_lookup._open(object())


if __name__ == "__main__":
    unittest.main()
