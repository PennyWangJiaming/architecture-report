"""各来源解析器、通用过滤与日期工具的离线测试（只用 tests/fixtures 里的真实页面样本）。"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from sources import (
    SOURCES,
    bj_fgw,
    bj_ggzy,
    bj_ghzrzyw,
    bj_jtw,
    bj_swj,
    bj_zjw,
    filter_items,
)
from sources.common import (
    ParseError,
    make_item,
    parse_date,
    parse_html,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------

def test_registry_contains_verified_sources():
    assert list(SOURCES) == [
        "bj_ggzy",
        "bj_jtw",
        "bj_swj",
        "bj_fgw",
        "bj_zjw",
        "bj_ghzrzyw",
    ]
    for code, spec in SOURCES.items():
        assert spec.code == code
        assert spec.name
        assert callable(spec.fetch)


# ---------------------------------------------------------------------------
# bj_ggzy
# ---------------------------------------------------------------------------

def test_ggzy_page_urls():
    assert bj_ggzy.page_url("/jyxxzbgg/", 1) == "https://ggzyfw.beijing.gov.cn/jyxxzbgg/index.html"
    assert bj_ggzy.page_url("/jyxxzbgg/", 2) == "https://ggzyfw.beijing.gov.cn/jyxxzbgg/index_2.html"


def test_ggzy_parse_listing():
    content = (FIXTURES / "bj_ggzy_zbgg.html").read_bytes()
    url = bj_ggzy.page_url("/jyxxzbgg/", 1)
    items = bj_ggzy.parse_listing(content, url, "招标公告")
    assert len(items) == 10

    first = items[0]
    assert first.source == "bj_ggzy"
    assert first.title == "首都师范大学未来实验学校扩建项目中标结果公告"
    assert first.publish_date == "2026-12-19"
    assert first.notice_type == "招标公告"
    assert first.url == "https://ggzyfw.beijing.gov.cn/jyxxzbgg/20261219/5842978.html"
    assert first.buyer == ""
    assert first.deadline == ""
    assert len(first.content_hash) == 64

    # 同一页面重复解析 → 指纹稳定
    again = bj_ggzy.parse_listing(content, url, "招标公告")
    assert [i.fingerprint() for i in items] == [i.fingerprint() for i in again]
    # 全部有日期和绝对链接
    assert all(i.publish_date and i.url.startswith("https://") for i in items)


def test_ggzy_layout_change_raises():
    with pytest.raises(ParseError):
        bj_ggzy.parse_listing("<html><body>改版了</body></html>", "https://example.com/", "招标公告")


def _ggzy_page(dates: list[str], prefix: str) -> bytes:
    lis = "".join(
        f'<li><a class="divtitlejy" href="/t/{prefix}{i}.html" title="{prefix}{i}">'
        f'{prefix}{i}</a><span class="list-times1">{d}</span></li>'
        for i, d in enumerate(dates)
    )
    return f'<html><body><ul class="article-listjy2">{lis}</ul></body></html>'.encode("utf-8")


class _FakeClient:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeResponse:
    def __init__(self, content: bytes):
        self.content = content


def _patch_ggzy_fetch(monkeypatch, pages: dict[str, bytes], requested: list[str]):
    def fake_http_get(client, url, **kwargs):
        requested.append(url)
        return _FakeResponse(pages[url.rsplit("/", 1)[-1]])

    monkeypatch.setattr(bj_ggzy, "FEEDS", [("/testfeed/", "招标公告")])
    monkeypatch.setattr(bj_ggzy, "make_client", lambda timeout=30.0: _FakeClient())
    monkeypatch.setattr(bj_ggzy, "http_get", fake_http_get)
    monkeypatch.setattr(bj_ggzy.time, "sleep", lambda _s: None)


def test_ggzy_fetch_pages_until_older_than_since(monkeypatch):
    pages = {
        "index.html": _ggzy_page(["2026-12-15"] * 10, "p1_"),
        "index_2.html": _ggzy_page(["2026-12-13"] * 10, "p2_"),
        "index_3.html": _ggzy_page(["2026-12-12"] * 10, "p3_"),
        "index_4.html": _ggzy_page(["2026-12-11"] * 10, "p4_"),
    }
    requested: list[str] = []
    _patch_ggzy_fetch(monkeypatch, pages, requested)

    items = bj_ggzy.fetch(date(2026, 12, 13))
    assert [u.rsplit("/", 1)[-1] for u in requested] == [
        "index.html",
        "index_2.html",
        "index_3.html",
    ]
    assert len(items) == 30
    assert all(u.startswith("https://ggzyfw.beijing.gov.cn/t/") for u in [i.url for i in items])


def test_ggzy_fetch_stops_on_short_page(monkeypatch):
    pages = {"index.html": _ggzy_page(["2026-12-15"] * 9, "p1_")}
    requested: list[str] = []
    _patch_ggzy_fetch(monkeypatch, pages, requested)

    items = bj_ggzy.fetch(date(2026, 12, 13))
    assert len(items) == 9
    assert [u.rsplit("/", 1)[-1] for u in requested] == ["index.html"]


def test_ggzy_fetch_respects_max_pages(monkeypatch):
    # 所有页面都在窗口内时，不能无限翻页，最多 MAX_PAGES 页
    pages = {
        ("index.html" if n == 1 else f"index_{n}.html"): _ggzy_page(
            ["2026-12-18"] * 10, f"p{n}_"
        )
        for n in range(1, bj_ggzy.MAX_PAGES + 2)
    }
    requested: list[str] = []
    _patch_ggzy_fetch(monkeypatch, pages, requested)
    monkeypatch.setattr(bj_ggzy, "MAX_PAGES", 3)

    items = bj_ggzy.fetch(date(2026, 12, 13))
    assert len(items) == 30
    assert [u.rsplit("/", 1)[-1] for u in requested] == [
        "index.html",
        "index_2.html",
        "index_3.html",
    ]


# ---------------------------------------------------------------------------
# bj_fgw
# ---------------------------------------------------------------------------

def test_fgw_page_urls():
    base = "https://fgw.beijing.gov.cn/fgwzwgk/ysqzzdgk/"
    assert bj_fgw.page_url("/fgwzwgk/ysqzzdgk/", 1) == base + "index.htm"
    assert bj_fgw.page_url("/fgwzwgk/ysqzzdgk/", 2) == base + "index_1.htm"


def test_fgw_parse_listing():
    content = (FIXTURES / "bj_fgw_ysq.html").read_bytes()
    url = bj_fgw.page_url("/fgwzwgk/ysqzzdgk/", 1)
    items = bj_fgw.parse_listing(content, url, "项目批复")
    assert len(items) == 15
    first = items[0]
    assert first.title.startswith("关于文新街（文新南街-太福路）道路工程")
    assert first.publish_date == "2026-12-17"
    assert first.url == "https://fgw.beijing.gov.cn/fgwzwgk/ysqzzdgk/202612/t20261217_4997966.htm"
    assert first.notice_type == "项目批复"
    assert first.source == "bj_fgw"

    # 第二个栏目样本
    other = bj_fgw.parse_listing(
        (FIXTURES / "bj_fgw_xzxk.html").read_bytes(),
        bj_fgw.page_url("/fzggzl/yfxz/xzxk_sgs/", 1),
        "行政许可公示",
    )
    assert len(other) == 15
    assert other[0].publish_date == "2026-12-14"
    assert other[0].url.startswith("https://fgw.beijing.gov.cn/fzggzl/yfxz/xzxk_sgs/")


def test_fgw_layout_change_raises():
    with pytest.raises(ParseError):
        bj_fgw.parse_listing("<html><body>empty</body></html>", "https://example.com/", "项目批复")


# ---------------------------------------------------------------------------
# bj_jtw / bj_swj
# ---------------------------------------------------------------------------

def test_jtw_parse_listing():
    content = (FIXTURES / "bj_jtw_ztb.html").read_bytes()
    url = bj_jtw.page_url(1)
    assert url == "https://jtw.beijing.gov.cn/xxgk/ztbxx/index.html"
    assert bj_jtw.page_url(2) == "https://jtw.beijing.gov.cn/xxgk/ztbxx/index_1.html"

    items = bj_jtw.parse_listing(content, url)
    assert len(items) == 30
    first = items[0]
    assert first.title == "2026年市管城市道路桥梁健康工程-农展馆南路等6项道路健康工程中标结果公示"
    assert first.publish_date == "2026-12-18"
    assert first.url == "https://jtw.beijing.gov.cn/xxgk/ztbxx/202612/t20261218_5001580.html"
    assert first.notice_type == "招投标信息"
    assert items[-1].publish_date == "2026-12-09"


def test_jtw_layout_change_raises():
    with pytest.raises(ParseError):
        bj_jtw.parse_listing("<html><body>no list</body></html>", bj_jtw.page_url(1))


def test_swj_parse_listing():
    content = (FIXTURES / "bj_swj_zbgg.html").read_bytes()
    url = bj_swj.page_url(1)
    assert url == "https://swj.beijing.gov.cn/zwgk/zfcg/zbgg/index.html"
    assert bj_swj.page_url(2) == "https://swj.beijing.gov.cn/zwgk/zfcg/zbgg/index_1.html"

    items = bj_swj.parse_listing(content, url)
    assert len(items) == 10
    first = items[0]
    assert first.title == "中心机关水务综合保障-食材采购配送比选公告"
    assert first.publish_date == "2026-12-18"
    assert first.url == "https://swj.beijing.gov.cn/zwgk/zfcg/zbgg/202612/t20261218_5001934.html"
    assert first.notice_type == "招标公告"
    assert items[-1].publish_date == "2026-12-03"


def test_swj_layout_change_raises():
    with pytest.raises(ParseError):
        bj_swj.parse_listing("<html><body>no list</body></html>", bj_swj.page_url(1))


# ---------------------------------------------------------------------------
# bj_zjw
# ---------------------------------------------------------------------------

def test_zjw_parse_listing():
    content = (FIXTURES / "bj_zjw_sgxk.html").read_bytes()
    items = bj_zjw.parse_listing(content)
    assert len(items) == 15
    first = items[0]
    assert first.source == "bj_zjw"
    assert first.title == (
        "北京市丰台区城乡一体化槐房村和新宫村旧村改造项目NY-030（北区）地块"
        "R2二类居住用地项目（1#住宅楼等34项）"
    )
    assert first.buyer == "北京兆轩房地产开发有限公司"
    assert first.publish_date == "2026-12-18"
    assert first.notice_type == "施工许可信息"
    assert first.url == (
        "http://bjjs.zjw.beijing.gov.cn/eportal/ui?pageId=53618592"
        "&t=toDetail&gcbm=202612182003"
    )


def test_zjw_extract_form_fields():
    soup = parse_html((FIXTURES / "bj_zjw_sgxk.html").read_bytes())
    fields = bj_zjw.extract_form_fields(soup)
    assert fields["currentPage"] == "1"
    assert fields["pageSize"] == "15"
    assert fields["recordCount"].isdigit()
    assert "filter_LIKE_gcmc" in fields
    assert "OrderByField" in fields
    # 没有 name 的 input / type=image 不应进入表单数据
    assert all(k and v is not None for k, v in fields.items())


def test_zjw_layout_change_raises():
    with pytest.raises(ParseError):
        bj_zjw.parse_listing("<html><body><table class='other'></table></body></html>")


# ---------------------------------------------------------------------------
# bj_ghzrzyw
# ---------------------------------------------------------------------------

def test_ghz_parse_jsgcgh():
    payload = json.loads((FIXTURES / "bj_ghzrzyw_jsgcgh.json").read_text(encoding="utf-8"))
    items = bj_ghzrzyw.parse_jsgcgh(payload)
    assert len(items) == 10
    first = items[0]
    assert first.source == "bj_ghzrzyw"
    assert first.title == "北京西城区新文化街10号平房修缮工程（新文化街10号修缮项目）"
    assert first.buyer == "苏州怀新文舍物业管理发展有限公司"
    assert first.publish_date == "2026-12-19"
    assert first.notice_type == "建设工程规划许可证"
    assert first.url == "https://yewu.ghzrzyw.beijing.gov.cn/gwxxfb/cxghjsgcgh/jsgcgh.html"


def test_ghz_parse_ghlgs():
    payload = json.loads((FIXTURES / "bj_ghzrzyw_ghlgs.json").read_text(encoding="utf-8"))
    items = bj_ghzrzyw.parse_ghlgs(payload)
    assert len(items) == 10
    first = items[0]
    assert first.title.startswith("关于《北京延庆区延庆新城YQ00-0205街区果品公司地块规划综合实施方案》")
    assert first.publish_date == "2026-12-16"
    assert first.notice_type == "规划类公示"
    assert first.url == (
        "https://yewu.ghzrzyw.beijing.gov.cn/gwxxfb/cxghghlgs/ghlgsxq.html"
        "?id=eb825526b5fac4945f6cf3c83a068d1d"
    )


def test_ghz_parse_errors():
    with pytest.raises(ParseError):
        bj_ghzrzyw.parse_jsgcgh({"code": "0"})
    with pytest.raises(ParseError):
        bj_ghzrzyw.parse_ghlgs({"code": "0", "data": None})

    class FakeResponse:
        def json(self):
            return {"code": "1", "msg": "接口维护中"}

    with pytest.raises(ParseError):
        bj_ghzrzyw._json_payload(FakeResponse())


def test_ghz_content_hash_changes_with_fields():
    payload = json.loads((FIXTURES / "bj_ghzrzyw_jsgcgh.json").read_text(encoding="utf-8"))
    before = bj_ghzrzyw.parse_jsgcgh(payload)[0]
    payload["data"][0]["jianZhuGuiMo"] = "999平方米"
    after = bj_ghzrzyw.parse_jsgcgh(payload)[0]
    assert before.fingerprint() != after.fingerprint()


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-12-18", "2026-12-18"),
        ("2026/12/08", "2026-12-08"),
        ("2026.1.5", "2026-01-05"),
        ("2026年12月18日", "2026-12-18"),
        ("发布时间：2026-12-18 09:30", "2026-12-18"),
        ("20261218", "2026-12-18"),
        ("1797642000000", "2026-12-19"),  # 毫秒时间戳，按北京时间
        ("1797642000", "2026-12-19"),  # 秒级时间戳
        ("", ""),
        ("   ", ""),
        ("暂无日期", ""),
        (None, ""),
        ("2026-13-40", ""),
    ],
)
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


def test_make_item_normalizes_and_hashes():
    a = make_item("bj_test", "  某项目   管理服务 ", "https://example.com/a", "2026-12-18")
    b = make_item("bj_test", "某项目 管理服务", "https://example.com/a", "2026-12-18")
    assert a.title == "某项目 管理服务"
    assert a.publish_date == "2026-12-18"
    assert a.content_hash == b.content_hash
    assert a.fingerprint() == b.fingerprint()

    c = make_item(
        "bj_test", "某项目 管理服务", "https://example.com/a", "2026-12-18", extra="新内容"
    )
    assert c.content_hash != a.content_hash
    assert c.fingerprint() != a.fingerprint()

    d = make_item("bj_test", "某项目 管理服务", "https://example.com/b", "2026-12-18")
    assert d.fingerprint() != a.fingerprint()


def _filter_fixture():
    return [
        make_item("s", "某学校项目全过程工程咨询招标公告", "https://e.com/1", "2026-12-18"),
        make_item("s", "某道路工程项目管理服务招标公告", "https://e.com/2", "2026-12-13"),
        make_item("s", "某道路代建项目招标公告", "https://e.com/3", "2026-12-12"),
        make_item("s", "某安置房项目管理招标公告", "https://e.com/4", "2026-12-19"),
        make_item("s", "某食材采购项目管理公告", "https://e.com/5", "2026-12-18"),
        make_item("s", "某全过程咨询公告（无日期）", "https://e.com/6", ""),
        make_item("s", "某老旧小区改造项目管理公告", "https://e.com/7", "2026-12-16"),
    ]


def test_filter_items_keywords_and_window():
    items = _filter_fixture()
    kept = filter_items(
        items,
        keywords=["全过程工程咨询", "全过程咨询", "项目管理", "代建"],
        exclude_keywords=["食材"],
        since="2026-12-13",
        until="2026-12-19",
    )
    assert [i.url for i in kept] == ["https://e.com/1", "https://e.com/2", "https://e.com/4", "https://e.com/7"]
    assert all(i.matched_keyword for i in kept)
    assert kept[0].matched_keyword == "全过程工程咨询"
    assert kept[1].matched_keyword == "项目管理"


def test_filter_items_extra_keywords_only_extend_given_source_list():
    items = [
        make_item("s", "某学校新建项目招标", "https://e.com/8", "2026-12-18"),
        make_item("s", "某道路项目管理招标", "https://e.com/9", "2026-12-18"),
    ]
    kept = filter_items(
        items,
        keywords=["项目管理"],
        extra_keywords=["学校"],
        since="2026-12-13",
        until="2026-12-19",
    )
    assert [i.url for i in kept] == ["https://e.com/8", "https://e.com/9"]
    # 不改动原始条目时也可以只传全局关键词
    kept_global = filter_items(items, keywords=["项目管理"], since="2026-12-13", until="2026-12-19")
    assert [i.url for i in kept_global] == ["https://e.com/9"]


def test_filter_items_keyword_casefold_and_exclude_casefold():
    items = [make_item("s", "EPC 项目管理咨询", "https://e.com/10", "2026-12-18")]
    kept = filter_items(items, keywords=["epc"], exclude_keywords=[])
    assert len(kept) == 1
    assert filter_items(items, keywords=["项目管理"], exclude_keywords=["epc"]) == []


def test_make_client_uses_short_connect_timeout():
    from sources.common import CONNECT_TIMEOUT, make_client

    with make_client(timeout=240.0) as client:
        assert client.timeout.connect == CONNECT_TIMEOUT
        assert client.timeout.read == 240.0
    with make_client(timeout=30.0) as client:
        assert client.timeout.connect == CONNECT_TIMEOUT
        assert client.timeout.read == 30.0


def test_http_helpers_do_not_pass_timeout_none(monkeypatch):
    """timeout=None 若传给 httpx 会关闭超时；必须省略参数，让 client 默认超时生效。"""
    import httpx

    from sources import common

    seen: list[dict] = []

    class FakeResponse:
        def raise_for_status(self):
            return None

    class FakeClient:
        def get(self, url, **kwargs):
            seen.append({"method": "get", "url": url, **kwargs})
            return FakeResponse()

        def post(self, url, **kwargs):
            seen.append({"method": "post", "url": url, **kwargs})
            return FakeResponse()

    client = FakeClient()
    common.http_get(client, "https://example.com/a", params={"x": "1"})
    common.http_get(client, "https://example.com/b", timeout=12.0)
    common.http_post(client, "https://example.com/c", data={"p": "2"})
    assert seen[0]["method"] == "get" and "timeout" not in seen[0]
    assert seen[0]["params"] == {"x": "1"}
    assert seen[1]["timeout"] == 12.0
    assert seen[2]["method"] == "post" and "timeout" not in seen[2]
    assert seen[2]["data"] == {"p": "2"}

    # 网络错误按 retries 重试，最终仍失败则把异常抛出
    attempts = []
    monkeypatch.setattr(common.time, "sleep", lambda _s: None)

    class FailingClient:
        def get(self, url, **kwargs):
            attempts.append(kwargs)
            raise httpx.ConnectError("模拟连接失败")

    with pytest.raises(httpx.ConnectError):
        common.http_get(FailingClient(), "https://example.com/x", retries=1)
    assert len(attempts) == 2
    assert all("timeout" not in call for call in attempts)
