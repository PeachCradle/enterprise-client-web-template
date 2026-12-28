"""演示数据：分类、商品图、客户、订单、支付与发票。"""
from __future__ import annotations

import os
import secrets
from datetime import timedelta
from decimal import Decimal

from flask import current_app
from PIL import Image, ImageDraw, ImageFont

from app.billing import (
    confirm_sandbox_payment,
    create_payment_for_order,
    issue_invoice,
    request_invoice,
    save_invoice_title,
)
from app.constants import (
    PAY_PAID,
    ROLE_ADMIN,
    ROLE_CUSTOMER,
    ROLE_SUPERADMIN,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_CONFIRMED,
    STATUS_PENDING,
    STATUS_SHIPPING,
)
from app.extensions import db
from app.models import Category, InvoiceTitle, Order, Product, User, utcnow
from app.services import add_to_cart, change_order_status, place_order

FONT_PATH = "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"

CATEGORIES = [
    ("办公设备", "office", "桌椅、打印与会议硬件", 1),
    ("文具耗材", "stationery", "纸张、笔与日常耗材", 2),
    ("数码配件", "digital", "键鼠、扩展坞与线材", 3),
    ("茶歇饮品", "pantry", "咖啡、茶与会议室饮品", 4),
    ("清洁护理", "clean", "办公环境清洁用品", 5),
    ("会议礼品", "gifts", "客户接待与活动礼盒", 6),
]

PRODUCTS = [
    ("office", "人体工学办公椅", "CX-CHAIR-01", "1299.00", 24, "把", "透气网布与腰托，适合长时间办公。", "#dbe7f3"),
    ("office", "电动升降办公桌", "CX-DESK-01", "2499.00", 12, "张", "双电机静音升降，支持记忆高度。", "#e7e1d8"),
    ("office", "激光多功能一体机", "CX-PRINT-01", "1899.00", 8, "台", "打印、复印、扫描一体，适合部门共享。", "#e4e8ee"),
    ("stationery", "A4 复印纸 5 包装", "CX-PAPER-05", "128.00", 80, "箱", "70g 高白复印纸，整箱采购更划算。", "#f3efe6"),
    ("stationery", "商务中性笔套装", "CX-PEN-12", "36.00", 120, "盒", "0.5mm 黑色签字笔，一盒 12 支。", "#ece7f4"),
    ("stationery", "会议记录本", "CX-NOTE-A5", "18.00", 6, "本", "A5 硬壳笔记本，低库存示例商品。", "#f6e8d8"),
    ("digital", "无线键鼠套装", "CX-KM-01", "199.00", 40, "套", "静音按键，适配 Windows 与 macOS。", "#e3eef0"),
    ("digital", "USB-C 扩展坞", "CX-HUB-07", "329.00", 22, "个", "HDMI、网口与读卡器，一线连笔记本。", "#e8e6f2"),
    ("digital", "显示器支架", "CX-ARM-02", "259.00", 18, "个", "气压悬停，释放桌面空间。", "#e9eee6"),
    ("pantry", "挂耳咖啡 20 袋", "CX-COF-20", "68.00", 50, "盒", "中深烘焙，适合茶水间日常补给。", "#efe4d8"),
    ("pantry", "明前龙井礼盒", "CX-TEA-01", "268.00", 16, "盒", "独立小罐，适合客户接待。", "#e4efe4"),
    ("pantry", "气泡水组合装", "CX-WATER-12", "42.00", 70, "箱", "无糖气泡水 12 罐。", "#e3eef6"),
    ("clean", "免洗洗手液 6 瓶", "CX-SOAP-06", "54.00", 35, "组", "办公区与前台常备。", "#e7f1ea"),
    ("clean", "抽纸整箱装", "CX-TISSUE-24", "76.00", 44, "箱", "三层加厚，会议室与工位通用。", "#f4f1ea"),
    ("gifts", "皮质会议礼盒", "CX-GIFT-01", "399.00", 10, "套", "笔记本、签字笔与名片夹组合。", "#efe6dc"),
    ("gifts", "定制保温杯", "CX-CUP-01", "89.00", 30, "个", "316 不锈钢，可印企业标识。", "#e6eef3"),
]


