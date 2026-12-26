"""安全读取 .env 文件：仅使用标准库，不执行命令，也不展开变量。"""
from __future__ import annotations

import os
import re
from pathlib import Path

_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def parse_env(text: str) -> dict[str, str]:
    """解析 KEY=VALUE。支持 export 前缀、单双引号和行内注释。"""
    result: dict[str, str] = {}
    for lineno, raw in enumerate(text.lstrip("\ufeff").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") or line.startswith("export\t"):
            line = line[6:].lstrip()
        if "=" not in line:
            raise ValueError(f".env 第 {lineno} 行格式错误：应为 KEY=VALUE。")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not _KEY.match(key):
            raise ValueError(f".env 第 {lineno} 行的变量名无效。")
        if value[:1] in {"'", '"'}:
            quote = value[0]
            chars: list[str] = []
            closed = False
            end = len(value)
            i = 1
            while i < len(value):
                ch = value[i]
                if quote == '"' and ch == "\\" and i + 1 < len(value):
                    nxt = value[i + 1]
                    if nxt in {'"', "\\", "n", "t"}:
                        chars.append({'"': '"', "\\": "\\", "n": "\n", "t": "\t"}[nxt])
                        i += 2
                        continue
                if ch == quote:
                    closed = True
                    end = i + 1
                    break
                chars.append(ch)
                i += 1
            if not closed:
                raise ValueError(f".env 第 {lineno} 行的引号未闭合。")
            rest = value[end:].strip()
            if rest and not rest.startswith("#"):
                raise ValueError(f".env 第 {lineno} 行的引号后存在多余内容。")
            value = "".join(chars)
        else:
            # 与常见 .env 语法一致：空白后的 # 开始注释；值中间的 # 保留
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
            if value.startswith("#"):
                value = ""
        result[key] = value
    return result


def load_env(path: str | os.PathLike | None = None) -> dict[str, str]:
    """读取项目根目录的 .env；已存在的系统环境变量优先，不会被覆盖。"""
    target = Path(path) if path is not None else PROJECT_ROOT / ".env"
    if not target.is_file():
        return {}
    data = parse_env(target.read_text(encoding="utf-8-sig"))
    for key, value in data.items():
        if key not in os.environ:
            os.environ[key] = value
    return data
