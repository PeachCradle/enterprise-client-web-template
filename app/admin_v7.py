"""后台 V7：插件、开关、API Key、Webhook、审批、RBAC、回收站、分析与配置中心。"""
from __future__ import annotations

import csv
import io
import json

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from app.analytics import analytics_snapshot, export_analytics_csv
from app.api.auth import SCOPES, issue_key, revoke_key, rotate_key
from app.approvals import approve, enqueue, needs_refund_approval, reject
from app.audit_chain import verify_chain
from app.custom_fields import ALLOWED_ENTITIES, ALLOWED_TYPES, list_defs
from app.extensions import db
from app.features import FLAG_LABELS, all_flags, set_flag
from app.helpers import admin_required, superadmin_required
from app.models import AuditLog, Category, Order, Product, User
from app.models_v7 import (
    AbacRule,
    ApiKey,
    ApprovalRequest,
    Coupon,
    CustomFieldDef,
    CustomerTier,
    IpRule,
    OutboundWebhook,
    PriceTier,
    ProductSku,
    RiskEvent,
    Role,
    RolePermission,
    SupportTicket,
    WebhookDelivery,
)
from app.plugins import PluginError, discover, set_plugin_enabled
from app.rbac import PERMISSIONS
from app.recycle import recycle_items, restore_category, restore_coupon, restore_product, soft_delete_coupon, soft_delete_product
from app.security import audit
from app.sessions import list_sessions, revoke_others
from app.theme import export_config_bundle, get_theme, import_config_bundle, save_theme
from app.tickets import reply_ticket, set_status
from app.webhooks_out import WebhookError, replay_delivery, store_webhook_secret, validate_webhook_url

admin_v7_bp = Blueprint("admin_v7", __name__)


@admin_v7_bp.route("/platform")
@admin_required
def platform():
    return render_template(
        "admin/platform.html",
        flags=all_flags(),
        labels=FLAG_LABELS,
        plugins=discover_safe(),
        theme=get_theme(),
    )


def discover_safe():
    from flask import current_app

    loaded = {item["name"]: item for item in current_app.extensions.get("plugins", [])}
    rows = []
    for item in discover(current_app):
        extra = loaded.get(item["name"], {})
        rows.append({**item, **extra, "enabled": extra.get("enabled", True)})
    return rows


@admin_v7_bp.route("/platform/flags", methods=["POST"])
@superadmin_required
def platform_flags():
    for key in FLAG_LABELS:
        set_flag(key, request.form.get(key) == "true")
    audit("feature_flags.update", "更新模块开关", actor=current_user)
    db.session.commit()
    flash("模块开关已保存。邮件通知保持关闭。", "success")
    return redirect(url_for("admin_v7.platform"))


@admin_v7_bp.route("/platform/plugins", methods=["POST"])
@superadmin_required
def platform_plugins():
    name = request.form.get("name") or ""
    enabled = request.form.get("enabled") == "1"
    try:
        set_plugin_enabled(name, enabled)
        flash("插件状态已更新，重启后完全生效。", "success")
    except PluginError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_v7.platform"))


