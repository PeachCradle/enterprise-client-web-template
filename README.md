# 采购程序控制板 · 企业下单系统开源模板

**V7 Phase 1** — 基于 Python / Flask 的可扩展采购与下单平台。默认品牌为「采购程序控制板」，部署后可在后台站点设置、配置中心或 `SITE_NAME` 环境变量中自由改名。系统不发送邮件，订单与售后提醒只显示在站内。

> **演示模式声明：** 本项目默认启用演示支付（`DEMO_MODE=true`）。演示支付不会产生真实扣款，演示收款地址不能用于转账，演示发票不具备税务效力。本版本仅提供真实支付渠道的扩展接口，正式运营前必须自行完成支付接入，并遵守所在地区的法律法规。

![前台首页（浅色）](docs/screenshots/home-light.png)

| 前台首页（深色） | 后台站点设置 |
| --- | --- |
| ![前台首页（深色）](docs/screenshots/home-dark.png) | ![后台站点设置](docs/screenshots/admin-settings-light.png) |

| 支付页面 | 服务条款 |
| --- | --- |
| ![支付页面](docs/screenshots/payment-light.png) | ![服务条款](docs/screenshots/terms-dark.png) |

## 功能亮点

- **Apple 风格界面**：克制的 Liquid Glass 效果、流畅动画、浅色与深色模式，适配桌面和手机浏览器，并尊重系统的“减少动态效果”设置。
- **后台可配置**：超级管理员可在「站点设置」中修改网站名称、标语、客服信息、页脚、支付方式、发票销售方和法律文档，修改会记录到审计日志。
- **完整采购流程**：商品分类与搜索、购物车、下单、库存管理、订单跟踪、退款、发票申请与中文 PDF 发票。
- **多种支付方式**：VISA、USDT（仅以太坊 ERC20）、BTC，可分别启用或关闭。
- **安全默认值**：Argon2id 密码哈希、CSRF 防护、登录频率限制、管理员 TOTP 二次验证、敏感发票字段加密、CSP 和审计日志。
- **不发送邮件或短信**：支付和订单提醒直接显示在页面上。
- **易于部署**：默认 SQLite，可切换 PostgreSQL 或 MySQL；支持 macOS（含 Intel Mac）、Linux、Windows 和 Docker。

## 快速开始

需要 **Python 3.12 或更高版本**。项目依赖保持与 Python 3.14 兼容。

### macOS / Linux

先获取代码（任选一种方式）：

```bash
# 方式一：通过 Git 克隆
git clone https://github.com/PeachCradle/enterprise-client-web-template.git
cd enterprise-client-web-template
```

方式二：在 GitHub 仓库页面点击 **Code → Download ZIP** 下载并解压，然后进入解压后的目录（目录名通常为 `enterprise-client-web-template-Main-V6`）。

```bash
# 1. 进入项目目录（换成你实际的项目目录名）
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
# 进入项目目录（换成你实际的项目目录名）
cd enterprise-client-web-template
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt tzdata
python -c "from app import create_app; from app.seed import seed_if_empty; app=create_app(); ctx=app.app_context(); ctx.push(); seed_if_empty()"
python run.py
```

如果 PowerShell 禁止激活虚拟环境，可以不激活，直接使用 `.\.venv\Scripts\python.exe` 代替上面的 `python`。

### 访问与演示账号

- 用户端：http://127.0.0.1:5000
- 管理后台：http://127.0.0.1:5000/admin/login
- 站点设置：http://127.0.0.1:5000/admin/settings（仅超级管理员）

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

管理员首次登录时需要修改密码，然后使用验证器 App（如 Google Authenticator、Microsoft Authenticator）绑定二次验证。

VISA 演示卡号：`4242 4242 4242 4242`，有效期填写任意未来月份，安全码填写任意 3 位数字。

### 自定义配置

```bash
cp .env.example .env
```

Windows PowerShell：`Copy-Item .env.example .env`。编辑 `.env` 后重新启动。`.env` 文件不会被提交到代码仓库。

站点品牌相关的环境变量只在**首次初始化**时写入数据库。之后请登录后台「站点设置」修改；也可以在该页面底部选择「恢复初始设置」，重新应用 `.env` 中的值。

