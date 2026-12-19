"""北京市公共资源交易服务平台（ggzyfw.beijing.gov.cn）。

已核验的静态列表栏目（2026-12-19）：
- 招标公告   /jyxxzbgg/index.html
- 招标计划   /jyxxgcjszbjh/index.html
- 资格预审公告 /jyxxggjtbyqs/index.html
- 政府采购公告 /jyxxcggg/index.html

列表结构：ul.article-listjy2 > li；标题在 a.divtitlejy 的 title 属性（或链接文字），
日期在 .list-times1。第 1 页 index.html，第 N 页（N>=2）index_N.html，每页 10 条。
"""
from __future__ import annotations

import time
from datetime import date
from urllib.parse import urljoin

from .common import ParseError, http_get, make_client, make_item, parse_date, parse_html

CODE = "bj_ggzy"
NAME = "北京市公共资源交易服务平台"
BASE_URL = "https://ggzyfw.beijing.gov.cn"

# (栏目目录, 公告类型标签)
FEEDS = [
    ("/jyxxzbgg/", "招标公告"),
    ("/jyxxgcjszbjh/", "招标计划"),
    ("/jyxxggjtbyqs/", "资格预审公告"),
    ("/jyxxcggg/", "政府采购公告"),
]

ITEMS_PER_PAGE = 10
# 该平台公告量很大（7 天窗口实测需要约 90–100 页），给足页数上限以保证覆盖完整；
# 仍然遇到早于 since 的日期就提前停止。2026-12-19 探测：7 天需 招标公告 ~27 页、
# 招标计划 ~14 页、资格预审 ~12 页、政府采购 ~42 页。
MAX_PAGES = 45
# 公告量大、页面多；间隔放宽到 1.5 秒，避免短时间请求过密触发站点限流
REQUEST_DELAY = 1.5
TIMEOUT = 30.0


def page_url(feed_dir: str, page: int) -> str:
    filename = "index.html" if page == 1 else f"index_{page}.html"
    return urljoin(BASE_URL, feed_dir.lstrip("/") + filename)


def parse_listing(content: bytes | str, url: str, notice_type: str) -> list:
    soup = parse_html(content)
    container = soup.select_one("ul.article-listjy2")
    if container is None:
        raise ParseError(f"{CODE}: 未找到列表 ul.article-listjy2，页面可能改版")

    items = []
    for li in container.find_all("li", recursive=False):
        link = li.find("a", href=True)
        if link is None:
            continue
        title = link.get("title") or link.get_text(" ", strip=True)
        date_el = li.select_one(".list-times1")
        pub = parse_date(date_el.get_text(" ", strip=True) if date_el else "")
        target = urljoin(url, link["href"])
        item = make_item(
            CODE,
            title,
            target,
            pub,
            notice_type=notice_type,
        )
        if item.title and item.url:
            items.append(item)
    return items


def fetch(since: date) -> list:
    """抓取 since（含）之后发布的条目；各栏目按日期倒序翻页，遇到更早日期即停。"""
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
