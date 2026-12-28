<cursor_untrusted_data_1337 source="CallDynamicTool">

# 采购程序控制板 · 企业采购与后台管理开源平台（V7）

**V7** 是基于 **Python / Flask** 构建的新一代可扩展企业采购、下单与后台管理开源模板。系统延续克制精致的 **Apple 风格界面与浅色/深色双主题**，并在 V6 基础上全面升级为 **高自由度可二次开发平台**：内置插件系统、事件钩子、UI 插槽、模块热开关、版本化 `/api/v1` 开放接口、出站 Webhook、企业级零信任安全扩展以及大量高频采购实用功能。

默认品牌名称为 **「采购程序控制板」**，部署者可在后台「站点设置」、通过「配置中心」导入 JSON 配置，或通过 `SITE_NAME` 环境变量自由修改为任意品牌名。系统默认**不发送邮件或短信**，订单、支付与售后提醒均在站内展示。

> **演示模式声明：** 本项目默认启用演示支付（`DEMO_MODE=true`）。演示支付不会产生真实扣款，演示收款地址不能用于真实转账，演示发票不具备税务效力。正式运营前请先完成真实支付接入，并遵守所在地区的法律法规。

---

## 仓库分支说明

| 分支 | 说明 |
| --- | --- |
| **`Main-V7`** | **当前最新 V7 版本**（高自由开发底座、开放 API/Webhook、企业级安全扩展与 4,375 项自动化测试加固） |
| **`V6`** | **上一代 V6 归档版本**（保留原 V6 完整代码与历史记录，方便对比或回溯） |

---

## V7 相比 V6 增加了什么？

V6 完成了 Apple 风格 UI、基础下单支付闭环与站点设置；**V7 在 100% 向后兼容 V6 数据与路由的前提下**，从“基础下单模板”跃升为“高安全、高自由度、可扩展的企业采购平台”：

| 对比维度 | V6（上一版本） | V7（当前版本新增与升级） |
| --- | --- | --- |
| **品牌与配置自由度** | 固定默认品牌名，仅基础站点设置 | 默认更名为 **采购程序控制板**，支持后台站点设置、配置中心与 `SITE_NAME` 自由改名；新增 **配置中心**、**可视化主题 Token（主色/圆角/Logo/副标题）** 与 **JSON 配置导入/导出** |
| **高自由开发与插件内核** | 单体蓝图结构，二开需直接改核心代码 | 新增 **`plugins/` 自动发现插件引擎**（内置参考插件、后台启停）、**Hook 事件总线**（`before_order_create`、`after_payment_confirmed` 等）、**前端命名 UI 插槽**、**Feature Flags 模块热开关**、**自定义字段引擎**（商品/订单/客户动态字段）以及 **`flask v7` 开发者 CLI 脚手架** |
| **开放接口与系统集成** | 无对外开放 API 与 Webhook | 新增 **版本化 `/api/v1` REST API**（Cursor/Offset 分页、`fields=` 稀疏字段、过滤排序）、**细粒度 Scope API Key 管理**（明文仅展示一次、哈希存储）、**`Idempotency-Key` 幂等防重放**、**可选 HMAC-SHA256 请求签名**、**带 SSRF 防护的 Outgoing Webhooks**（签名投递/重试/死信重放），以及 **OpenAPI 3.1 规范 + 站内交互式 API 文档调试台** |
| **企业级安全扩展** | 基础登录、CSRF、Argon2id、管理员 2FA、普通审计日志 | 新增 **RBAC + ABAC 条件权限引擎**（自定义角色 + 金额/IP/部门策略）、**防篡改 SHA-256 Hash 链审计日志**（一键校验完整性 + 防 CRLF 日志伪造）、**双人复核（Four-Eyes Approval）审批队列**（敏感操作禁止自批）、**设备与活跃会话管理**（一键注销其他设备/强制下线）、**IP 黑白名单与并发会话风控**、**列级敏感凭证加密工具** |
| **安全测试与漏洞加固** | 183 项功能与基础安全测试 | 扩充至 **4,375 项全量自动化测试**（含 **4,169 项** OWASP Web/API Top 10 & CWE 防御性安全边界测试，**连续 2 轮零抖动全绿**），`bandit` **0 问题**，并在实战压测中直接发现并加固 **15 处真实安全/边界隐患**（详见下方安全加固列表） |
| **用户端采购便捷性** | 基础商品浏览、购物车、下单、查单 | 新增 **全局 `Cmd/Ctrl+K` 命令面板**、**多规格 SKU 与阶梯批发价**、**优惠券/折扣码引擎**、**多收货地址簿与常用发票抬头**、**收藏夹与常购清单**、**历史订单一键复购**、**CSV 批量下单与公式注入校验**、**站内售后与客服工单** |
| **企业后台与运营管理** | 基础商品、订单、发票与设置页 | 新增 **实时经营数据看板**（营收/订单趋势/热销/复购）、**低库存阈值预警**、**客户分级与专属折扣价**、**软删除与回收站一键恢复**、**带操作人元信息的安全 CSV 导出** |