## Docker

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

- SQLite 数据保存在 `./instance`。
- 上传的商品图片保存在 `uploads` 数据卷。
- 容器内的请求经过 Docker 网络转发，默认不能自行模拟确认支付。仅在可信的本机演示环境中，可在 `.env` 设置 `SANDBOX_SELF_CONFIRM=1`。
- 停止服务：`docker compose down`（不会删除数据）。

### 使用 PostgreSQL

1. 在 `docker-compose.yml` 的 `web.build` 下取消 `args` 注释，设置 `INSTALL_DB_DRIVERS: postgres`。
2. 将注释中的 `depends_on` 添加到 `web` 服务，并取消 `db` 服务和底部 `postgres-data` 的注释。
3. 在 `.env` 中设置：

```dotenv
POSTGRES_PASSWORD=replace-with-a-random-password
DATABASE_URL=postgresql+psycopg://chengxu:replace-with-a-random-password@db:5432/chengxu
```

4. 运行 `docker compose up -d --build`。

## 环境变量

完整示例见 [`.env.example`](.env.example)。系统环境变量优先于 `.env` 文件。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `APP_ENV` | `development` | `development` 或 `production` |
| `DEMO_MODE` | `true` | `true` 使用模拟支付；`false` 使用正式支付渠道 |
| `SECRET_KEY` | 开发环境自动生成 | 生产环境必须提供至少 32 个字符的随机密钥 |
| `FIELD_ENCRYPTION_KEY` | 开发环境自动生成 | 独立的字段加密密钥；生产环境必填 |
| `PAYMENT_WEBHOOK_SECRET` | 开发环境自动生成 | 演示支付回调密钥；生产环境必填 |
| `DATABASE_URL` | `sqlite:///order.db` | 相对 SQLite 路径位于 `instance/`；也支持 PostgreSQL、MySQL |
| `APP_TIMEZONE` | `Asia/Shanghai` | 页面显示时间所用时区，数据库保存 UTC |
| `HOST` / `PORT` | `127.0.0.1` / `5000` | 本地启动监听地址和端口 |
| `SITE_NAME` | `采购程序控制板` | 网站名称初始值，可随时在后台修改 |
| `SITE_TAGLINE` | `为企业日常采购，留出更多从容。` | 网站标语初始值 |
| `SUPPORT_EMAIL` | `support@example.com` | 页脚展示的客服邮箱，请替换 |
| `SUPPORT_CONTACT` | `客服时间：工作日 09:00–18:00` | 其他客服联系方式 |
| `FOOTER_COPYRIGHT` | `© {year} {site_name} · 保留所有权利` | 页脚版权信息 |
| `CURRENCY_SYMBOL` | `¥` | 金额显示符号；只改变显示，不换算价格 |
| `ENABLE_VISA` | `true` | 是否初始启用 VISA |
| `ENABLE_USDT_ETH` | `true` | 是否初始启用 USDT-ETH（ERC20） |
| `ENABLE_BTC` | `true` | 是否初始启用 BTC |
| `CARD_GATEWAY` | `mock` | 正式收款时设为 `stripe` |
| `CRYPTO_GATEWAY` | `mock` | 正式收款时设为 `generic`、`nowpayments`、`btcpay` 或 `coinbase` |
| `STRIPE_SECRET_KEY`、`STRIPE_WEBHOOK_SECRET` | 空 | Stripe 扩展接口密钥 |
| `STRIPE_PUBLISHABLE_KEY` | 空 | Stripe 公钥（兼容旧配置） |
| `CRYPTO_GATEWAY_API_KEY`、`CRYPTO_WEBHOOK_SECRET` | 空 | 通用加密货币网关扩展接口密钥 |
| `PAYMENT_EXPIRE_MINUTES` | `30` | 加密货币支付有效期（分钟） |
| `USDT_CNY_RATE` / `BTC_CNY_RATE` | `7.20` / `680000` | 演示汇率 |
| `COOKIE_SECURE` | 生产环境开启 | 是否仅通过 HTTPS 发送 Cookie |
| `TRUST_PROXY` | `0` | 可信反向代理层数 |
| `REQUIRE_ADMIN_2FA` | `1` | 管理员是否必须启用二次验证 |
| `SANDBOX_SELF_CONFIRM` | 仅本机允许 | 设为 `1` 时允许其他设备模拟确认支付；正式模式始终禁止 |
| `INVOICE_SELLER_NAME` 等 | 演示信息 | 发票销售方初始信息，可在后台修改 |

