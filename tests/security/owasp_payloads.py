"""OWASP / CWE 第二轮防御测试载荷。"""

OPEN_REDIRECTS = [
    "https://evil.example",
    "http://evil.example",
    "//evil.example",
    "/\\evil.example",
    "/\\/evil.example",
    "\\/\\/evil.example",
    "///evil.example",
    "https:evil.example",
    "javascript:alert(1)",
    "/%2f%2fevil.example",
    "/%2F%2Fevil.example",
    "/%5cevil.example",
    "/%5Cevil.example",
    "/%252f%252fevil.example",
    "/ /evil",
    "/\tevil",
    "/\nevil",
    "/\revil",
    " /cart",
    "\t/cart",
    "/cart\n",
    "/%0d%0aLocation:https://evil.example",
    "/login?next=https://evil.example",
    "http://127.0.0.1/",
    "\\\\evil.example",
    "/\\evil",
    "/%2f%5cevil",
    "data:text/html,evil",
]

SAFE_NEXT = ["/", "/cart", "/orders", "/profile", "/p/1", "/legal/terms", "/admin/login"]

HOST_HEADERS = [
    "evil.example",
    "evil.example:443",
    "127.0.0.1",
    "localhost",
    "localhost:5000",
    "example.com",
    "chengxu.local",
    "[::1]",
    "evil.example%00.good",
    "evil.example:80",
    "xn--fsq.com",
    "good.example.evil.example",
]

METHOD_OVERRIDES = ["PUT", "DELETE", "PATCH", "TRACE", "OPTIONS", "HEAD"]

CONTENT_TYPES = [
    "application/json",
    "text/plain",
    "application/xml",
    "multipart/form-data",
    "application/x-www-form-urlencoded",
    "text/html",
    "",
]

MASS_FIELDS = [
    "role",
    "is_admin",
    "is_active",
    "status",
    "price",
    "total",
    "total_amount",
    "discount",
    "discount_amount",
    "tier",
    "tier_id",
    "approved_by",
    "balance",
    "payment_status",
    "session_version",
    "totp_enabled",
    "must_change_password",
]

PRIV_VALUES = ["superadmin", "admin", "1", "true", "0.01", "-1", "999999", "approved"]

STORED_XSS = [
    "<script>alert(1)</script>",
    "\" onmouseover=\"alert(1)",
    "' onfocus='alert(1)",
    "<img src=x onerror=alert(1)>",
    "</textarea><script>alert(1)</script>",
    "<svg><animate onbegin=alert(1)>",
    "{{7*7}}",
    "${7*7}",
    "<iframe srcdoc='<script>alert(1)</script>'>",
    "javascript:alert(1)",
]

SQLI_BLIND = [
    "' AND 1=1--",
    "' AND 1=2--",
    "' OR SLEEP(0)--",
    "1 AND (SELECT 1)=1",
    "' OR 'a'='a",
    "admin'/*",
    "1' ORDER BY 1--",
    "1' ORDER BY 99--",
    "' UNION SELECT NULL--",
    "'; SELECT pg_sleep(0)--",
]

PATH_ENCODED = [
    "%2e%2e%2fetc/passwd",
    "%252e%252e%252fetc/passwd",
    "..%2f..%2fetc/passwd",
    "..%5c..%5cwindows",
    "%2e%2e/%2e%2e/secret",
    "....%2f....%2f",
    "..\\..\\boot.ini",
    "%00.pdf",
    "invoice.pdf%00.png",
    "..%c0%af..%c0%af",
]

REDOS = [
    "a" * 200,
    "(" * 80,
    "a" * 50 + "!",
    "(a+)+$" + "a" * 40,
    "0" * 120,
    " " * 150,
    "\t" * 80,
    "A" * 180,
]

THEME_BAD = [
    "</style><script>alert(1)</script>",
    "url(javascript:alert(1))",
    "expression(alert(1))",
    "@import 'https://evil.example/x.css'",
    "javascript:alert(1)",
    "data:text/html,evil",
    "#0071e3;}</style><script>",
    "red",
    "#fff",
    "#0071e3\nbody{background:red}",
    "22;}</style>",
    "/static/../secret",
    "https://evil.example/\" onerror=\"alert(1)",
    "http://evil.example/logo.png",
    "data:image/svg+xml,<svg>",
]

UPLOAD_NAMES = [
    "shell.php",
    "shell.png.php",
    "shell.html",
    "shell.svg",
    "shell.jpg.exe",
    "../shell.png",
    "..\\shell.png",
    "shell.png\x00.php",
    "a" * 300 + ".png",
    "shell.PNG",
    "shell.webp",
    "shell.gif",
    "shell.jpeg",
    "shell.bmp",
    "shell.pdf",
]

CSV_VARIANTS = [
    "=1+1",
    "+1+1",
    "-1+1",
    "@SUM(1)",
    "\t=1+1",
    "\r=1+1",
    " =1+1",
    "  +cmd",
    "\n=1+1",
    "=HYPERLINK(\"http://evil\")",
    "+A1",
    "-A1",
    "@A1",
    "＝1+1",
]

CIPHERTEXTS = [
    "",
    "enc:",
    "enc:not-valid",
    "enc:AAAA",
    "plain-secret",
    "enc2:abcd",
    "ENC:abcd",
    "enc:" + "A" * 20,
    "enc:" + "B" * 200,
    "\x00enc:abcd",
]

UNICODE_FUZZ = [
    "admin\u200b",
    "admіn",
    "ＡＤＭＩＮ",
    "user\u0000name",
    "name\u202e",
    "zero\u200cwidth",
    "nbsp\u00a0",
    "line\u2028",
    "para\u2029",
    "emoji😀",
    "\ufeffbom",
    "tab\tname",
]
