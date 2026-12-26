# 接入真实支付 / Payment Integration

> **重要：** V6 Beta 只实现了演示支付。Stripe、NOWPayments、BTCPay Server 和 Coinbase Commerce 目前都是扩展接口。仅填写 API 密钥**不会**开始真实收款。完成并测试对应适配器之前，请保持 `DEMO_MODE=true`。

## 1. 统一接口

接口位于 `app/services/payment_providers.py`：

| 方法 | 作用 |
| --- | --- |
| `create_payment_intent(payment, order, network=None)` | 创建收款单，填写 `payment` 的地址、金额、过期时间等信息，并返回 `PaymentIntent` |
| `verify_payment(payment, succeed=True, extra=None)` | 验证支付。真实渠道不能根据浏览器提交的内容确认收款 |
| `handle_webhook(headers, payload)` | 验证并解析支付服务发来的回调 |
| `verify_webhook_signature(headers, payload)` | 验证回调签名；未实现时返回 `False` |
| `refund(payment, reason)` | 执行退款 |

具体类：

- `DemoPaymentProvider`：演示 VISA、USDT-ETH（ERC20）和 BTC。
- `StripePaymentProvider`：Stripe Checkout 扩展点。
- `CryptoGatewayProvider`：加密货币网关扩展点。

`app/payments/registry.py` 根据运行模式选择渠道。正式收款模式不会回退到演示支付。金额校验、过期检查、防止重复支付和库存处理位于 `app/billing.py` 与 `app/services/__init__.py`。

## 2. 通用步骤

1. 在支付服务商处创建测试环境的应用。
2. 将密钥写入本地 `.env` 或服务器的密钥管理服务，不要提交到 Git。
3. 实现对应渠道的创建支付、回调验签和退款方法。
4. 使用服务商的测试环境和小额交易验证完整流程。
5. 设置生产密钥，并将 `DEMO_MODE=false`。如果旧配置中还有 `PAYMENT_MODE`，请删除它或保持两者一致。

关闭演示模式后，程序会按生产环境要求检查 `SECRET_KEY`、`FIELD_ENCRYPTION_KEY` 和 `PAYMENT_WEBHOOK_SECRET`。

```dotenv
DEMO_MODE=false
APP_ENV=production
CARD_GATEWAY=stripe
CRYPTO_GATEWAY=generic
```

| `CRYPTO_GATEWAY` | 使用的配置 |
| --- | --- |
| `generic` | `CRYPTO_GATEWAY_API_KEY`、`CRYPTO_WEBHOOK_SECRET` |
| `nowpayments` | `NOWPAYMENTS_API_KEY`、`NOWPAYMENTS_IPN_SECRET` |
| `btcpay` | `BTCPAY_URL`、`BTCPAY_API_KEY`、`BTCPAY_STORE_ID`、`BTCPAY_WEBHOOK_SECRET` |
| `coinbase` | `COINBASE_COMMERCE_API_KEY`、`COINBASE_COMMERCE_WEBHOOK_SECRET` |

使用指定网关时，专用 API 密钥和回调密钥留空会读取通用的 `CRYPTO_GATEWAY_API_KEY` 和 `CRYPTO_WEBHOOK_SECRET`。

如果只启用部分支付方式，启动时只检查已启用方式所需的配置。首次启动前可在 `.env` 设置 `ENABLE_VISA`、`ENABLE_USDT_ETH`、`ENABLE_BTC`；之后在后台「站点设置」中修改。

## 3. Stripe（VISA）

推荐使用 **Stripe Checkout 托管收银台**，银行卡信息直接提交给 Stripe。

```dotenv
CARD_GATEWAY=stripe
STRIPE_SECRET_KEY=
STRIPE_WEBHOOK_SECRET=
```

1. 安装 Stripe 官方 Python SDK，并固定经过测试的版本。
2. 在 `StripePaymentProvider.create_payment_intent` 中创建 Checkout Session：
   - 金额取自服务端的 `order.total_amount`，转换为货币的最小单位（例如人民币分）。
   - 使用幂等键，例如 `payment.payment_no`。
   - 在 `metadata` 中保存本地支付编号。
   - 将返回的 Session ID 保存到 `payment.charge_id`。
