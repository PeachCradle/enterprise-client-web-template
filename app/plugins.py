"""插件自动发现、生命周期与后台启停。"""
from __future__ import annotations

import importlib
import importlib.util
import os
import re
import sys
from pathlib import Path

from flask import Flask

from app.extensions import db
from app.hooks import hooks
from app.models_v7 import PluginState
from app.slots import register_slot

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")


class PluginError(ValueError):
    pass


def plugin_roots(app: Flask) -> list[Path]:
    roots = []
    builtin = Path(app.root_path) / "builtin_plugins"
    extra = Path(app.root_path).parent / "plugins"
    configured = app.config.get("PLUGIN_DIR")
    if builtin.is_dir():
        roots.append(builtin)
    if extra.is_dir():
        roots.append(extra)
    if configured:
        path = Path(configured)
        if path.is_dir() and path not in roots:
            roots.append(path)
    return roots


def discover(app: Flask) -> list[dict]:
    found = []
    for root in plugin_roots(app):
        for child in sorted(root.iterdir()):
            if child.name.startswith("_") or child.name.startswith("."):
                continue
            module_file = child / "__init__.py" if child.is_dir() else None
            if child.is_file() and child.suffix == ".py":
                module_file = child
                name = child.stem
            elif module_file and module_file.is_file():
                name = child.name
            else:
                continue
            if not NAME_RE.match(name):
                continue
            found.append({"name": name, "path": str(module_file), "root": str(root)})
    return found


def _load_module(name: str, path: str):
    module_name = f"chengxu_plugin_{name}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise PluginError(f"无法加载插件 {name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _state(name: str) -> PluginState:
    row = db.session.get(PluginState, name)
    if row is None:
        row = PluginState(name=name, enabled=True)
        db.session.add(row)
        db.session.commit()
    return row


def load_plugins(app: Flask) -> list[dict]:
    from app.slots import reset_slots

    hooks.reset()
    reset_slots()
    loaded = []
    admin_items = app.extensions.setdefault("plugin_admin_menu", [])
    admin_items.clear()
    for info in discover(app):
        try:
            module = _load_module(info["name"], info["path"])
        except Exception as exc:
            app.logger.warning("插件 %s 加载失败：%s", info["name"], exc)
            continue
        meta = getattr(module, "PLUGIN", {}) or {}
        version = str(meta.get("version") or "0.1.0")
        with app.app_context():
            state = _state(info["name"])
            state.version = version
            db.session.commit()
            enabled = bool(state.enabled)
        record = {
            "name": info["name"],
            "title": str(meta.get("title") or info["name"]),
            "version": version,
            "enabled": enabled,
            "description": str(meta.get("description") or ""),
        }
        loaded.append(record)
        if not enabled:
            continue
        register = getattr(module, "register", None)
        if callable(register):
            register(app, hooks, register_slot, admin_items)
        init_app = getattr(module, "init_app", None)
        if callable(init_app):
            init_app(app)
        blueprint = getattr(module, "bp", None)
        if blueprint is not None:
            app.register_blueprint(blueprint)
    app.extensions["plugins"] = loaded
    return loaded


def set_plugin_enabled(name: str, enabled: bool) -> None:
    if not NAME_RE.match(name or ""):
        raise PluginError("插件名称无效。")
    row = db.session.get(PluginState, name)
    if row is None:
        row = PluginState(name=name, enabled=enabled)
        db.session.add(row)
    else:
        row.enabled = bool(enabled)
    db.session.commit()
    hooks.emit("plugin_enabled" if enabled else "plugin_disabled", name=name)


def scaffold_plugin(name: str, dest_root: str | None = None) -> str:
    if not NAME_RE.match(name or ""):
        raise PluginError("插件名称只能使用小写字母、数字和下划线，且以字母开头。")
    root = Path(dest_root or (Path(__file__).resolve().parent.parent / "plugins"))
    target = root / name
    if target.exists():
        raise PluginError("该插件目录已存在。")
    target.mkdir(parents=True, exist_ok=False)
    (target / "__init__.py").write_text(
        f'''"""示例插件 {name}。不要修改核心文件即可扩展路由、钩子、菜单和插槽。"""
from flask import Blueprint

PLUGIN = {{
    "title": "{name}",
    "version": "0.1.0",
    "description": "由 flask v7 plugin scaffold 生成的示例插件。",
}}

bp = Blueprint("{name}", __name__, url_prefix="/plugins/{name}")


@bp.route("/")
def index():
    return "{name} plugin ok"


def register(app, hooks, register_slot, admin_menu):
    def after_order_create(order=None, **_kwargs):
        app.logger.info("plugin {name} saw order %s", getattr(order, "order_no", ""))

    hooks.on("after_order_create", after_order_create)
    register_slot("home.after_featured", lambda: "")
    admin_menu.append({{"label": "{name}", "endpoint": "{name}.index"}})


def init_app(app):
    app.logger.info("plugin {name} initialized")
''',
        encoding="utf-8",
    )
    return str(target)
