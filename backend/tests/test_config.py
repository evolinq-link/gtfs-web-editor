"""設定のテスト。

設定ミスは起動時に落とす方針なので、その境界をテストで固定する。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings, get_settings

ENV_EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"
VALID_SESSION_SECRET = "prod-session-secret-0123456789abcdef"
VALID_MFA_KEY = "prod-mfa-key-0123456789abcdefghijk"
VALID_DATABASE_URL = "postgresql+psycopg://gtfs:strong-db-password@postgres:5432/gtfs"


def _read_env_example() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _production(**overrides: object) -> Settings:
    params: dict[str, object] = {
        "app_env": "production",
        "session_secret": VALID_SESSION_SECRET,
        "mfa_encryption_key": VALID_MFA_KEY,
        "database_url": VALID_DATABASE_URL,
        "migration_database_url": "",
    }
    params.update(overrides)
    return Settings(**params)


def test_csv_env_is_split_into_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", "https://a.example, https://b.example")
    get_settings.cache_clear()

    assert get_settings().cors_allow_origins == ["https://a.example", "https://b.example"]


def test_empty_csv_env_is_empty_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", "")
    get_settings.cache_clear()

    assert get_settings().cors_allow_origins == []


def test_wildcard_cors_is_rejected() -> None:
    """Cookie 認証と '*' の併用を禁じる（設計書 I-5）。"""
    with pytest.raises(ValueError, match="cors_allow_origins"):
        Settings(cors_allow_origins=["*"])


def test_production_requires_real_session_secret() -> None:
    with pytest.raises(ValueError, match="SESSION_SECRET"):
        _production(session_secret="dev_only_insecure_secret")


def test_production_rejects_short_session_secret() -> None:
    with pytest.raises(ValueError, match="32 文字以上"):
        _production(session_secret="too-short")


def test_production_requires_real_mfa_encryption_key() -> None:
    with pytest.raises(ValueError, match="MFA_ENCRYPTION_KEY"):
        _production(mfa_encryption_key="dev_only_insecure_mfa_key")


def test_production_rejects_short_mfa_encryption_key() -> None:
    with pytest.raises(ValueError, match="32 文字以上"):
        _production(mfa_encryption_key="too-short")


def test_production_rejects_env_example_values() -> None:
    values = _read_env_example()

    with pytest.raises(ValueError) as exc_info:
        Settings(
            app_env="production",
            session_secret=values["SESSION_SECRET"],
            mfa_encryption_key=values["MFA_ENCRYPTION_KEY"],
            database_url=values["DATABASE_URL"],
            migration_database_url="",
        )

    message = str(exc_info.value)
    assert values["SESSION_SECRET"] not in message
    assert values["MFA_ENCRYPTION_KEY"] not in message
    assert values["DATABASE_URL"] not in message


@pytest.mark.parametrize(
    "value", ["  Change_Me_SECRET_abcdefghijklmnopqrstuvwxyz", "DEV_ONLY_secret"]
)
def test_production_rejects_placeholder_session_secret_case_insensitively(value: str) -> None:
    with pytest.raises(ValueError, match="SESSION_SECRET") as exc_info:
        _production(session_secret=value)

    assert value not in str(exc_info.value)


@pytest.mark.parametrize(
    "value", [" change_me_mfa_key_abcdefghijklmnopqrstuvwxyz", "Dev_Only_mfa_key"]
)
def test_production_rejects_placeholder_mfa_key_case_insensitively(value: str) -> None:
    with pytest.raises(ValueError, match="MFA_ENCRYPTION_KEY") as exc_info:
        _production(mfa_encryption_key=value)

    assert value not in str(exc_info.value)


def test_production_rejects_same_session_and_mfa_secret() -> None:
    with pytest.raises(ValueError, match="同じ値"):
        _production(session_secret=VALID_SESSION_SECRET, mfa_encryption_key=VALID_SESSION_SECRET)


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql+psycopg://gtfs@postgres:5432/gtfs",
        "postgresql+psycopg://gtfs:gtfs@postgres:5432/gtfs",
        "postgresql+psycopg://gtfs:change_me_in_production@postgres:5432/gtfs",
        "postgresql+psycopg://gtfs:change%5Fme_secret@postgres:5432/gtfs",
    ],
)
def test_production_rejects_sample_database_password(database_url: str) -> None:
    with pytest.raises(ValueError, match="DATABASE_URL") as exc_info:
        _production(database_url=database_url)

    assert database_url not in str(exc_info.value)


def test_production_rejects_sample_migration_database_password() -> None:
    url = "postgresql+psycopg://gtfs:change_me_secret@postgres:5432/gtfs"

    with pytest.raises(ValueError, match="MIGRATION_DATABASE_URL") as exc_info:
        _production(migration_database_url=url)

    assert url not in str(exc_info.value)


def test_production_accepts_valid_settings() -> None:
    settings = _production()

    assert settings.is_production is True


def test_development_accepts_env_example_values() -> None:
    values = _read_env_example()

    settings = Settings(
        app_env="development",
        session_secret=values["SESSION_SECRET"],
        mfa_encryption_key=values["MFA_ENCRYPTION_KEY"],
        database_url=values["DATABASE_URL"],
    )

    assert settings.is_production is False


def test_ses_configured_property() -> None:
    """すべて明示的に渡す（`Settings()` 単体だと、実行環境の実際の
    SES_* 環境変数が漏れ込んで判定が不安定になる。`test_routing_configured_property`
    が `routing_engine` を明示するのと同じ理由）。"""
    assert (
        Settings(
            ses_smtp_host="",
            ses_smtp_username="",
            ses_smtp_password="",
            ses_from_address="",
        ).ses_configured
        is False
    )
    assert (
        Settings(
            ses_smtp_host="email-smtp.ap-northeast-1.amazonaws.com",
            ses_smtp_username="smtp-user",
            ses_smtp_password="smtp-pass",
            ses_from_address="a@example.jp",
        ).ses_configured
        is True
    )


def test_routing_configured_property() -> None:
    """`routing_configured` は機能が有効かどうかだけを見る（利用者ごとの
    API キーの有無は関知しない。`get_routing_adapter` 側の責務）。"""
    assert Settings(routing_engine="none").routing_configured is False
    assert Settings(routing_engine="graphhopper").routing_configured is True


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ValueError, match="log_level"):
        Settings(log_level="VERBOSE")


def test_log_level_is_normalized_to_upper() -> None:
    assert Settings(log_level="debug").log_level == "DEBUG"


def test_public_base_url_empty_is_allowed() -> None:
    """未設定（メール送信機能自体が無効）は許容する。"""
    assert Settings(public_base_url="").public_base_url == ""


def test_public_base_url_accepts_http_and_https() -> None:
    assert (
        Settings(public_base_url="http://localhost:5173").public_base_url == "http://localhost:5173"
    )
    assert (
        Settings(public_base_url="https://gtfs.example.jp").public_base_url
        == "https://gtfs.example.jp"
    )


def test_public_base_url_rejects_malformed_value() -> None:
    """`.env` の区切り誤字（`gtfs@example.jp` のように `.` が `@` になる等）が
    そのまま利用者へのメールリンクに使われた実インシデントの再発防止。"""
    with pytest.raises(ValueError, match="PUBLIC_BASE_URL"):
        Settings(public_base_url="gtfs@example.jp")


def test_gtfs_limits_have_safe_defaults() -> None:
    settings = Settings()

    assert settings.gtfs_max_upload_size == 512 * 1024 * 1024
    assert settings.gtfs_max_extracted_size == 2 * 1024 * 1024 * 1024
    assert settings.gtfs_max_entries == 200
    assert settings.gtfs_max_compression_ratio == 200
