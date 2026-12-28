"""启动时补齐 V7 表与旧库缺失列，兼容已有 SQLite 数据库。"""
from __future__ import annotations

from sqlalchemy import inspect, text

from app.extensions import db


V7_COLUMNS = {
    "users": {
        "department": "VARCHAR(80) DEFAULT ''",
        "tier_id": "INTEGER",
    },
    "categories": {
        "deleted_at": "DATETIME",
    },
    "products": {
        "deleted_at": "DATETIME",
    },
    "orders": {
        "coupon_code": "VARCHAR(40) DEFAULT ''",
        "discount_amount": "NUMERIC(12, 2) DEFAULT 0",
        "tier_discount": "NUMERIC(12, 2) DEFAULT 0",
    },
    "order_items": {
        "sku_id": "INTEGER",
        "variant_label": "VARCHAR(120) DEFAULT ''",
    },
    "cart_items": {
        "sku_id": "INTEGER DEFAULT 0",
    },
    "audit_logs": {
        "prev_hash": "VARCHAR(64) DEFAULT ''",
        "entry_hash": "VARCHAR(64) DEFAULT ''",
    },
}


def _existing_columns(table: str) -> set[str]:
    inspector = inspect(db.engine)
    if table not in inspector.get_table_names():
        return set()
    return {col["name"] for col in inspector.get_columns(table)}


def ensure_v7_schema() -> None:
    """创建新表并给旧表补列。SQLite / PostgreSQL / MySQL 均可重复执行。"""
    from app import models_v7  # noqa: F401

    db.create_all()
    dialect = db.engine.dialect.name
    with db.engine.begin() as conn:
        for table, columns in V7_COLUMNS.items():
            existing = _existing_columns(table)
            if not existing:
                continue
            for name, ddl in columns.items():
                if name in existing:
                    continue
                if dialect == "sqlite":
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
                else:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
    _backfill_audit_chain()


def _backfill_audit_chain() -> None:
    from app.audit_chain import seal_unhashed_entries

    try:
        seal_unhashed_entries()
    except Exception:
        db.session.rollback()