3. 将客户引导到 Stripe 返回的 HTTPS 地址。当前支付路由会渲染本地页面，需要增加托管收银台跳转。网站的 CSP 限制了 `form-action 'self'`，跳转方式也需要相应调整。
4. 在 Stripe 控制台配置 Webhook，监听 `checkout.session.completed`、`checkout.session.async_payment_succeeded` 等事件。
5. 回调必须使用**原始请求体**验证 `Stripe-Signature`。

当前通用回调路由是 `POST /pay/webhook/<provider>`，它会把 JSON 解析为字典，并且 `app/billing.py` 的 `apply_webhook` 使用演示格式中的 `token` 查找支付单。因此接入真实渠道时，建议增加独立的回调路由，或扩展 `apply_webhook` 以解析服务商自己的数据格式。

Stripe 回调处理框架（示意，需自行补全）：

```python
# raw_body = request.get_data()
# event = stripe.Webhook.construct_event(
#     raw_body, request.headers.get("Stripe-Signature"),
#     current_app.config["STRIPE_WEBHOOK_SECRET"],
# )
# 找到对应的本地 Payment
# 核对 payment_status、金额、币种和 Session ID
# 使用 WebhookEvent 记录唯一事件 ID，保证重复回调不会重复入账
# 调用 app.billing.mark_paid(...)
```

## 4. NOWPayments（USDT-ERC20 / BTC）

```dotenv
CRYPTO_GATEWAY=nowpayments
NOWPAYMENTS_API_KEY=
NOWPAYMENTS_IPN_SECRET=
```

- 创建支付时，USDT 必须指定以太坊网络（NOWPayments 中通常为 `usdteth`）；BTC 使用 Bitcoin 主网。请以 NOWPayments 当前的币种列表为准。
- 保存返回的支付 ID、收款地址、应付数量和过期时间。
- IPN 回调使用 `x-nowpayments-sig` 请求头。按照 NOWPayments 文档，将回调数据按键排序后序列化，再用 IPN secret 计算 HMAC-SHA512，并进行常量时间比较。
- 只有确认完成（通常为 `finished`）且金额、币种、网络与本地支付单一致时才入账。部分支付应留给人工处理。
- 加密货币退款通常需要人工审核或调用服务商的出款接口。

## 5. BTCPay Server（BTC / USDT）

```dotenv
CRYPTO_GATEWAY=btcpay
BTCPAY_URL=https://btcpay.example.com
BTCPAY_API_KEY=
BTCPAY_STORE_ID=
BTCPAY_WEBHOOK_SECRET=
```

- 使用 Greenfield API 为指定商店创建 Invoice，并保存 Invoice ID。
- BTCPay 原生支持 BTC。USDT-ERC20 需要确认你的 BTCPay 实例已安装并配置相应插件；如果没有，请不要启用该方式。
- Webhook 使用 `BTCPay-Sig` 请求头，格式为 `sha256=<hex>`，即对原始请求体计算 HMAC-SHA256。
- 收到 `InvoiceSettled` 后，再通过 API 查询 Invoice，核对商店、金额和状态，然后入账。
- API Key 只授予创建和读取发票所需的最小权限。

## 6. 所有真实渠道都必须满足的安全要求

- 验证回调签名时使用原始请求体或服务商规定的规范化数据，并使用常量时间比较。
- 核对订单、支付编号、金额、币种和网络。USDT 只接受 ERC20。
- 回调必须幂等；重复通知不能重复入账。
- 不要在日志、数据库或前端保存完整银行卡号、CVC 或服务商密钥。
- 支付过期后收到款项时，记录异常并交由管理员处理。
- 正式模式发生错误时必须明确失败，不能切换回演示支付。
- 为新适配器编写自动化测试，覆盖错误签名、金额不符、重复回调、过期支付和退款。

## 7. 演示回调

仅演示模式支持以下回调：

```http
POST /pay/webhook/usdt
Content-Type: application/json
X-Sandbox-Signature: <HMAC-SHA256(PAYMENT_WEBHOOK_SECRET, checkout_token)>

{"token":"...","status":"confirmed","tx_hash":"0x..."}
```

VISA 演示卡号为 `4242 4242 4242 4242`，有效期填写任意未来月份，安全码填写任意 3 位数字。
