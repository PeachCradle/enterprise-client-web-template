"""商品、分类、优惠券的软删除与恢复。"""
from __future__ import annotations

from app.extensions import db
from app.models import Category, Product, utcnow
from app.models_v7 import Coupon


def soft_delete_product(product: Product) -> None:
    product.deleted_at = utcnow()
    product.is_on_shelf = False
    db.session.commit()


def restore_product(product: Product) -> None:
    product.deleted_at = None
    db.session.commit()


def purge_product(product: Product) -> None:
    db.session.delete(product)
    db.session.commit()


def soft_delete_category(category: Category) -> None:
    category.deleted_at = utcnow()
    category.is_active = False
    db.session.commit()


def restore_category(category: Category) -> None:
    category.deleted_at = None
    category.is_active = True
    db.session.commit()


def purge_category(category: Category) -> None:
    db.session.delete(category)
    db.session.commit()


def soft_delete_coupon(coupon: Coupon) -> None:
    coupon.deleted_at = utcnow()
    coupon.is_active = False
    db.session.commit()


def restore_coupon(coupon: Coupon) -> None:
    coupon.deleted_at = None
    coupon.is_active = True
    db.session.commit()


def purge_coupon(coupon: Coupon) -> None:
    db.session.delete(coupon)
    db.session.commit()


def recycle_items() -> dict:
    products = Product.query.filter(Product.deleted_at.isnot(None)).all()
    categories = Category.query.filter(Category.deleted_at.isnot(None)).all()
    coupons = Coupon.query.filter(Coupon.deleted_at.isnot(None)).all()
    return {"products": products, "categories": categories, "coupons": coupons}
