"""cd pipeline && python -m unittest test_collect.py"""
import unittest
import urllib.error
from unittest.mock import patch

from collect import fetch_feed, http_get_bytes, merge_duplicates, parse_xml


class FakeResponse:
    def __init__(self, data: bytes):
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._data


def place(pid, name, lat, lng, sources=(), created="2026-01-01", address=""):
    return {"place_id": pid, "name": name, "latitude": lat, "longitude": lng, "sources": list(sources),
            "created_at": created, "address": address, "city": "", "district": ""}


class MergeDuplicates(unittest.TestCase):
    def test_merges_same_name_nearby(self):
        a = place("pl-a", "鍾家原上海生煎包", 25.0400, 121.5000, ["c1", "c2"])
        b = place("pl-b", "鍾家原上海生煎包", 25.0402, 121.5001, ["c3"], address="台北市中正區某路1號")
        places = [a, b]
        contents = [{"place_id": "pl-a"}, {"place_id": "pl-a"}, {"place_id": "pl-b"}]
        awards = [{"place_id": "pl-b"}]
        self.assertEqual(merge_duplicates(places, contents, refs=[awards]), 1)
        self.assertEqual([p["place_id"] for p in places], ["pl-a"])  # 保留推薦較多的
        self.assertEqual(a["sources"], ["c1", "c2", "c3"])
        self.assertEqual(a["address"], "台北市中正區某路1號")  # 補上缺少的地址
        self.assertTrue(all(c["place_id"] == "pl-a" for c in contents + awards))

    def test_keeps_branches_far_apart(self):
        places = [place("pl-a", "鼎泰豐", 25.033, 121.564), place("pl-b", "鼎泰豐", 25.040, 121.520)]
        self.assertEqual(merge_duplicates(places, []), 0)
        self.assertEqual(len(places), 2)

    def test_ignores_places_without_coords(self):
        places = [place("pl-a", "小店", 25.0, 121.5), place("pl-b", "小店", None, None)]
        self.assertEqual(merge_duplicates(places, []), 0)

    def test_different_names_same_spot(self):  # 同一棟百貨的不同店
        places = [place("pl-a", "甲餐廳", 25.0, 121.5), place("pl-b", "乙咖啡", 25.0, 121.5)]
        self.assertEqual(merge_duplicates(places, []), 0)


class ParseXml(unittest.TestCase):
    def test_valid_xml_unchanged(self):
        root = parse_xml("<rss><channel><title>A &amp; B</title></channel></rss>".encode())
        self.assertEqual(root.findtext("./channel/title"), "A & B")

    def test_repairs_bare_ampersand_and_html_entity(self):
        root = parse_xml("<rss><channel><title>魚 & 肉&nbsp;湯</title></channel></rss>".encode())
        self.assertIn("魚 & 肉", root.findtext("./channel/title"))

    def test_repairs_control_char_and_invalid_utf8(self):
        data = b"<rss><channel><title>a\x0bb\xff\xfec</title></channel></rss>"
        self.assertEqual(parse_xml(data).findtext("./channel/title"), "ab\ufffd\ufffdc")

    def test_repairs_stray_less_than(self):
        root = parse_xml("<rss><channel><title>價格 < 100</title></channel></rss>".encode())
        self.assertEqual(root.findtext("./channel/title"), "價格 < 100")


class HttpGetBytesRetry(unittest.TestCase):
    def test_retries_timeout_then_succeeds(self):
        sleeps = []
        with patch("urllib.request.urlopen",
                   side_effect=[urllib.error.URLError(TimeoutError("timed out")), FakeResponse(b"ok")]) as m:
            self.assertEqual(http_get_bytes("https://example.com/feed", sleep=sleeps.append), b"ok")
        self.assertEqual(m.call_count, 2)
        self.assertEqual(sleeps, [2])

    def test_retries_503_and_respects_retry_after(self):
        sleeps = []
        err = urllib.error.HTTPError("https://example.com/feed", 503, "busy", {"Retry-After": "7"}, None)
        with patch("urllib.request.urlopen", side_effect=[err, FakeResponse(b"ok")]) as m:
            self.assertEqual(http_get_bytes("https://example.com/feed", sleep=sleeps.append), b"ok")
        self.assertEqual(m.call_count, 2)
        self.assertEqual(sleeps, [7])

    def test_does_not_retry_404(self):
        err = urllib.error.HTTPError("https://example.com/feed", 404, "gone", {}, None)
        with patch("urllib.request.urlopen", side_effect=err) as m:
            with self.assertRaises(urllib.error.HTTPError):
                http_get_bytes("https://example.com/feed", sleep=lambda s: None)
        self.assertEqual(m.call_count, 1)

    def test_gives_up_after_attempts(self):
        sleeps = []
        with patch("urllib.request.urlopen",
                   side_effect=urllib.error.URLError(TimeoutError("timed out"))) as m:
            with self.assertRaises(urllib.error.URLError):
                http_get_bytes("https://example.com/feed", sleep=sleeps.append)
        self.assertEqual(m.call_count, 3)
        self.assertEqual(sleeps, [2, 5])

    def test_fetch_feed_survives_one_timeout(self):
        rss = (b"<rss><channel><item><title>\xe6\xb8\xac\xe8\xa9\xa6</title>"
               b"<link>https://example.com/a</link><description>x</description></item></channel></rss>")
        with patch("urllib.request.urlopen",
                   side_effect=[urllib.error.URLError(TimeoutError("timed out")), FakeResponse(rss)]):
            with patch("collect.time.sleep", lambda s: None):
                items = fetch_feed("https://example.com/feed")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["link"], "https://example.com/a")


if __name__ == "__main__":
    unittest.main()
