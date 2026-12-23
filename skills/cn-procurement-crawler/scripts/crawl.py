#!/usr/bin/env python3
"""命令行入口。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

from crawler import CST, ProcurementCrawler, now
from parsers import PLATFORMS
from transport import CrawlError


def clean(value):
    if not value.strip():
        raise argparse.ArgumentTypeError("筛选条件不能为空")
    return value.strip()


def options(argv=None):
    parser = argparse.ArgumentParser(
        description="中国政府采购公告采集。在线采集要求公网出口 IP 位于中国大陆境内。"
    )
    parser.add_argument("--mode", choices=["mock", "live", "html"], default="mock")
    parser.add_argument("--source", choices=PLATFORMS, default="ccgp",
                        help="ccgp 采购公告首页，search 标题检索（均为中国政府采购网）")
    parser.add_argument("--confirm-mainland-ip", action="store_true",
                        help="确认访问采购网站的公网出口 IP 在中国大陆境内。脚本不做地理定位。")
    parser.add_argument("--html", type=Path, help="离线解析 UTF-8 列表页文件")
    parser.add_argument("--region", action="append", default=[], type=clean, help="按中国政府采购网的地域字段精确匹配，可重复")
    parser.add_argument("--type", action="append", default=[], type=clean, help="公告类型完整名称，可重复")
    parser.add_argument("--keyword", action="append", default=[], type=clean, help="标题包含任一关键词，可重复")
    parser.add_argument("--exclude", action="append", default=[], type=clean, help="排除标题关键词，可重复")
    parser.add_argument("--start", type=date.fromisoformat, help="起始发布日期 YYYY-MM-DD（含）")
    parser.add_argument("--end", type=date.fromisoformat, help="结束发布日期 YYYY-MM-DD（含）")
    parser.add_argument("--pages", type=int, default=1, help="列表页数，1 至 5，默认 1")
    parser.add_argument("--limit", type=int, default=30, help="最多返回条数，1 至 100，默认 30")
    parser.add_argument("--details", type=int, default=3, help="详情请求上限，0 至 10，默认 3")
    parser.add_argument("--output-dir", type=Path, help="新建结果目录，默认在当前目录的 runs 下")
    cfg = parser.parse_args(argv)
    if cfg.mode == "live" and not cfg.confirm_mainland_ip:
        parser.error("在线采集需中国大陆境内公网出口 IP。核实后传入 --confirm-mainland-ip。")
    if cfg.mode != "live" and cfg.confirm_mainland_ip:
        parser.error("--confirm-mainland-ip 仅适用于 live。")
    if (cfg.mode == "html") != bool(cfg.html) or (cfg.html and not cfg.html.is_file()):
        parser.error("html 模式须配合 --html 指定现有的 UTF-8 列表页。")
    if cfg.start and cfg.end and cfg.start > cfg.end:
        parser.error("起始日期不能晚于结束日期。")
    if not 1 <= cfg.pages <= 5 or not 1 <= cfg.limit <= 100 or not 0 <= cfg.details <= 10:
        parser.error("请检查 --pages (1–5)、--limit (1–100)、--details (0–10)。")
    if cfg.pages > 1 and (cfg.mode != "live" or cfg.source != "search"):
        parser.error("仅在线标题检索支持多页。")
    if cfg.source == "search" and cfg.mode == "live":
        if len(cfg.keyword) != 1:
            parser.error("在线标题检索一次需要一个 --keyword，会发送给中国政府采购网。")
        if bool(cfg.start) != bool(cfg.end):
            parser.error("在线标题检索请同时提供 --start 和 --end，或都省略。")
    return cfg


def main(argv=None):
    cfg = options(argv)
    if cfg.mode == "live":
        print("在线采集要求公网出口 IP 位于中国大陆境内。已收到手动确认，未自动定位。", file=sys.stderr)
    directory = cfg.output_dir or Path("runs") / datetime.now(CST).strftime("%Y%m%d-%H%M%S-%f")
    try:
        directory.mkdir(parents=True, exist_ok=False)
        with (directory / "announcement_raw.jsonl").open("x", encoding="utf-8") as raw:
            crawler = ProcurementCrawler(cfg, raw)
            rows = crawler.fetch_announcements(
                regions=cfg.region, announcement_types=cfg.type, date_start=cfg.start,
                date_end=cfg.end, use_mock=cfg.mode == "mock",
            )
        status = ("partial" if rows else "failed") if crawler.errors else "ok"
        result = {
            "mode": cfg.mode, "platform": PLATFORMS[cfg.source], "status": status,
            "finished_at": now(), "candidates": crawler.candidates, "count": len(rows),
            "filters": {k: getattr(cfg, k) for k in ("region", "type", "keyword", "exclude", "start", "end")},
            "errors": crawler.errors, "items": rows,
        }
        path = directory / "announcements.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        print(json.dumps({"mode": cfg.mode, "status": status, "count": len(rows),
                          "output": str(path), "errors": crawler.errors}, ensure_ascii=False))
        return 0 if status == "ok" else 1
    except FileExistsError:
        print("输出目录已存在，请选择新目录。原文件已保留。", file=sys.stderr)
    except (OSError, CrawlError) as exc:
        print(f"未完成采集。{exc}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
