"""Docker 启动入口：初始化演示数据（仅演示模式），然后用 waitress 提供服务。"""
import os

os.umask(0o077)

from app import create_app  # noqa: E402
from app.seed import seed_if_empty  # noqa: E402


def main() -> None:
    from waitress import serve

    app = create_app()
    with app.app_context():
        if str(app.config.get("PAYMENT_MODE", "sandbox")).lower() != "live":
            seed_if_empty()
    # 容器内必须监听所有网卡；宿主机映射地址由 docker-compose.yml 限制为本机。
    serve(app, host="0.0.0.0", port=5000, ident="enterprise-client-web-template", threads=8)  # nosec B104


if __name__ == "__main__":
    main()
