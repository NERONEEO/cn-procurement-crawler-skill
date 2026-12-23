"""低频读取固定来源的公开网页，不自动跟随跳转。"""
from __future__ import annotations

import re
import time
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from parsers import SITES

LIMIT = 4 * 1024 * 1024
AGENT = "CNProcurementCrawler"
HOSTS = {urlsplit(url).netloc for url in SITES.values()}


class CrawlError(Exception):
    """可向用户报告的采集错误。"""


class AccessDenied(CrawlError):
    """出现访问限制时停止整个任务。"""


def check_page(html: str):
    if re.search(r"访问受限|访问过于频繁|人机验证|请输入验证码|安全验证|请先登录|"
                 r"<title[^>]*>[^<]*(?:验证码|登录|access denied|captcha|forbidden|just a moment)", html, re.I):
        raise AccessDenied("遇到验证、登录或访问限制，已停止。")


class PublicClient:
    def __init__(self):
        self.client = httpx.Client(timeout=15, follow_redirects=False,
                                   headers={"User-Agent": f"{AGENT}/1.0"})
        self.last_request = 0.0
        self.rules = {}
        self.delay = 2.0

    def close(self):
        self.client.close()

    def _read(self, url: str, *, robots=False) -> tuple[str, str]:
        for attempt in range(2):
            time.sleep(max(0, self.last_request + self.delay - time.monotonic()))
            self.last_request = time.monotonic()
            try:
                with self.client.stream("GET", url) as response:
                    code = response.status_code
                    if code in (401, 403, 407, 429, 451):
                        raise AccessDenied(f"HTTP {code}，站点限制访问，已停止。")
                    if code in (404, 410) and robots:
                        return "", url
                    if response.is_redirect:
                        if robots:
                            raise AccessDenied("robots.txt 被重定向，无法确认访问规则。")
                        return "", urljoin(url, response.headers.get("location", ""))
                    transient = code in (502, 503, 504)
                    if transient and response.headers.get("retry-after"):
                        raise AccessDenied(f"HTTP {code}，站点要求稍后再试，已停止。")
                    if code != 200 and not transient:
                        raise CrawlError(f"HTTP {code}")
                    body = bytearray()
                    for chunk in response.iter_bytes(chunk_size=65536):
                        body.extend(chunk)
                        if len(body) > LIMIT:
                            raise CrawlError("页面超过 4 MiB 限制。")
                    charset = response.charset_encoding or "utf-8"
                    if re.search(br"charset\s*=\s*['\"]?gb(?:2312|k|18030)", body[:4096], re.I):
                        charset = "gb18030"
                    try:
                        page = body.decode(charset, errors="replace")
                    except LookupError as exc:
                        raise CrawlError("无法识别页面编码。") from exc
                    if transient:
                        check_page(page)
                        if not attempt:
                            continue
                        raise CrawlError(f"HTTP {code}")
                    return page, url
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                if attempt:
                    raise CrawlError("连接失败或超时，请核对网络、证书和中国大陆出口 IP。") from exc
            except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
                raise CrawlError("网络请求失败或响应无效。") from exc
        raise CrawlError("重试次数已用尽。")

    def get(self, url: str) -> tuple[str, str]:
        try:
            host = urlsplit(url).netloc
            if host not in HOSTS:
                raise AccessDenied("来源不在允许列表。")
            for _ in range(4):
                parts = urlsplit(url)
                if parts.scheme != "https" or parts.netloc != host:
                    raise AccessDenied("已停止跨站或非 HTTPS 跳转。")
                if re.search(r"/(?:captcha|login|signin|verify)(?:[./]|$)", parts.path, re.I):
                    raise AccessDenied("已停止访问验证或登录页面。")
                if host not in self.rules:
                    robots_url = f"https://{host}/robots.txt"
                    content, _ = self._read(robots_url, robots=True)
                    check_page(content)
                    if "<html" in content.lower():
                        raise AccessDenied("无法确认 robots.txt 规则。")
                    rule = RobotFileParser(robots_url)
                    rule.parse(content.splitlines())
                    self.rules[host] = rule
                    self.delay = max(self.delay, rule.crawl_delay(AGENT) or 0)
                if not self.rules[host].can_fetch(AGENT, url):
                    raise AccessDenied("robots.txt 未允许访问此路径。")
                body, target = self._read(url)
                if target == url:
                    return body, url
                url = target
        except ValueError as exc:
            raise CrawlError("网址格式无效。") from exc
        raise CrawlError("重定向次数过多。")