@admin_v7_bp.route("/platform/theme", methods=["POST"])
@superadmin_required
def platform_theme():
    try:
        save_theme(request.form)
        flash("主题已保存。", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_v7.platform"))


@admin_v7_bp.route("/platform/export.json")
@superadmin_required
def platform_export():
    payload = json.dumps(export_config_bundle(), ensure_ascii=False, indent=2)
    return Response(payload, mimetype="application/json", headers={"Content-Disposition": "attachment; filename=site-config.json"})


@admin_v7_bp.route("/platform/import", methods=["POST"])
@superadmin_required
def platform_import():
    raw = request.form.get("payload") or ""
    upload = request.files.get("file")
    if upload and upload.filename:
        raw = upload.read().decode("utf-8", errors="replace")
    try:
        import_config_bundle(json.loads(raw or "{}"))
        flash("配置已导入。", "success")
    except Exception as exc:
        flash(f"导入失败：{exc}", "error")
    return redirect(url_for("admin_v7.platform"))


@admin_v7_bp.route("/api-keys", methods=["GET", "POST"])
@admin_required
def api_keys():
    issued = None
    if request.method == "POST":
        scopes = request.form.getlist("scopes") or ["products:read"]
        row, raw, signing = issue_key(
            request.form.get("name") or "API Key",
            scopes,
            created_by=current_user.id,
            expires_days=request.form.get("expires_days", type=int),
            require_signature=request.form.get("require_signature") == "1",
        )
        issued = {"row": row, "raw": raw, "signing": signing}
        audit("api_key.issue", row.name, actor=current_user, target=row.prefix)
        db.session.commit()
        flash("API Key 已创建。明文只显示这一次。", "success")
    keys = ApiKey.query.order_by(ApiKey.id.desc()).all()
    return render_template("admin/api_keys.html", keys=keys, scopes=SCOPES, issued=issued)


@admin_v7_bp.route("/api-keys/<int:key_id>/rotate", methods=["POST"])
@admin_required
def api_key_rotate(key_id: int):
    row = db.session.get(ApiKey, key_id)
    if not row:
        abort(404)
    raw, signing = rotate_key(row)
    flash(f"已轮换。新密钥：{raw} 签名密钥：{signing}", "success")
    return redirect(url_for("admin_v7.api_keys"))


@admin_v7_bp.route("/api-keys/<int:key_id>/revoke", methods=["POST"])
@admin_required
def api_key_revoke(key_id: int):
    row = db.session.get(ApiKey, key_id)
    if not row:
        abort(404)
    revoke_key(row)
    flash("API Key 已吊销。", "success")
    return redirect(url_for("admin_v7.api_keys"))


@admin_v7_bp.route("/api-docs")
@admin_required
def api_docs():
    return render_template("admin/api_docs.html")


@admin_v7_bp.route("/webhooks", methods=["GET", "POST"])
@admin_required
def webhooks():
    if request.method == "POST":
        try:
            url = validate_webhook_url(request.form.get("url") or "")
            secret = request.form.get("secret") or ""
            hook = OutboundWebhook(
                name=(request.form.get("name") or "Webhook")[:80],
                url=url,
                secret=store_webhook_secret(secret),
                events=(request.form.get("events") or "order.created,payment.confirmed")[:500],
            )
            db.session.add(hook)
            db.session.commit()
            flash("Webhook 已保存。", "success")
        except WebhookError as exc:
            flash(str(exc), "error")
        return redirect(url_for("admin_v7.webhooks"))
    hooks = OutboundWebhook.query.order_by(OutboundWebhook.id.desc()).all()
    deliveries = WebhookDelivery.query.order_by(WebhookDelivery.id.desc()).limit(50).all()
    return render_template("admin/webhooks.html", hooks=hooks, deliveries=deliveries)


@admin_v7_bp.route("/webhooks/deliveries/<int:delivery_id>/replay", methods=["POST"])
@admin_required
def webhook_replay(delivery_id: int):
    try:
        replay_delivery(delivery_id)
        flash("已重新投递。", "success")
    except WebhookError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_v7.webhooks"))


@admin_v7_bp.route("/approvals")
@admin_required
def approvals():
    rows = ApprovalRequest.query.order_by(ApprovalRequest.id.desc()).limit(100).all()
    return render_template("admin/approvals.html", rows=rows)


@admin_v7_bp.route("/approvals/<int:request_id>/approve", methods=["POST"])
@admin_required
def approval_approve(request_id: int):
    try:
        approve(request_id, current_user, request.form.get("note") or "")
        flash("已批准。", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_v7.approvals"))


@admin_v7_bp.route("/approvals/<int:request_id>/reject", methods=["POST"])
@admin_required
def approval_reject(request_id: int):
    try:
        reject(request_id, current_user, request.form.get("note") or "")
        flash("已驳回。", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_v7.approvals"))


@admin_v7_bp.route("/rbac", methods=["GET", "POST"])
@superadmin_required
def rbac():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "role":
            role = Role(name=request.form.get("name") or "角色", slug=request.form.get("slug") or "role", description="")
            db.session.add(role)
            db.session.flush()
            for perm in request.form.getlist("permissions"):
                if perm in PERMISSIONS:
                    db.session.add(RolePermission(role_id=role.id, permission=perm))
            db.session.commit()
            flash("角色已创建。", "success")
        elif action == "abac":
            db.session.add(
                AbacRule(
                    name=request.form.get("name") or "规则",
                    permission=request.form.get("permission") or "orders.refund",
                    max_amount=request.form.get("max_amount") or None,
                    ip_allowlist=request.form.get("ip_allowlist") or "",
                    department=request.form.get("department") or "",
                    hour_start=request.form.get("hour_start", type=int),
                    hour_end=request.form.get("hour_end", type=int),
                )
            )
            db.session.commit()
            flash("属性规则已保存。", "success")
        return redirect(url_for("admin_v7.rbac"))
    return render_template("admin/rbac.html", roles=Role.query.all(), rules=AbacRule.query.all(), permissions=PERMISSIONS)


@admin_v7_bp.route("/security-center", methods=["GET", "POST"])
@admin_required
def security_center():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "ip":
            db.session.add(IpRule(cidr=(request.form.get("cidr") or "").strip(), kind=request.form.get("kind") or "block", note=request.form.get("note") or ""))
            db.session.commit()
            flash("IP 规则已添加。", "success")
        elif action == "session_cap":
            from app.models import SiteSetting

            value = str(request.form.get("session_cap") or "0")
            row = db.session.get(SiteSetting, "session_cap")
            if row is None:
                db.session.add(SiteSetting(key="session_cap", value=value))
            else:
                row.value = value
            db.session.commit()
            flash("并发会话上限已保存。", "success")
        elif action == "revoke_others":
            revoke_others(current_user.id)
            flash("已退出其他设备。", "success")
        return redirect(url_for("admin_v7.security_center"))
    return render_template(
        "admin/security_center.html",
        rules=IpRule.query.all(),
        risks=RiskEvent.query.order_by(RiskEvent.id.desc()).limit(50).all(),
        sessions=list_sessions(current_user.id),
    )


@admin_v7_bp.route("/audit/verify", methods=["POST"])
@admin_required
def audit_verify():
    result = verify_chain()
    if result.get("ok"):
        flash(f"审计链完整，共 {result.get('count')} 条。", "success")
    else:
        flash(f"审计链校验失败：{result}", "error")
    return redirect(url_for("admin.audit_logs"))


@admin_v7_bp.route("/audit/export.<fmt>")
@admin_required
def audit_export(fmt: str):
    logs = AuditLog.query.order_by(AuditLog.id.asc()).all()
    if fmt == "json":
        payload = [
            {
                "id": log.id,
                "action": log.action,
                "actor": log.actor_email,
                "target": log.target,
                "detail": log.detail,
                "prev_hash": log.prev_hash,
                "entry_hash": log.entry_hash,
            }
            for log in logs
        ]
        return Response(json.dumps(payload, ensure_ascii=False, indent=2), mimetype="application/json")
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id", "action", "actor", "target", "detail", "prev_hash", "entry_hash"])
    for log in logs:
        writer.writerow([log.id, log.action, log.actor_email, log.target, log.detail, log.prev_hash, log.entry_hash])
    return Response(buffer.getvalue(), mimetype="text/csv")


@admin_v7_bp.route("/coupons", methods=["GET", "POST"])
@admin_required
def coupons():
    if request.method == "POST":
        code = (request.form.get("code") or "").strip().upper()
        db.session.add(
            Coupon(
                code=code,
                kind=request.form.get("kind") or "fixed",
                amount=request.form.get("amount") or 0,
                min_spend=request.form.get("min_spend") or 0,
                max_uses=request.form.get("max_uses", type=int) or 0,
                per_user_limit=request.form.get("per_user_limit", type=int) or 1,
            )
        )
        db.session.commit()
        flash("优惠券已创建。", "success")
        return redirect(url_for("admin_v7.coupons"))
    items = Coupon.query.filter(Coupon.deleted_at.is_(None)).order_by(Coupon.id.desc()).all()
    return render_template("admin/coupons.html", coupons=items)


@admin_v7_bp.route("/coupons/<int:coupon_id>/delete", methods=["POST"])
@admin_required
def coupon_delete(coupon_id: int):
    coupon = db.session.get(Coupon, coupon_id)
    if not coupon:
        abort(404)
    soft_delete_coupon(coupon)
    flash("优惠券已移入回收站。", "success")
    return redirect(url_for("admin_v7.coupons"))


@admin_v7_bp.route("/recycle")
@admin_required
def recycle():
    return render_template("admin/recycle.html", **recycle_items())


@admin_v7_bp.route("/recycle/<kind>/<int:item_id>/<action>", methods=["POST"])
@admin_required
def recycle_action(kind: str, item_id: int, action: str):
    model = {"product": Product, "category": Category, "coupon": Coupon}.get(kind)
    if model is None:
        abort(404)
    item = db.session.get(model, item_id)
    if not item:
        abort(404)
    if action == "restore":
        {"product": restore_product, "category": restore_category, "coupon": restore_coupon}[kind](item)
        flash("已恢复。", "success")
    elif action == "purge":
        db.session.delete(item)
        db.session.commit()
        flash("已永久删除。", "success")
    return redirect(url_for("admin_v7.recycle"))


@admin_v7_bp.route("/products/<int:product_id>/delete", methods=["POST"])
@admin_required
def product_delete(product_id: int):
    product = db.session.get(Product, product_id)
    if not product:
        abort(404)
    soft_delete_product(product)
    flash("商品已移入回收站。", "success")
    return redirect(url_for("admin.products"))


@admin_v7_bp.route("/products/<int:product_id>/skus", methods=["GET", "POST"])
@admin_required
def product_skus(product_id: int):
    product = db.session.get(Product, product_id)
    if not product:
        abort(404)
    if request.method == "POST":
        db.session.add(
            ProductSku(
                product_id=product.id,
                sku=(request.form.get("sku") or "").strip(),
                attributes=json.dumps({"规格": request.form.get("attr") or "默认"}, ensure_ascii=False),
                price=request.form.get("price") or product.price,
                stock=request.form.get("stock", type=int) or 0,
            )
        )
        if request.form.get("min_qty"):
            db.session.add(
                PriceTier(
                    product_id=product.id,
                    min_qty=request.form.get("min_qty", type=int) or 1,
                    unit_price=request.form.get("tier_price") or product.price,
                )
            )
        db.session.commit()
        flash("规格已保存。", "success")
        return redirect(url_for("admin_v7.product_skus", product_id=product.id))
    skus = ProductSku.query.filter_by(product_id=product.id).all()
    tiers = PriceTier.query.filter_by(product_id=product.id).all()
    return render_template("admin/product_skus.html", product=product, skus=skus, tiers=tiers)


@admin_v7_bp.route("/custom-fields", methods=["GET", "POST"])
@admin_required
def custom_fields():
    if request.method == "POST":
        entity = request.form.get("entity") or "product"
        field_type = request.form.get("field_type") or "text"
        if entity not in ALLOWED_ENTITIES or field_type not in ALLOWED_TYPES:
            flash("字段类型无效。", "error")
        else:
            db.session.add(
                CustomFieldDef(
                    entity=entity,
                    name=(request.form.get("name") or "").strip()[:80],
                    slug=(request.form.get("slug") or "").strip()[:80],
                    field_type=field_type,
                    options=request.form.get("options") or "",
                    required=request.form.get("required") == "1",
                )
            )
            db.session.commit()
            flash("自定义字段已创建。", "success")
        return redirect(url_for("admin_v7.custom_fields"))
    fields = CustomFieldDef.query.order_by(CustomFieldDef.id.desc()).all()
    return render_template("admin/custom_fields.html", fields=fields)


@admin_v7_bp.route("/tiers", methods=["GET", "POST"])
@admin_required
def tiers():
    if request.method == "POST":
        db.session.add(
            CustomerTier(
                name=(request.form.get("name") or "").strip(),
                discount_percent=request.form.get("discount_percent") or 0,
                min_spend=request.form.get("min_spend") or 0,
            )
        )
        db.session.commit()
        flash("客户等级已创建。", "success")
        return redirect(url_for("admin_v7.tiers"))
    return render_template("admin/tiers.html", tiers=CustomerTier.query.all(), customers=User.query.filter_by(role="customer").all())


@admin_v7_bp.route("/tiers/assign", methods=["POST"])
@admin_required
def tier_assign():
    user = db.session.get(User, request.form.get("user_id", type=int))
    if user:
        user.tier_id = request.form.get("tier_id", type=int)
        db.session.commit()
        flash("客户等级已更新。", "success")
    return redirect(url_for("admin_v7.tiers"))


@admin_v7_bp.route("/tickets")
@admin_required
def tickets():
    items = SupportTicket.query.order_by(SupportTicket.id.desc()).all()
    return render_template("admin/tickets.html", tickets=items)


@admin_v7_bp.route("/tickets/<int:ticket_id>", methods=["GET", "POST"])
@admin_required
def ticket_detail(ticket_id: int):
    ticket = db.session.get(SupportTicket, ticket_id)
    if not ticket:
        abort(404)
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "reply":
                reply_ticket(ticket, current_user, request.form.get("body") or "")
            elif action == "status":
                set_status(ticket, request.form.get("status") or ticket.status, current_user)
            elif action == "assign":
                ticket.assignee_id = current_user.id
                db.session.commit()
            flash("工单已更新。", "success")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("admin_v7.ticket_detail", ticket_id=ticket.id))
    return render_template("admin/ticket_detail.html", ticket=ticket)


@admin_v7_bp.route("/analytics")
@admin_required
def analytics():
    return render_template("admin/analytics.html", stats=analytics_snapshot())


@admin_v7_bp.route("/analytics/export.csv")
@admin_required
def analytics_export():
    data = export_analytics_csv(current_user)
    return Response(data, mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=analytics.csv"})


@admin_v7_bp.route("/customers/export.csv")
@admin_required
def customers_export():
    from app.features import is_enabled

    if is_enabled("four_eyes") and request.args.get("approved") != "1":
        enqueue("customer_export", current_user, "customers", {})
        flash("批量导出客户需要另一位管理员批准。", "warning")
        return redirect(url_for("admin_v7.approvals"))
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["watermark", current_user.email, "internal"])
    writer.writerow(["id", "name", "email", "company"])
    for user in User.query.filter_by(role="customer").all():
        writer.writerow([user.id, user.name, user.email, user.company])
    return Response(buffer.getvalue(), mimetype="text/csv")
