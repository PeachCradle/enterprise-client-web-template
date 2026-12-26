"""生成中文 PDF 发票 / 收据。"""
from __future__ import annotations

import os
import struct
from datetime import datetime

from flask import current_app
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont, TTFError
from reportlab.pdfgen import canvas

from app.helpers import to_local_dt

FONT_CANDIDATES = [
    # macOS 系统自带中文字体（Intel / Apple Silicon 均预装）
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    # Linux 常见中文字体
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    # Windows 系统自带中文字体
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
]


def _register_font() -> str:
    if "InvoiceCJK" in pdfmetrics.getRegisteredFontNames():
        return "InvoiceCJK"
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                if path.lower().endswith(".ttc"):
                    pdfmetrics.registerFont(TTFont("InvoiceCJK", path, subfontIndex=0))
                else:
                    pdfmetrics.registerFont(TTFont("InvoiceCJK", path))
                return "InvoiceCJK"
            except (OSError, ValueError, TTFError, struct.error):
                # ReportLab 不支持 CFF 轮廓的字体（如 Noto CJK），继续尝试下一个字体
                continue
    # ReportLab 内置中文 CID 字体，无需额外字体文件
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def invoice_dir() -> str:
    folder = os.path.join(current_app.instance_path, "invoices")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    return folder


def _wrap_text(text: str, font_name: str, font_size: float, max_width: float) -> list[str]:
    """按实际渲染宽度将长文本拆分为多行，避免超出 A4 右边界或与金额重叠。"""
    s = str(text or "—")
    lines: list[str] = []
    buf = ""
    for ch in s:
        if ch == "\n":
            lines.append(buf)
            buf = ""
            continue
        candidate = buf + ch
        if pdfmetrics.stringWidth(candidate, font_name, font_size) <= max_width or not buf:
            buf = candidate
        else:
            lines.append(buf)
            buf = ch
    if buf or not lines:
        lines.append(buf)
    return lines


def render_invoice_pdf(invoice, order) -> str:
    font = _register_font()
    filename = f"{invoice.invoice_no}.pdf"
    path = os.path.join(invoice_dir(), filename)
    from app.site_settings import get_settings

    site = get_settings()
    symbol = site["currency_symbol"]
    c = canvas.Canvas(path, pagesize=A4)
    c.setTitle(f"{site['site_name']} · 电子发票 / 收据 · {invoice.invoice_no}")
    c.setAuthor(site["site_name"])
    width, height = A4
    y = height - 56

    c.setFillColorRGB(0.11, 0.11, 0.12)
    c.setFont(font, 20)
    c.drawString(48, y, "电子发票 / 收据")
    y -= 22
    c.setFont(font, 10)
    c.setFillColorRGB(0.43, 0.43, 0.45)
    brand_lines = _wrap_text(site["site_name"], font, 10, width - 48 - 250)
    c.drawString(48, y, brand_lines[0])
    for extra_line in brand_lines[1:]:
        y -= 13
        c.drawString(48, y, extra_line)
    c.drawRightString(width - 48, y, f"发票号码  {invoice.invoice_no}")

    y -= 28
    c.setStrokeColorRGB(0.85, 0.85, 0.87)
    c.line(48, y, width - 48, y)

    def row(label, value, yy):
        c.setFillColorRGB(0.43, 0.43, 0.45)
        c.setFont(font, 10)
        c.drawString(48, yy, label)
        c.setFillColorRGB(0.11, 0.11, 0.12)
        wrapped = _wrap_text(str(value or "—"), font, 10, width - 48 - 150)
        for idx, line in enumerate(wrapped):
            if yy < 80:
                c.showPage()
                yy = height - 56
                c.setFont(font, 10)
                c.setFillColorRGB(0.11, 0.11, 0.12)
            c.drawString(150, yy, line)
            yy -= 15 if idx < len(wrapped) - 1 else 18
        return yy

    y -= 28
    c.setFillColorRGB(0.11, 0.11, 0.12)
    c.setFont(font, 12)
    c.drawString(48, y, "销售方")
    y -= 20
    y = row("名称", site["invoice_seller_name"], y)
    y = row("税号", site["invoice_seller_tax_id"], y)
    y = row("地址电话", f"{site['invoice_seller_address']}  {site['invoice_seller_phone']}".strip(), y)

    y -= 10
    c.setFont(font, 12)
    c.drawString(48, y, "购买方")
    y -= 20
    y = row("抬头类型", invoice.type_label, y)
    y = row("抬头", invoice.title, y)
    y = row("税号", invoice.tax_id or "—", y)
    y = row("地址电话", f"{invoice.address or '—'}  {invoice.phone or ''}".strip(), y)
    if invoice.bank_name or invoice.bank_account:
        y = row("开户行账号", f"{invoice.bank_name}  {invoice.bank_account}".strip(), y)

    y -= 10
    c.setFont(font, 12)
    c.drawString(48, y, "订单信息")
    y -= 20
    y = row("订单号", order.order_no, y)
    y = row("开票金额", f"{symbol}{float(invoice.amount):,.2f}", y)
    issued = to_local_dt(invoice.reviewed_at) or datetime.now().astimezone()
    y = row("开具日期", issued.strftime("%Y-%m-%d"), y)

    y -= 12
    c.setStrokeColorRGB(0.85, 0.85, 0.87)
    c.line(48, y, width - 48, y)
    y -= 24
    c.setFont(font, 11)
    c.setFillColorRGB(0.11, 0.11, 0.12)
    c.drawString(48, y, "商品明细")
    y -= 20
    c.setFont(font, 10)
    for item in order.items:
        amount_text = f"{item.quantity} × {symbol}{float(item.unit_price):,.2f}    {symbol}{float(item.subtotal):,.2f}"
        name_max = max(140.0, width - 96 - pdfmetrics.stringWidth(amount_text, font, 10) - 16)
        name_lines = _wrap_text(item.product_name, font, 10, name_max)
        for idx, nline in enumerate(name_lines):
            if y < 80:
                c.showPage()
                y = height - 56
                c.setFont(font, 10)
                c.setFillColorRGB(0.11, 0.11, 0.12)
            c.drawString(48, y, nline)
            if idx == 0:
                c.drawRightString(width - 48, y, amount_text)
            y -= 16

    y -= 16
    if y < 90:
        c.showPage()
        y = height - 56
    c.setFont(font, 12)
    c.setFillColorRGB(0.11, 0.11, 0.12)
    c.drawRightString(width - 48, y, f"合计  {symbol}{float(invoice.amount):,.2f}")
    y -= 36
    c.setFillColorRGB(0.43, 0.43, 0.45)
    c.setFont(font, 9)
    note = "演示环境发票不具备税务效力。" if str(current_app.config.get("PAYMENT_MODE", "sandbox")).lower() != "live" else "本文件为商业账单，税务发票请联系商家。"
    footer = f"本文件由{site['site_name']}系统开具，用于企业内部采购对账。{note}"
    contacts = "  ".join(v.replace("\n", " ") for v in (site["support_email"], site["support_contact"]) if v)
    lines = _wrap_text(footer, font, 9, width - 96)
    if contacts:
        lines += _wrap_text("客服：" + contacts, font, 9, width - 96)
    for line in lines:
        if y < 48:
            c.showPage()
            y = height - 56
            c.setFillColorRGB(0.43, 0.43, 0.45)
            c.setFont(font, 9)
        c.drawString(48, y, line)
        y -= 13
    c.save()
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return filename
