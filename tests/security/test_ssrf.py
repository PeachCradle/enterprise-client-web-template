"""Webhook SSRF 防护矩阵。主机名解析一律 mock，避免外网 DNS。"""
from __future__ import annotations

import socket

import pytest

from app.webhooks_out import WebhookError, validate_webhook_url

BLOCKED_URLS = []

for host in [
    "127.0.0.1",
    "127.0.0.2",
    "127.1.2.3",
    "127.255.255.255",
    "10.0.0.1",
    "10.1.2.3",
    "10.255.255.255",
    "172.16.0.1",
    "172.16.9.9",
    "172.31.255.255",
    "192.168.0.1",
    "192.168.1.1",
    "192.168.255.255",
    "169.254.169.254",
    "169.254.0.1",
    "169.254.1.1",
    "0.0.0.0",
    "0.1.2.3",
    "[::1]",
    "[::ffff:127.0.0.1]",
    "[::ffff:10.0.0.1]",
    "[::ffff:192.168.1.1]",
    "[fe80::1]",
    "[fc00::1]",
    "[fd12:3456:789a::1]",
    "localhost",
    "LOCALHOST",
    "localhost.",
    "localhost.localdomain",
    "metadata",
    "metadata.google.internal",
    "foo.internal",
    "2130706433",
    "0x7f000001",
    "127.1",
    "0",
    "0177.0.0.1",
]:
    BLOCKED_URLS.append(f"http://{host}/hook")
    BLOCKED_URLS.append(f"https://{host}/hook")
    BLOCKED_URLS.append(f"http://{host}:80/hook")
    BLOCKED_URLS.append(f"http://{host}:8080/admin")

for scheme in ["file", "gopher", "ftp", "javascript", "data", "dict", "jar", "ssh", "ldap", "ws"]:
    BLOCKED_URLS.append(f"{scheme}://127.0.0.1/x")
    BLOCKED_URLS.append(f"{scheme}://example.com/x")

BLOCKED_URLS.extend(
    [
        "http://user:pass@127.0.0.1/hook",
        "https://example.com@127.0.0.1/hook",
        "http://example.com@10.0.0.1/",
        "http://127.0.0.1%00.example.com/",
        "http://[::1",
        "http://",
        "https://",
        "http:///nohost",
        " http://127.0.0.1/hook",
        "http://127.0.0.1/hook\n",
        "http:\\\\127.0.0.1\\hook",
        "http://例子.测试/",
        "",
        "not-a-url",
        "//127.0.0.1/hook",
        "http://[0:0:0:0:0:0:0:1]/",
        "http://[::ffff:169.254.169.254]/",
        "https://metadata.google.internal/computeMetadata/v1/",
    ]
)


@pytest.fixture(autouse=True)
def _no_external_dns(monkeypatch):
    real = socket.getaddrinfo

    def guarded(host, port, *args, **kwargs):
        text = str(host).lower().rstrip(".")
        # 仅允许本机字面量解析，其它主机名一律视为不可解析，杜绝外网 DNS
        if text in {"localhost", "localhost.localdomain"} or text.replace(".", "").isdigit() or ":" in text or text.startswith("0x"):
            return real(host, port, *args, **kwargs)
        raise socket.gaierror("blocked-dns")

    monkeypatch.setattr(socket, "getaddrinfo", guarded)


@pytest.mark.parametrize("url", BLOCKED_URLS)
def test_webhook_ssrf_blocks_dangerous_urls(url):
    with pytest.raises(WebhookError):
        validate_webhook_url(url)


@pytest.mark.parametrize(
    "resolved",
    ["127.0.0.1", "10.0.0.8", "192.168.0.9", "172.16.1.1", "169.254.169.254", "::1", "fe80::1"],
)
def test_webhook_ssrf_blocks_dns_rebinding_to_private(monkeypatch, resolved):
    def fake(host, port, *args, **kwargs):
        family = socket.AF_INET6 if ":" in resolved else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (resolved, port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    with pytest.raises(WebhookError):
        validate_webhook_url("https://public.example/hook")