### V7 安全专项加固亮点（两轮 4,375 项极端安全测试验证）

- **开放重定向防护**：拦截 `next` 参数中的编码斜杠（`/%2f%2fevil`、`/%5c`、`%252f`）、空白符与协议跳转。
- **主题 Token 防注入**：严格校验主色、圆角、副标题与 Logo URL，拦截 `<script>` / CSS 逃逸 / `javascript:` / `data:` 协议，并在 `/theme.css` 输出前二次校验。
- **Webhook 纵深 SSRF 防护**：拦截十进制/十六进制/简写 IPv4、IPv4 映射 IPv6、环回与私网段、云元数据地址（`169.254.169.254`）、尾点 `localhost.`，并**禁止跟随 HTTP 重定向**防止公网跳转内网。
- **防篡改与双人复核**：审计日志采用 SHA-256 哈希链并剥离控制字符防日志伪造；敏感后台操作强制双管理员复核，且严格校验审批人必须为有效在职管理员。
- **接口与业务完整性**：修复畸形 API JSON 异常处理、幂等键冲突防护、API 分页 `offset` 上限、非 ASCII 数字与科学计数法拦截、自定义数字字段拒绝 `NaN`/`Infinity`、CSV 批量下单拒绝公式注入行、优惠券模块开关强制生效。

---

## 界面预览

![前台首页（浅色）](docs/screenshots/home-light.png)

| 前台首页（深色） | 后台站点设置 |
| --- | --- |
| ![前台首页（深色）](docs/screenshots/home-dark.png) | ![后台站点设置](docs/screenshots/admin-settings-light.png) |

| 支付页面 | 服务条款 |
| --- | --- |
| ![支付页面](docs/screenshots/payment-light.png) | ![服务条款](docs/screenshots/terms-dark.png) |

---

## V7 核心功能总览

- **Apple 风格精致界面**：克制的 Liquid Glass 质感、流畅动效、浅色与深色双主题、全局 `Cmd/Ctrl+K` 命令面板，适配桌面与移动端，并尊重系统的“减少动态效果”设置。
- **高自由开发与插件扩展**：独立 `plugins/` 目录自动发现插件、事件钩子总线、命名模板插槽、后台模块热开关、自定义字段、主题 Token 配置中心，以及 `flask v7` CLI 工具。
- **开放 API 与 Webhook**：版本化 `/api/v1`、Scoped API Key、幂等键、可选 HMAC-SHA256 签名、带 SSRF 防护的出站 Webhook、OpenAPI 3.1 规范及站内 API 文档调试台。
- **完整采购与 B2B 实用能力**：多规格 SKU、阶梯价、客户分级价、优惠券、多地址簿与发票抬头、收藏/常购/一键复购、CSV 批量下单、站内售后工单、中文 PDF 发票、经营看板、低库存预警、软删除回收站。
- **多种支付方式**：VISA、USDT（仅以太坊 ERC20）、BTC，可分别启用或关闭，预留真实支付网关扩展接口。
- **零信任级安全默认**：Argon2id、CSRF、RBAC/ABAC、双人复核、Hash 链审计日志、设备会话管理、IP 规则、列级加密、管理员 TOTP 二次验证与严格 CSP。
- **无打扰站内通知**：默认不发送邮件或短信，支付、订单与工单提示均在页面内清晰呈现。

