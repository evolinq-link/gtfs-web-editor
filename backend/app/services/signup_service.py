"""オンラインサインアップ（公開・誰でも登録可能）。

セルフサービス パスワードリセット（`password_reset_service.py`）と同じ2段階
（`request_signup` → `confirm_signup`）・同じセキュリティ方針（トークンは
ハッシュのみ保存、応答は常に同一でメール列挙を防止、レート制限は実在確認
より前）を踏襲する。異なるのはこの時点でまだ `User` が存在しないことと、
確認完了時に `User` 単体ではなく `User` + 空の `Project` + `ProjectMember`
（owner）をまとめて作る点である。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ValidationError
from app.logging import get_logger
from app.models.user import SignupRequest, User
from app.repositories import project_repository, user_repository
from app.security.passwords import hash_password, validate_password_strength
from app.security.rate_limit import check_rate_limit, signup_rate_limit_key
from app.security.tokens import generate_token, hash_token
from app.services import audit_service, project_member_service, project_service, user_service

logger = get_logger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def request_signup(session: Session, *, email: str, ip_address: str | None) -> str | None:
    """サインアップを要求する。

    戻り値は「確認メールを送るべきか」を呼び出し側(Celeryタスクを積む router)
    へ伝えるためのものであり、HTTP応答には使わない。**応答は常に同一にする**
    （メールアドレスの存在有無を漏らさない。`password_reset_service.request_reset`
    と同じ哲学）。

    レート制限は既存アカウントの確認より前に行う（同じ理由: 存在確認自体を
    無制限に試行できる穴を作らない）。
    """
    settings = get_settings()
    rate_key = signup_rate_limit_key(email, ip_address)
    check_rate_limit(
        rate_key,
        limit=settings.signup_max_requests,
        window_seconds=settings.signup_window_minutes * 60,
    )

    existing = user_repository.get_by_email(session, email)
    if existing is not None:
        # 既にアカウントがあるメールアドレスでの再サインアップは、トークンを
        # 発行しない（新しいアカウントを作る話ではないため）。応答は変えない。
        # **無効化されたアカウントも同じ。** 発行すると、メールのリンクから最後まで
        # 進んだところで「使われています」で失敗する。復帰は管理者の再有効化で行う。
        logger.info(
            "signup requested: email already has an account",
            extra={"extra_fields": {"ip": ip_address}},
        )
        return None

    token = generate_token()
    now = _now()
    session.add(
        SignupRequest(
            email=email,
            token_hash=hash_token(token),
            expires_at=now + timedelta(minutes=settings.signup_token_ttl_minutes),
            ip_address=ip_address,
        )
    )
    session.flush()

    logger.info("signup token issued", extra={"extra_fields": {"ip": ip_address}})
    return token


def build_signup_verification_email(email: str, token: str) -> tuple[str, str]:
    """メールの件名・本文を組み立てる。`app.jobs.tasks` から呼ぶ。

    `password_reset_service.build_reset_email` と同じ形（`public_base_url` で
    絶対URLを組み立てる）。
    """
    settings = get_settings()
    confirm_url = f"{settings.public_base_url.rstrip('/')}/signup/confirm?token={token}"
    subject = f"【{settings.app_name}】メールアドレスの確認"
    hours = settings.signup_token_ttl_minutes // 60
    body = (
        "ご登録ありがとうございます。\n\n"
        f"以下のリンクから{hours}時間以内に登録を完了してください。\n\n"
        f"{confirm_url}\n\n"
        "このメールに心当たりが無い場合は、何もせずこのメールを破棄してください。"
        "アカウントは作成されません。\n"
    )
    return subject, body


def _unique_project_name(session: Session, organization_name: str) -> str:
    """組織名はほかの Project と重複してもよい(同名の事業者は実在しうる)ので、
    衝突したときだけ連番を付けて Project.name の一意制約を満たす。ユーザーが
    重複を気にする必要はない。"""
    name = organization_name
    suffix = 2
    while project_repository.get_by_name(session, name) is not None:
        name = f"{organization_name} ({suffix})"
        suffix += 1
    return name


def confirm_signup(
    session: Session, *, token: str, username: str, password: str, organization_name: str
) -> User:
    """トークンを検証し、User・空のProject・ProjectMember(owner)をまとめて作る。"""
    signup_request = session.scalars(
        select(SignupRequest).where(SignupRequest.token_hash == hash_token(token))
    ).one_or_none()

    if signup_request is None or signup_request.used_at is not None:
        raise ValidationError(
            "このリンクは無効です。もう一度サインアップをお試しください。",
            details=[
                {"field": "token", "code": "SIGNUP_TOKEN_INVALID", "message": "無効なトークン"}
            ],
        )

    if signup_request.expires_at <= _now():
        raise ValidationError(
            "このリンクの有効期限が切れています。もう一度サインアップをお試しください。",
            details=[{"field": "token", "code": "SIGNUP_TOKEN_EXPIRED", "message": "期限切れ"}],
        )

    # 受付後にアカウントができた（または古い版で無効アカウント宛てに発行した）
    # トークン。`ensure_unique` の 409 は既存ユーザーの id を返すので、ここで止める。
    # リンクを受け取れた人はそのメールの持ち主なので、登録済みであることは伝えてよい。
    if user_repository.get_by_email(session, signup_request.email) is not None:
        signup_request.used_at = _now()
        session.flush()
        raise ValidationError(
            "このメールアドレスには既にアカウントがあります。ログインするか、"
            "ログインできない場合は管理者に連絡してください。",
            details=[
                {
                    "field": "token",
                    "code": "SIGNUP_EMAIL_REGISTERED",
                    "message": "登録済みのメールアドレス",
                }
            ],
        )

    validate_password_strength(password)
    user_service.ensure_unique(session, username=username, email=signup_request.email)

    user = user_repository.add(
        session,
        User(
            username=username,
            email=signup_request.email,
            password_hash=hash_password(password),
            role="viewer",
            is_active=True,
            is_system_admin=False,
        ),
    )

    # 本人の登録なので、操作者は作られたユーザー自身とする
    audit_service.record(
        session,
        action="CREATE",
        actor=user,
        entity_type="users",
        entity_id=user.id,
        summary=f"ユーザー「{user.username}」がオンラインで登録",
        after={"role": user.role},
    )

    project_name = _unique_project_name(session, organization_name)
    project = project_service.create_project(
        session, name=project_name, description=None, actor=user
    )
    project_member_service.add_member(session, project, user_id=user.id, role="owner", actor=user)

    signup_request.used_at = _now()
    session.flush()

    logger.info(
        "signup completed",
        extra={"extra_fields": {"user_id": user.id, "project_id": project.id}},
    )
    return user
