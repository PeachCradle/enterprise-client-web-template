"""订单导出 CSV / Excel。"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from flask import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.constants import ORDER_STATUS_LABELS
from app.helpers import local_now, to_local_dt
from app.models import Order

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def safe_cell(value):
    """防止 CSV / Excel 公式注入：以公式字符开头的文本前加单引号。"""
    if isinstance(value, str):
        stripped = value.lstrip(" ")
        if value.startswith(FORMULA_PREFIXES) or stripped.startswith(("=", "+", "-", "@")):
            return "'" + value
    return value


HEADERS = [
    "订单号",
    "客户姓名",
    "客户邮箱",
    "公司",
    "状态",
    "金额",
    "收货人",
    "电话",
    "地址",
    "备注",
    "下单时间",
    "商品明细",
]


def _order_rows(orders: list[Order]) -> list[list]:
    rows = []
    for order in orders:
        items = "；".join(f"{i.product_name} x{i.quantity}" for i in order.items)
        local_created = to_local_dt(order.created_at)
        created_text = local_created.strftime("%Y-%m-%d %H:%M") if local_created else ""
        rows.append(
            [
                order.order_no,
                order.user.name if order.user else "",
                order.user.email if order.user else "",
                order.user.company if order.user else "",
                ORDER_STATUS_LABELS.get(order.status, order.status),
                float(order.total_amount),
                order.recipient_name,
                order.recipient_phone,
                order.recipient_address,
                order.notes or "",
                created_text,
                items,
            ]
        )
    return rows


def export_orders_csv(orders: list[Order]) -> Response:
    buffer = io.StringIO()
    buffer.write("\ufeff")
    writer = csv.writer(buffer)
    writer.writerow(HEADERS)
    writer.writerows([[safe_cell(v) for v in row] for row in _order_rows(orders)])
    stamp = local_now().strftime("%Y%m%d")
    return Response(
        buffer.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=orders-{stamp}.csv"},
    )


def export_orders_xlsx(orders: list[Order]) -> Response:
    wb = Workbook()
    ws = wb.active
    ws.title = "订单"
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1D1D1F")
    ws.append(HEADERS)
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")
    for row in _order_rows(orders):
        ws.append([safe_cell(v) for v in row])
    # 即使以单引号开头，也强制按文本保存，避免被当作公式
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith("'"):
                cell.data_type = "s"
    widths = [18, 12, 24, 18, 10, 12, 12, 14, 28, 20, 18, 40]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + idx)].width = width
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    stamp = local_now().strftime("%Y%m%d")
    return Response(
        output.getvalue(),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=orders-{stamp}.xlsx"},
    )
