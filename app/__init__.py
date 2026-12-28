"""采购程序控制板 — 企业下单系统应用工厂。"""
from __future__ import annotations

import os
import tempfile

from flask import Flask, g, render_template
from flask_wtf.csrf import CSRFError
from flask_login import current_user

from app.config import Config
from app.extensions import csrf, db, login_manager
from app.models import User
from app.security import apply_security_headers, new_csp_nonce


def create_app(config_object: type | None = None, instance_path: str | None = None) -> Flask:
    cfg_cls = config_object or Config
    if instance_path is None and getattr(cfg_cls, "TESTING", False):
        instance_path = tempfile.mkdtemp(prefix="chengxu-test-instance-")
    flask_kwargs = dict(
        template_folder="templates",
        static_folder="static",
    )
    if instance_path is not None:
        flask_kwargs["instance_path"] = instance_path
    else:
        flask_kwargs["instance_relative_config"] = True
    app = Flask(__name__, **flask_kwargs)
    os.makedirs(app.instance_path, mode=0o700, exist_ok=True)
    _chmod(app.instance_path, 0o700)
    os.makedirs(os.path.join(app.static_folder, "uploads"), exist_ok=True)

    app.config.from_object(config_object or Config)
    from app.secrets_store import InsecureConfiguration, normalize_sqlite_uri, resolve_secrets

    env = str(app.config.get("APP_ENV") or "development").strip().lower()
    if env not in {"development", "production", "prod", "testing"}:
        raise InsecureConfiguration("APP_ENV 无效，请设置为 development 或 production。")
    mode = str(app.config.get("PAYMENT_MODE") or "").strip().lower()
    if mode not in {"sandbox", "live"}:
        raise InsecureConfiguration("支付模式无效，请设置 DEMO_MODE=true 或 DEMO_MODE=false。")
    app.config["PAYMENT_MODE"] = mode

    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    tz_name = str(app.config.get("APP_TIMEZONE") or "Asia/Shanghai")
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise InsecureConfiguration(
            f"APP_TIMEZONE 无效或系统缺少时区数据：{tz_name}。请使用如 Asia/Shanghai、UTC 的时区名称；"
            "Windows 用户请安装 tzdata。"
        ) from None

    if app.config.get("SQLALCHEMY_DATABASE_URI"):
        app.config["SQLALCHEMY_DATABASE_URI"] = normalize_sqlite_uri(app, app.config["SQLALCHEMY_DATABASE_URI"])
    resolve_secrets(app)
    _configure_cookies(app)
    hops = int(app.config.get("TRUST_PROXY") or 0)
    if hops > 0:
        from werkzeug.middleware.proxy_fix import ProxyFix

        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops)
    if not app.config.get("SQLALCHEMY_DATABASE_URI"):
        db_path = os.path.join(app.instance_path, "order.db")
        app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{db_path}"

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    login_manager.login_view = "shop.login"
    login_manager.login_message = "请先登录后再继续。"
    login_manager.login_message_category = "warning"

    from werkzeug.routing import IntegerConverter

    class DatabaseIntConverter(IntegerConverter):
        """只接受 SQLite / 数据库 INTEGER 能存储的编号（最多 18 位）。

        超出范围的编号（如 /p/99999999999999999999999）在路由匹配阶段即视为不匹配，返回 404，
        而不是在查询数据库时抛出 OverflowError 变成 500。
        """

        regex = r"\d{1,18}"

    app.url_map.converters["int"] = DatabaseIntConverter

    from app.admin import admin_bp
    from app.shop import shop_bp
    from app.admin_v7 import admin_v7_bp
    from app.shop_v7 import shop_v7_bp
    from app.api.v1 import api_bp

    app.register_blueprint(shop_bp)
    app.register_blueprint(shop_v7_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(admin_v7_bp, url_prefix="/admin")
    from app.site_routes import site_bp

    app.register_blueprint(site_bp)
    app.register_blueprint(api_bp)
    csrf.exempt(app.view_functions["shop.pay_webhook"])
    csrf.exempt(api_bp)

    @app.before_request
    def set_csp_nonce():
        new_csp_nonce()
        g.pop("_site_settings", None)

    @app.after_request
    def set_security_headers(response):
        return apply_security_headers(response)

    @app.context_processor
    def inject_csp_nonce():
        return {"csp_nonce": getattr(g, "csp_nonce", "")}

    @login_manager.user_loader
    def load_user(user_id: str):
        raw = str(user_id or "")
        if ":" not in raw:
            # 旧版会话不含版本号，升级后要求重新登录
            return None
        uid, _, version = raw.partition(":")
        try:
            user = db.session.get(User, int(uid))
            version_num = int(version)
        except (TypeError, ValueError):
            return None
        if user is None or int(user.session_version or 1) != version_num:
            return None
        try:
            from app.sessions import current_revoked

            if current_revoked():
                return None
        except Exception:
            app.logger.debug("session revoke check skipped", exc_info=True)
        return user

    @app.before_request
    def enforce_account_hardening():
        from app.ip_policy import enforce_ip_policy

        blocked = enforce_ip_policy()
        if blocked is not None:
            return blocked
        return _enforce_account_hardening()

    @app.before_request
    def touch_device_session():
        from app.sessions import touch_current

        try:
            touch_current()
        except Exception:
            db.session.rollback()

    @app.context_processor
    def inject_globals():
        from app.constants import PROVIDER_LABELS
        from app.helpers import local_now
        from app.site_settings import enabled_payment_methods, format_copyright, get_settings

        cart_count = 0
        if current_user.is_authenticated and current_user.is_customer:
            cart_count = current_user.cart_quantity
        settings = get_settings()
        year = local_now().year
        return {
            "cart_count": cart_count,
            "brand_name": settings["site_name"],
            "site": settings,
            "demo_mode": str(app.config.get("PAYMENT_MODE", "sandbox")).lower() != "live",
            "footer_copyright": format_copyright(settings, year),
            "enabled_payment_names": [PROVIDER_LABELS[c] for c in enabled_payment_methods()],
            "enabled_payment_short": [{"usdt": "USDT (ERC20)", "btc": "BTC", "visa": "VISA"}[c] for c in enabled_payment_methods()],
            "now_year": year,
            "features": __import__("app.features", fromlist=["all_flags"]).all_flags(),
            "plugin_admin_menu": app.extensions.get("plugin_admin_menu", []),
            "render_slot": __import__("app.slots", fromlist=["render_slot"]).render_slot,
            "theme_css_url": "/theme.css",
        }

    @app.template_filter("money")
    def money_filter(value):
        from app.site_settings import get_settings

        symbol = get_settings()["currency_symbol"]
        try:
            return f"{symbol}{float(value):,.2f}"
        except (TypeError, ValueError):
            return f"{symbol}0.00"

    @app.template_filter("dt")
    def dt_filter(value):
        from app.helpers import to_local_dt

        local = to_local_dt(value)
        if not local:
            return "—"
        return local.strftime("%Y-%m-%d %H:%M")

    @app.template_filter("status_label")
    def status_label_filter(value):
        from app.constants import ORDER_STATUS_LABELS

        return ORDER_STATUS_LABELS.get(value, value)

    @app.template_filter("pay_label")
    def pay_label_filter(value):
        from app.constants import PAYMENT_STATUS_LABELS

        return PAYMENT_STATUS_LABELS.get(value, value)

    @app.template_filter("inv_label")
    def inv_label_filter(value):
        from app.constants import INVOICE_STATUS_LABELS

        return INVOICE_STATUS_LABELS.get(value, value)

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("error.html", code=403, title="无权访问", message="您没有权限查看此页面。"), 403

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("error.html", code=404, title="页面不存在", message="您访问的页面不存在或已移除。"), 404

    @app.errorhandler(OverflowError)
    def numeric_overflow(_e):
        # 兜底：任何超出数据库整数范围的编号都按“不存在”处理
        db.session.rollback()
        return render_template("error.html", code=404, title="页面不存在", message="您访问的页面不存在或已移除。"), 404

    @app.errorhandler(413)
    def too_large(_e):
        return render_template("error.html", code=413, title="文件过大", message="上传文件超过大小限制。"), 413

    @app.errorhandler(CSRFError)
    def csrf_error(_e):
        return render_template("error.html", code=400, title="表单验证失败", message="页面已过期或表单安全验证未通过，请返回刷新页面后重试。"), 400

    @app.errorhandler(500)
    def internal_error(_e):
        db.session.rollback()
        return render_template("error.html", code=500, title="系统繁忙", message="系统开小差了，请稍后重试。"), 500

    @app.cli.command("init-db")
    def init_db_command():
        """创建数据表。"""
        from app.site_settings import init_site_settings

        db.create_all()
        init_site_settings()
        print("数据库已初始化。")

    @app.cli.command("seed")
    def seed_command():
        """写入演示数据。"""
        from app.seed import seed_if_empty

        created = seed_if_empty(force=True)
        print("演示数据已写入。" if created else "演示数据已存在，已跳过。")

    @app.cli.command("create-admin")
    def create_admin_command():
        """交互式创建超级管理员，不写入演示数据。"""
        import click
        from email_validator import EmailNotValidError, validate_email

        from app.constants import ROLE_SUPERADMIN

        email = click.prompt("管理员邮箱").strip().lower()
        try:
            email = validate_email(email, check_deliverability=False).normalized
        except EmailNotValidError:
            raise click.ClickException("邮箱格式无效。") from None
        if User.query.filter_by(email=email).first():
            raise click.ClickException("该邮箱已存在。")
        name = click.prompt("管理员姓名", default="系统管理员").strip()
        if not name or len(name) > 80:
            raise click.ClickException("管理员姓名长度应为 1 到 80 个字符。")
        password = click.prompt("管理员密码（至少 12 位）", hide_input=True, confirmation_prompt=True)
        if len(password) < 12:
            raise click.ClickException("管理员密码至少需要 12 位。")
        user = User(email=email, name=name, role=ROLE_SUPERADMIN)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        click.echo("超级管理员已创建。首次登录后台时请绑定二次验证。")

    from app.cli_v7 import register_cli

    register_cli(app)

    with app.app_context():
        from app.features import init_flags
        from app.rbac import seed_system_roles
        from app.schema import ensure_v7_schema
        from app.site_settings import init_site_settings
        from app.theme import ensure_theme_defaults

        db.create_all()
        _ensure_sqlite_columns()
        ensure_v7_schema()
        init_site_settings()
        init_flags()
        seed_system_roles()
        ensure_theme_defaults()
        _flag_default_passwords()
        harden_instance_permissions(app)
        from app.features import is_enabled
        from app.plugins import load_plugins

        if is_enabled("plugins"):
            load_plugins(app)

    if str(app.config.get("PAYMENT_MODE", "sandbox")).lower() == "live":
        from app.payments.registry import live_config_problems
        from app.secrets_store import InsecureConfiguration

        with app.app_context():
            problems = live_config_problems()
        if problems:
            raise InsecureConfiguration("正式收款模式（PAYMENT_MODE=live）配置不完整，拒绝启动：" + "；".join(problems))

    return app


def _chmod(path: str, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def harden_instance_permissions(app) -> None:
    """instance 目录 700，数据库、密钥、演示密码、发票 PDF 等文件 600。"""
    root = app.instance_path
    if not os.path.isdir(root):
        return
    _chmod(root, 0o700)
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames:
            _chmod(os.path.join(dirpath, name), 0o700)
        for name in filenames:
            _chmod(os.path.join(dirpath, name), 0o600)


def _configure_cookies(app) -> None:
    flag = str(app.config.get("COOKIE_SECURE") or "").strip().lower()
    if flag in {"1", "true", "yes", "on"}:
        secure = True
    elif flag in {"0", "false", "no", "off"}:
        secure = False
    else:
        secure = bool(app.config.get("PRODUCTION"))
    if app.config.get("TESTING") and not flag:
        secure = False
    app.config["SESSION_COOKIE_SECURE"] = secure
    app.config["REMEMBER_COOKIE_SECURE"] = secure


_SETUP_ALLOWED_ENDPOINTS = {
    "static",
    "shop.logout",
    "admin.logout",
    "shop.force_password",
    "admin.force_password",
    "admin.security",
    "admin.security_qr",
}


def _enforce_account_hardening():
    from flask import redirect, request, url_for
    from flask_login import current_user

    if not current_user.is_authenticated:
        return None
    endpoint = request.endpoint or ""
    if endpoint in _SETUP_ALLOWED_ENDPOINTS:
        return None
    if current_user.must_change_password:
        target = "admin.force_password" if current_user.is_admin else "shop.force_password"
        return redirect(url_for(target))
    if (
        current_user.is_admin
        and current_app_require_2fa()
        and not current_user.totp_enabled
    ):
        return redirect(url_for("admin.security"))
    return None


def current_app_require_2fa() -> bool:
    from flask import current_app

    return bool(current_app.config.get("REQUIRE_ADMIN_2FA"))


def _flag_default_passwords() -> None:
    """升级旧库时，仍在使用公开演示密码的账号必须在下次登录后修改密码。"""
    marker = os.path.join(current_app_instance_path(), ".default-password-check")
    if os.path.exists(marker):
        return
    from app.extensions import db
    from app.models import User

    known = ("Admin123!", "User123!")  # nosec B105
    try:
        users = User.query.all()
    except Exception:
        return
    if not users:
        return
    for user in users:
        if any(user.check_password(pw) for pw in known):
            user.must_change_password = True
    db.session.commit()
    fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.close(fd)


def current_app_instance_path() -> str:
    from flask import current_app

    return current_app.instance_path


def _ensure_sqlite_columns() -> None:
    """SQLite 不会用 create_all 补齐旧库缺失列，启动时补上安全相关字段。"""
    uri = str(db.engine.url)
    if not uri.startswith("sqlite"):
        return
    needed = {
        "users": {
            "totp_secret": "TEXT DEFAULT ''",  # nosec B105
            "totp_enabled": "BOOLEAN NOT NULL DEFAULT 0",
            "session_version": "INTEGER NOT NULL DEFAULT 1",
            "must_change_password": "BOOLEAN NOT NULL DEFAULT 0",
        }
    }
    with db.engine.begin() as conn:
        for table, columns in needed.items():
            existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            if not existing:
                continue
            for name, ddl in columns.items():
                if name not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
