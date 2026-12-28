"""出站 Webhook：HMAC 签名、重试、死信与 SSRF 防护。"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import socket
from datetime import timedelta
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.extensions import db
from app.features import is_enabled
from app.models import utcnow
from app.models_v7 import OutboundWebhook, WebhookDelivery
from app.secretbox import open_secret, seal_secret

BLOCKED_NETWORKS = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
]
METADATA_HOSTS = {"metadata.google.internal", "metadata", "169.254.169.254"}
MAX_ATTEMPTS = 5


class WebhookError(ValueError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise WebhookError("Webhook 不允许跟随重定向。")


def _normalize_ip(ip: str):
    text = (ip or "").split("%", 1)[0]
    addr = ipaddress.ip_address(text)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def _is_blocked_ip(ip: str) -> bool:
    try:
        addr = _normalize_ip(ip)
    except ValueError:
        return True
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return True
    return any(addr in network for network in BLOCKED_NETWORKS)


def _coerce_literal_ip(host: str):
    """把十进制、十六进制、短写等混淆 IP 还原成地址，避免只依赖系统解析。"""
    candidate = (host or "").strip().rstrip(".").lower()
    if not candidate:
        return None
    try:
        return _normalize_ip(candidate)
    except ValueError:
        pass
    if candidate.isdigit():
        value = int(candidate)
        if 0 <= value <= 0xFFFFFFFF:
            return ipaddress.IPv4Address(value)
    if candidate.startswith("0x"):
        try:
            value = int(candidate, 16)
        except ValueError:
            return None
        if 0 <= value <= 0xFFFFFFFF:
            return ipaddress.IPv4Address(value)
    try:
        packed = socket.inet_aton(candidate)
        return ipaddress.IPv4Address(packed)
    except OSError:
        return None


def validate_webhook_url(url: str) -> str:
    text = (url or "").strip()
    if not text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise WebhookError("Webhook 地址包含非法字符。")
    if "\\" in text or text.count("@") > 1:
        raise WebhookError("Webhook 地址格式无效。")
    try:
        parsed = urlparse(text)
    except ValueError as exc:
        raise WebhookError("Webhook 地址格式无效。") from exc
    if parsed.scheme not in {"http", "https"}:
        raise WebhookError("Webhook 地址只允许 http 或 https。")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in METADATA_HOSTS or host.endswith(".internal") or host.endswith(".localhost"):
        raise WebhookError("Webhook 地址指向了不被允许的主机。")
    if host in {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}:
        raise WebhookError("Webhook 地址指向了不被允许的主机。")
    if parsed.username or parsed.password:
        raise WebhookError("Webhook 地址不能包含账号信息。")
    literal = _coerce_literal_ip(host)
    if literal is not None and _is_blocked_ip(str(literal)):
        raise WebhookError("Webhook 地址解析到了内网、回环或链路本地地址。")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise WebhookError("无法解析 Webhook 主机名。") from exc
    if not infos:
        raise WebhookError("无法解析 Webhook 主机名。")
    for info in infos:
        ip = info[4][0]
        if _is_blocked_ip(ip):
            raise WebhookError("Webhook 地址解析到了内网、回环或链路本地地址。")
    return text


def sign_payload(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def enqueue_event(event: str, payload: dict) -> None:
    if not is_enabled("webhooks"):
        return
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    for hook in OutboundWebhook.query.filter_by(is_active=True).all():
        events = {item.strip() for item in (hook.events or "").split(",") if item.strip()}
        if events and event not in events and "*" not in events:
            continue
        db.session.add(
            WebhookDelivery(webhook_id=hook.id, event=event, payload=body, status="pending", next_retry_at=utcnow())
        )
    db.session.commit()
    deliver_pending(limit=10)


def deliver_pending(limit: int = 20) -> int:
    now = utcnow()
    rows = (
        WebhookDelivery.query.filter(WebhookDelivery.status.in_(["pending", "retry"]))
        .filter((WebhookDelivery.next_retry_at.is_(None)) | (WebhookDelivery.next_retry_at <= now))
        .order_by(WebhookDelivery.id.asc())
        .limit(limit)
        .all()
    )
    done = 0
    for row in rows:
        _deliver_one(row)
        done += 1
    return done


def _deliver_one(row: WebhookDelivery) -> None:
    hook = row.webhook
    row.attempts = int(row.attempts or 0) + 1
    if hook is None or not hook.is_active:
        row.status = "dead"
        row.last_error = "endpoint disabled"
        db.session.commit()
        return
    try:
        url = validate_webhook_url(hook.url)
        secret = open_secret(hook.secret) or "unsigned"
        body = (row.payload or "").encode("utf-8")
        signature = sign_payload(secret, body)
        req = Request(  # noqa: S310  # nosec B310
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Webhook-Signature": signature,
                "X-Webhook-Event": row.event,
                "User-Agent": "procurement-control-webhook/1.0",
            },
        )
        opener = build_opener(_NoRedirect)
        with opener.open(req, timeout=5) as resp:  # nosec B310
            if 200 <= int(resp.status) < 300:
                row.status = "delivered"
                row.delivered_at = utcnow()
                row.last_error = ""
            else:
                raise WebhookError(f"HTTP {resp.status}")
    except Exception as exc:
        row.last_error = str(exc)[:500]
        if row.attempts >= MAX_ATTEMPTS:
            row.status = "dead"
        else:
            row.status = "retry"
            row.next_retry_at = utcnow() + timedelta(minutes=min(30, 2 ** row.attempts))
    db.session.commit()


def replay_delivery(delivery_id: int) -> WebhookDelivery:
    row = db.session.get(WebhookDelivery, delivery_id)
    if row is None:
        raise WebhookError("投递记录不存在。")
    row.status = "pending"
    row.next_retry_at = utcnow()
    db.session.commit()
    _deliver_one(row)
    return row


def store_webhook_secret(plain: str) -> str:
    return seal_secret(plain)
