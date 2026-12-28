"""参考插件：向首页插槽注入一条说明，不改核心模板。"""
from flask import Blueprint

from markupsafe import Markup, escape

PLUGIN = {
    "title": "首页提示条",
    "version": "1.0.0",
    "description": "演示如何向 home.after_featured 插槽注入 UI。",
}

bp = Blueprint("hello_banner", __name__, url_prefix="/plugins/hello-banner")


@bp.route("/")
def index():
    return "hello-banner plugin ok"


def register(app, hooks, register_slot, admin_menu):
    def banner():
        from app.site_settings import get_settings

        name = get_settings().get("site_name") or ""
        return Markup('<div class="panel plugin-banner"><p class="muted">插件插槽 · ') + escape(name) + Markup(
            " 支持在不改核心文件的情况下扩展首页。</p></div>"
        )

    register_slot("home.after_featured", banner)
    admin_menu.append({"label": "首页提示插件", "endpoint": "hello_banner.index"})


def init_app(app):
    app.logger.debug("hello_banner ready")
