#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

# 新建的数据库、密钥、发票等文件仅当前用户可读写
umask 077

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

# 依赖已装好时跳过联网安装，避免网络慢时看起来“卡住”。
# 需要重新安装时：FORCE_INSTALL=1 ./start.sh
# 使用国内镜像时：PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple ./start.sh
if [[ "${FORCE_INSTALL:-0}" != "1" ]] && python - <<'PY'
import importlib.metadata as md
import sys

for line in open("requirements.txt", encoding="utf-8"):
    line = line.split("#", 1)[0].strip()
    if not line or "==" not in line:
        continue
    name, version = [part.strip() for part in line.split("==", 1)]
    try:
        if md.version(name) != version:
            sys.exit(1)
    except md.PackageNotFoundError:
        sys.exit(1)
PY
then
  echo "依赖已安装，跳过下载。"
else
  echo "正在安装依赖，会显示下载进度……"
  if [[ -n "${PIP_INDEX_URL:-}" ]]; then
    echo "使用软件源：${PIP_INDEX_URL}"
  fi
  python -m pip install -r requirements.txt
fi

python - <<'PY'
from app import create_app
from app.constants import ROLE_SUPERADMIN
from app.models import User
from app.seed import seed_if_empty
app = create_app()
with app.app_context():
    # create_app() 已加载 .env；PRODUCTION 同时涵盖生产环境和正式收款模式。
    demo = str(app.config.get("PAYMENT_MODE", "sandbox")).lower() == "sandbox"
    if demo and not app.config.get("PRODUCTION", False):
        created = seed_if_empty()
        print("已写入演示数据。" if created else "演示数据已存在。")
    else:
        print("当前为生产环境或正式收款模式，已跳过写入演示数据。")
        admin = User.query.filter_by(role=ROLE_SUPERADMIN).first()
        if admin is None:
            print("提示：尚未创建超级管理员，请运行 flask --app wsgi create-admin 创建正式管理员。")
PY

# 命令行环境变量优先，其次读取 .env，最后使用仅本机可访问的默认值。
eval "$(python - <<'PY'
import os
import shlex
from app import create_app
from app.site_settings import get_settings

a = create_app()
with a.app_context():
    label = get_settings()["site_name"]
for key, value in (
    ("HOST", os.environ.get("HOST") or "127.0.0.1"),
    ("PORT", os.environ.get("PORT") or "5000"),
    ("SITE_LABEL", label),
):
    print(f"{key}={shlex.quote(value)}")
PY
)"
export HOST PORT
echo "$SITE_LABEL 已启动： http://127.0.0.1:$PORT"
if [[ -f instance/demo-credentials.txt ]]; then
  echo "演示账号密码见 instance/demo-credentials.txt（首次初始化时随机生成）"
else
  echo "演示账号密码沿用已有数据库中的密码；仍在使用旧演示密码的账号登录后会被要求修改。"
fi
echo "后台首次登录需要修改密码，并按页面提示绑定验证器 App（二次验证）。"
if [[ "${HOST}" != "127.0.0.1" && "${HOST}" != "localhost" && "${HOST}" != "::1" && "${SANDBOX_SELF_CONFIRM:-}" != "1" ]]; then
  echo "提示：当前监听 ${HOST}，其他设备可以访问。沙箱模式下只有本机可以自助“模拟支付成功”；如需允许其他设备，请设置 SANDBOX_SELF_CONFIRM=1（仅限可信演示环境）。"
fi
exec python run.py
