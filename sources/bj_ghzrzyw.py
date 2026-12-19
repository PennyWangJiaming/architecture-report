"""北京市规划和自然资源委员会（yewu.ghzrzyw.beijing.gov.cn）公开信息。

已核验的两个数据接口（2026-12-19，匿名 GET，返回 JSON）：
1. 建设工程规划许可证
   /zkdncms/cxghspjggsszjsjsgcghxkz/esSearchList
   字段：xiangMuMingCheng(项目名称)、jianSheDanWei(建设单位)、
         faWenRiQi/scgsrq/publishTime(毫秒时间戳)、id 等。
2. 规划类公示
   /zkdncms/cxghpqgsghlgs/esSearchList
   字段：wzbt(标题)、fbrq(发布日期，毫秒时间戳)、gqsj(公示结束)、id 等；
   详情页：/gwxxfb/cxghghlgs/ghlgsxq.html?id=<id>

注意：
- 接口响应曾经很慢（实测 0.1–200 秒），根因是本机 IPv6 不可达、连接要等很久才回退
  IPv4；现在公共客户端的连接超时是 5 秒，会自动回退到 IPv4，通常几秒内完成；
  读超时仍设为 240 秒且不重试（慢接口不反复重试）；
- 建设工程规划许可证没有静态详情页，条目链接指向官网查询页；
- 每页最多取 50–100 条：建设工程规划许可证一次取 100 条（约覆盖 1–2 周，单次请求
  避免多次慢查询）；规划类公示取 50 条/页（一页约覆盖 1–1.5 个月）。
"""
from __future__ import annotations

import time
from datetime import date
from urllib.parse import quote

from .common import (
    ParseError,
    clean_text,
    http_get,
    make_client,
    make_item,
    parse_date,
    parse_html,
)

CODE = "bj_ghzrzyw"
NAME = "北京市规划和自然资源委员会"
WEB_BASE = "https://yewu.ghzrzyw.beijing.gov.cn/gwxxfb"
API_BASE = "https://yewu.ghzrzyw.beijing.gov.cn/zkdncms"

JSGCGH_LIST_URL = f"{WEB_BASE}/cxghjsgcgh/jsgcgh.html"
GHLGS_DETAIL_URL = f"{WEB_BASE}/cxghghlgs/ghlgsxq.html?id={{id}}"

API_HEADERS = {
    "Referer": "https://yewu.ghzrzyw.beijing.gov.cn/",
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}

JSGCGH_LIMIT = 100
GHLGS_LIMIT = 50
REQUEST_DELAY = 1.0
TIMEOUT = 240.0


def parse_jsgcgh(payload: dict) -> list:
    """解析“建设工程规划许可证”接口返回。"""
    rows = payload.get("data")
    if rows is None:
        raise ParseError(f"{CODE}: 建设工程规划许可证接口缺少 data 字段")
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = clean_text(row.get("xiangMuMingCheng"))
        if not title:
            continue
        pub = (
            parse_date(row.get("publishTime"))
            or parse_date(row.get("scgsrq"))
            or parse_date(row.get("faWenRiQi"))
        )
        buyer = clean_text(row.get("jianSheDanWei"))
        extra = "|".join(
            str(row.get(key) or "")
            for key in ("id", "faWenHao", "tongYiBianHao", "jianZhuGuiMo", "jianSheWeiZhi")
        )
        items.append(
            make_item(
                CODE,
                title,
                JSGCGH_LIST_URL,
                pub,
                buyer=buyer,
                notice_type="建设工程规划许可证",
                extra=extra,
            )
        )
    return items


def parse_ghlgs(payload: dict) -> list:
    """解析“规划类公示”接口返回。"""
    rows = payload.get("data")
    if rows is None:
        raise ParseError(f"{CODE}: 规划类公示接口缺少 data 字段")
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = clean_text(row.get("wzbt"))
        if not title:
            continue
        pub = parse_date(row.get("fbrq")) or parse_date(row.get("gqsj"))
        row_id = clean_text(row.get("id"))
        url = (
            GHLGS_DETAIL_URL.format(id=quote(row_id, safe=""))
            if row_id
            else f"{WEB_BASE}/cxghghlgs/ghlgs.html"
        )
        extra = "|".join(
            str(row.get(key) or "")
            for key in ("id", "laiyuan", "gqsj", "gsqx", "qxName")
        )
        items.append(
            make_item(
                CODE,
                title,
                url,
                pub,
                notice_type="规划类公示",
                extra=extra,
            )
        )
    return items


def _json_payload(resp) -> dict:
    try:
        payload = resp.json()
    except ValueError as exc:
        raise ParseError(f"{CODE}: 接口返回的不是合法 JSON") from exc
    if not isinstance(payload, dict):
        raise ParseError(f"{CODE}: 接口返回格式异常")
    if str(payload.get("code")) != "0":
        raise ParseError(
            f"{CODE}: 接口返回异常 code={payload.get('code')} msg={payload.get('msg')}"
        )
    return payload


def fetch(since: date) -> list:
    since_str = since.isoformat()
    all_items: list = []
    requests_made = 0

    # (接口地址, 额外参数, 解析函数, 每页条数, 最多取几页)
    feeds = [
        (
            f"{API_BASE}/cxghspjggsszjsjsgcghxkz/esSearchList",
            {"sortFieldOrder": "scgsrq@@desc"},
            parse_jsgcgh,
            JSGCGH_LIMIT,
            1,
        ),
        (
            f"{API_BASE}/cxghpqgsghlgs/esSearchList",
            {"sortFieldOrder": "gqsj@@desc"},
            parse_ghlgs,
            GHLGS_LIMIT,
            2,
        ),
    ]

    with make_client(timeout=TIMEOUT) as client:
        for api_url, extra_params, parser, limit, max_pages in feeds:
            for page in range(1, max_pages + 1):
                if requests_made:
                    time.sleep(REQUEST_DELAY)
                params = {"page": str(page), "limit": str(limit), "gjz": ""}
                params.update(extra_params)
                # 慢接口：不重试，避免一次运行被拖太久
                resp = http_get(
                    client, api_url, params=params, headers=API_HEADERS, retries=0
                )
                requests_made += 1
                payload = _json_payload(resp)
                rows = payload.get("data") or []
                page_items = parser(payload)
                all_items.extend(page_items)

                dates = [i.publish_date for i in page_items if i.publish_date]
                if len(rows) < limit or not dates or min(dates) < since_str:
                    break
    return all_items
