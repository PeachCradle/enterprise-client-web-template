"""后台分析：复购、趋势与带水印的导出。"""
from __future__ import annotations

import csv
import io

from sqlalchemy import func

from app.constants import PAY_PAID, STATUS_CANCELLED
from app.export import safe_cell
from app.extensions import db
from app.helpers import local_now
from app.models import Order, OrderItem, Product, User
from app.services import dashboard_stats


def analytics_snapshot() -> dict:
    stats = dashboard_stats()
    paid_users = (
        db.session.query(Order.user_id, func.count(Order.id))
        .filter(Order.payment_status == PAY_PAID, Order.status != STATUS_CANCELLED)
        .group_by(Order.user_id)
        .all()
    )
    repeat = sum(1 for _uid, count in paid_users if int(count) >= 2)
    buyers = len(paid_users)
    low_stock = (
        Product.query.filter(Product.is_on_shelf.is_(True), Product.stock <= Product.low_stock_threshold)
        .filter(Product.deleted_at.is_(None))
        .order_by(Product.stock.asc())
        .limit(20)
        .all()
    )
    stats["repeat_buyers"] = repeat
    stats["repeat_rate"] = round((repeat / buyers) * 100, 1) if buyers else 0
    stats["low_stock_items"] = low_stock
    stats["paid_buyers"] = buyers
    return stats


def export_analytics_csv(actor: User) -> str:
    snap = analytics_snapshot()
    buffer = io.StringIO()
    buffer.write("\ufeff")
    writer = csv.writer(buffer)
    stamp = local_now().strftime("%Y-%m-%d %H:%M")
    writer.writerow(["watermark", f"exported_by={actor.email}", f"exported_at={stamp}", "classification=internal"])
    writer.writerow(["metric", "value"])
    writer.writerow(["orders_today", snap["orders_today"]])
    writer.writerow(["revenue_today", snap["revenue_today"]])
    writer.writerow(["revenue_month", snap["revenue_month"]])
    writer.writerow(["repeat_buyers", snap["repeat_buyers"]])
    writer.writerow(["repeat_rate", snap["repeat_rate"]])
    writer.writerow([])
    writer.writerow(["top_product", "qty", "amount"])
    for row in snap["top_products"]:
        writer.writerow([safe_cell(row["name"]), row["qty"], row["amount"]])
    return buffer.getvalue()
