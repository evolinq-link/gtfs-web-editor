"""アプリケーション設定。

秘密情報をコードへ書かず、すべて環境変数から読む（要件46）。

`app_settings` テーブル（設計書 E-9）による実行時上書きは M2 以降で追加する。
ここで定義するのはその既定値であり、二段構成の下段にあたる。
"""

from __future__ import annotations

import functools
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

# pydantic-settings は list 型の環境変数を JSON として解釈しようとし、
# `CORS_ALLOW_ORIGINS=` や `A,B` のような値で SettingsError になる。
# NoDecode を付けると生文字列がそのまま validator へ渡るため、
# カンマ区切りを自前で分解できる。
CsvList = Annotated[list[str], NoDecode]

AppEnv = Literal["development", "production", "test"]
LogFormat = Literal["json", "console"]
# `fake` は道路に従わない直線補間のエンジン（設計書 J-1 の受入条件）。
# 外部サービスなしで経路探索の流れを通せるようにするために用意している。
# **本番で使ってはいけない**ため、production では起動時に拒否する。
#
# **対応エンジンは graphhopper のみ。** Valhalla / OpenRouteService の
# Adapter 実装自体は残っている（将来の再有効化に備えて）が、設定からは
# 選べない（API キーが利用者ごとの設定になり、複数エンジンぶんの鍵を
# 利用者に管理させるのは複雑さに見合わないため）。
RoutingEngine = Literal["graphhopper", "fake", "none"]

_SAMPLE_SECRET_PREFIXES = ("dev_only", "change_me")


def _is_sample_secret(value: str) -> bool:
    normalized = value.strip().lower()
    return normalized.startswith(_SAMPLE_SECRET_PREFIXES)


