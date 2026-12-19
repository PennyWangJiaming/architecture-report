"""各来源共用的工具：统一条目结构、日期解析、HTTP 请求、关键词过滤。

原则：
- 只访问匿名公开页面，不处理登录、验证码、付费墙；
- 请求低频、串行，单个来源内请求间隔不少于 1 秒（住建委约 0.8 秒）；
- 连接超时单独设为 5 秒（读超时仍按各来源设置）：这样 DNS 同时返回不可达的 IPv6
  和可用的 IPv4 时，socket.create_connection 会在 5 秒后自动回退到 IPv4；
- 解析失败（页面改版）明确抛出 ParseError，让主流程在日志和邮件底部提示，
  而不是悄悄返回 0 条。
"""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Sequence

import httpx
from bs4 import BeautifulSoup

BEIJING_TZ = timezone(timedelta(hours=8))

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

DEFAULT_TIMEOUT = 30.0
CONNECT_TIMEOUT = 5.0

_DATE_PATTERN = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})")


class ParseError(RuntimeError):
    """页面/接口结构与预期不符（通常是网站改版）。"""


@dataclass
class Item:
    """统一的信息条目。字段拿不到就留空，不编造。"""

    source: str
    title: str
    url: str
    publish_date: str  # YYYY-MM-DD
    buyer: str = ""
    deadline: str = ""
    notice_type: str = ""
    content_hash: str = ""

    # 以下为运行时临时字段，不写入 sent.json
    matched_keyword: str = ""
    is_update: bool = False

    def fingerprint(self) -> str:
        """发给家里人看的那条内容的唯一指纹（同一链接内容变了指纹就变）。"""
        payload = "\x1f".join(
            [self.source, self.url, self.title, self.publish_date, self.content_hash]
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def to_sent_record(self, sent_at: str) -> dict:
        return {
            "source": self.source,
            "url": self.url,
            "title": self.title,
            "publish_date": self.publish_date,
            "buyer": self.buyer,
            "deadline": self.deadline,
            "notice_type": self.notice_type,
            "content_hash": self.content_hash,
            "sent_at": sent_at,
        }


def clean_text(value: object) -> str:
    """去掉首尾空白、把连续空白（含 &nbsp;）压成一个空格。"""
    if value is None:
        return ""
    text = str(value).replace("\xa0", " ").replace("\u3000", " ")
    return " ".join(text.split()).strip()


def parse_date(value: object) -> str:
    """尽量把各种日期写法转成 YYYY-MM-DD；认不出返回空字符串。

    支持：2026-12-18、2026/12/18、2026.12.18、2026年12月18日、
    20261218、10 位秒级时间戳、13 位毫秒级时间戳。
    """
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""

    m = _DATE_PATTERN.search(text)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return ""

    if text.isdigit():
        # 20261218 这种 8 位日期
        if len(text) == 8:
            try:
                return date(int(text[:4]), int(text[4:6]), int(text[6:8])).isoformat()
            except ValueError:
                return ""
        # 秒 / 毫秒时间戳
        if len(text) >= 10:
            number = int(text)
            if len(text) >= 12:
                number = number / 1000.0
            try:
                return datetime.fromtimestamp(number, BEIJING_TZ).strftime("%Y-%m-%d")
            except (OverflowError, OSError, ValueError):
                return ""
    return ""


def compute_content_hash(*parts: object) -> str:
    payload = "\x1f".join(clean_text(p) for p in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def make_item(
    source: str,
    title: object,
    url: object,
    publish_date: object,
    *,
    buyer: object = "",
    deadline: object = "",
    notice_type: object = "",
    extra: object = "",
) -> Item:
    """构造 Item 并计算内容哈希（标题+日期+已抽取字段+来源额外内容）。"""
    clean_title = clean_text(title)
    clean_url = str(url or "").strip()
    pub = parse_date(publish_date)
    clean_buyer = clean_text(buyer)
    clean_deadline = clean_text(deadline)
    clean_type = clean_text(notice_type)
    content_hash = compute_content_hash(
        clean_title, pub, clean_buyer, clean_deadline, clean_type, extra
    )
    return Item(
        source=source,
        title=clean_title,
        url=clean_url,
        publish_date=pub,
        buyer=clean_buyer,
        deadline=clean_deadline,
        notice_type=clean_type,
        content_hash=content_hash,
    )


def parse_html(content: bytes | str) -> BeautifulSoup:
    """用 lxml 解析 HTML；直接传 bytes，让 BeautifulSoup 依据页面 meta 判断编码。"""
    return BeautifulSoup(content, "lxml")


def make_client(timeout: float = DEFAULT_TIMEOUT) -> httpx.Client:
    return httpx.Client(
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "zh-CN,zh;q=0.9",
        },
        timeout=httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT, timeout)),
        follow_redirects=True,
    )


