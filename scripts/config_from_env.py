#!/usr/bin/env python3
"""在 GitHub Actions 中用仓库 Secrets / 环境变量生成 config.yaml。

本地使用不需要它；本地直接改项目根目录的 config.yaml 即可。

做法：读取 config.example.yaml 作为底稿（来源开关、关键词、days 都以它为准），
只覆盖 mail 部分，写到项目根目录的 config.yaml（已在 .gitignore 中，不会被提交）。

环境变量 / GitHub Secrets：
  必填（正式运行时）：
    SMTP_HOST       如 smtp.qq.com
    SMTP_PORT       如 465（SSL）或 587（STARTTLS）
    SMTP_USERNAME   发件邮箱完整地址
    SMTP_PASSWORD   邮箱授权码（不是登录密码）
    SMTP_TO         收件人，多个用英文逗号分隔
  可选：
    SMTP_FROM           发件人地址；不填则等于 SMTP_USERNAME
    SMTP_USE_SSL        true / false；不填时端口 465 用 SSL，其他端口用 STARTTLS
    MAIL_SUBJECT_PREFIX 邮件标题前缀
    MAIL_SEND_WHEN_EMPTY 本周 0 条新增时是否仍发信（true / false）

用法：
  python scripts/config_from_env.py
  python scripts/config_from_env.py --allow-empty-mail   # 试运行用：允许 SMTP 变量为空
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TEMPLATE = ROOT / "config.example.yaml"
DEFAULT_OUTPUT = ROOT / "config.yaml"

REQUIRED_ENV = ("SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_TO")


class ConfigEnvError(ValueError):
    """环境变量 / Secrets 缺失或格式不对。"""


def _truthy(name: str, value: str | None) -> bool | None:
    if value is None:
        return None
    text = value.strip().lower()
    if not text:
        return None
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    raise ConfigEnvError(f"{name} 应为 true 或 false，当前为 {value!r}")


def _split_recipients(text: str) -> list[str]:
    """按英文/中文逗号或分号拆收件人。"""
    normalized = text.replace(";", ",").replace("，", ",").replace("；", ",")
    return [part.strip() for part in normalized.split(",") if part.strip()]


def render_config(
    env: dict[str, str] | os._Environ,
    template: dict,
    *,
    allow_empty_mail: bool = False,
) -> dict:
    """根据环境变量覆盖 template 里的 mail 部分，返回新的配置字典。"""
    if not isinstance(template, dict):
        raise ConfigEnvError("配置模板顶层应为字典")
    config = copy.deepcopy(template)
    mail = dict(config.get("mail") or {})

    def get(name: str) -> str:
        return (env.get(name) or "").strip()

    if not allow_empty_mail:
        missing = [name for name in REQUIRED_ENV if not get(name)]
        if missing:
            raise ConfigEnvError(
                "缺少 GitHub Secrets / 环境变量：" + "、".join(missing)
            )

    host = get("SMTP_HOST")
    if host:
        mail["smtp_host"] = host

    port_text = get("SMTP_PORT")
    if port_text:
        try:
            port = int(port_text)
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            if not allow_empty_mail:
                raise ConfigEnvError(f"SMTP_PORT 不是有效端口：{port_text!r}") from None
        else:
            mail["smtp_port"] = port

    username = get("SMTP_USERNAME")
    if username:
        mail["username"] = username

    password = (env.get("SMTP_PASSWORD") or "").strip()
    if password:
        mail["password"] = password

    from_addr = get("SMTP_FROM") or username
    if from_addr:
        mail["from"] = from_addr

    to_text = get("SMTP_TO")
    if to_text:
        to_list = _split_recipients(to_text)
        if to_list:
            mail["to"] = to_list

    use_ssl = _truthy("SMTP_USE_SSL", get("SMTP_USE_SSL"))
    if use_ssl is None:
        port_value = mail.get("smtp_port")
        if isinstance(port_value, int) and not isinstance(port_value, bool):
            use_ssl = port_value == 465
    if use_ssl is not None:
        mail["use_ssl"] = use_ssl

    subject_prefix = get("MAIL_SUBJECT_PREFIX")
    if subject_prefix:
        mail["subject_prefix"] = subject_prefix

    send_empty = _truthy("MAIL_SEND_WHEN_EMPTY", get("MAIL_SEND_WHEN_EMPTY"))
    if send_empty is not None:
        mail["send_when_empty"] = send_empty

    config["mail"] = mail
    return config


def main(argv: list[str] | None = None, env: dict[str, str] | os._Environ | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="用环境变量/Secrets 生成 config.yaml（GitHub Actions 用）"
    )
    parser.add_argument("--template", default=str(DEFAULT_TEMPLATE), help="配置模板路径")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="输出 config.yaml 路径")
    parser.add_argument(
        "--allow-empty-mail",
        action="store_true",
        help="允许 SMTP 相关变量为空（仅供 --dry-run 使用）",
    )
    args = parser.parse_args(argv)
    actual_env = os.environ if env is None else env

    template_path = Path(args.template)
    try:
        template = yaml.safe_load(template_path.read_text(encoding="utf-8"))
        config = render_config(actual_env, template, allow_empty_mail=args.allow_empty_mail)
    except (OSError, yaml.YAMLError, ConfigEnvError) as exc:
        print(f"[config_from_env] 生成配置失败：{exc}", file=sys.stderr)
        return 2

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    mail = config.get("mail") or {}
    print(
        f"[config_from_env] 已生成 {output_path}：smtp_host={mail.get('smtp_host')}，"
        f"port={mail.get('smtp_port')}，use_ssl={mail.get('use_ssl')}，"
        f"收件人 {len(mail.get('to') or [])} 个"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
