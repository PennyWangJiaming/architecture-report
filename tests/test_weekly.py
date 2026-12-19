"""主流程、sent.json 去重、邮件渲染与配置的离线测试。"""
from __future__ import annotations

import json
import logging
from argparse import Namespace
from datetime import date, datetime
from pathlib import Path

import pytest
import yaml

import weekly
from sources import SourceSpec, SOURCES
from sources.common import BEIJING_TZ, make_item

ROOT = Path(__file__).resolve().parents[1]
FIXED_NOW = datetime(2026, 12, 19, 17, 0, tzinfo=BEIJING_TZ)


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------

class DummyLogger:
    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass

    def exception(self, *args, **kwargs):
        pass


def write_config(
    tmp_path: Path,
    *,
    codes: list[str] | None = None,
    mail: dict | None = None,
    days: int = 7,
    keywords: list[str] | None = None,
) -> Path:
    data = {
        "mail": mail or {},
        "sources": [
            {"code": code, "enabled": True} for code in (codes or ["bj_ggzy"])
        ],
        "filters": {
            "keywords": keywords if keywords is not None else ["项目管理", "全过程工程咨询"],
            "exclude_keywords": [],
            "days": days,
        },
    }
    path = tmp_path / "config.yaml"
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return path


def sample_items() -> list:
    return [
        make_item(
            "bj_ggzy",
            "某学校项目全过程工程咨询招标公告",
            "https://example.com/tender/1",
            "2026-12-18",
        ),
        make_item(
            "bj_ggzy",
            "某道路工程项目管理服务招标公告",
            "https://example.com/tender/2",
            "2026-12-14",
            buyer="某建设单位",
            deadline="2026-12-28",
            notice_type="招标公告",
        ),
        make_item(
            "bj_ggzy",
            "不相关的食材采购公告",
            "https://example.com/other",
            "2026-12-18",
        ),
        make_item(
            "bj_ggzy",
            "太旧的项目管理公告",
            "https://example.com/old",
            "2026-11-01",
        ),
    ]


def fake_spec(code: str, fetch_fn, name: str = "测试来源") -> SourceSpec:
    return SourceSpec(code=code, name=name, fetch=fetch_fn)


def prepared_report():
    item_new = make_item(
        "bj_ggzy",
        "某项目全过程工程咨询招标公告",
        "https://example.com/1",
        "2026-12-18",
        notice_type="招标公告",
    )
    item_update = make_item(
        "bj_zjw",
        "某项目施工许可（更正）",
        "https://example.com/2",
        "2026-12-17",
        buyer="某公司",
        notice_type="施工许可信息",
    )
    item_update.is_update = True
    ok = weekly.SourceResult(
        code="bj_ggzy",
        name="北京市公共资源交易服务平台",
        ok=True,
        fetched=12,
        matched=[item_new],
        new_items=[item_new],
    )
    ok2 = weekly.SourceResult(
        code="bj_zjw",
        name="北京市住房和城乡建设委员会（施工许可）",
        ok=True,
        fetched=30,
        matched=[item_update],
        new_items=[item_update],
    )
    failed = weekly.SourceResult(
        code="bj_jtw",
        name="北京市交通委员会（招投标信息）",
        ok=False,
        error="ReadTimeout: <b>连接超时</b>",
    )
    return weekly.Report(
        since=date(2026, 12, 13),
        until=date(2026, 12, 19),
        generated_at=FIXED_NOW,
        results=[ok, ok2, failed],
    )


# ---------------------------------------------------------------------------
# 日期 / 配置
# ---------------------------------------------------------------------------

def test_date_window():
    assert weekly.date_window(date(2026, 12, 19), 7) == ("2026-12-13", "2026-12-19")
    assert weekly.date_window(date(2026, 12, 19), 1) == ("2026-12-19", "2026-12-19")
    with pytest.raises(ValueError):
        weekly.date_window(date(2026, 12, 19), 0)


def test_load_real_config_files():
    for name in ("config.yaml", "config.example.yaml"):
        config = weekly.load_config(ROOT / name)
        assert config.keywords == ["全过程工程咨询", "全过程咨询", "项目管理", "代建"]
        assert config.exclude_keywords == []
        assert config.days == 7
        assert [s.code for s in config.sources] == [
            "bj_ggzy",
            "bj_fgw",
            "bj_ghzrzyw",
            "bj_zjw",
            "bj_jtw",
            "bj_swj",
        ]
        assert all(s.enabled for s in config.sources)