def _check_database_password(url: str, variable_name: str) -> None:
    if not url:
        return
    try:
        parsed = make_url(url)
    except ArgumentError as exc:
        raise ValueError(f"production では {variable_name} を解析できません。") from exc
    password = parsed.password or ""
    normalized = str(password).strip().lower()
    if not normalized or normalized == "gtfs" or normalized.startswith("change_me"):
        raise ValueError(f"production では {variable_name} のパスワードにサンプル値を使えません。")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        # 検証エラーに秘密値や接続 URL（入力値）を含めない。
        hide_input_in_errors=True,
    )

    # --- 実行環境 ------------------------------------------------------------
    app_env: AppEnv = "development"
    app_name: str = "GTFS WEB Editor"
    app_version: str = "0.1.0"
    # このイメージを作ったコミット（ビルド引数 APP_COMMIT → 環境変数）。
    # `ops/deploy.sh` が渡し、`GET /api/health` で「いま本番で動いているのは
    # どのコミットか」を外から確かめられるようにする。手でビルドすると unknown。
    app_commit: str = "unknown"
    log_level: str = "INFO"
    log_format: LogFormat = "console"
    tz: str = "Asia/Tokyo"

    # --- Database ------------------------------------------------------------
    database_url: str = "postgresql+psycopg://gtfs:gtfs@localhost:5432/gtfs"
    # マイグレーション専用の接続先。未設定なら DATABASE_URL を使う。
    # アプリ実行ロール（DML のみ）と、DDL/拡張作成が必要な管理ロールを
    # 分けるときに設定する。例: postgresql+psycopg://gtfs:...@postgres:5432/gtfs
    migration_database_url: str = ""
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_pre_ping: bool = True

    # --- Redis ---------------------------------------------------------------
    redis_url: str = "redis://localhost:6379/0"

    # --- セッション -----------------------------------------------------------
    # 既定値は「見て分かる placeholder」であることが重要。production では
    # _check_consistency がこの値を拒否する（下記 validator 参照）。
    session_secret: str = "dev_only_insecure_secret_do_not_use_in_production"  # noqa: S105
    session_ttl_hours: int = 12
    session_absolute_ttl_hours: int = 168
    session_cookie_name: str = "gtfs_session"
    csrf_cookie_name: str = "gtfs_csrf"
    csrf_header_name: str = "X-CSRF-Token"
    # Secure 属性。http://localhost は安全なコンテキストとして扱われるため
    # 開発でも支障はないが、http で公開する検証環境のために切り替えられる。
    session_cookie_secure: bool | None = None
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    # `X-Forwarded-For` を信じてよいリバースプロキシの IP / CIDR 一覧。
    # **既定は空（誰も信頼しない）。** ここが空だと `get_client_ip` は常に
    # 直接接続してきた相手（`request.client.host`）を使い、ヘッダ偽装で
    # ログインのレート制限（IP 単位）を回避できなくする。プロキシ配下で
    # 動かす場合だけ、そのプロキシの IP（例: Caddy コンテナ）を明示する。
    trusted_proxies: CsvList = Field(default_factory=list)

    # --- パスワードとログイン制限（要件48）------------------------------------
    password_min_length: int = 12
    login_max_attempts: int = 5
    login_lockout_minutes: int = 15
    # Argon2id のパラメータ。メモリは MiB 指定で受けて内部で KiB へ換算する。
    argon2_time_cost: int = 3
    argon2_memory_mib: int = 64
    argon2_parallelism: int = 4

    # --- CORS ----------------------------------------------------------------
    cors_allow_origins: CsvList = Field(default_factory=list)

    # --- ファイル保存 --------------------------------------------------------
    file_store_path: str = "/data/file-store"

    # --- GTFS Import の上限（要件10）-----------------------------------------
    gtfs_max_upload_size: int = 536_870_912
    gtfs_max_extracted_size: int = 2_147_483_648
    gtfs_max_entries: int = 200
    gtfs_max_compression_ratio: int = 200
    gtfs_download_timeout: int = 300
    gtfs_allowed_private_hosts: CsvList = Field(default_factory=list)

    # --- 祝日（運行日の例外の一括設定）---------------------------------------
    #
    # **URL は設定でのみ与える。** 利用者が指定できるようにすると SSRF の入口に
    # なる（取得そのものは SSRF 対策済みの fetcher を通す / 要件10）。
    # 既定は内閣府「国民の祝日について」の CSV（1955 年〜翌年、Shift_JIS）。
    jp_holiday_csv_url: str = "https://www8.cao.go.jp/chosei/shukujitsu/syukujitsu.csv"
    # 取り込んだ祝日表を覚えておく時間。祝日は前年 2 月頃に確定するので長くてよい
    jp_holiday_cache_hours: int = 24
    jp_holiday_max_bytes: int = 1_048_576

    # --- GTFS Realtime（M9）--------------------------------------------------
    realtime_retention_days: int = 7
    realtime_store_raw_payload: bool = False
    # rt-scheduler が realtime_feeds を読み直す間隔
    realtime_scheduler_tick_seconds: int = 10

    # --- 経路探索（M7）-------------------------------------------------------
    routing_engine: RoutingEngine = "none"
    # 省略すると公開 API（https://graphhopper.com/api/1）を使う
    # （自前ホスト GraphHopper への差し替えにも使える）
    routing_base_url: str = ""
    routing_costing: str = "bus"
    routing_timeout: int = 30
    # **API キーはここに置かない。** 利用者ごとの設定（`users.
    # routing_api_key_encrypted`、アカウント設定画面）に変わった
    # （1つの鍵を全テナントで共有すると、無料枠・レート制限を奪い合うため）。

    # --- GTFS データリポジトリ（gtfs-data.jp / API 設計 5-2）------------------
    # 既定で有効。API キーが不要な公開カタログなので設定なしで使える。
    # **閉じたネットワークでは false にする**（起動時に外へ出ない）。
    feed_registry_enabled: bool = True
    feed_registry_base_url: str = "https://api.gtfs-data.jp/v2"
    feed_registry_timeout: int = 30
    # カタログ全件（約 790KB）をこの秒数だけ保持する。相手への負荷を抑える
    feed_registry_cache_ttl: int = 3600

    # --- 不動産情報ライブラリ（GISレイヤの自動取得 / 実装計画参照）-------------
    # 利用登録(審査あり)が必要な API のため、既定は未設定。未設定の間は
    # 自動取得を無効化する（`reinfolib_configured` で判定）。**ログに出さない**
    reinfolib_api_key: str = ""
    reinfolib_base_url: str = "https://www.reinfolib.mlit.go.jp/ex-api/external"
    reinfolib_timeout: float = 30.0

    # --- reCAPTCHA v2（未ログイン向けエンドポイントのスパム対策）-----------------
    # 未構成の間は検証をスキップする（requireしないだけで、機能自体は止めない。
    # `reinfolib_configured` 等と違い「機能の可否」ではなく「必須かどうか」）。
    recaptcha_site_key: str = ""
    recaptcha_secret_key: str = ""  # ログに出さない
    recaptcha_timeout: float = 10.0

    # --- 検証・Export の既定（設計書 E-9）------------------------------------
    validation_profile: str = "gtfs_jp_4"
    validation_max_issues_per_code: int = 1000
    export_target_spec: str = "gtfs_jp_4"
    export_block_on_error: bool = False

    # --- メール送信 (AWS SES SMTPインターフェース / パスワードリセット) --------
    # IAMのアクセスキーではなく、SESコンソールの「SMTP settings」で発行する
    # 専用のユーザー名/パスワードを使う。未設定の間は機能そのものを無効化する
    # （`ses_configured` で判定）。**ログに出さない**（要件39）
    ses_smtp_host: str = ""
    ses_smtp_port: int = 587
    ses_smtp_username: str = ""
    ses_smtp_password: str = ""
    ses_smtp_timeout: float = 30.0
    ses_from_address: str = ""
    # メール内のリンクを組み立てるための絶対URL。同一オリジン配信のため
    # 他に「自分のURL」を持っておらず、ここでだけ明示する必要がある
    # （例: https://gtfs.example.jp）。
    public_base_url: str = ""

    # --- パスワードリセット ----------------------------------------------------
    password_reset_token_ttl_minutes: int = 60
    password_reset_max_requests: int = 3
    password_reset_window_minutes: int = 60

    # --- オンラインサインアップ ---------------------------------------------------
    # パスワードリセットより緩め（本人確認の緊急性が低いため。メールを
    # すぐ確認できない事情があっても24時間なら間に合う）。
    signup_token_ttl_minutes: int = 1440
    signup_max_requests: int = 3
    signup_window_minutes: int = 60

    # --- MFA (TOTP) ------------------------------------------------------------
    # TOTPシークレットの保管時暗号化キー（Fernet）。既定値は「見て分かる
    # placeholder」（`session_secret` と同じ理由）。production では
    # _check_consistency がこの値を拒否する。
    mfa_encryption_key: str = "dev_only_insecure_mfa_key_do_not_use_in_production"
    # ±1ステップ(30秒)のクロックドリフトを許容する
    mfa_totp_window: int = 1
    mfa_challenge_ttl_minutes: int = 5
    mfa_max_verify_attempts: int = 5
    mfa_recovery_code_count: int = 8
    # 「この端末を記憶する」の有効期間。ログイン画面でのオプトイン
    # （既定は記憶しない）。
    mfa_trust_device_days: int = 30
    mfa_trust_cookie_name: str = "gtfs_mfa_trust"
    # MFA を必須にするロール（カンマ区切り）。空なら全ロールで任意。
    # 例: MFA_REQUIRED_ROLES=admin,editor
    # 対象ロールは MFA 未設定でもログインできるが、MFA 設定 API と
    # /api/auth/me 以外の認証済み操作は 403 になる。
    mfa_required_roles: CsvList = Field(default_factory=list)

    # --- GTFSフィード有効期限 ----------------------------------------------------
    # feed_end_date がこの日数以内（経過後も含む）になったら、Project の
    # owner/editor とシステム管理者へ警告メールを送る。1つの有効期間につき
    # 1通（再取り込みで feed_end_date が変われば、新しい期限について改めて送る）。
    feed_expiry_warning_days: int = 30
    # rt-scheduler がこの日次チェックを実行する時刻（settings.tz）。
    feed_expiry_check_hour: int = 9

    # --- Job の滞留検知 ------------------------------------------------------
    # queued のままこの分数を超えた Job があれば `GET /api/health` を degraded
    # にする（外形監視が拾えるように）。running の取り残しはリース切れの回収
    # （job_lease）が扱うので、ここは「Worker に取り出されない」側だけを見る。
    # Worker の同時実行は 2 で、長い取り込みの後ろに並ぶのは正常なので余裕を持たせる。
    job_queue_stall_minutes: int = 30

    # --- バックアップの鮮度 ------------------------------------------------------
    # ops/backup/pg_dump.sh は外部転送まで成功したとき、file-store 直下の
    # `.backup-last-success` に完了時刻を書く。最後の成功からこの時間を超えたら
    # `GET /api/health` を degraded にし、外形監視（UptimeRobot）で気づけるようにする。
    # 0 は無効（開発環境など定期バックアップの無い環境）。本番は 26（毎晩 + 余裕）。
    backup_max_age_hours: int = 0

    # -------------------------------------------------------------------------
    @field_validator(
        "cors_allow_origins",
        "gtfs_allowed_private_hosts",
        "trusted_proxies",
        "mfa_required_roles",
        mode="before",
    )
    @classmethod
    def _split_csv(cls, value: object) -> object:
        """カンマ区切り文字列を list へ。空文字は空リストとして扱う。"""
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, value: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = value.upper()
        if upper not in allowed:
            raise ValueError(f"log_level must be one of {sorted(allowed)}")
        return upper

    @field_validator("public_base_url")
    @classmethod
    def _validate_public_base_url(cls, value: str) -> str:
        """設定ミス（区切りの誤字など）が、利用者への通知メールのリンクに
        そのまま使われてしまう事故が実際に起きたため、起動時に検知する。
        未設定（空文字）は許容する（メール送信自体は `ses_configured` が
        無効なら動かない）。"""
        if value and not value.startswith(("http://", "https://")):
            raise ValueError(
                "PUBLIC_BASE_URL は http:// または https:// で始まる絶対URLにしてください"
                f"（現在の値: {value!r}）"
            )
        return value

    @model_validator(mode="after")
    def _check_consistency(self) -> Settings:
        # Cookie セッションを使うため、ワイルドカード Origin と認証情報の併用を禁じる
        # （設計書 I-5）。設定ミスを起動時に落とす。
        if "*" in self.cors_allow_origins:
            raise ValueError(
                "cors_allow_origins に '*' は使えません。"
                "Cookie 認証と併用すると資格情報が任意オリジンへ渡ります。"
            )

        if self.app_env == "production":
            if _is_sample_secret(self.session_secret):
                raise ValueError(
                    "production では SESSION_SECRET に"
                    "サンプル値（dev_only / change_me）を使えません。"
                )
            if len(self.session_secret) < 32:
                raise ValueError("SESSION_SECRET は 32 文字以上にしてください。")
            if _is_sample_secret(self.mfa_encryption_key):
                raise ValueError(
                    "production では MFA_ENCRYPTION_KEY に"
                    "サンプル値（dev_only / change_me）を使えません。"
                )
            if len(self.mfa_encryption_key) < 32:
                raise ValueError("MFA_ENCRYPTION_KEY は 32 文字以上にしてください。")
            if self.session_secret.strip() == self.mfa_encryption_key.strip():
                raise ValueError(
                    "production では SESSION_SECRET と MFA_ENCRYPTION_KEY に同じ値を使えません。"
                )
            _check_database_password(self.database_url, "DATABASE_URL")
            _check_database_password(self.migration_database_url, "MIGRATION_DATABASE_URL")

        allowed_roles = {"admin", "editor", "viewer"}
        unknown_mfa_roles = set(self.mfa_required_roles) - allowed_roles
        if unknown_mfa_roles:
            raise ValueError(
                "MFA_REQUIRED_ROLES に未知のロールがあります: "
                f"{sorted(unknown_mfa_roles)}（許容: {sorted(allowed_roles)}）"
            )

        if self.routing_engine == "fake" and self.app_env == "production":
            raise ValueError("ROUTING_ENGINE=fake は開発・テスト専用です（道路形状に従いません）。")
        # graphhopper の API キーは利用者ごとの設定になったため、ここでは
        # 検査しない（`ROUTING_ENGINE=graphhopper` でも、鍵は各利用者が
        # アカウント設定画面で登録する。未登録の利用者には使わせないだけで、
        # 起動時に弾く必要はない）。

        return self

    # -------------------------------------------------------------------------
    @property
    def cookie_secure(self) -> bool:
        """Cookie の Secure 属性。未指定なら production でのみ有効にする。"""
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.is_production

    @property
    def argon2_memory_kib(self) -> int:
        return self.argon2_memory_mib * 1024

    @property
    def routing_configured(self) -> bool:
        """経路探索の仕組みそのものをシステムとして有効にしているか。

        未構成でもアプリは正常に動く。Shape の手動編集は経路探索に依存しない
        （設計書 H-1）。**利用者ごとの API キー設定は見ない**（`graphhopper`
        の場合、実際に使えるかはさらに利用者本人の鍵登録が要る）。
        """
        return self.routing_engine != "none"

    @property
    def reinfolib_configured(self) -> bool:
        """不動産情報ライブラリからのGISレイヤ自動取得が使える構成かどうか。

        未構成でもアプリは正常に動く。手動でのShapefileアップロードは
        これに依存しない。
        """
        return bool(self.reinfolib_api_key)

    @property
    def ses_configured(self) -> bool:
        """SES(SMTPインターフェース)経由のメール送信が使える構成かどうか。

        未構成でもアプリは正常に動く。管理者による手動パスワードリセット
        （`POST /api/users/{id}/password`）はこれに依存しない。
        """
        return bool(
            self.ses_smtp_host
            and self.ses_smtp_username
            and self.ses_smtp_password
            and self.ses_from_address
        )

    @property
    def recaptcha_configured(self) -> bool:
        """reCAPTCHA検証が使える構成かどうか。

        未構成でもアプリは正常に動く（ログイン・サインアップ・パスワード
        リセット要求のいずれもreCAPTCHAを要求しなくなるだけ）。
        """
        return bool(self.recaptcha_site_key and self.recaptcha_secret_key)

    @property
    def user_agent(self) -> str:
        """外部への HTTP リクエスト（GTFS フィード取得等）で送る User-Agent。

        `app_name` はメール件名・MFA の issuer 名など人が読む表示用の値
        （空白を含みうる）だが、User-Agent の product token（RFC 7231）は
        空白を含められない。表示用の値をそのまま送らないよう、ここで
        整形する。
        """
        return f"{self.app_name.replace(' ', '-')}/{self.app_version}"

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@functools.lru_cache(maxsize=1)
def get_settings() -> Settings:
    """設定のシングルトン。テストでは `get_settings.cache_clear()` を使う。"""
    return Settings()
