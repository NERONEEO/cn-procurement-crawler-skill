"""从公开列表和静态详情页提取政府采购公告。"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

SITES = {
    "ccgp": "https://www.ccgp.gov.cn/cggg/",
    "search": "https://search.ccgp.gov.cn/bxsearch",
}
PLATFORMS = {
    "ccgp": "中国政府采购网·采购公告",
    "search": "中国政府采购网·标题检索",
}
CATEGORIES = {
    "gkzb": "公开招标公告", "jzcs": "竞争性磋商公告", "jztp": "竞争性谈判公告",
    "jzxcs": "竞争性磋商公告", "jzxtp": "竞争性谈判公告",
    "xjgg": "询价公告", "dyly": "单一来源采购公告", "zgys": "资格预审公告",
    "zgysg": "资格预审公告", "zbgg": "中标公告", "cjgg": "成交公告",
    "gggg": "更正公告", "bggg": "更正公告", "zzgg": "终止公告", "qtgg": "其他公告",
}
DATE = re.compile(r"(?<!\d)(\d{4})[-/年]?(\d{1,2})[-/月]?(\d{1,2})日?(?!\d)")
CCGP_PATH = re.compile(r"/cggg/(?:dfgg|zygg)/([a-z0-9]+)/\d{6,8}/[^/]+\.html?$", re.I)
FILE_TYPES = re.compile(r"\.(pdf|docx?|xlsx?|zip|rar)$", re.I)


def extract_date(value: str) -> date | None:
    match = DATE.search(value)
    if match:
        try:
            return date(*map(int, match.groups()))
        except ValueError:
            pass
    return None


def notice_type(code: str, title: str) -> str:
    # 结果和更正公告可能在标题中提及原采购方式，优先保留公告阶段。
    for suffix in ("更正公告", "变更公告", "终止公告", "废标公告", "中标结果公告",
                   "中标公告", "成交公告", "采购结果公告", "中标（成交）结果公告",
                   "公开招标公告", "竞争性磋商公告", "竞争性谈判公告", "询价公告"):
        if title.rstrip("。 ").endswith(suffix):
            return suffix
    return CATEGORIES.get(code, "采购公告")


def parse_list(html: str, source: str, base: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    items = []
    if source == "search":
        base = SITES["ccgp"]
    for link in soup.select("a[href]"):
        try:
            url = urlsplit(urljoin(base, link["href"].strip()))
        except ValueError:
            continue
        if url.scheme not in ("http", "https") or url.netloc != "www.ccgp.gov.cn":
            continue
        url = url._replace(scheme="https", fragment="")
        row = link.find_parent("li") or link
        text = row.get_text(" ", strip=True)
        title = (link.get("title") or link.get_text(" ", strip=True)).strip()
        purchaser = None
        path = CCGP_PATH.fullmatch(url.path)
        if not path:
            continue
        code = path[1]
        stamp = re.search(r"发布时间\s*[：:]\s*([^\s]+)", text)
        published = extract_date(stamp[1] if stamp else text.replace(title, ""))
        if not published:
            name = re.search(r"/t(\d{8})_", url.path)
            published = extract_date(name[1]) if name else None
        area = re.search(r"(?:地域|地区)\s*[：:]\s*([^\s|]+)", text)
        province = area[1] if area else None
        if not province:
            tag = row.find("em")
            if tag and re.fullmatch(r"[\u4e00-\u9fff]{2,8}", tag.get_text(strip=True)):
                province = tag.get_text(strip=True)
        buyer = re.search(r"采购人\s*[：:]\s*(.+?)(?=\s*(?:[|｜]|采购代理机构[：:]|代理机构[：:]|地域[：:]|$))", text)
        if buyer:
            purchaser = buyer[1].strip()
        if len(title) < 4:
            continue
        items.append({
            "source_url": url.geturl(), "raw_title": title, "publish_date": published,
            "province": province, "announcement_type": notice_type(code, title),
            "purchaser_name": purchaser, "agency_name": None, "project_code": None,
            "budget_amount_cny": None, "max_price_cny": None, "bid_deadline": None,
            "attachments": [], "detail_status": "not_requested",
        })
    return items


def money(text: str, label: str) -> float | None:
    match = re.search(
        rf"(?:{label})\s*(?:[（(]\s*(万元|元)\s*[）)])?\s*[：:]?\s*"
        r"(?:人民币|[¥￥])?\s*(\d[\d,]*(?:\.\d+)?)\s*(万元|元)?", text
    )
    if not match:
        return None
    before, amount, after = match.groups()
    if not (before or after) or (before and after and before != after):
        return None
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", amount) or len(amount) > 30:
        return None
    return float(Decimal(amount.replace(",", "")) * (10000 if "万元" in (before, after) else 1))


def deadline(text: str) -> str | None:
    match = re.search(
        r"(?:投标|响应文件|提交投标文件|递交响应文件|报价)(?:提交|递交)?截止时间\s*[：:]?\s*"
        r"(\d{4}[-/年]\s*\d{1,2}[-/月]\s*\d{1,2}日?)\s*"
        r"(\d{1,2})\s*[:：时]\s*(\d{1,2})分?(?:[:：]?(\d{1,2})秒?)?", text
    )
    if not match:
        return None
    day = extract_date(match[1].replace(" ", ""))
    if day:
        try:
            return datetime(day.year, day.month, day.day, int(match[2]), int(match[3]),
                            int(match[4] or 0)).isoformat()
        except ValueError:
            pass
    return None


def parse_detail(html: str, base: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one(".vF_detail_content, .vFz_detail, .detail, .article-content, "
                           ".detail-content, .TRS_Editor, article, main")
    if not root and not soup.find("table"):
        return {}
    root = root or soup
    summary = soup.select_one(".table, .vF_detail_table, .table_title")
    text = root.get_text("\n", strip=True)
    if summary and summary not in root.descendants and root not in summary.descendants:
        text += "\n" + summary.get_text("\n", strip=True)
    if not text:
        return {}
    result = {}
    for key, labels in {
        "purchaser_name": "采购人名称|采购人|招标人|采购单位|招标单位",
        "agency_name": "采购代理机构名称|采购代理机构|代理机构名称|代理机构|招标代理",
        "project_code": "项目编号|招标编号|采购编号",
    }.items():
        field = re.search(rf"(?:^|\n)\s*(?:\d+[.、．]\s*)?(?:{labels})[ \t]*(?:[：:]|\n)\s*([^\n]+)", text)
        if field and len(field[1]) < 150:
            result[key] = field[1].strip()
    result["budget_amount_cny"] = money(text, "预算金额|项目预算|采购预算|预算")
    result["max_price_cny"] = money(text, "最高投标限价|最高限价")
    result["bid_deadline"] = deadline(text)
    attachments = []
    for link in root.select("a[href]"):
        try:
            target = urlsplit(urljoin(base, link["href"]))
        except ValueError:
            continue
        if (target.scheme in ("http", "https") and target.netloc == urlsplit(base).netloc
                and FILE_TYPES.search(target.path)):
            attachments.append({"name": link.get_text(strip=True) or target.path.split("/")[-1],
                                "url": target._replace(scheme="https").geturl()})
    result["attachments"] = attachments
    return {key: value for key, value in result.items() if value is not None and value != []}