### 手动切换数据库

```bash
# PostgreSQL
pip install -r requirements-postgres.txt
# .env: DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/chengxu

# MySQL
pip install -r requirements-mysql.txt
# .env: DATABASE_URL=mysql+pymysql://user:password@localhost:3306/chengxu?charset=utf8mb4
```

切换数据库不会自动迁移已有数据，需要自行备份和迁移。

## 真实支付接入

支付接口位于 `app/services/payment_providers.py`。请阅读 [docs/PAYMENT_INTEGRATION.md](docs/PAYMENT_INTEGRATION.md)，了解如何接入 Stripe、NOWPayments 或 BTCPay Server。当前版本中的真实支付适配器尚未实现，填写密钥不会直接启用真实收款。

## V7 Phase 1

- 插件目录 `plugins/` 与内置参考插件，支持钩子、后台菜单和页面插槽。
- `/api/v1` 开放接口、作用域 API Key、幂等键、可选 HMAC 签名、出站 Webhook 与 OpenAPI 3.1。
- 配置中心、模块开关、主题 Token、自定义字段、命令面板（Ctrl/Cmd+K）。
- 多规格 SKU、阶梯价、优惠券、地址簿、收藏、再次购买、CSV 批量下单、站内工单、客户等级、回收站。
- 审计哈希链、四眼审批、设备会话、IP 规则与 RBAC/ABAC。
- 开发者命令：`flask v7 security-check`、`flask v7 plugin list`、`flask v7 plugin scaffold <name>`、`flask v7 export-openapi`。

从 V6 升级时保留 `instance/`，启动后会自动补齐新表和缺失列。

## 从 V5 升级

1. 停止旧服务，备份整个 `instance/` 目录。
2. 使用 V6 代码，并保留原有的 `instance/` 目录。
3. 运行 `./start.sh`。程序会自动创建 `site_settings` 表并写入默认设置，不会删除已有用户、订单或商品。
4. V5 的 `PAYMENT_MODE`、`BRAND_NAME` 配置仍然兼容。若同时设置 `DEMO_MODE` 和 `PAYMENT_MODE`，两者必须一致。

## 生产部署

1. 设置 `APP_ENV=production`，并分别生成三个独立密钥：

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

2. 使用全新的数据库，不写入演示数据，创建正式管理员：

```bash
flask --app wsgi create-admin
```

3. 完成真实支付接入后设置 `DEMO_MODE=false`。
4. 使用 waitress 提供服务，并参考 [deploy/nginx.conf.example](deploy/nginx.conf.example) 配置 Nginx 和 HTTPS。
5. 按照 [SECURITY.md](SECURITY.md) 完成安全检查，并在后台更新品牌、客服和法律文档。

```bash
waitress-serve --listen=127.0.0.1:5000 --ident=chengxu wsgi:app
```

## 测试

```bash
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q
bandit -r app
```

GitHub Actions 会在推送和 Pull Request 时自动运行测试与 Bandit 检查。

## 目录结构

```text
app/
  admin.py                 管理后台
  shop.py                  用户端
  billing.py               支付与发票业务
  models.py                数据模型
  site_settings.py         站点设置与安全的法律文档渲染
  services/                订单、库存与统一支付接口
  payments/                具体支付实现
  templates/               页面模板
  static/                  样式、脚本和图片
deploy/                    Nginx 配置示例
docs/                      支付接入文档与截图
tests/                     自动化测试
Dockerfile                 容器镜像
docker-compose.yml         Docker Compose 配置
start.sh                   macOS / Linux 一键启动
```

## 授权协议（License）

本项目采用 **个人免费 + 企业/商用 1 USD 授权**，详见 [LICENSE](LICENSE)：

- **个人非商业使用**：免费（学习、研究、本地测试及个人非营利使用，需保留版权声明）。
- **企业及商业使用**：需购买商业授权，授权费 1 USD
