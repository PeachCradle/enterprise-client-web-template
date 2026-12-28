"""OpenAPI 3.1 描述。"""
from __future__ import annotations


def openapi_spec(server_url: str = "") -> dict:
    paths = {}
    resources = [
        ("/api/v1/health", "get", "健康检查", None),
        ("/api/v1/products", "get", "商品列表", "products:read"),
        ("/api/v1/products/{id}", "get", "商品详情", "products:read"),
        ("/api/v1/categories", "get", "分类列表", "products:read"),
        ("/api/v1/orders", "get", "订单列表", "orders:read"),
        ("/api/v1/orders", "post", "创建订单", "orders:write"),
        ("/api/v1/orders/{id}", "get", "订单详情", "orders:read"),
        ("/api/v1/customers", "get", "客户列表", "customers:read"),
        ("/api/v1/inventory", "get", "库存列表", "inventory:read"),
        ("/api/v1/coupons", "get", "优惠券列表", "coupons:read"),
        ("/api/v1/tickets", "get", "工单列表", "tickets:read"),
        ("/api/v1/config", "get", "公开配置", "config:read"),
    ]
    for path, method, summary, scope in resources:
        item = paths.setdefault(path, {})
        op = {
            "summary": summary,
            "responses": {"200": {"description": "OK"}},
            "parameters": [
                {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                {"name": "offset", "in": "query", "schema": {"type": "integer"}},
                {"name": "cursor", "in": "query", "schema": {"type": "integer"}},
                {"name": "fields", "in": "query", "schema": {"type": "string"}},
                {"name": "sort", "in": "query", "schema": {"type": "string"}},
            ],
        }
        if scope:
            op["security"] = [{"ApiKeyAuth": [scope]}]
        if method == "post":
            op["parameters"].append({"name": "Idempotency-Key", "in": "header", "schema": {"type": "string"}})
        item[method] = op
    return {
        "openapi": "3.1.0",
        "info": {"title": "采购程序控制板 API", "version": "1.0.0"},
        "servers": [{"url": server_url or "/"}],
        "paths": paths,
        "components": {
            "securitySchemes": {
                "ApiKeyAuth": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
                "BearerAuth": {"type": "http", "scheme": "bearer"},
            }
        },
    }