---

## 快速开始

需要 **Python 3.12 或更高版本**（兼容 Python 3.14）。

### macOS / Linux

先获取代码（任选一种方式）：

```bash
# 方式一：通过 Git 克隆
git clone https://github.com/PeachCradle/enterprise-client-web-template.git
cd enterprise-client-web-template
```

方式二：在 GitHub 仓库页面点击 **Code → Download ZIP** 下载并解压，然后进入解压后的目录（目录名通常为 `enterprise-client-web-template-Main-V7`）。

```bash
# 1. 进入项目目录（换成你实际的目录名）
cd enterprise-client-web-template

# 2. 启动（首次运行会自动创建虚拟环境、安装依赖并写入演示数据）
chmod +x start.sh
./start.sh
```

看到类似下面的输出即表示启动成功：

```text
采购程序控制板 已启动： http://127.0.0.1:5000
 * Serving with waitress on http://127.0.0.1:5000
```

按 `Ctrl+C` 停止服务。国内网络下载依赖较慢时，可使用镜像：

```bash
PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple ./start.sh
```

### Windows（PowerShell）

```powershell
# 进入项目目录（换成你实际的目录名）
cd enterprise-client-web-template
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt tzdata
python -c "from app import create_app; from app.seed import seed_if_empty; app=create_app(); ctx=app.app_context(); ctx.push(); seed_if_empty()"
python run.py
```

如果 PowerShell 禁止激活虚拟环境，可以不激活，直接使用 `.\.venv\Scripts\python.exe` 代替上面的 `python`。

### 访问入口与演示账号

- 用户端：http://127.0.0.1:5000
- 管理后台：http://127.0.0.1:5000/admin/login
- 站点设置：http://127.0.0.1:5000/admin/settings（仅超级管理员）
- OpenAPI 3.1 规范：http://127.0.0.1:5000/api/v1/openapi.json

演示密码在首次初始化时随机生成：

```bash
cat instance/demo-credentials.txt
```

Windows 使用：

```powershell
Get-Content instance\demo-credentials.txt
```

| 角色 | 邮箱 |
| --- | --- |
| 超级管理员 | `admin@chengxu.com` |
| 运营管理员 | `ops@chengxu.com` |
| 客户 | `li@chengxu.com` |
| 客户 | `wang@chengxu.com` |

管理员首次登录时需要修改密码，并使用验证器 App（如 Google Authenticator、Microsoft Authenticator）绑定二次验证。

VISA 演示卡号：`4242 4242 4242 4242`，有效期填写任意未来月份，安全码填写任意 3 位数字。

---

## 开发者工具与二次开发（V7）

### 常用 `flask v7` CLI 命令

```bash
# 运行安全基线自检
flask --app wsgi v7 security-check

# 查看已发现与已启用的插件
flask --app wsgi v7 plugin list

# 一键生成新插件骨架到 plugins/<name>
flask --app wsgi v7 plugin scaffold my_extension

# 导出 OpenAPI 3.1 JSON 规范
flask --app wsgi v7 export-openapi
```

### 自定义配置与改名

```bash
cp .env.example .env
```

Windows PowerShell：`Copy-Item .env.example .env`。编辑 `.env` 后重启（`.env` 不会被提交到仓库）。

- 修改品牌名：可在 `.env` 中设置 `SITE_NAME=你的平台名称`，或直接登录后台「站点设置」实时修改。「配置中心」可修改品牌副标题和 Logo，也可通过导入 JSON 配置修改品牌名。
- 站点品牌相关的环境变量在首次初始化时写入数据库；之后可在后台修改，也可在页面底部选择「恢复初始设置」重新应用 `.env` 中的值。