def _font(size: int):
    if os.path.exists(FONT_PATH):
        return ImageFont.truetype(FONT_PATH, size)
    return ImageFont.load_default()


def _draw_product_shape(draw: ImageDraw.ImageDraw, sku: str, accent: str) -> None:
    ink = "#1d1d1f"
    if "CHAIR" in sku:
        draw.rounded_rectangle((330, 250, 570, 430), radius=28, fill=ink)
        draw.rounded_rectangle((300, 430, 600, 500), radius=18, fill=ink)
        draw.rectangle((340, 500, 370, 640), fill=ink)
        draw.rectangle((530, 500, 560, 640), fill=ink)
    elif "DESK" in sku:
        draw.rounded_rectangle((220, 340, 680, 390), radius=12, fill=ink)
        draw.rectangle((260, 390, 290, 640), fill=ink)
        draw.rectangle((610, 390, 640, 640), fill=ink)
    elif "PRINT" in sku:
        draw.rounded_rectangle((250, 300, 650, 560), radius=28, fill=ink)
        draw.rectangle((310, 250, 590, 320), fill="#ffffff")
        draw.rounded_rectangle((330, 470, 570, 530), radius=10, fill=accent)
    elif "PAPER" in sku:
        for i, offset in enumerate((0, 18, 36)):
            draw.rounded_rectangle((280 + offset, 250 + offset, 620 + offset, 620 + offset), radius=12, outline=ink, width=8)
    elif "PEN" in sku:
        for i, x in enumerate((300, 390, 480, 570)):
            draw.rounded_rectangle((x, 240, x + 36, 640), radius=16, fill=ink if i % 2 == 0 else accent)
    elif "NOTE" in sku:
        draw.rounded_rectangle((280, 230, 620, 650), radius=18, fill=ink)
        draw.rectangle((320, 270, 580, 610), fill="#ffffff")
    elif "KM" in sku:
        draw.rounded_rectangle((220, 360, 560, 500), radius=18, fill=ink)
        draw.ellipse((590, 390, 700, 520), fill=ink)
    elif "HUB" in sku:
        draw.rounded_rectangle((250, 360, 650, 500), radius=24, fill=ink)
        for x in (300, 390, 480, 570):
            draw.rounded_rectangle((x, 400, x + 50, 460), radius=8, fill=accent)
    elif "ARM" in sku:
        draw.rectangle((430, 220, 470, 520), fill=ink)
        draw.rounded_rectangle((300, 200, 600, 250), radius=12, fill=ink)
        draw.ellipse((400, 520, 500, 620), fill=ink)
    elif "COF" in sku:
        draw.rounded_rectangle((300, 260, 600, 620), radius=30, fill=ink)
        draw.ellipse((360, 300, 540, 380), fill=accent)
    elif "TEA" in sku:
        draw.rounded_rectangle((270, 280, 630, 600), radius=24, fill=ink)
        draw.rectangle((270, 280, 630, 340), fill=accent)
    elif "WATER" in sku:
        for x in (280, 400, 520):
            draw.rounded_rectangle((x, 250, x + 90, 620), radius=30, fill=ink)
    elif "SOAP" in sku:
        draw.rounded_rectangle((360, 300, 540, 640), radius=40, fill=ink)
        draw.rectangle((420, 240, 480, 310), fill=ink)
    elif "TISSUE" in sku:
        draw.rounded_rectangle((250, 340, 650, 600), radius=24, fill=ink)
        draw.polygon([(360, 340), (450, 230), (540, 340)], fill="#ffffff")
    elif "GIFT" in sku:
        draw.rounded_rectangle((250, 320, 650, 620), radius=18, fill=ink)
        draw.rectangle((430, 320, 470, 620), fill=accent)
        draw.rectangle((250, 450, 650, 490), fill=accent)
    else:
        draw.rounded_rectangle((340, 250, 560, 620), radius=50, fill=ink)
        draw.rectangle((390, 210, 510, 260), fill=ink)


