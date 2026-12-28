"""自定义字段：定义、校验、读写。"""
from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal, InvalidOperation

from app.extensions import db
from app.models_v7 import CustomFieldDef, CustomFieldValue

ALLOWED_ENTITIES = {"product", "order", "customer"}
ALLOWED_TYPES = {"text", "number", "select", "boolean", "date"}


class FieldError(ValueError):
    pass


def list_defs(entity: str, active_only: bool = True) -> list[CustomFieldDef]:
    query = CustomFieldDef.query.filter_by(entity=entity)
    if active_only:
        query = query.filter_by(is_active=True)
    return query.order_by(CustomFieldDef.sort_order, CustomFieldDef.id).all()


def parse_options(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            data = json.loads(text)
            return [str(item).strip() for item in data if str(item).strip()]
        except json.JSONDecodeError:
            pass
    return [part.strip() for part in text.split(",") if part.strip()]


def validate_value(field: CustomFieldDef, raw) -> str:
    value = "" if raw is None else str(raw).strip()
    if field.required and not value:
        raise FieldError(f"请填写{field.name}。")
    if not value:
        return ""
    if field.field_type == "number":
        try:
            number = Decimal(value)
        except (InvalidOperation, ValueError) as exc:
            raise FieldError(f"{field.name}必须是数字。") from exc
        if not number.is_finite():
            raise FieldError(f"{field.name}必须是数字。")
    elif field.field_type == "boolean":
        if value.lower() not in {"1", "0", "true", "false", "yes", "no", "on", "off"}:
            raise FieldError(f"{field.name}必须是是/否。")
        value = "true" if value.lower() in {"1", "true", "yes", "on"} else "false"
    elif field.field_type == "date":
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError as exc:
            raise FieldError(f"{field.name}日期格式应为 YYYY-MM-DD。") from exc
    elif field.field_type == "select":
        options = parse_options(field.options)
        if options and value not in options:
            raise FieldError(f"{field.name}的选项无效。")
    elif len(value) > 500:
        raise FieldError(f"{field.name}不能超过 500 个字符。")
    return value


def save_values(entity: str, entity_id: int, data: dict) -> None:
    for field in list_defs(entity):
        raw = data.get(field.slug, data.get(f"cf_{field.slug}"))
        if raw is None and not field.required:
            continue
        value = validate_value(field, raw)
        row = CustomFieldValue.query.filter_by(field_id=field.id, entity_id=entity_id).first()
        if row is None:
            db.session.add(
                CustomFieldValue(field_id=field.id, entity=entity, entity_id=entity_id, value=value)
            )
        else:
            row.value = value


def values_for(entity: str, entity_id: int) -> list[dict]:
    defs = {item.id: item for item in list_defs(entity, active_only=False)}
    rows = CustomFieldValue.query.filter_by(entity=entity, entity_id=entity_id).all()
    result = []
    for row in rows:
        field = defs.get(row.field_id)
        if not field:
            continue
        result.append({"name": field.name, "slug": field.slug, "type": field.field_type, "value": row.value})
    return result
