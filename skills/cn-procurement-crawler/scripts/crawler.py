"""独立版采集器。先保留原始页面，再解析、过滤和去重。"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

from base import BaseCrawler
from parsers import PLATFORMS, SITES, parse_detail, parse_list
from samples import DETAIL, LISTS
from transport import AccessDenied, CrawlError, LIMIT, PublicClient, check_page

CST = timezone(timedelta(hours=8))


def now():
    return datetime.now(CST).isoformat(timespec="seconds")


def list_url(source, page, keyword, start, end):
    if source == "search":
        params = {
            "searchtype": 1, "page_index": page, "bidSort": 0, "bidType": 0,
            "pinMu": 0, "dbselect": "bidx", "kw": keyword, "pppStatus": 0,
            "timeType": 6 if start and end else 3,
        }
        if start and end:
            params.update(start_time=start.strftime("%Y:%m:%d"), end_time=end.strftime("%Y:%m:%d"))
        return SITES[source] + "?" + urlencode(params)
    return SITES[source]


class ProcurementCrawler(BaseCrawler):
    crawler_name = "cn-procurement-crawler"

    def __init__(self, options, raw):
        self.options = options
        self.raw = raw
        self.errors = []
        self.page_count = 0
        self.candidates = 0
        self.client = None

    def _page(self, url, kind):
        cfg = self.options
        if cfg.mode == "mock":
            html = LISTS[cfg.source] if kind == "list" else DETAIL
        elif cfg.mode == "html":
            with cfg.html.open("rb") as stream:
                data = stream.read(LIMIT + 1)
            if len(data) > LIMIT:
                raise CrawlError("本地 HTML 超过 4 MiB。")
            try:
                html = data.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise CrawlError("请提供 UTF-8 编码的列表页 HTML。") from exc
        else:
            html, url = self.client.get(url)
        check_page(html)
        self.page_count += 1
        record = {
            "raw_id": self.page_count, "mode": cfg.mode, "source_platform": PLATFORMS[cfg.source],
            "kind": kind, "retrieved_at": now(), "url": url if cfg.mode == "live" else None,
            "html": html,
        }
        self.raw.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.raw.flush()
        return html, url

    def _matches(self, row, regions, types, start, end):
        when = row["publish_date"]
        if start and (not when or when < start):
            return False
        if end and (not when or when > end):
            return False
        if regions and row["province"] not in regions:
            return False
        if types and row["announcement_type"] not in types:
            return False
        title = row["raw_title"].casefold()
        if any(word.casefold() in title for word in self.options.exclude):
            return False
        words = self.options.keyword
        return not words or any(word.casefold() in title for word in words)

    def fetch_announcements(
        self, *, regions: list[str], announcement_types: list[str],
        date_start: date | None = None, date_end: date | None = None, use_mock: bool = True,
    ) -> list[dict]:
        cfg = self.options
        if use_mock != (cfg.mode == "mock"):
            raise CrawlError("采集模式与调用参数不一致。")
        if cfg.mode == "live":
            if not cfg.confirm_mainland_ip:
                raise CrawlError("在线采集必须确认公网出口 IP 位于中国大陆境内。")
            try:
                self.client = PublicClient()
            except (ValueError, ImportError, OSError) as exc:
                raise CrawlError("无法初始化 HTTPS 客户端，请检查证书和本机网络配置。") from exc
        results = []
        seen = set()
        stage = "list"
        try:
            for page in range(1, cfg.pages + 1):
                url = list_url(cfg.source, page, next(iter(cfg.keyword), ""), date_start, date_end)
                html, url = self._page(url, "list")
                parsed = parse_list(html, cfg.source, url)
                if not parsed:
                    if cfg.source == "search" and re.search(r"共\s*0\s*条|未找到相关公告|没有找到符合条件", html):
                        break
                    raise CrawlError("列表中未识别到公告，可能需要动态渲染或解析规则已变更。")
                before = len(seen)
                for row in parsed:
                    link = row["source_url"]
                    if link in seen:
                        continue
                    seen.add(link)
                    self.candidates += 1
                    if not self._matches(row, regions, announcement_types, date_start, date_end):
                        continue
                    if cfg.mode == "mock":
                        row["source_url"] = "https://example.invalid" + urlsplit(link).path
                    row.update(list_raw_id=self.page_count, mode=cfg.mode, source_platform=PLATFORMS[cfg.source])
                    results.append(row)
                    if len(results) >= cfg.limit:
                        break
                pagination = re.search(r"\d+\s*/\s*(\d+)\s*页", html)
                if pagination and page >= int(pagination[1]):
                    break
                if len(results) >= cfg.limit or len(seen) == before or cfg.mode != "live":
                    break
            stage = "detail"
            if cfg.mode != "html":
                for row in results[:cfg.details]:
                    try:
                        html, url = self._page(row["source_url"], stage)
                        row["detail_raw_id"] = self.page_count
                        extra = parse_detail(html, url)
                        if not extra:
                            raise CrawlError("详情页未提取出结构化字段，请核对原文。")
                        row.update(extra, detail_status="parsed")
                    except CrawlError as exc:
                        row["detail_status"] = "failed"
                        if isinstance(exc, AccessDenied):
                            raise
                        self.errors.append({"stage": stage, "url": row["source_url"], "reason": str(exc)})
        except CrawlError as exc:
            self.errors.append({"stage": stage, "reason": str(exc)})
        finally:
            if self.client:
                self.client.close()
        return results
