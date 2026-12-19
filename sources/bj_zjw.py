"""北京市住房和城乡建设委员会 · 施工许可信息（bjjs.zjw.beijing.gov.cn）。

已核验（2026-12-19）：
- 页面：http://bjjs.zjw.beijing.gov.cn/eportal/ui?pageId=53618592
  （该主机 HTTPS 超时，只有 HTTP 可访问）
- 无需登录；筛选表单 id=CommonSearchResult，POST 到同一 URL 并带 currentPage 翻页；
- 每页 15 条，table.gridview 列为：序号、工程名称、施工许可证号、建设单位、发证日期、详细信息；
- 详情链接形如 /eportal/ui?pageId=53618592&t=toDetail&gcbm=...
- 记录约 5.9 万条，每天新增十几条，7 天窗口最多取 12 页（180 条）封顶。
"""
from __future__ import annotations

import time
from datetime import date
from urllib.parse import urljoin

from .common import (
    ParseError,
    clean_text,
    http_get,
    http_post,
    make_client,
    make_item,
    parse_date,
    parse_html,
)

CODE = "bj_zjw"
NAME = "北京市住房和城乡建设委员会（施工许可）"
BASE_URL = "http://bjjs.zjw.beijing.gov.cn"
LIST_URL = f"{BASE_URL}/eportal/ui?pageId=53618592"

ITEMS_PER_PAGE = 15
MAX_PAGES = 12
REQUEST_DELAY = 0.8
TIMEOUT = 30.0


def parse_listing(content: bytes | str) -> list:
    soup = parse_html(content)
    tables = soup.select("table.gridview")
    if not tables:
        raise ParseError(f"{CODE}: 未找到施工许可列表 table.gridview，页面可能改版")

    items = []
    for table in tables:
        for tr in table.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < 5:
                continue  # 表头行（th）
            cells = [clean_text(td.get_text(" ", strip=True)) for td in tds]
            name = cells[1] if len(cells) > 1 else ""
            permit_no = cells[2] if len(cells) > 2 else ""
            buyer = cells[3] if len(cells) > 3 else ""
            pub = parse_date(cells[4] if len(cells) > 4 else "")
            link = tr.find("a", href=True)
            href = link["href"] if link else LIST_URL
            target = urljoin(BASE_URL, href)
            if not name:
                continue
            items.append(
                make_item(
                    CODE,
                    name,
                    target,
                    pub,
                    buyer=buyer,
                    notice_type="施工许可信息",
                    extra=permit_no,
                )
            )
    return items


def extract_form_fields(soup) -> dict:
    """取列表页筛选表单的隐藏/默认字段，翻页 POST 时原样带上。"""
    form = soup.find("form", {"id": "CommonSearchResult"}) or soup.find("form")
    if form is None:
        return {}
    fields: dict[str, str] = {}
    for inp in form.find_all("input"):
        name = inp.get("name")
        if not name:
            continue
        input_type = (inp.get("type") or "text").lower()
        if input_type == "image":
            continue
        fields[name] = inp.get("value") or ""
    return fields


def fetch(since: date) -> list:
    since_str = since.isoformat()
    all_items = []
    requests_made = 0

    with make_client(timeout=TIMEOUT) as client:
        # 第 1 页：GET
        resp = http_get(client, LIST_URL)
        requests_made += 1
        soup = parse_html(resp.content)
        page_items = parse_listing(resp.content)
        all_items.extend(page_items)
        form_fields = extract_form_fields(soup)
        dates = [i.publish_date for i in page_items if i.publish_date]
        need_more = bool(dates) and min(dates) >= since_str and len(page_items) >= ITEMS_PER_PAGE

        # 第 2..N 页：POST 表单，currentPage 递增
        page = 2
        while need_more and page <= MAX_PAGES:
            time.sleep(REQUEST_DELAY)
            data = dict(form_fields)
            data["currentPage"] = str(page)
            resp = http_post(client, LIST_URL, data=data)
            requests_made += 1
            page_items = parse_listing(resp.content)
            all_items.extend(page_items)
            dates = [i.publish_date for i in page_items if i.publish_date]
            if (
                len(page_items) < ITEMS_PER_PAGE
                or not dates
                or min(dates) < since_str
            ):
                break
            page += 1
    return all_items