def render_product_image(filename: str, title: str, color: str, sku: str = "") -> None:
    folder = os.path.join(current_app.static_folder, "img")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, filename)
    if os.path.isfile(path):
        # 保留随项目发布或由使用者替换的商品图片
        return
    img = Image.new("RGB", (900, 900), color)
    draw = ImageDraw.Draw(img)
    _draw_product_shape(draw, sku or filename.upper(), color)
    img.save(path, "PNG")


DEMO_ACCOUNTS = [
    ("admin@chengxu.com", "超级管理员"),
    ("ops@chengxu.com", "运营管理员"),
    ("li@chengxu.com", "客户"),
    ("wang@chengxu.com", "客户"),
]


def generate_demo_password() -> str:
    """随机演示密码：字母数字加符号，满足长度要求。"""
    return secrets.token_urlsafe(9) + "-7a"


def demo_credentials_path() -> str:
    return os.path.join(current_app.instance_path, "demo-credentials.txt")


def write_demo_credentials(credentials: list[tuple[str, str, str]]) -> str:
    path = demo_credentials_path()
    lines = [
        "采购程序控制板 · 演示账号密码（首次初始化时随机生成，仅保存在本文件）",
        "请妥善保管，不要分享。管理员首次登录后需要修改密码并绑定二次验证。",
        "",
    ]
    for role, email, password in credentials:
        lines.append(f"{role}\t{email}\t{password}")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(path, 0o600)
    return path


def should_print_demo_passwords() -> bool:
    """只在本地开发且输出到交互式终端时打印演示密码；生产环境或日志重定向时不打印。"""
    import sys

    from app.secrets_store import is_production

    if is_production(current_app.config):
        return False
    try:
        return bool(sys.stdout.isatty())
    except Exception:
        return False


def announce_demo_credentials(credentials: list[tuple[str, str, str]], path: str) -> None:
    if not should_print_demo_passwords():
        print(f"演示账号密码已随机生成，保存在 {path}（仅本机当前用户可读）。")
        return
    print("演示账号密码已随机生成（仅显示这一次）：")
    for role, email, password in credentials:
        print(f"  {role}  {email}  {password}")
    print(f"以上密码也保存在 {path}（仅本机当前用户可读）。")


def _user(email, password, name, role, **kwargs) -> User:
    user = User(email=email, name=name, role=role, **kwargs)
    user.set_password(password)
    db.session.add(user)
    db.session.flush()
    return user


def _buy(user, items, notes, pay_method, paid, status, days_ago, admin):
    for product, qty in items:
        add_to_cart(user, product.id, qty)
    order = place_order(user, user.name, user.phone, user.address, notes)
    from app.site_settings import enabled_payment_methods

    enabled = enabled_payment_methods()
    if enabled and pay_method not in enabled:
        pay_method = enabled[0]
    elif not enabled:
        paid = False
        if status != STATUS_CANCELLED:
            status = STATUS_PENDING
    if days_ago:
        order.created_at = utcnow() - timedelta(days=days_ago)
    if paid:
        payment = create_payment_for_order(order, pay_method)
        extra = None
        if pay_method == "visa":
            extra = {"card_number": "4242424242424242", "exp": "12/30", "cvc": "123", "holder": user.name}
        confirm_sandbox_payment(payment, succeed=True, extra=extra)
    if status and status != STATUS_PENDING:
        if status == STATUS_CANCELLED:
            change_order_status(order, STATUS_CANCELLED, admin, "演示取消")
        else:
            if order.payment_status == PAY_PAID:
                change_order_status(order, STATUS_CONFIRMED, admin)
            if status in {STATUS_SHIPPING, STATUS_COMPLETED}:
                change_order_status(order, STATUS_SHIPPING, admin)
            if status == STATUS_COMPLETED:
                change_order_status(order, STATUS_COMPLETED, admin)
    db.session.commit()
    return order


