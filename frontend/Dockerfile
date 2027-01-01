# =============================================================================
# frontend
#
#   target=dev   … Vite 開発サーバ。/api を backend へ転送する
#   target=prod  … ビルド成果物を Caddy で配信し、/api を backend へプロキシする
#
# 本番のリバースプロキシを独立コンテナにせずこのイメージへ同梱している。
# 静的成果物を 2 つのコンテナで共有する必要がなくなり、配信とプロキシの設定が
# 1 ファイル（ops/caddy/Caddyfile）に収まる。
# =============================================================================

FROM node:26-alpine AS deps

WORKDIR /app

# package-lock.json が存在すればそれを使う（再現性のため）。
# 初回は lock が無いので npm install で生成する。
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then \
        npm ci --no-audit --no-fund; \
    else \
        echo "package-lock.json が無いため npm install を実行します" && \
        npm install --no-audit --no-fund; \
    fi


# -----------------------------------------------------------------------------
FROM deps AS dev

COPY frontend/ ./

EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0", "--port", "5173"]


# -----------------------------------------------------------------------------
FROM deps AS build

# Vite は `VITE_*` を**ビルド時に埋め込む**ため、実行時の environment では
# 効かない。タイルの提供元は本番で必ず差し替える値なので build arg で受ける。
# 既定は国土地理院タイル（設計書 Q5。OSM 公式タイルは本番利用不可）。
ARG VITE_TILE_URL="https://cyberjapandata.gsi.go.jp/xyz/pale/{z}/{x}/{y}.png"
ARG VITE_TILE_ATTRIBUTION="<a href=\"https://maps.gsi.go.jp/development/ichiran.html\" target=\"_blank\" rel=\"noreferrer\">地理院タイル</a>"
ARG VITE_TILE_MAX_ZOOM="18"
# reCAPTCHA v2 のサイトキー（公開情報）。未設定なら画面側でチェックボックスを
# 表示しない（`frontend/src/components/Recaptcha.tsx` 参照）。
ARG VITE_RECAPTCHA_SITE_KEY=""
# 運営会社へのリンクを表示するか（既定 true）。著作権とライセンス表示は残る。
ARG VITE_SHOW_COMPANY_LINKS="true"
# 不具合・要望の登録先（EvoLiNQ サイトのフォームと GitHub Issue）。
ARG VITE_FEEDBACK_FORM_URL=""
ARG VITE_FEEDBACK_ISSUE_URL=""

ENV VITE_TILE_URL=${VITE_TILE_URL} \
    VITE_TILE_ATTRIBUTION=${VITE_TILE_ATTRIBUTION} \
    VITE_TILE_MAX_ZOOM=${VITE_TILE_MAX_ZOOM} \
    VITE_RECAPTCHA_SITE_KEY=${VITE_RECAPTCHA_SITE_KEY} \
    VITE_SHOW_COMPANY_LINKS=${VITE_SHOW_COMPANY_LINKS} \
    VITE_FEEDBACK_FORM_URL=${VITE_FEEDBACK_FORM_URL} \
    VITE_FEEDBACK_ISSUE_URL=${VITE_FEEDBACK_ISSUE_URL}

COPY frontend/ ./
RUN npm run build


# -----------------------------------------------------------------------------
# 公式 caddy:2-alpine (v2.11.9) は Go 1.27.3 / golang.org/x/net / compress に
# 未修正の HIGH CVE を同梱していたため、パッチ済み Go と依存でビルドする。
FROM golang:1.27.5-alpine AS caddy-build

ENV GOTOOLCHAIN=local

RUN apk add --no-cache git \
    && git clone --depth 1 --branch v2.11.9 https://github.com/caddyserver/caddy.git /src

WORKDIR /src

RUN go get golang.org/x/net@v0.64.0 github.com/klauspost/compress@v1.20.2 \
    && go mod tidy \
    && CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" -o /out/caddy ./cmd/caddy

FROM alpine:3.25 AS prod

# ベースイメージの Alpine パッケージにもセキュリティ修正を適用する
RUN apk upgrade --no-cache \
    && apk add --no-cache ca-certificates

ENV XDG_CONFIG_HOME=/config \
    XDG_DATA_HOME=/data

COPY --from=caddy-build /out/caddy /usr/bin/caddy
COPY --from=build /app/dist /srv
COPY LICENSE NOTICE THIRD_PARTY_NOTICES.md /usr/share/doc/gtfs-web-editor/
# Caddyfile は frontend ディレクトリに置いている（context はリポジトリ直下）
COPY frontend/Caddyfile /etc/caddy/Caddyfile

EXPOSE 80 443
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile"]
