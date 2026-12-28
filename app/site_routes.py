"""后台站点设置与前台法律页面。"""
from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from app.helpers import superadmin_required
from app.site_defaults import PAYMENT_SWITCHES
from app.site_settings import (
    FIELDS,
    SettingsError,
    default_settings,
    get_settings,
    render_legal,
    save_settings,
)

site_bp = Blueprint("site", __name__)

LEGAL_PAGES = {
    "terms": ("服务条款", "terms_content"),
    "privacy": ("隐私政策", "privacy_content"),
    "refund": ("退款与售后政策", "refund_content"),
}


@site_bp.route("/theme.css")
def theme_css():
    from flask import Response

    from app.theme import theme_css as build_css

    return Response(build_css(), mimetype="text/css")


@site_bp.route("/legal/<slug>")
def legal(slug: str):
    page = LEGAL_PAGES.get(slug)
    if page is None:
        abort(404)
    settings = get_settings()
    title, key = page
    return render_template(
        "shop/legal.html",
        legal_title=title,
        legal_slug=slug,
        legal_content=render_legal(settings[key], settings["site_name"]),
    )


def register_admin_settings(admin_bp):
    @admin_bp.route("/settings", methods=["GET", "POST"])
    @superadmin_required
    def settings():
        current = get_settings()
        if request.method == "POST":
            action = request.form.get("action", "save")
            if action == "reset":
                data = default_settings()
            elif action == "save":
                data = {}
                for key in FIELDS:
                    if key in PAYMENT_SWITCHES.values():
                        values = request.form.getlist(key)
                        if any(v not in {"true", "false"} for v in values):
                            flash("支付方式的开关值无效。", "error")
                            return render_template("admin/settings.html", form_settings=current, fields=FIELDS), 400
                        data[key] = "true" if "true" in values else "false"
                    elif key in request.form:
                        data[key] = request.form.get(key, "")
            else:
                abort(400)
            try:
                changed = save_settings(data, actor=current_user._get_current_object())
            except SettingsError as exc:
                for error in exc.errors:
                    flash(error, "error")
                submitted = dict(current)
                submitted.update({k: v for k, v in data.items() if k in FIELDS})
                return render_template("admin/settings.html", form_settings=submitted, fields=FIELDS), 400
            if changed:
                flash(f"站点设置已保存，共更新 {len(changed)} 项。", "success")
            else:
                flash("站点设置没有变化。", "success")
            return redirect(url_for("admin.settings"))
        return render_template("admin/settings.html", form_settings=current, fields=FIELDS)
