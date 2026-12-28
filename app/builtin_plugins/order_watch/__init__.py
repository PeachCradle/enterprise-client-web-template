"""参考插件：订阅下单钩子并注册后台菜单。"""
from flask import Blueprint

PLUGIN = {
    "title": "订单观察",
    "version": "1.0.0",
    "description": "演示 after_order_create 钩子与后台菜单注册。",
}

bp = Blueprint("order_watch", __name__, url_prefix="/plugins/order-watch")
_SEEN: list[str] = []


@bp.route("/")
def index():
    return {"ok": True, "seen": list(_SEEN[-20:])}


def register(app, hooks, register_slot, admin_menu):
    def after_order_create(order=None, **_kwargs):
        if order is not None:
            _SEEN.append(order.order_no)

    hooks.on("after_order_create", after_order_create)
    admin_menu.append({"label": "订单观察插件", "endpoint": "order_watch.index"})


def init_app(app):
    app.extensions["order_watch_seen"] = _SEEN
