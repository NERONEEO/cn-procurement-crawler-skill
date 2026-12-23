"""离线验证。所有在线路径均使用模拟响应，不访问真实站点。"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "cn-procurement-crawler" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import crawl
from crawler import list_url
from parsers import SITES, parse_detail, parse_list
from samples import DETAIL, LISTS
from transport import AccessDenied, PublicClient

LIVE = ["--mode", "live", "--confirm-mainland-ip"]


class SkillTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "result"
        self.requests = []
        self.responses = {}
        client = httpx.Client(transport=httpx.MockTransport(self.respond))
        self.addCleanup(client.close)
        mock_client = patch("transport.httpx.Client", return_value=client)
        self.addCleanup(mock_client.stop)
        mock_client.start()
        sleep = patch("transport.time.sleep")
        self.addCleanup(sleep.stop)
        sleep.start()

    def respond(self, request):
        url = str(request.url)
        self.requests.append(url)
        if request.url.path == "/robots.txt" and url not in self.responses:
            return httpx.Response(404)
        response = self.responses[url]
        if isinstance(response, list):
            response = response.pop(0)
        if isinstance(response, str):
            response = httpx.Response(200, text=response)
        return response

    def execute(self, *args, expected=0):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            status = crawl.main([*args, "--output-dir", str(self.output)])
        self.assertEqual(status, expected)
        return json.loads((self.output / "announcements.json").read_text(encoding="utf-8"))

    def test_mock_filter_detail_and_provenance(self):
        report = self.execute("--keyword", "网络", "--type", "公开招标公告",
                              "--region", "北京", "--start", "2026-04-15", "--end", "2026-04-15")
        self.assertEqual(self.requests, [])
        self.assertEqual(report["mode"], "mock")
        self.assertEqual(report["count"], 1)
        item = report["items"][0]
        self.assertEqual(item["budget_amount_cny"], 125000)
        self.assertEqual(item["max_price_cny"], 120000)
        self.assertEqual(item["bid_deadline"], "2026-05-08T09:30:00")
        self.assertIn("example.invalid", item["source_url"])
        raw = [json.loads(x) for x in (self.output / "announcement_raw.jsonl").read_text().splitlines()]
        self.assertEqual(raw[0]["raw_id"], item["list_raw_id"])
        self.assertEqual(raw[1]["raw_id"], item["detail_raw_id"])
        self.assertEqual(raw[1]["html"], DETAIL)

    def test_mock_all_sources(self):
        for code, count in (("ccgp", 2), ("search", 1)):
            with self.subTest(source=code):
                self.output = self.root / code
                report = self.execute("--source", code, "--details", "0")
                self.assertEqual(report["count"], count)
                self.assertEqual(report["items"][0]["detail_status"], "not_requested")
        self.assertFalse(self.requests)

    def test_exclusion_and_dates(self):
        report = self.execute("--exclude", "网络", "--start", "2026-04-15")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["count"], 0)

    def test_invalid_options_do_not_start_requests(self):
        for args in (["--mode", "live"], ["--pages", "9"], ["--mode", "html"],
                     ["--start", "2026-05-01", "--end", "2026-04-01"],
                     [*LIVE, "--source", "search"], [*LIVE, "--source", "ccgp", "--pages", "2"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as caught:
                self.execute(*args)
            self.assertEqual(caught.exception.code, 2)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.requests)

    def test_local_html_dedup_and_no_requests(self):
        path = self.root / "saved.html"
        path.write_text(LISTS["ccgp"] * 2 + LISTS["ccgp"].replace("/zygg/", "/other/"))
        report = self.execute("--mode", "html", "--keyword", "网络", "--html", str(path))
        self.assertEqual(report["count"], 1)
        self.assertEqual(report["mode"], "html")
        self.assertEqual(report["items"][0]["announcement_type"], "公开招标公告")
        self.assertFalse(self.requests)

    def test_local_unknown_structure_is_error(self):
        path = self.root / "saved.html"
        path.write_text("<html>页面加载中</html>")
        report = self.execute("--mode", "html", "--html", str(path), expected=1)
        self.assertEqual(report["status"], "failed")
        self.assertTrue(report["errors"])

    def test_output_is_not_overwritten(self):
        initial = self.execute()
        self.assertEqual(self.execute("--keyword", "其他", expected=1), initial)

    def test_search_special_characters_and_pagination(self):
        keyword = "网络 A&B + 设备"
        url = list_url("search", 2, keyword, date(2026, 3, 1), date(2026, 3, 5))
        params = parse_qs(urlsplit(url).query)
        self.assertEqual(params["kw"], [keyword])
        self.assertEqual(params["start_time"], ["2026:03:01"])
        self.assertEqual(params["page_index"], ["2"])

    def test_ccgp_relative_links_and_region(self):
        rows = parse_list(LISTS["ccgp"], "ccgp", SITES["ccgp"])
        self.assertEqual(rows[0]["province"], "北京")
        self.assertEqual(rows[0]["publish_date"], date(2026, 4, 15))
        self.assertEqual(rows[0]["announcement_type"], "公开招标公告")
        self.assertIn("/cggg/zygg/", rows[0]["source_url"])
        self.assertIn("/cggg/dfgg/", rows[1]["source_url"])

    def test_only_ccgp_hosts_are_enabled(self):
        self.assertEqual({urlsplit(url).hostname for url in SITES.values()},
                         {"www.ccgp.gov.cn", "search.ccgp.gov.cn"})
        with self.assertRaises(SystemExit):
            self.execute("--source", "province")
        self.assertFalse(self.requests)

    def test_search_respects_last_page_and_date(self):
        start = end = date(2026, 4, 15)
        url = list_url("search", 1, "网络", start, end)
        self.responses[url] = "<div>1 / 1 页</div>" + LISTS["search"]
        report = self.execute(*LIVE, "--source", "search", "--keyword", "网络",
                              "--start", str(start), "--end", str(end), "--pages", "5", "--details", "0")
        self.assertEqual(report["count"], 1)
        self.assertEqual(report["items"][0]["province"], "北京")
        self.assertEqual(len(self.requests), 2)

    def test_detail_units_and_links(self):
        html = """<article><p>预算金额：850元</p><p>最高限价：0.08万元</p>
        <a href="./x.pdf">文件</a><a href="//example.org/a.zip">外链</a></article>"""
        parsed = parse_detail(html, SITES["ccgp"] + "a.htm")
        self.assertEqual(parsed["budget_amount_cny"], 850)
        self.assertEqual(parsed["max_price_cny"], 800)
        self.assertEqual(parsed["attachments"], [{"name": "文件", "url": SITES["ccgp"] + "x.pdf"}])
        self.assertNotIn("budget_amount_cny", parse_detail("<main>预算金额：10</main>", SITES["ccgp"]))

    def test_live_pages_dedup_and_limit_detail_requests(self):
        base = SITES["ccgp"]
        self.responses[base] = LISTS["ccgp"]
        self.responses[list_url("search", 1, "设备", None, None)] = LISTS["search"]
        self.responses[list_url("search", 2, "设备", None, None)] = LISTS["search"] * 2 + LISTS["search"].replace("demo01", "demo02")
        self.responses[base + "dfgg/gkzb/202604/t20260415_demo01.htm"] = DETAIL
        report = self.execute(*LIVE, "--source", "search", "--keyword", "设备", "--pages", "2", "--details", "1")
        self.assertEqual(report["count"], 2)
        self.assertEqual(len(self.requests), 5)
        self.assertEqual(report["items"][0]["detail_status"], "parsed")
        self.assertEqual(report["items"][1]["detail_status"], "not_requested")

    def test_real_empty_search_does_not_return_samples(self):
        url = list_url("search", 1, "虚构项目", None, None)
        self.responses[url] = "<div>共 0 条</div>"
        report = self.execute(*LIVE, "--source", "search", "--keyword", "虚构项目")
        self.assertEqual(report["count"], 0)
        self.assertEqual(report["mode"], "live")

    def test_live_failure_never_falls_back_to_mock(self):
        self.responses[SITES["ccgp"]] = httpx.Response(403)
        report = self.execute(*LIVE, expected=1)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["items"], [])
        self.assertEqual(len(self.requests), 2)

    def test_captcha_on_detail_stops_all_remaining_requests(self):
        base = SITES["ccgp"]
        self.responses[base] = LISTS["ccgp"]
        self.responses[base + "zygg/gkzb/202604/t20260415_demo01.htm"] = "<title>验证码</title>"
        report = self.execute(*LIVE, expected=1)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(report["items"][0]["detail_status"], "failed")
        self.assertEqual(report["items"][1]["detail_status"], "not_requested")

    def test_robots_disallow(self):
        self.responses["https://www.ccgp.gov.cn/robots.txt"] = "User-agent: *\nDisallow: /cggg/"
        report = self.execute(*LIVE, expected=1)
        self.assertIn("robots.txt", report["errors"][0]["reason"])
        self.assertEqual(len(self.requests), 1)

    def test_external_detail_and_redirect_are_not_requested(self):
        base = SITES["ccgp"]
        bad = LISTS["ccgp"].replace("./zygg/gkzb/", "https://example.org/cggg/dfgg/gkzb/")
        self.assertEqual(len(parse_list(bad, "ccgp", base)), 1)
        self.responses[base] = httpx.Response(302, headers={"Location": "https://example.org/"})
        client = PublicClient()
        self.addCleanup(client.close)
        with self.assertRaises(AccessDenied):
            client.get(base)
        self.assertEqual(len(self.requests), 2)

    def test_transient_error_retries_once(self):
        self.responses[SITES["ccgp"]] = [httpx.Response(502), LISTS["ccgp"]]
        report = self.execute(*LIVE, "--limit", "1", "--details", "0")
        self.assertEqual(report["count"], 1)
        self.assertEqual(len(self.requests), 3)

    def test_server_challenge_is_not_retried(self):
        self.responses[SITES["ccgp"]] = httpx.Response(503, text="<title>安全验证</title>")
        report = self.execute(*LIVE, expected=1)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(len(self.requests), 2)

    def test_partial_detail_failure_keeps_list(self):
        base = SITES["ccgp"]
        self.responses[base] = LISTS["ccgp"]
        self.responses[base + "zygg/gkzb/202604/t20260415_demo01.htm"] = "<article>尚未加载</article>"
        report = self.execute(*LIVE, "--details", "1", expected=1)
        self.assertEqual(report["count"], 2)
        self.assertEqual(report["status"], "partial")
        self.assertIsNone(report["items"][0]["budget_amount_cny"])
        self.assertEqual(report["errors"][0]["stage"], "detail")


if __name__ == "__main__":
    unittest.main()
