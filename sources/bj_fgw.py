"""北京市发展和改革委员会（fgw.beijing.gov.cn）公开批复与行政许可公示。

已核验栏目（2026-12-19）：
- 依申请转主动公开（项目建议书/可研/实施方案等批复）
  /fgwzwgk/ysqzzdgk/index.htm
- 行政许可公示（节能审查、核准批复等）
  /fzggzl/yfxz/xzxk_sgs/index.htm

列表结构：ul.list > li > a + span(日期)。第 1 页 index.htm，
第 N 页（N>=2）index_{N-1}.htm，每页 15 条，按日期倒序。
注意：这里都是项目批复/许可标题，通常不含“全过程咨询/项目管理”等词，
默认关键词过滤后可能长期为 0 条；如想单独放宽，可在 config.yaml 里给
该来源配置 extra_keywords。
"""
from __future__ import annotations

import time
from datetime import date
from urllib.parse import urljoin

from .common import ParseError, http_get, make_client, make_item, parse_date, parse_html

CODE = "bj_fgw"
NAME = "北京市发展和改革委员会"
BASE_URL = "https://fgw.beijing.gov.cn"

# (栏目目录, 公告类型标签)
FEEDS = [
    ("/fgwzwgk/ysqzzdgk/", "项目批复"),
    ("/fzggzl/yfxz/xzxk_sgs/", "行政许可公示"),
]

ITEMS_PER_PAGE = 15
MAX_PAGES = 5
REQUEST_DELAY = 1.0
TIMEOUT = 30.0


def page_url(feed_dir: str, page: int) -> str:
    filename = "index.htm" if page == 1 else f"index_{page - 1}.htm"
    return urljoin(BASE_URL, feed_dir.lstrip("/") + filename)


def parse_listing(content: bytes | str, url: str, notice_type: str) -> list:
    soup = parse_html(content)
    lists = soup.select("ul.list")
    if not lists:
        raise ParseError(f"{CODE}: 未找到列表 ul.list，页面可能改版")

    items = []
    for li in soup.select("ul.list li"):
        link = li.find("a", href=True)
        if link is None:
            continue
        title = link.get("title") or link.get_text(" ", strip=True)
        date_el = li.find("span")
        pub = parse_date(date_el.get_text(" ", strip=True) if date_el else "")
        target = urljoin(url, link["href"])
        item = make_item(CODE, title, target, pub, notice_type=notice_type)
        if item.title and item.url:
            items.append(item)
    return items


def fetch(since: date) -> list:
    since_str = since.isoformat()
    all_items = []
    requests_made = 0

    with make_client(timeout=TIMEOUT) as client:
        for feed_dir, notice_type in FEEDS:
            for page in range(1, MAX_PAGES + 1):
                if requests_made:
                    time.sleep(REQUEST_DELAY)
                url = page_url(feed_dir, page)
                resp = http_get(client, url)
                requests_made += 1
                page_items = parse_listing(resp.content, url, notice_type)
                all_items.extend(page_items)

                dates = [i.publish_date for i in page_items if i.publish_date]
                if (
                    len(page_items) < ITEMS_PER_PAGE
                    or not dates
                    or min(dates) < since_str
                ):
                    break
    return all_items
