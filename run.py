"""本地启动入口。默认只监听本机 127.0.0.1。"""
import os

from app import create_app

app = create_app()


def serve(host: str, port: int) -> None:
    """优先使用 waitress（生产级 WSGI 服务器，纯 Python，不暴露软件版本）。"""
    try:
        from waitress import serve as waitress_serve
    except ImportError:
        from werkzeug.serving import WSGIRequestHandler, run_simple

        class QuietHandler(WSGIRequestHandler):
            server_version = "enterprise-client-web-template"
            sys_version = ""

        run_simple(host, port, app, request_handler=QuietHandler)
        return
    print(f" * Serving with waitress on http://{host}:{port}")
    waitress_serve(app, host=host, port=port, ident="enterprise-client-web-template", threads=8)


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    if os.environ.get("FLASK_DEBUG", "0") == "1":
        app.run(host=host, port=port, debug=True)
    else:
        serve(host, port)