---

## Docker 部署

需要 Docker Compose 2.24 或更高版本（支持可选的 `env_file`）。

```bash
# 可选：需要自定义配置时创建 .env
cp .env.example .env

# Linux 宿主机：创建数据目录并授权给容器内的非 root 用户
mkdir -p instance
sudo chown 10001:10001 instance

docker compose up -d --build
docker compose exec web cat /app/instance/demo-credentials.txt
```

打开 http://127.0.0.1:5000。默认只映射到宿主机的 `127.0.0.1`。

- SQLite 数据保存在 `./instance`，上传的商品图片保存在 `uploads` 数据卷。
- 容器内默认禁止自行模拟确认支付；仅在可信的本机演示环境中，可在 `.env` 设置 `SANDBOX_SELF_CONFIRM=1`。
- 停止服务：`docker compose down`（不会删除数据）。

### 使用 PostgreSQL / MySQL

- **Docker + PostgreSQL**：在 `docker-compose.yml` 中取消 `INSTALL_DB_DRIVERS: postgres`、`depends_on`、`db` 服务与 `postgres-data` 的注释，在 `.env` 配置 `POSTGRES_PASSWORD` 与 `DATABASE_URL` 后重新 `docker compose up -d --build`。
- **手动切换数据库**：

```bash
# PostgreSQL
pip install -r requirements-postgres.txt
# .env: DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/chengxu

# MySQL
pip install -r requirements-mysql.txt
# .env: DATABASE_URL=mysql+pymysql://user:password@localhost:3306/chengxu?charset=utf8mb4
```

切换数据库不会自动迁移已有数据，请先自行备份。

---

## 环境变量一览

完整示例见 [`.env.example`](.env.example)。系统环境变量优先于 `.env` 文件。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `APP_ENV` | `development` | `development` 或 `production` |
| `DEMO_MODE` | `true` | `true` 使用模拟支付；`false` 使用正式支付渠道 |
| `SECRET_KEY` | 开发环境自动生成 | 生产环境必须提供至少 32 个字符的随机密钥 |
| `FIELD_ENCRYPTION_KEY` | 开发环境自动生成 | 独立的字段与凭证加密密钥；生产环境必填 |
| `PAYMENT_WEBHOOK_SECRET` | 开发环境自动生成 | 演示支付回调密钥；生产环境必填 |
| `DATABASE_URL` | `sqlite:///order.db` | 相对 SQLite 路径位于 `instance/`；支持 PostgreSQL、MySQL |
| `APP_TIMEZONE` | `Asia/Shanghai` | 页面显示时区，数据库保存 UTC |
| `HOST` / `PORT` | `127.0.0.1` / `5000` | 本地监听地址和端口 |
| `SITE_NAME` | `采购程序控制板` | 网站默认名称，部署后可自由修改 |
| `SITE_TAGLINE` | `为企业日常采购，留出更多从容。` | 网站标语初始值 |
| `SUPPORT_EMAIL` | `support@example.com` | 页脚展示的客服邮箱，请替换 |
| `SUPPORT_CONTACT` | `客服时间：工作日 09:00–18:00` | 其他客服联系方式 |
| `FOOTER_COPYRIGHT` | `© {year} {site_name} · 保留所有权利` | 页脚版权信息 |
| `CURRENCY_SYMBOL` | `¥` | 金额显示符号 |
| `ENABLE_VISA` / `ENABLE_USDT_ETH` / `ENABLE_BTC` | `true` | 是否初始启用对应支付方式 |
| `CARD_GATEWAY` / `CRYPTO_GATEWAY` | `mock` | 正式收款通道扩展配置 |
| `COOKIE_SECURE` | 生产环境开启 | 是否仅通过 HTTPS 发送 Cookie |
| `TRUST_PROXY` | `0` | 可信反向代理层数 |
| `REQUIRE_ADMIN_2FA` | `1` | 管理员是否必须启用二次验证 |
| `SANDBOX_SELF_CONFIRM` | 仅本机允许 | 设为 `1` 允许其他设备模拟确认支付；正式模式始终禁止 |