def http_get(
    client: httpx.Client,
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: float | None = None,
    retries: int = 1,
) -> httpx.Response:
    """GET，网络错误或 5xx 时重试 retries 次；4xx 直接抛错。

    注意：timeout 为 None 时不能把 timeout=None 传给 httpx（那会关闭超时），
    而是省略该参数，让 client 的默认超时生效。
    """
    extra = {"timeout": timeout} if timeout is not None else {}
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = client.get(url, params=params, headers=headers, **extra)
            resp.raise_for_status()
            return resp
        except httpx.HTTPStatusError as exc:
            last_exc = exc
            status = exc.response.status_code
            if status < 500 or attempt >= retries:
                raise
        except httpx.HTTPError as exc:
            last_exc = exc
            if attempt >= retries:
                raise
        time.sleep(1.5)
    assert last_exc is not None
    raise last_exc


def http_post(
    client: httpx.Client,
    url: str,
    *,
    data: dict | None = None,
    headers: dict | None = None,
    timeout: float | None = None,
    retries: int = 1,
) -> httpx.Response:
    """POST 表单，逻辑同 http_get。"""
    extra = {"timeout": timeout} if timeout is not None else {}
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = client.post(url, data=data, headers=headers, **extra)
            resp.raise_for_status()
            return resp
        except httpx.HTTPStatusError as exc:
            last_exc = exc
            status = exc.response.status_code
            if status < 500 or attempt >= retries:
                raise
        except httpx.HTTPError as exc:
            last_exc = exc
            if attempt >= retries:
                raise
        time.sleep(1.5)
    assert last_exc is not None
    raise last_exc


def filter_items(
    items: Iterable[Item],
    keywords: Sequence[str],
    exclude_keywords: Sequence[str] = (),
    since: str | None = None,
    until: str | None = None,
    extra_keywords: Sequence[str] = (),
) -> list[Item]:
    """按日期窗口、关键词、排除词过滤；标题命中任一关键词才保留。

    - since / until 都是 YYYY-MM-DD，闭区间；
    - extra_keywords 追加在全局关键词之后（给某些来源单独放宽用）；
    - 没有有效发布日期的条目无法确认是否本周，直接跳过。
    """
    all_keywords: list[str] = []
    for word in list(keywords) + list(extra_keywords):
        w = clean_text(word)
        if w and w not in all_keywords:
            all_keywords.append(w)
    excludes = [clean_text(w).casefold() for w in exclude_keywords if clean_text(w)]

    result: list[Item] = []
    for item in items:
        if not item.title or not item.publish_date:
            continue
        if since and item.publish_date < since:
            continue
        if until and item.publish_date > until:
            continue
        title_folded = item.title.casefold()
        if any(word in title_folded for word in excludes):
            continue
        matched = ""
        for word in all_keywords:
            if word.casefold() in title_folded:
                matched = word
                break
        if not matched:
            continue
        item.matched_keyword = matched
        result.append(item)
    return result
