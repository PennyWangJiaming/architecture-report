#!/usr/bin/env python3
"""北京工程咨询项目周报（家庭自用版）。

每周运行一次：
  读取 config.yaml → 依次抓取各北京公开来源 → 关键词/日期过滤 → 对照 data/sent.json 去重
  → 拼成一封 HTML 邮件 → 通过 SMTP 发送 → 发送成功后记录指纹到 data/sent.json。

用法：
  python weekly.py --dry-run              # 试运行：只生成 data/preview.html，不发邮件、不写 sent.json
  python weekly.py --source bj_ggzy --dry-run   # 只跑一个来源调试
  python weekly.py                        # 正式抓取并发送邮件
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import logging
import os
import smtplib
import ssl
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

import yaml

from sources import SOURCES, Item, filter_items
from sources.common import BEIJING_TZ, clean_text

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
SENT_PATH = DATA_DIR / "sent.json"
LOG_PATH = DATA_DIR / "weekly.log"
PREVIEW_PATH = DATA_DIR / "preview.html"
TEMPLATE_PATH = BASE_DIR / "templates" / "weekly_email.html"
DEFAULT_CONFIG_PATH = BASE_DIR / "config.yaml"
DEFAULT_SUBJECT_PREFIX = "北京工程咨询项目周报"
# 单个来源的兜底硬上限（秒）：防止底层 socket / DNS 卡死把整次运行拖住。
# 正常情况下各来源的 HTTP 超时远小于这个值，不会触发；公共资源交易平台
# 7 天窗口页面较多（90+ 页、约 3 分钟），所以留出较宽裕的余量。
SOURCE_HARD_TIMEOUT = 600.0

# 邮件底部“暂未覆盖”的固定说明。来源有变化时同步更新本列表和 docs/sources.md。
UNCOVERED_NOTES = [
    "北京市政府采购网（ccgp-beijing.gov.cn）：当前网络多次访问超时，暂未接入；市级政府采购公告可能遗漏。",
    "民营企业 / 个人项目（含个人自建房、装修、私人委托等）：多数没有稳定的匿名公开列表；已核验的候选平台（京能电子商务平台、中国招标投标公共服务平台公告公示、北京产权交易所、海淀区公共资源交易信息网等）因限流、验证码或页面由脚本动态加载，暂未接入，详见 docs/sources.md。",
    "项目后续进展（中标后签约、开工、竣工等）与招标文件附件全文：只抓列表页公开的标题和少量字段，不逐条下载附件。",
]


class ConfigError(ValueError):
    """config.yaml 内容有误。"""


class MailConfigError(ValueError):
    """SMTP 邮件配置不完整。"""


class SourceTimeoutError(TimeoutError):
    """单个来源超过硬上限仍未返回。"""


def call_with_timeout(fn, timeout: float, *args):
    """在守护线程里执行 fn(*args)，超过 timeout 秒就抛 SourceTimeoutError。

    socket/DNS 偶发卡死时，HTTP 库自己的超时不一定能及时打断；这里兜底：
    超时后主流程继续跑下一个来源，遗留线程随进程退出被回收。
    """
    box: dict[str, object] = {}

    def target() -> None:
        try:
            box["value"] = fn(*args)
        except BaseException as exc:  # 原样转交给主线程处理
            box["error"] = exc

    worker = threading.Thread(target=target, name="source-fetch", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise SourceTimeoutError(f"超过 {timeout:g} 秒仍未返回，已跳过该来源")
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return box.get("value")


@dataclass
class SourceConfig:
    code: str
    enabled: bool = True
    extra_keywords: list[str] = field(default_factory=list)


@dataclass
class Config:
    mail: dict
    sources: list[SourceConfig]
    keywords: list[str]
    exclude_keywords: list[str]
    days: int


@dataclass
class SourceResult:
    code: str
    name: str
    ok: bool = True
    error: str = ""
    fetched: int = 0
    matched: list[Item] = field(default_factory=list)
    new_items: list[Item] = field(default_factory=list)


@dataclass
class Report:
    since: date
    until: date
    generated_at: datetime
    results: list[SourceResult]

    @property
    def ok_results(self) -> list[SourceResult]:
        return [r for r in self.results if r.ok]

    @property
    def failed_results(self) -> list[SourceResult]:
        return [r for r in self.results if not r.ok]

    @property
    def total_fetched(self) -> int:
        return sum(r.fetched for r in self.results)

    @property
    def total_matched(self) -> int:
        return sum(len(r.matched) for r in self.results)

    @property
    def total_new(self) -> int:
        return sum(len(r.new_items) for r in self.results)

    @property
    def total_updates(self) -> int:
        return sum(1 for r in self.results for item in r.new_items if item.is_update)


@dataclass
class PreparedEmail:
    subject: str
    html_body: str
    text_body: str


# ---------------------------------------------------------------------------
# 时间 / 配置
# ---------------------------------------------------------------------------

def now_beijing() -> datetime:
    return datetime.now(BEIJING_TZ)


def date_window(today: date, days: int) -> tuple[str, str]:
    """返回 (起始日期, 结束日期) 的 YYYY-MM-DD 字符串，含今天共 days 天。"""
    if days < 1:
        raise ValueError("days 必须 >= 1")
    since = today - timedelta(days=days - 1)
    return since.isoformat(), today.isoformat()


def resolve_config_path(arg: str | None) -> Path:
    if not arg:
        return DEFAULT_CONFIG_PATH
    path = Path(arg).expanduser()
    return path if path.is_absolute() else (Path.cwd() / path)


def _string_list(value: object, field_name: str, *, required: bool = False) -> list[str]:
    if value is None:
        if required:
            raise ConfigError(f"{field_name} 不能为空")
        return []
    if not isinstance(value, list):
        raise ConfigError(f"{field_name} 应为列表")
    result: list[str] = []
    for entry in value:
        if not isinstance(entry, (str, int, float)) or isinstance(entry, bool):
            raise ConfigError(f"{field_name} 里的每一项都应为文字")
        text = clean_text(entry)
        if text and text not in result:
            result.append(text)
    if required and not result:
        raise ConfigError(f"{field_name} 不能为空")
    return result


def load_config(path: Path) -> Config:
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise FileNotFoundError(str(path)) from None
    data = yaml.safe_load(raw_text)
    if not isinstance(data, dict):
        raise ConfigError("配置文件顶层应为字典（mail / sources / filters）")

    filters = data.get("filters")
    if filters is None:
        filters = {}
    if not isinstance(filters, dict):
        raise ConfigError("filters 应为字典")

    keywords = _string_list(filters.get("keywords"), "filters.keywords", required=True)
    exclude_keywords = _string_list(filters.get("exclude_keywords"), "filters.exclude_keywords")

    days = filters.get("days", 7)
    if isinstance(days, bool) or not isinstance(days, int) or not (1 <= days <= 366):
        raise ConfigError("filters.days 应为 1–366 的整数（默认 7）")

    raw_sources = data.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ConfigError("sources 不能为空，至少要配置一个来源")
    sources: list[SourceConfig] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw_sources):
        if not isinstance(entry, dict):
            raise ConfigError(f"sources[{index}] 应为字典（至少包含 code 和 enabled）")
        code = str(entry.get("code") or "").strip()
        if code not in SOURCES:
            raise ConfigError(
                f"sources[{index}].code={code!r} 不是已注册来源；可用来源：{', '.join(SOURCES)}"
            )
        if code in seen:
            raise ConfigError(f"来源 {code} 在 sources 里重复出现")
        seen.add(code)
        enabled = entry.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ConfigError(f"sources[{code}].enabled 应为 true 或 false")
        extra_keywords = _string_list(
            entry.get("extra_keywords"), f"sources[{code}].extra_keywords"
        )
        sources.append(SourceConfig(code=code, enabled=enabled, extra_keywords=extra_keywords))

    mail = data.get("mail")
    if mail is None:
        mail = {}
    if not isinstance(mail, dict):
        raise ConfigError("mail 应为字典")

    return Config(
        mail=mail,
        sources=sources,
        keywords=keywords,
        exclude_keywords=exclude_keywords,
        days=days,
    )


# ---------------------------------------------------------------------------
# sent.json 与去重
# ---------------------------------------------------------------------------

def load_sent_state(path: Path = SENT_PATH) -> dict[str, dict]:
    """读取已发送指纹；文件不存在视为首次运行；格式损坏则报错（避免误重发）。"""
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("sent"), dict):
        raise ValueError("sent.json 格式不正确（应为包含 sent 对象的 JSON）")
    sent = data["sent"]
    for key, record in sent.items():
        if not isinstance(record, dict):
            raise ValueError(f"sent.json 中记录 {key} 格式不正确")
    return dict(sent)


def save_sent_state(sent: dict[str, dict], path: Path = SENT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "sent": sent}
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    atomic_write_text(path, text)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def apply_new_items(results: list[SourceResult], sent: dict[str, dict]) -> None:
    """给每个来源挑出未发送过的新条目，并标记“同一链接内容有变化”的更新。

    - 指纹已在 sent 中 → 跳过（不重复发）；
    - 指纹不在 sent，但 (source, url) 出现过 → 标记 is_update=True（作为更新再发一次）；
    - 同一次运行内重复出现的相同指纹只保留第一条。
    """
    sent_fingerprints = set(sent.keys())
    known_urls: set[tuple[object, object]] = set()
    for record in sent.values():
        if isinstance(record, dict):
            known_urls.add((record.get("source"), record.get("url")))
    seen_new: set[str] = set()

    for result in results:
        result.new_items = []
        if not result.ok:
            continue
        for item in sorted(result.matched, key=lambda it: (it.publish_date, it.title), reverse=True):
            fingerprint = item.fingerprint()
            if fingerprint in sent_fingerprints or fingerprint in seen_new:
                continue
            item.is_update = (item.source, item.url) in known_urls
            seen_new.add(fingerprint)
            result.new_items.append(item)


# ---------------------------------------------------------------------------
# 邮件渲染
# ---------------------------------------------------------------------------

def _e(value: object) -> str:
    return html_lib.escape(str(value), quote=True)


def _short_period(since: date, until: date) -> str:
    return f"{since.month}/{since.day}–{until.month}/{until.day}"


def _safe_href(url: str) -> str:
    return url if url.startswith(("http://", "https://")) else "#"


def _render_overview(report: Report) -> str:
    total = len(report.results)
    ok_count = len(report.ok_results)
    failed_count = len(report.failed_results)
    total_new = report.total_new
    updates = report.total_updates

    summary = (
        f"本周共检查 <strong>{total}</strong> 个来源："
        f"成功 <strong style=\"color:#1b7a4a;\">{ok_count}</strong> 个，"
        f"失败 <strong style=\"color:{'#b3261e' if failed_count else '#5f7189'};\">{failed_count}</strong> 个；"
        f"新增 <strong>{total_new}</strong> 条"
    )
    if updates:
        summary += f"（其中 <strong>{updates}</strong> 条为已发过链接的内容更新）"
    summary += "。"

    stat_cell = (
        '<td class="stat-cell" width="25%" style="padding:4px 8px 4px 0;vertical-align:top;">'
        '<div style="background-color:#f4f8fd;border:1px solid #dfe9f5;border-radius:8px;padding:12px 14px;">'
        '<div style="font-size:24px;font-weight:700;line-height:1.2;color:#17365d;">{value}</div>'
        '<div style="font-size:12px;color:#5f7189;margin-top:3px;">{label}</div>'
        "</div></td>"
    )
    stats = (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:6px;">'
        "<tr>"
        + stat_cell.format(value=total_new, label="新增条目")
        + stat_cell.format(value=updates, label="内容更新")
        + stat_cell.format(value=f"{ok_count}/{total}", label="成功抓取来源")
        + stat_cell.format(value=f"{failed_count}/{total}", label="失败来源")
        + "</tr></table>"
    )

    parts = [
        '<div style="margin:0 0 14px;font-size:15px;line-height:1.85;color:#22324a;">',
        summary,
        "</div>",
        stats,
    ]

    if total_new == 0:
        parts.append(
            '<div style="margin-top:16px;padding:13px 16px;background-color:#f7f9fc;'
            'border:1px dashed #c9d7e8;border-radius:8px;font-size:14px;line-height:1.8;color:#4c5f78;">'
            "本周没有发现符合当前关键词、且尚未发送过的新条目。"
            "可查看下方“来源覆盖说明”了解各来源的抓取情况。"
            "</div>"
        )
    if failed_count:
        parts.append(
            '<div style="margin-top:16px;padding:12px 16px;background-color:#fff8ec;'
            'border:1px solid #f0d9ae;border-radius:8px;font-size:13.5px;line-height:1.8;color:#7a5310;">'
            f"有 {failed_count} 个来源抓取失败或可能改版，本期信息可能不完整，详见下方“来源覆盖说明”。"
            "</div>"
        )
    return "\n".join(parts)


def _render_item_row(item: Item) -> str:
    tags = []
    if item.notice_type:
        tags.append(
            '<span style="display:inline-block;font-size:11px;line-height:1.6;padding:1px 7px;'
            'border-radius:9px;background-color:#eaf1fb;color:#24518c;margin-right:4px;">'
            f"{_e(item.notice_type)}</span>"
        )
    if item.is_update:
        tags.append(
            '<span style="display:inline-block;font-size:11px;line-height:1.6;padding:1px 7px;'
            'border-radius:9px;background-color:#fff1dc;color:#945600;margin-right:4px;">'
            "内容更新</span>"
        )
    tags_html = (
        f'<div style="margin-bottom:3px;">{"".join(tags)}</div>' if tags else ""
    )
    href = _e(_safe_href(item.url))
    title = _e(item.title)
    buyer = _e(item.buyer) if item.buyer else "—"
    deadline = _e(item.deadline) if item.deadline else "—"
    return (
        "<tr>"
        f'<td style="padding:10px 8px 10px 0;border-top:1px solid #e7edf4;vertical-align:top;font-size:13px;color:#51627a;white-space:nowrap;">{_e(item.publish_date)}</td>'
        f'<td class="cell-title" style="padding:10px 10px 10px 0;border-top:1px solid #e7edf4;vertical-align:top;font-size:14px;line-height:1.65;">'
        f'{tags_html}<a href="{href}" target="_blank" rel="noopener noreferrer" style="color:#1f5fbf;text-decoration:none;border-bottom:1px solid #b9cff0;word-break:break-word;">{title}</a>'
        "</td>"
        f'<td class="col-buyer" style="padding:10px 10px 10px 0;border-top:1px solid #e7edf4;vertical-align:top;font-size:13px;line-height:1.65;color:#33465e;width:22%;word-break:break-word;">{buyer}</td>'
        f'<td class="col-deadline" style="padding:10px 0;border-top:1px solid #e7edf4;vertical-align:top;font-size:13px;line-height:1.65;color:#33465e;white-space:nowrap;">{deadline}</td>'
        "</tr>"
    )


def _render_sections(report: Report) -> str:
    sections = []
    for result in report.results:
        if not result.new_items:
            continue
        rows = "\n".join(_render_item_row(item) for item in result.new_items)
        sections.append(
            '<div style="margin-top:28px;">'
            '<h2 style="margin:0 0 10px;padding-left:10px;border-left:4px solid #2f6fbf;font-size:17px;line-height:1.5;color:#17365d;">'
            f"{_e(result.name)}"
            '<span style="display:inline-block;margin-left:6px;padding:1px 9px;border-radius:10px;background-color:#eaf1fb;color:#24518c;font-size:12px;font-weight:500;vertical-align:2px;">'
            f"新增 {len(result.new_items)} 条</span>"
            "</h2>"
            '<table role="presentation" class="items" width="100%" cellpadding="0" cellspacing="0" border="0" style="width:100%;border-collapse:collapse;">'
            "<thead><tr>"
            '<th align="left" style="padding:8px 8px 8px 0;background-color:#f3f6fa;font-size:12px;font-weight:600;color:#51627a;border-bottom:1px solid #e1e9f2;">发布日期</th>'
            '<th align="left" style="padding:8px 10px 8px 0;background-color:#f3f6fa;font-size:12px;font-weight:600;color:#51627a;border-bottom:1px solid #e1e9f2;">标题 / 原文链接</th>'
            '<th align="left" style="padding:8px 10px 8px 0;background-color:#f3f6fa;font-size:12px;font-weight:600;color:#51627a;border-bottom:1px solid #e1e9f2;">采购人 / 建设单位</th>'
            '<th align="left" style="padding:8px 0;background-color:#f3f6fa;font-size:12px;font-weight:600;color:#51627a;border-bottom:1px solid #e1e9f2;">截止时间</th>'
            "</tr></thead>"
            f"<tbody>{rows}</tbody>"
            "</table>"
            "</div>"
        )
    return "\n".join(sections)


def _render_coverage(report: Report, keywords: list[str], exclude_keywords: list[str], days: int) -> str:
    total = len(report.results)
    ok_results = report.ok_results
    failed_results = report.failed_results

    ok_lines = []
    for r in ok_results:
        ok_lines.append(
            "<li style=\"margin:2px 0;\">"
            f"{_e(r.name)}：抓取 {r.fetched} 条，关键词匹配 {len(r.matched)} 条，本期新增 {len(r.new_items)} 条"
            "</li>"
        )
    if not ok_lines:
        ok_lines.append('<li style="margin:2px 0;">无</li>')

    failed_lines = []
    for r in failed_results:
        failed_lines.append(
            f'<li style="margin:2px 0;">{_e(r.name)}：{_e(r.error or "原因未知")}</li>'
        )
    if not failed_lines:
        failed_lines.append('<li style="margin:2px 0;">无</li>')

    uncovered = "".join(f'<li style="margin:2px 0;">{_e(note)}</li>' for note in UNCOVERED_NOTES)
    keyword_text = "、".join(keywords) if keywords else "（未设置）"
    exclude_text = "、".join(exclude_keywords) if exclude_keywords else "无"

    failed_color = "#9a5b00" if failed_results else "#1b6b45"
    return (
        '<div style="margin-top:32px;padding:18px 20px;background-color:#f7f9fc;border:1px solid #e1e8f0;border-radius:8px;font-size:12.5px;line-height:1.85;color:#4a5a70;">'
        '<h3 style="margin:0 0 8px;font-size:14px;color:#233853;">本周来源覆盖说明</h3>'
        f'<p style="margin:0 0 2px;"><strong style="color:#1b6b45;">成功抓取（{len(ok_results)}/{total}）：</strong></p>'
        f'<ul style="margin:2px 0 10px;padding-left:18px;">{"".join(ok_lines)}</ul>'
        f'<p style="margin:0 0 2px;"><strong style="color:{failed_color};">抓取失败或可能改版（{len(failed_results)}）：</strong></p>'
        f'<ul style="margin:2px 0 10px;padding-left:18px;">{"".join(failed_lines)}</ul>'
        '<p style="margin:0 0 2px;"><strong>暂未覆盖 / 无稳定公开源的类别：</strong></p>'
        f'<ul style="margin:2px 0 10px;padding-left:18px;">{uncovered}</ul>'
        f'<p style="margin:8px 0 0;color:#7a889b;">关键词：{_e(keyword_text)}；排除词：{_e(exclude_text)}；时间窗口：最近 {days} 天（{report.since.isoformat()} 至 {report.until.isoformat()}）。</p>'
        "</div>"
    )


def _render_text(report: Report, keywords: list[str], exclude_keywords: list[str], days: int) -> str:
    total = len(report.results)
    ok_count = len(report.ok_results)
    failed_count = len(report.failed_results)
    lines = [
        f"统计周期：{report.since.isoformat()} 至 {report.until.isoformat()}",
        "",
        f"本周共检查 {total} 个来源：成功 {ok_count} 个，失败 {failed_count} 个；新增 {report.total_new} 条"
        + (f"（其中 {report.total_updates} 条为已发过链接的内容更新）" if report.total_updates else "")
        + "。",
        "",
    ]
    if report.total_new == 0:
        lines.append("本周没有发现符合当前关键词、且尚未发送过的新条目。")
        lines.append("")

    for result in report.results:
        if not result.new_items:
            continue
        lines.append(f"【{result.name}】新增 {len(result.new_items)} 条")
        for index, item in enumerate(result.new_items, start=1):
            tags = [t for t in (item.notice_type, "内容更新" if item.is_update else "") if t]
            tag_text = f"（{'，'.join(tags)}）" if tags else ""
            lines.append(f"{index}. [{item.publish_date}] {item.title}{tag_text}")
            lines.append(f"   链接：{item.url}")
            lines.append(
                f"   采购人/建设单位：{item.buyer or '—'}；截止时间：{item.deadline or '—'}"
            )
        lines.append("")

    lines.append("—— 来源覆盖说明 ——")
    lines.append("成功抓取：")
    for r in report.ok_results:
        lines.append(
            f"- {r.name}：抓取 {r.fetched} 条，关键词匹配 {len(r.matched)} 条，本期新增 {len(r.new_items)} 条"
        )
    if not report.ok_results:
        lines.append("- 无")
    lines.append("抓取失败或可能改版：")
    for r in report.failed_results:
        lines.append(f"- {r.name}：{r.error or '原因未知'}")
    if not report.failed_results:
        lines.append("- 无")
    lines.append("暂未覆盖 / 无稳定公开源的类别：")
    for note in UNCOVERED_NOTES:
        lines.append(f"- {note}")
    lines.append(
        f"关键词：{'、'.join(keywords)}；排除词：{'、'.join(exclude_keywords) or '无'}；时间窗口：最近 {days} 天。"
    )
    lines.append("本邮件由家庭自用的每周抓取脚本自动生成，仅汇总公开网页信息；请以原文链接内容为准。")
    return "\n".join(lines)


def build_email(
    report: Report,
    *,
    keywords: list[str],
    exclude_keywords: list[str],
    days: int,
    subject_prefix: str = DEFAULT_SUBJECT_PREFIX,
    template_path: Path = TEMPLATE_PATH,
) -> PreparedEmail:
    prefix = clean_text(subject_prefix) or DEFAULT_SUBJECT_PREFIX
    short = _short_period(report.since, report.until)
    subject = f"{prefix}（{short}，新增 {report.total_new} 条）"
    preheader = (
        f"新增 {report.total_new} 条 · 成功 {len(report.ok_results)}/{len(report.results)} 个来源"
    )
    template = template_path.read_text(encoding="utf-8")
    mapping = {
        "TITLE": _e(prefix),
        "PERIOD": f"{report.since.isoformat()} 至 {report.until.isoformat()}",
        "OVERVIEW": _render_overview(report),
        "SECTIONS": _render_sections(report),
        "COVERAGE": _render_coverage(report, keywords, exclude_keywords, days),
        "GENERATED_AT": f"生成时间：{report.generated_at.strftime('%Y-%m-%d %H:%M')}（北京时间）",
        "PREHEADER": _e(preheader),
    }
    html_body = template
    for key, value in mapping.items():
        html_body = html_body.replace("{{" + key + "}}", value)
    text_body = f"{prefix}（{short}，新增 {report.total_new} 条）\n\n" + _render_text(
        report, keywords, exclude_keywords, days
    )
    return PreparedEmail(subject=subject, html_body=html_body, text_body=text_body)


# ---------------------------------------------------------------------------
# SMTP
# ---------------------------------------------------------------------------

def build_mail_settings(mail_cfg: dict) -> dict:
    mail_cfg = mail_cfg or {}
    missing: list[str] = []

    host = str(mail_cfg.get("smtp_host") or "").strip()
    if not host:
        missing.append("mail.smtp_host")

    port = None
    try:
        port = int(mail_cfg.get("smtp_port"))
        if not (1 <= port <= 65535):
            raise ValueError
    except (TypeError, ValueError):
        port = None
        missing.append("mail.smtp_port")

    username = str(mail_cfg.get("username") or "").strip()
    if not username:
        missing.append("mail.username")

    password = str(mail_cfg.get("password") or "")
    if not password.strip():
        missing.append("mail.password")

    from_addr = str(mail_cfg.get("from") or "").strip() or username
    if not from_addr:
        missing.append("mail.from")

    to_raw = mail_cfg.get("to") or []
    if isinstance(to_raw, str):
        to_raw = [to_raw]
    to_list = [str(x).strip() for x in to_raw if str(x).strip()] if isinstance(to_raw, list) else []
    if not to_list:
        missing.append("mail.to")

    if missing:
        raise MailConfigError("邮件配置不完整：" + "、".join(missing))

    use_ssl = mail_cfg.get("use_ssl")
    if use_ssl is None:
        use_ssl = port == 465
    return {
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "from_addr": from_addr,
        "to_list": to_list,
        "use_ssl": bool(use_ssl),
    }


def send_email(settings: dict, subject: str, text_body: str, html_body: str) -> None:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings["from_addr"]
    message["To"] = ", ".join(settings["to_list"])
    message.set_content(text_body)
    message.add_alternative(html_body, subtype="html")

    context = ssl.create_default_context()
    host, port = settings["host"], settings["port"]
    if settings["use_ssl"]:
        with smtplib.SMTP_SSL(host, port, timeout=30, context=context) as server:
            server.login(settings["username"], settings["password"])
            server.send_message(
                message, from_addr=settings["from_addr"], to_addrs=settings["to_list"]
            )
    else:
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(settings["username"], settings["password"])
            server.send_message(
                message, from_addr=settings["from_addr"], to_addrs=settings["to_list"]
            )


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def setup_logging() -> logging.Logger:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("weekly")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        logger.addHandler(handler)
    return logger


def write_preview(html_body: str, path: Path = PREVIEW_PATH) -> None:
    atomic_write_text(path, html_body)


def run(args: argparse.Namespace) -> int:
    logger = setup_logging()
    mode = "试运行" if args.dry_run else "正式发送"
    logger.info("===== 开始运行（%s）=====", mode)

    config_path = resolve_config_path(args.config)
    try:
        config = load_config(config_path)
    except FileNotFoundError:
        msg = f"找不到配置文件：{config_path}。请复制 config.example.yaml 为 config.yaml 并填写邮箱和关键词。"
        logger.error(msg)
        print(msg, file=sys.stderr)
        return 2
    except (ConfigError, yaml.YAMLError, OSError, UnicodeDecodeError) as exc:
        msg = f"配置文件有误（{config_path}）：{exc}"
        logger.error(msg)
        print(msg, file=sys.stderr)
        return 2

    if args.source:
        code = args.source.strip()
        if code not in SOURCES:
            available = "；".join(f"{c}（{s.name}）" for c, s in SOURCES.items())
            msg = f"未知来源 {code!r}。可用来源：{available}"
            logger.error(msg)
            print(msg, file=sys.stderr)
            return 2
        configured = next((s for s in config.sources if s.code == code), None)
        targets = [
            SourceConfig(
                code=code,
                enabled=True,
                extra_keywords=configured.extra_keywords if configured else [],
            )
        ]
    else:
        targets = [s for s in config.sources if s.enabled]
        if not targets:
            msg = "config.yaml 里没有启用任何来源（sources 的 enabled 全为 false）。"
            logger.error(msg)
            print(msg, file=sys.stderr)
            return 2

    try:
        sent = load_sent_state(SENT_PATH)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        msg = (
            f"读取 data/sent.json 失败：{exc}。为避免重复发送，本次不运行；"
            "请检查该文件（必要时备份后删除，下次会当作首次运行）。"
        )
        logger.error(msg)
        print(msg, file=sys.stderr)
        return 1

    now = now_beijing()
    today = now.date()
    since = today - timedelta(days=config.days - 1)
    since_str, until_str = date_window(today, config.days)

    results: list[SourceResult] = []
    for sc in targets:
        spec = SOURCES[sc.code]
        result = SourceResult(code=sc.code, name=spec.name)
        started = time.monotonic()
        try:
            raw_items = call_with_timeout(spec.fetch, SOURCE_HARD_TIMEOUT, since)
            result.ok = True
            result.fetched = len(raw_items)
            result.matched = filter_items(
                raw_items,
                config.keywords,
                config.exclude_keywords,
                since_str,
                until_str,
                extra_keywords=sc.extra_keywords,
            )
            item_dates = [item.publish_date for item in raw_items if item.publish_date]
            logger.info(
                "来源 %s（%s）：抓取 %d 条（日期 %s 至 %s），过滤后 %d 条，耗时 %.1fs",
                sc.code,
                spec.name,
                result.fetched,
                min(item_dates) if item_dates else "?",
                max(item_dates) if item_dates else "?",
                len(result.matched),
                time.monotonic() - started,
            )
        except Exception as exc:  # 单个来源出错不能拖累其他来源
            result.ok = False
            result.error = f"{type(exc).__name__}: {exc}"
            logger.exception("来源 %s（%s）抓取失败：%s", sc.code, spec.name, result.error)
        results.append(result)

    apply_new_items(results, sent)
    for r in results:
        if r.ok:
            logger.info(
                "来源 %s：新增 %d 条，其中更新 %d 条",
                r.code,
                len(r.new_items),
                sum(1 for item in r.new_items if item.is_update),
            )
        else:
            logger.warning("来源 %s 失败，本期在邮件底部提示：%s", r.code, r.error)

    report = Report(since=since, until=today, generated_at=now, results=results)
    subject_prefix = str(config.mail.get("subject_prefix") or DEFAULT_SUBJECT_PREFIX)
    prepared = build_email(
        report,
        keywords=config.keywords,
        exclude_keywords=config.exclude_keywords,
        days=config.days,
        subject_prefix=subject_prefix,
    )

    ok_count = len(report.ok_results)
    failed_count = len(report.failed_results)

    if args.dry_run:
        write_preview(prepared.html_body, PREVIEW_PATH)
        logger.info(
            "试运行完成：来源 %d 个，成功 %d 个，失败 %d 个；新增 %d 条（更新 %d 条）；预览：%s",
            len(results),
            ok_count,
            failed_count,
            report.total_new,
            report.total_updates,
            PREVIEW_PATH,
        )
        print(
            f"[试运行] 来源 {len(results)} 个：成功 {ok_count} 个，失败 {failed_count} 个；"
            f"新增 {report.total_new} 条（其中更新 {report.total_updates} 条）。"
        )
        print(f"预览已生成：{PREVIEW_PATH}")
        for r in results:
            if not r.ok:
                print(f"  - 抓取失败：{r.name}：{r.error}")
        return 0

    if ok_count == 0:
        msg = "所有来源均抓取失败，本次不发送邮件（避免误报“无新增”）；详情见 data/weekly.log。"
        logger.error(msg)
        print(msg, file=sys.stderr)
        return 1

    send_when_empty = bool(config.mail.get("send_when_empty", True))
    if report.total_new == 0 and not send_when_empty:
        logger.info("本周无新增，且 mail.send_when_empty=false，跳过发送。")
        print("本周无新增，按配置未发送邮件。")
        return 0

    try:
        settings = build_mail_settings(config.mail)
    except MailConfigError as exc:
        msg = (
            f"{exc}。请填写 config.yaml 的 mail 部分后再正式运行"
            "（--dry-run 不需要邮箱配置）。"
        )
        logger.error(msg)
        print(msg, file=sys.stderr)
        return 2

    try:
        send_email(settings, prepared.subject, prepared.text_body, prepared.html_body)
    except Exception as exc:
        msg = (
            f"SMTP 发送失败：{type(exc).__name__}: {exc}。"
            "本次不会写入 sent.json，下次运行会重试。"
        )
        logger.exception("SMTP 发送失败：%s", exc)
        print(msg, file=sys.stderr)
        return 1

    sent_at = now_beijing().isoformat(timespec="seconds")
    for r in results:
        for item in r.new_items:
            sent[item.fingerprint()] = item.to_sent_record(sent_at)
    try:
        save_sent_state(sent, SENT_PATH)
    except OSError as exc:
        msg = f"邮件已发送，但写入 data/sent.json 失败：{exc}"
        logger.exception(msg)
        print(msg, file=sys.stderr)
        return 1

    logger.info(
        "邮件发送成功（%s）：新增 %d 条（更新 %d 条），收件人 %d 个，sent.json 累计 %d 条记录",
        prepared.subject,
        report.total_new,
        report.total_updates,
        len(settings["to_list"]),
        len(sent),
    )
    print(
        f"邮件已发送：{prepared.subject}；收件人 {len(settings['to_list'])} 个，"
        f"已记录 {report.total_new} 条到 data/sent.json。"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="北京工程咨询项目周报：抓取北京公开来源，过滤去重后发邮件。"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="试运行：只抓取并生成 data/preview.html，不发邮件、不写 sent.json",
    )
    parser.add_argument(
        "--source",
        metavar="CODE",
        help="只运行指定来源（调试用；忽略 enabled 开关）",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        help="配置文件路径（默认使用项目目录下的 config.yaml）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Exception as exc:  # 兜底：保证日志里有记录
        logger = logging.getLogger("weekly")
        logger.exception("未预期的错误：%s", exc)
        print(f"运行出错：{type(exc).__name__}: {exc}（详见 data/weekly.log）", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
