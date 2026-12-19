"""北京市交通委员会 · 招投标信息（jtw.beijing.gov.cn/xxgk/ztbxx/）。

已核验（2026-12-19）：
- 静态列表：div.publicity ul > li > a + span.pull-right(日期)
- 第 1 页 index.html，第 N 页（N>=2）index_{N-1}.html，每页 30 条，共 34 页
- 列表含招标计划、招标公告、中标候选人公示、中标结果等
"""
from __future__ import annotations

import time
from datetime import date
from urllib.parse import urljoin

from .common import ParseError, http_get, make_client, make_item, parse_date, parse_html

CODE = "bj_jtw"
NAME = "北京市交通委员会（招投标信息）"
BASE_URL = "https://jtw.beijing.gov.cn/xxgk/ztbxx/"

ITEMS_PER_PAGE = 30
MAX_PAGES = 3
REQUEST_DELAY = 1.0
TIMEOUT = 30.0


def page_url(page: int) -> str:
    filename = "index.html" if page == 1 else f"index_{page - 1}.html"
    return urljoin(BASE_URL, filename)


def parse_listing(content: bytes | str, url: str) -> list:
    soup = parse_html(content)
    container = soup.select_one("div.publicity ul")
    if container is None:
        raise ParseError(f"{CODE}: 未找到列表 div.publicity ul，页面可能改版")

    items = []
    for li in container.find_all("li", recursive=False):
        link = li.find("a", href=True)
        if link is None:
            continue
        title = link.get("title") or link.get_text(" ", strip=True)
        date_el = li.select_one("span.pull-right") or li.find("span")
        pub = parse_date(date_el.get_text(" ", strip=True) if date_el else "")
        target = urljoin(url, link["href"])
        item = make_item(CODE, title, target, pub, notice_type="招投标信息")
        if item.title and item.url:
            items.append(item)
    return items


def fetch(since: date) -> list:
    since_str = since.isoformat()
    all_items = []
    requests_made = 0

    with make_client(timeout=TIMEOUT) as client:
        for page in range(1, MAX_PAGES + 1):
            if requests_made:
                time.sleep(REQUEST_DELAY)
            url = page_url(page)
            resp = http_get(client, url)
            requests_made += 1
            page_items = parse_listing(resp.content, url)
            all_items.extend(page_items)

            dates = [i.publish_date for i in page_items if i.publish_date]
            if (
                len(page_items) < ITEMS_PER_PAGE
                or not dates
                or min(dates) < since_str
            ):
                break
    return all_items