---

## 平滑升级说明

### 从 V6 升级到 V7

1. 停止旧服务，先备份整个 `instance/` 目录。
2. 拉取最新 `Main-V7`（V7）代码，保留原有的 `instance/` 目录。
3. 运行 `./start.sh`。启动时会自动就地创建 V7 新增表与缺失列，保留原有用户、订单、商品与设置数据，无需手工迁移。

升级不会覆盖数据库中已保存的站点设置。如果旧数据库仍保存着 V6 的默认品牌名，请在后台「站点设置」中手动改为 **采购程序控制板** 或你自己的品牌名。

### 从 V5 升级

同样保留并备份 `instance/` 目录后启动即可自动平滑升级；V5 的 `PAYMENT_MODE`、`BRAND_NAME` 环境变量依然兼容。

---

## 真实支付接入与生产部署

- **真实支付接入**：接口位于 `app/services/payment_providers.py`，详见 [docs/PAYMENT_INTEGRATION.md](docs/PAYMENT_INTEGRATION.md)。
- **生产部署检查清单**：
  1. 设置 `APP_ENV=production`，并生成三个独立的强随机密钥（`SECRET_KEY`、`FIELD_ENCRYPTION_KEY`、`PAYMENT_WEBHOOK_SECRET`）。
  2. 使用全新数据库，不写入演示数据，运行 `flask --app wsgi create-admin` 创建正式管理员。
  3. 运行 `flask --app wsgi v7 security-check` 检查安全基线，并按 [SECURITY.md](SECURITY.md) 完成核对。
  4. 使用 Waitress 提供服务，并参考 [deploy/nginx.conf.example](deploy/nginx.conf.example) 配置 Nginx 与 HTTPS：

```bash
waitress-serve --listen=127.0.0.1:5000 --ident=enterprise-client-web-template wsgi:app
```

---

## 自动化测试与安全扫描

```bash
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q
bandit -r app plugins docker-entrypoint.py run.py wsgi.py
```

- 当前包含 **4,375 项自动化测试**（206 项功能测试 + 4,169 项 OWASP/CWE 防御性安全边界测试）与 `bandit` **0 问题**静态安全检查。
- GitHub Actions 会在推送和 Pull Request 时跨 Linux、macOS、Windows 自动运行测试与安全扫描。

---

## 目录结构

```text
app/
  admin.py                 管理后台与运营管理
  shop.py                  用户端商城与采购流程
  billing.py               支付与发票业务
  models.py                基础数据模型
  models_v7.py             V7 扩展数据模型
  schema.py                启动时自动升级数据库结构
  site_settings.py         站点设置与安全的法律文档渲染
  plugins.py               V7 插件引擎（另见 hooks.py、slots.py、theme.py、rbac.py）
  builtin_plugins/         V7 内置参考插件
  webhooks_out.py          V7 出站 Webhook
  api/                     V7 版本化 /api/v1 开放接口、Webhook 与 OpenAPI 3.1
  services/                订单、库存与统一支付接口
  payments/                支付适配器
  templates/               Apple 风格页面模板（含命名插件插槽）
  static/                  样式、脚本、命令面板与图片
plugins/                   自定义插件目录
deploy/                    Nginx 配置示例
docs/                      支付接入文档与界面截图
tests/                     4,375 项功能与全方位防御性安全测试
Dockerfile                 容器镜像
docker-compose.yml         Docker Compose 配置
start.sh                   macOS / Linux 一键启动
```

---

## 授权协议（License）

本项目采用 **个人免费 + 企业/商用 1 USD 授权**，详见 [LICENSE](LICENSE)：

- **个人非商业使用**：免费（学习、研究、本地测试及个人非营利使用，需保留版权声明）。
- **企业及商业使用**：需购买商业授权，授权费 **1 USD**（详见 `LICENSE` 中的授权与支付说明）。


</cursor_untrusted_data_1337>