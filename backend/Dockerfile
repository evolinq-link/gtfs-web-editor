# =============================================================================
# backend — FastAPI / Celery / rt-scheduler で同一イメージを共有する
#
#   target=dev   … 開発依存込み。ソースは bind mount で差し替える
#   target=prod  … 実行依存のみ。ソースをイメージへ焼き込む
# =============================================================================

FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# psycopg[binary] が libpq を同梱するため、DB 接続に追加の apt パッケージは不要。
# curl も入れない（healthcheck は python の urllib で行う）。
#
# 時刻表 PDF のために IPA フォントだけ入れる。reportlab は文字を自分で描画する
# ため、システムのフォント探索（fontconfig）は要らず、埋め込む .ttf が 1 つ
# あればよい。Noto Sans CJK 一式（数百 MB）ではなく、日本語のみを持つ
# ipaexfont-gothic（数 MB）を選び、イメージの肥大化を避ける。
RUN apt-get update \
 && apt-get install --no-install-recommends -y fonts-ipaexfont-gothic \
 && test -s /usr/share/doc/fonts-ipaexfont-gothic/copyright \
 && grep -q "IPA Font License Agreement v1.0" /usr/share/doc/fonts-ipaexfont-gothic/copyright \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 非 root 実行（要件48）
RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid app --create-home --shell /usr/sbin/nologin app \
 && mkdir -p /data/file-store \
 && chown -R app:app /app /data

COPY backend/pyproject.toml backend/constraints.txt ./
COPY backend/app ./app

COPY LICENSE NOTICE THIRD_PARTY_NOTICES.md ./

COPY backend/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh
ENTRYPOINT ["docker-entrypoint.sh"]


# -----------------------------------------------------------------------------
FROM base AS dev

RUN pip install --constraint constraints.txt --editable ".[dev]"

COPY backend/alembic.ini ./
COPY backend/migrations ./migrations

USER app
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", \
     "--reload-dir", "/app/app"]


# -----------------------------------------------------------------------------
FROM base AS prod

RUN pip install --constraint constraints.txt .

COPY backend/alembic.ini ./
COPY backend/migrations ./migrations

# 最後に置く（コミットが変わっても依存インストールの層をキャッシュから使う）。
ARG APP_COMMIT=unknown
ENV APP_COMMIT=${APP_COMMIT}

USER app
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--workers", "4", "--proxy-headers", "--forwarded-allow-ips", "*"]