def test_load_config_rejects_unknown_source(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text(
        "sources:\n  - code: bj_not_exist\n    enabled: true\n"
        "filters:\n  keywords: [项目管理]\n",
        encoding="utf-8",
    )
    with pytest.raises(weekly.ConfigError, match="不是已注册来源"):
        weekly.load_config(path)


def test_load_config_rejects_empty_keywords(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text(
        "sources:\n  - code: bj_ggzy\n    enabled: true\nfilters:\n  keywords: []\n",
        encoding="utf-8",
    )
    with pytest.raises(weekly.ConfigError, match="keywords"):
        weekly.load_config(path)


def test_load_config_rejects_bad_days(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text(
        "sources:\n  - code: bj_ggzy\n    enabled: true\n"
        "filters:\n  keywords: [项目管理]\n  days: true\n",
        encoding="utf-8",
    )
    with pytest.raises(weekly.ConfigError, match="days"):
        weekly.load_config(path)


def test_load_config_parses_extra_keywords(tmp_path):
    path = tmp_path / "ok.yaml"
    path.write_text(
        "sources:\n"
        "  - code: bj_zjw\n"
        "    enabled: true\n"
        "    extra_keywords: [学校, 医院]\n"
        "filters:\n"
        "  keywords: [项目管理]\n"
        "  exclude_keywords: [食材]\n"
        "  days: 14\n",
        encoding="utf-8",
    )
    config = weekly.load_config(path)
    assert config.days == 14
    assert config.exclude_keywords == ["食材"]
    assert config.sources[0].extra_keywords == ["学校", "医院"]


# ---------------------------------------------------------------------------
# sent.json
# ---------------------------------------------------------------------------

def test_load_sent_state_missing_file(tmp_path):
    assert weekly.load_sent_state(tmp_path / "none.json") == {}


def test_save_and_load_sent_state_roundtrip(tmp_path):
    path = tmp_path / "data" / "sent.json"
    sent = {
        "abc": {
            "source": "bj_ggzy",
            "url": "https://example.com/1",
            "title": "某项目",
            "publish_date": "2026-12-18",
            "sent_at": "2026-12-19T17:00:00+08:00",
        }
    }
    weekly.save_sent_state(sent, path)
    assert weekly.load_sent_state(path) == sent
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert "sent" in payload


def test_load_sent_state_invalid_json(tmp_path):
    path = tmp_path / "sent.json"
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        weekly.load_sent_state(path)


def test_load_sent_state_invalid_shape(tmp_path):
    path = tmp_path / "sent.json"
    path.write_text('["not", "a", "dict"]', encoding="utf-8")
    with pytest.raises(ValueError, match="sent.json"):
        weekly.load_sent_state(path)


def test_apply_new_items_skips_sent_and_marks_updates():
    old = make_item("bj_ggzy", "旧标题", "https://e.com/1", "2026-12-10")
    updated = make_item("bj_ggzy", "新标题（更正）", "https://e.com/1", "2026-12-18")
    fresh = make_item("bj_ggzy", "全新项目", "https://e.com/2", "2026-12-17")
    duplicate = make_item("bj_ggzy", "全新项目", "https://e.com/2", "2026-12-17")

    sent = {
        old.fingerprint(): {
            "source": old.source,
            "url": old.url,
            "title": old.title,
            "publish_date": old.publish_date,
        }
    }
    result = weekly.SourceResult(
        code="bj_ggzy",
        name="测试来源",
        ok=True,
        matched=[updated, fresh, duplicate],
    )
    failed = weekly.SourceResult(
        code="bj_jtw", name="失败来源", ok=False, error="boom", matched=[fresh]
    )

    weekly.apply_new_items([result, failed], sent)
    assert [i.title for i in result.new_items] == ["新标题（更正）", "全新项目"]
    assert result.new_items[0].is_update is True
    assert result.new_items[1].is_update is False
    assert failed.new_items == []


# ---------------------------------------------------------------------------
# 邮件渲染
# ---------------------------------------------------------------------------

def test_build_email_contains_sections_and_coverage():
    report = prepared_report()
    email = weekly.build_email(
        report,
        keywords=["全过程工程咨询", "项目管理"],
        exclude_keywords=[],
        days=7,
    )
    assert email.subject == "北京工程咨询项目周报（12/13–12/19，新增 2 条）"
    html = email.html_body
    assert "{{" not in html
    assert "北京市公共资源交易服务平台" in html
    assert "某项目全过程工程咨询招标公告" in html
    assert "https://example.com/1" in html
    assert "内容更新" in html
    assert "某公司" in html
    assert "ReadTimeout" in html
    assert "&lt;b&gt;连接超时&lt;/b&gt;" in html  # 错误信息已转义
    assert "暂未覆盖" in html
    assert "ccgp-beijing.gov.cn" in html
    assert "成功抓取（2/3）" in html
    assert "抓取失败或可能改版（1）" in html

    text = email.text_body
    assert "统计周期：2026-12-13 至 2026-12-19" in text
    assert "【北京市公共资源交易服务平台】新增 1 条" in text
    assert "https://example.com/1" in text
    assert "来源覆盖说明" in text
    assert "ReadTimeout" in text


def test_build_email_escapes_dangerous_content():
    item = make_item(
        "bj_ggzy",
        '<script>alert("x")</script> 项目管理',
        "javascript:alert(1)",
        "2026-12-18",
        buyer='<img src=x onerror="alert(1)">',
        notice_type="<b>类型</b>",
    )
    result = weekly.SourceResult(
        code="bj_ggzy", name="测试来源", ok=True, matched=[item], new_items=[item]
    )
    report = weekly.Report(
        since=date(2026, 12, 13),
        until=date(2026, 12, 19),
        generated_at=FIXED_NOW,
        results=[result],
    )
    email = weekly.build_email(
        report, keywords=["项目管理"], exclude_keywords=[], days=7
    )
    assert "<script>alert" not in email.html_body
    assert 'href="javascript:' not in email.html_body
    assert "&lt;script&gt;alert" in email.html_body
    assert "&lt;b&gt;类型&lt;/b&gt;" in email.html_body
    assert "&lt;img src=x" in email.html_body


def test_build_email_zero_items_and_all_failed():
    ok_empty = weekly.SourceResult(
        code="bj_ggzy", name="测试来源", ok=True, fetched=10, matched=[]
    )
    failed = weekly.SourceResult(
        code="bj_jtw", name="失败来源", ok=False, error="Timeout"
    )
    report = weekly.Report(
        since=date(2026, 12, 13),
        until=date(2026, 12, 19),
        generated_at=FIXED_NOW,
        results=[ok_empty, failed],
    )
    email = weekly.build_email(
        report, keywords=["项目管理"], exclude_keywords=[], days=7
    )
    assert "新增 0 条" in email.subject
    assert "本周没有发现符合当前关键词" in email.html_body
    assert "有 1 个来源抓取失败" in email.html_body
    assert "本周没有发现符合当前关键词" in email.text_body


# ---------------------------------------------------------------------------
# SMTP 配置
# ---------------------------------------------------------------------------

def test_build_mail_settings_missing_fields():
    with pytest.raises(weekly.MailConfigError) as exc:
        weekly.build_mail_settings({})
    message = str(exc.value)
    assert "mail.smtp_host" in message
    assert "mail.password" in message
    assert "mail.to" in message


def test_build_mail_settings_valid_defaults():
    settings = weekly.build_mail_settings(
        {
            "smtp_host": "smtp.qq.com",
            "smtp_port": 465,
            "username": "me@qq.com",
            "password": "auth-code",
            "to": ["me@qq.com", "family@example.com"],
        }
    )
    assert settings["use_ssl"] is True
    assert settings["from_addr"] == "me@qq.com"
    assert settings["to_list"] == ["me@qq.com", "family@example.com"]

    starttls = weekly.build_mail_settings(
        {
            "smtp_host": "smtp.example.com",
            "smtp_port": "587",
            "use_ssl": False,
            "username": "me@example.com",
            "password": "x",
            "to": "a@example.com",
        }
    )
    assert starttls["use_ssl"] is False
    assert starttls["to_list"] == ["a@example.com"]


# ---------------------------------------------------------------------------
# 主流程（用假来源，不联网）
# ---------------------------------------------------------------------------

def test_dry_run_writes_preview_without_sent_json(tmp_path, monkeypatch, capsys):
    config_path = write_config(tmp_path, codes=["bj_ggzy", "bj_jtw"])
    monkeypatch.setattr(weekly, "setup_logging", lambda: DummyLogger())
    monkeypatch.setattr(weekly, "now_beijing", lambda: FIXED_NOW)
    monkeypatch.setattr(weekly, "PREVIEW_PATH", tmp_path / "preview.html")
    monkeypatch.setattr(weekly, "SENT_PATH", tmp_path / "sent.json")

    def ok_fetch(since):
        assert since == date(2026, 12, 13)
        return sample_items()

    def fail_fetch(since):
        raise RuntimeError("模拟来源改版")

    monkeypatch.setitem(SOURCES, "bj_ggzy", fake_spec("bj_ggzy", ok_fetch, "测试交易平台"))
    monkeypatch.setitem(SOURCES, "bj_jtw", fake_spec("bj_jtw", fail_fetch, "测试交通委"))

    rc = weekly.run(Namespace(dry_run=True, source=None, config=str(config_path)))

    assert rc == 0
    preview = (tmp_path / "preview.html").read_text(encoding="utf-8")
    assert "某学校项目全过程工程咨询招标公告" in preview
    assert "某道路工程项目管理服务招标公告" in preview
    assert "测试交通委" in preview
    assert "模拟来源改版" in preview
    assert "不相关的食材采购公告" not in preview
    assert not (tmp_path / "sent.json").exists()
    out = capsys.readouterr().out
    assert "[试运行]" in out
    assert "新增 2 条" in out


def test_real_run_sends_then_second_run_does_not_duplicate(tmp_path, monkeypatch):
    mail = {
        "smtp_host": "smtp.example.com",
        "smtp_port": 465,
        "username": "me@example.com",
        "password": "auth-code",
        "from": "me@example.com",
        "to": ["me@example.com"],
        "send_when_empty": False,
    }
    config_path = write_config(tmp_path, mail=mail)
    monkeypatch.setattr(weekly, "setup_logging", lambda: DummyLogger())
    monkeypatch.setattr(weekly, "now_beijing", lambda: FIXED_NOW)
    monkeypatch.setattr(weekly, "PREVIEW_PATH", tmp_path / "preview.html")
    monkeypatch.setattr(weekly, "SENT_PATH", tmp_path / "sent.json")
    monkeypatch.setitem(
        SOURCES,
        "bj_ggzy",
        fake_spec("bj_ggzy", lambda since: sample_items(), "测试交易平台"),
    )

    calls = []

    def fake_send(settings, subject, text_body, html_body):
        calls.append((settings, subject, text_body, html_body))

    monkeypatch.setattr(weekly, "send_email", fake_send)

    rc = weekly.run(Namespace(dry_run=False, source=None, config=str(config_path)))
    assert rc == 0
    assert len(calls) == 1
    subject, text, html = calls[0][1], calls[0][2], calls[0][3]
    assert "新增 2 条" in subject
    assert "某学校项目全过程工程咨询招标公告" in html
    assert "某道路工程项目管理服务招标公告" in text
    sent = weekly.load_sent_state(tmp_path / "sent.json")
    assert len(sent) == 2

    # 再跑一次：同样内容不应重复发送
    rc2 = weekly.run(Namespace(dry_run=False, source=None, config=str(config_path)))
    assert rc2 == 0
    assert len(calls) == 1
    assert len(weekly.load_sent_state(tmp_path / "sent.json")) == 2


def test_smtp_failure_does_not_write_sent_json(tmp_path, monkeypatch, capsys):
    mail = {
        "smtp_host": "smtp.example.com",
        "smtp_port": 465,
        "username": "me@example.com",
        "password": "auth-code",
        "to": ["me@example.com"],
    }
    config_path = write_config(tmp_path, mail=mail)
    monkeypatch.setattr(weekly, "setup_logging", lambda: DummyLogger())
    monkeypatch.setattr(weekly, "now_beijing", lambda: FIXED_NOW)
    monkeypatch.setattr(weekly, "SENT_PATH", tmp_path / "sent.json")
    monkeypatch.setattr(weekly, "PREVIEW_PATH", tmp_path / "preview.html")
    monkeypatch.setitem(
        SOURCES,
        "bj_ggzy",
        fake_spec("bj_ggzy", lambda since: sample_items(), "测试交易平台"),
    )

    def fail_send(*args, **kwargs):
        raise RuntimeError("535 Authentication failed")

    monkeypatch.setattr(weekly, "send_email", fail_send)
    rc = weekly.run(Namespace(dry_run=False, source=None, config=str(config_path)))
    assert rc == 1
    assert not (tmp_path / "sent.json").exists()
    assert "SMTP 发送失败" in capsys.readouterr().err


def test_all_sources_failed_does_not_send(tmp_path, monkeypatch, capsys):
    mail = {
        "smtp_host": "smtp.example.com",
        "smtp_port": 465,
        "username": "me@example.com",
        "password": "auth-code",
        "to": ["me@example.com"],
    }
    config_path = write_config(tmp_path, mail=mail)
    monkeypatch.setattr(weekly, "setup_logging", lambda: DummyLogger())
    monkeypatch.setattr(weekly, "now_beijing", lambda: FIXED_NOW)
    monkeypatch.setattr(weekly, "SENT_PATH", tmp_path / "sent.json")
    monkeypatch.setitem(
        SOURCES,
        "bj_ggzy",
        fake_spec("bj_ggzy", lambda since: (_ for _ in ()).throw(RuntimeError("改版")), "测试来源"),
    )
    called = []
    monkeypatch.setattr(weekly, "send_email", lambda *a, **k: called.append(1))

    rc = weekly.run(Namespace(dry_run=False, source=None, config=str(config_path)))
    assert rc == 1
    assert called == []
    assert "所有来源均抓取失败" in capsys.readouterr().err
    assert not (tmp_path / "sent.json").exists()


def test_call_with_timeout_returns_value_and_propagates_error():
    assert weekly.call_with_timeout(lambda x: x * 2, 2.0, 21) == 42
    with pytest.raises(ValueError, match="boom"):
        weekly.call_with_timeout(lambda: (_ for _ in ()).throw(ValueError("boom")), 2.0)


def test_call_with_timeout_abandons_slow_call():
    import threading

    gate = threading.Event()
    try:
        with pytest.raises(weekly.SourceTimeoutError, match="已跳过该来源"):
            weekly.call_with_timeout(gate.wait, 0.05, 5.0)
    finally:
        gate.set()  # 放行后台守护线程，避免影响后续测试


def test_slow_source_is_skipped_and_other_sources_continue(tmp_path, monkeypatch, capsys):
    import threading

    config_path = write_config(tmp_path, codes=["bj_ggzy", "bj_jtw"])
    monkeypatch.setattr(weekly, "setup_logging", lambda: DummyLogger())
    monkeypatch.setattr(weekly, "now_beijing", lambda: FIXED_NOW)
    monkeypatch.setattr(weekly, "SOURCE_HARD_TIMEOUT", 0.05)
    monkeypatch.setattr(weekly, "PREVIEW_PATH", tmp_path / "preview.html")
    monkeypatch.setattr(weekly, "SENT_PATH", tmp_path / "sent.json")

    gate = threading.Event()
    monkeypatch.setitem(
        SOURCES,
        "bj_ggzy",
        fake_spec("bj_ggzy", lambda since: sample_items(), "正常来源"),
    )
    monkeypatch.setitem(
        SOURCES,
        "bj_jtw",
        fake_spec("bj_jtw", lambda since: gate.wait(5.0) or [], "卡死来源"),
    )
    try:
        rc = weekly.run(Namespace(dry_run=True, source=None, config=str(config_path)))
    finally:
        gate.set()

    assert rc == 0
    preview = (tmp_path / "preview.html").read_text(encoding="utf-8")
    assert "某学校项目全过程工程咨询招标公告" in preview
    assert "卡死来源" in preview
    assert "已跳过该来源" in preview
    out = capsys.readouterr().out
    assert "成功 1 个，失败 1 个" in out
    assert "新增 2 条" in out


def test_missing_mail_config_returns_2_without_sending(tmp_path, monkeypatch, capsys):
    config_path = write_config(tmp_path, mail={})
    monkeypatch.setattr(weekly, "setup_logging", lambda: DummyLogger())
    monkeypatch.setattr(weekly, "now_beijing", lambda: FIXED_NOW)
    monkeypatch.setattr(weekly, "SENT_PATH", tmp_path / "sent.json")
    monkeypatch.setitem(
        SOURCES,
        "bj_ggzy",
        fake_spec("bj_ggzy", lambda since: sample_items(), "测试交易平台"),
    )
    called = []
    monkeypatch.setattr(weekly, "send_email", lambda *a, **k: called.append(1))

    rc = weekly.run(Namespace(dry_run=False, source=None, config=str(config_path)))
    assert rc == 2
    assert called == []
    assert "邮件配置不完整" in capsys.readouterr().err
    assert not (tmp_path / "sent.json").exists()