def _seed_orders(customer, customer2, products, admin) -> None:
    _buy(customer, [(products[3], 2), (products[4], 3)], "工作日送达", "usdt", True, STATUS_COMPLETED, 5, admin)
    _buy(customer, [(products[6], 1)], "放前台", "visa", True, STATUS_SHIPPING, 2, admin)
    _buy(customer2, [(products[9], 4), (products[11], 2)], "", "btc", True, STATUS_CONFIRMED, 1, admin)
    _buy(customer, [(products[5], 1)], "请尽快确认", "usdt", False, None, 0, admin)
    pending_paid = _buy(customer2, [(products[14], 1)], "礼盒请附卡片", "visa", True, STATUS_PENDING, 0, admin)

    title = InvoiceTitle.query.filter_by(user_id=customer.id).order_by(InvoiceTitle.id.desc()).first()
    if title is None:
        raise RuntimeError("演示发票抬头写入失败")
    completed = Order.query.filter_by(user_id=customer.id, status=STATUS_COMPLETED).first()
    invoice = request_invoice(customer, completed, title)
    issue_invoice(invoice, admin)
    request_invoice(
        customer2,
        pending_paid,
        save_invoice_title(
            customer2,
            {
                "title_type": "company",
                "title": "远山设计事务所",
                "tax_id": "91110000MA01234567",
                "is_default": True,
            },
        ),
    )


def seed_if_empty(force: bool = False) -> bool:
    if User.query.first() and not force:
        return False
    if force:
        db.drop_all()
        db.create_all()
        from app.site_settings import init_site_settings

        init_site_settings()

    cats = {}
    for name, slug, desc, order in CATEGORIES:
        cat = Category(name=name, slug=slug, description=desc, sort_order=order, is_active=True)
        db.session.add(cat)
        db.session.flush()
        cats[slug] = cat

    products = []
    for slug, name, sku, price, stock, unit, desc, color in PRODUCTS:
        filename = f"{sku.lower()}.png"
        render_product_image(filename, name, color, sku)
        product = Product(
            category_id=cats[slug].id,
            name=name,
            slug=sku.lower(),
            sku=sku,
            description=desc,
            price=Decimal(price),
            stock=stock,
            unit=unit,
            image_filename=filename,
            is_on_shelf=True,
            low_stock_threshold=8,
        )
        db.session.add(product)
        products.append(product)
    db.session.flush()

    passwords = {email: generate_demo_password() for email, _role in DEMO_ACCOUNTS}
    admin = _user("admin@chengxu.com", passwords["admin@chengxu.com"], "系统管理员", ROLE_SUPERADMIN, phone="13800000000")
    admin.must_change_password = True
    ops = _user("ops@chengxu.com", passwords["ops@chengxu.com"], "运营值班", ROLE_ADMIN, phone="13800000001")
    ops.must_change_password = True
    customer = _user(
        "li@chengxu.com",
        passwords["li@chengxu.com"],
        "李明",
        ROLE_CUSTOMER,
        phone="13912345678",
        company="澄明科技有限公司",
        address="上海市徐汇区漕溪北路 88 号",
    )
    customer2 = _user(
        "wang@chengxu.com",
        passwords["wang@chengxu.com"],
        "王芳",
        ROLE_CUSTOMER,
        phone="13700001111",
        company="远山设计事务所",
        address="北京市朝阳区建国路 19 号",
    )
    db.session.commit()

    save_invoice_title(
        customer,
        {
            "title_type": "company",
            "title": "澄明科技有限公司",
            "tax_id": "91310000MA1K0000X1",
            "address": "上海市徐汇区漕溪北路 88 号",
            "phone": "021-60000000",
            "is_default": True,
        },
    )

    with current_app.test_request_context("/"):
        _seed_orders(customer, customer2, products, admin)
    credentials = [(role, email, passwords[email]) for email, role in DEMO_ACCOUNTS]
    path = write_demo_credentials(credentials)
    announce_demo_credentials(credentials, path)
    return True
