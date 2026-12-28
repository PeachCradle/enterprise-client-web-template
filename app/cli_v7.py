"""V7 开发者命令。"""
from __future__ import annotations

import json
import os

import click
from flask import current_app

from app.api.openapi import openapi_spec
from app.audit_chain import verify_chain
from app.features import is_enabled
from app.plugins import discover, scaffold_plugin


def register_cli(app) -> None:
    @app.cli.group("v7")
    def v7():
        """采购程序控制板 V7 开发者命令。"""

    @v7.command("security-check")
    def security_check():
        problems = []
        warnings = []
        secret = str(current_app.config.get("SECRET_KEY") or "")
        env = str(current_app.config.get("APP_ENV") or "")
        if env == "production" and len(secret) < 32:
            problems.append("SECRET_KEY 少于 32 个字符")
        elif len(secret) < 32:
            warnings.append("当前 SECRET_KEY 较短，生产环境必须更换")
        if not str(current_app.config.get("FIELD_ENCRYPTION_KEY") or "").strip():
            warnings.append("FIELD_ENCRYPTION_KEY 为空，将使用派生密钥")
        if current_app.config.get("REQUIRE_ADMIN_2FA") is False:
            warnings.append("管理员二次验证未强制开启")
        if is_enabled("email_notifications"):
            problems.append("邮件通知被开启，当前产品策略要求保持关闭")
        chain = verify_chain()
        if not chain.get("ok"):
            problems.append(f"审计哈希链校验失败：{chain}")
        if env == "production" and os.environ.get("FLASK_DEBUG") in {"1", "true"}:
            problems.append("生产环境开启了调试模式")
        click.echo(json.dumps({"ok": not problems, "problems": problems, "warnings": warnings, "audit": chain}, ensure_ascii=False, indent=2))
        if problems:
            raise SystemExit(1)

    @v7.command("plugin")
    @click.argument("action")
    @click.argument("name", required=False)
    def plugin_cmd(action: str, name: str | None):
        if action == "list":
            rows = discover(current_app)
            states = {item["name"]: item for item in current_app.extensions.get("plugins", [])}
            for row in rows:
                extra = states.get(row["name"], {})
                flag = "on" if extra.get("enabled", True) else "off"
                click.echo(f"{row['name']}\t{flag}\t{row['path']}")
            return
        if action == "scaffold":
            if not name:
                raise click.ClickException("请提供插件名称。")
            path = scaffold_plugin(name)
            click.echo(path)
            return
        raise click.ClickException("用法：flask v7 plugin list | flask v7 plugin scaffold <name>")

    @v7.command("export-openapi")
    @click.option("--output", default="-", help="输出文件，默认 stdout")
    def export_openapi(output: str):
        spec = json.dumps(openapi_spec(), ensure_ascii=False, indent=2)
        if output == "-":
            click.echo(spec)
        else:
            with open(output, "w", encoding="utf-8") as fh:
                fh.write(spec)
            click.echo(output)
