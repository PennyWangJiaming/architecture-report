"""GitHub Actions 相关离线测试：Secrets → config.yaml 生成脚本、workflow 基本检查。"""
from __future__ import annotations

import importlib.util
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

import weekly

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "config_from_env.py"
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "weekly.yml"
TEMPLATE_PATH = ROOT / "config.example.yaml"


def _load_script():
    spec = importlib.util.spec_from_file_location("config_from_env_for_test", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cfe = _load_script()


def _template() -> dict:
    return yaml.safe_load(TEMPLATE_PATH.read_text(encoding="utf-8"))


def _full_env(**overrides) -> dict[str, str]:
    env = {
        "SMTP_HOST": "smtp.qq.com",
        "SMTP_PORT": "465",
        "SMTP_USERNAME": "me@qq.com",
        "SMTP_PASSWORD": "  auth-code-secret  ",
        "SMTP_TO": "me@qq.com, family@163.com",
    }
    env.update(overrides)
    return env


# ---------------------------------------------------------------------------
# config_from_env.py
# ---------------------------------------------------------------------------


def test_render_config_strict_requires_secrets():
    with pytest.raises(cfe.ConfigEnvError) as exc:
        cfe.render_config({}, _template())
    message = str(exc.value)
    assert "SMTP_HOST" in message
    assert "SMTP_PASSWORD" in message
    assert "SMTP_TO" in message


def test_render_config_maps_env_to_mail_and_keeps_sources_filters():
    template = _template()
    config = cfe.render_config(_full_env(), template)
    mail = config["mail"]
    assert mail["smtp_host"] == "smtp.qq.com"
    assert mail["smtp_port"] == 465
    assert mail["use_ssl"] is True
    assert mail["username"] == "me@qq.com"
    assert mail["password"] == "auth-code-secret"  # 首尾空白去掉
    assert mail["from"] == "me@qq.com"  # 未给 SMTP_FROM 时默认等于 username
    assert mail["to"] == ["me@qq.com", "family@163.com"]
    # 来源、关键词、days 仍来自 config.example.yaml，且未被修改
    assert config["sources"] == template["sources"]
    assert config["filters"] == template["filters"]
    # weekly.py 的邮件校验能通过
    settings = weekly.build_mail_settings(mail)
    assert settings["to_list"] == ["me@qq.com", "family@163.com"]
    assert settings["use_ssl"] is True


def test_render_config_starttls_and_optional_overrides():
    env = _full_env(
        SMTP_PORT="587",
        SMTP_FROM="noreply@163.com",
        SMTP_TO="a@qq.com; b@qq.com，c@qq.com；d@qq.com",
        MAIL_SUBJECT_PREFIX="自定义周报前缀",
        MAIL_SEND_WHEN_EMPTY="false",
    )
    config = cfe.render_config(env, _template())
    mail = config["mail"]
    assert mail["smtp_port"] == 587
    assert mail["use_ssl"] is False
    assert mail["from"] == "noreply@163.com"
    assert mail["to"] == ["a@qq.com", "b@qq.com", "c@qq.com", "d@qq.com"]
    assert mail["subject_prefix"] == "自定义周报前缀"
    assert mail["send_when_empty"] is False

    env_ssl = _full_env(SMTP_PORT="587", SMTP_USE_SSL="true")
    assert cfe.render_config(env_ssl, _template())["mail"]["use_ssl"] is True


def test_render_config_rejects_bad_port_and_bool():
    with pytest.raises(cfe.ConfigEnvError, match="SMTP_PORT"):
        cfe.render_config(_full_env(SMTP_PORT="abc"), _template())
    with pytest.raises(cfe.ConfigEnvError, match="SMTP_PORT"):
        cfe.render_config(_full_env(SMTP_PORT="70000"), _template())
    with pytest.raises(cfe.ConfigEnvError, match="SMTP_USE_SSL"):
        cfe.render_config(_full_env(SMTP_USE_SSL="maybe"), _template())


def test_render_config_allow_empty_mail_for_dry_run():
    config = cfe.render_config({}, _template(), allow_empty_mail=True)
    assert config["mail"]["smtp_host"] == "smtp.qq.com"  # 保留模板占位值
    assert config["sources"] == _template()["sources"]

    partial = cfe.render_config(
        {"SMTP_HOST": "smtp.163.com", "SMTP_PORT": "not-a-port"},
        _template(),
        allow_empty_mail=True,
    )
    assert partial["mail"]["smtp_host"] == "smtp.163.com"
    assert partial["mail"]["smtp_port"] == 465  # 无效端口在试运行模式下忽略


def test_main_writes_config_usable_by_weekly(tmp_path, capsys):
    output = tmp_path / "config.yaml"
    rc = cfe.main(
        ["--template", str(TEMPLATE_PATH), "--output", str(output)],
        env=_full_env(),
    )
    assert rc == 0
    printed = capsys.readouterr().out
    assert "auth-code-secret" not in printed  # 不打印授权码
    assert "SMTP_PASSWORD" not in printed

    config = weekly.load_config(output)
    assert config.days == 7
    assert len(config.sources) == 6
    settings = weekly.build_mail_settings(config.mail)
    assert settings["host"] == "smtp.qq.com"
    assert settings["password"] == "auth-code-secret"


def test_main_missing_secrets_returns_2_and_writes_nothing(tmp_path, capsys):
    output = tmp_path / "config.yaml"
    rc = cfe.main(
        ["--template", str(TEMPLATE_PATH), "--output", str(output)],
        env={"SMTP_HOST": "smtp.qq.com"},
    )
    assert rc == 2
    assert not output.exists()
    err = capsys.readouterr().err
    assert "缺少 GitHub Secrets" in err
    assert "SMTP_PASSWORD" in err


# ---------------------------------------------------------------------------
# workflow 文件
# ---------------------------------------------------------------------------


def test_workflow_yaml_syntax_and_expected_steps():
    text = WORKFLOW_PATH.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert isinstance(data, dict)
    assert "jobs" in data and "weekly" in data["jobs"]
    steps = data["jobs"]["weekly"]["steps"]
    uses = [s.get("uses", "") for s in steps]
    assert "actions/checkout@v7" in uses
    assert "actions/setup-python@v7" in uses
    assert "actions/upload-artifact@v7" in uses
    assert 'cron: "30 0 * * 1"' in text  # UTC 周一 00:30 = 北京时间周一 08:30
    assert "workflow_dispatch:" in text
    # 手动触发默认只试运行，避免误发；定时触发没有 inputs，按正式运行处理
    assert re.search(r"dry_run:\s*\n(?:\s+.*\n)*?\s+default: true", text)
    assert "scripts/config_from_env.py" in text
    assert "weekly.py --dry-run" in text
    assert "data/sent.json" in text and "data/last_run.txt" in text
    assert "github.event_name == 'schedule' || inputs.dry_run != true" in text
    assert "contents: write" in text
    assert "concurrency:" in text
    # workflow 中不应硬编码任何授权码/邮箱口令：提到 password 的行只能引用 Secrets
    password_lines = [line for line in text.splitlines() if "password" in line.lower()]
    assert password_lines
    assert all("secrets.SMTP_PASSWORD" in line for line in password_lines)
    # 引用的 Secrets 名称必须覆盖 config_from_env.py 要求的 5 个必填项 + 常用可选项
    for name in (
        "SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_TO",
        "SMTP_FROM", "SMTP_USE_SSL", "MAIL_SUBJECT_PREFIX", "MAIL_SEND_WHEN_EMPTY",
    ):
        assert f"{name}: ${{{{ secrets.{name} }}}}" in text
    # 引用的项目文件必须存在
    for rel in ("scripts/config_from_env.py", "weekly.py", "requirements.txt"):
        assert (ROOT / rel).exists()


def test_workflow_cron_maps_to_monday_0830_beijing():
    text = WORKFLOW_PATH.read_text(encoding="utf-8")
    m = re.search(r'^\s*-\s*cron:\s*"([^"]+)"', text, re.M)
    assert m is not None
    minute, hour, dom, month, dow = m.group(1).split()
    assert (dom, month, dow) == ("*", "*", "1")  # 每周一
    utc = datetime(2026, 12, 21, int(hour), int(minute), tzinfo=timezone.utc)
    assert utc.weekday() == 0
    bj = utc.astimezone(timezone(timedelta(hours=8)))
    assert (bj.weekday(), bj.hour, bj.minute) == (0, 8, 30)  # 北京时间周一 08:30


def test_gitignore_tracks_only_dedup_state_and_heartbeat_in_data():
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines()]
    assert "data/*" in lines
    assert "!data/sent.json" in lines
    assert "!data/last_run.txt" in lines
    assert "config.yaml" in lines
    assert ".pytest_cache/" in lines
    assert "myeloma_watch/" in lines  # 与本项目无关的本地资料，不应随项目上传
