# 安全政策 / Security Policy

## 支持的版本

目前仅维护最新的 V6 Beta 版本。请在报告问题前确认最新版本中仍可复现。

## 报告安全漏洞

请**不要**通过公开的 GitHub Issue、讨论区或 Pull Request 报告安全漏洞。

1. 打开本项目的 GitHub 仓库页面。
2. 进入 **Security**（安全）选项卡。
3. 选择 **Report a vulnerability**（报告漏洞），提交私密漏洞报告。
4. 如果仓库尚未启用私密漏洞报告，请只创建一个不含漏洞细节的 Issue，请维护者提供私下联系渠道。

仓库维护者在公开仓库前，应在 GitHub 的 **Settings → Advanced Security** 中启用 **Private vulnerability reporting**。

报告中请尽量包含：

- 受影响的版本和运行环境；
- 漏洞类型及可能造成的影响；
- 复现步骤或最小示例；
- 如有，建议的修复方式。

请勿在报告中附带真实密码、密钥、客户个人信息或真实支付数据。请给维护者合理的时间进行修复，修复发布前不要公开漏洞细节。

## 生产部署安全检查清单

- [ ] 设置 `APP_ENV=production`，并关闭调试模式（不要设置 `FLASK_DEBUG=1`）。
- [ ] 为 `SECRET_KEY`、`FIELD_ENCRYPTION_KEY` 和 `PAYMENT_WEBHOOK_SECRET` 分别生成独立的强随机密钥；`SECRET_KEY` 至少 32 个字符。
- [ ] 妥善备份字段加密密钥；不要将 `.env`、`instance/`、数据库或备份文件提交到代码仓库。
- [ ] 使用全新的数据库，通过 `flask --app wsgi create-admin` 创建正式管理员；不要把演示账号和演示数据带到正式环境。
- [ ] 保持 `REQUIRE_ADMIN_2FA=1`，为所有管理员启用二次验证。
- [ ] 完成真实支付接入并验证回调签名、金额、币种和网络后，再设置 `DEMO_MODE=false`。
- [ ] 关闭 `SANDBOX_SELF_CONFIRM`。
- [ ] 使用 HTTPS，保持 Cookie 的 Secure 标志开启。
- [ ] 仅在可信反向代理之后设置 `TRUST_PROXY=1`；应用端口只监听本机或内部网络。
- [ ] 修改默认品牌、客服信息、发票销售方信息，并审核服务条款、隐私政策和退款政策。
- [ ] 定期备份数据库和 `instance/`，并实际演练恢复。
- [ ] 定期检查审计日志，及时更新依赖和服务器系统。

## English summary

Please report vulnerabilities privately through GitHub's **Security → Report a vulnerability** feature. Do not disclose security issues in public issues.
