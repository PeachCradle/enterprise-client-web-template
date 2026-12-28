FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

# ReportLab 无法嵌入 CFF 轮廓的 Noto CJK；同时安装 TrueType 的文泉驿字体用于 PDF。
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-cjk fonts-wqy-microhei tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-create-home --home-dir /app --shell /usr/sbin/nologin app

WORKDIR /app

COPY requirements.txt requirements-postgres.txt requirements-mysql.txt ./
ARG INSTALL_DB_DRIVERS=""
RUN pip install -r requirements.txt \
    && if [ "$INSTALL_DB_DRIVERS" = "postgres" ]; then pip install -r requirements-postgres.txt; fi \
    && if [ "$INSTALL_DB_DRIVERS" = "mysql" ]; then pip install -r requirements-mysql.txt; fi

COPY app ./app
COPY plugins ./plugins
COPY run.py wsgi.py docker-entrypoint.py ./

RUN mkdir -p /app/instance /app/app/static/uploads \
    && chown -R app:app /app/instance /app/app/static/uploads \
    && chmod 700 /app/instance

USER app

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/login', timeout=3)"]

ENTRYPOINT ["python", "docker-entrypoint.py"]
