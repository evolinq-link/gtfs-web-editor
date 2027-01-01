"""Validation の実行（設計書 A-5-5 / 12）。

プロファイルによってルールの集合が変わる。`international` では JP 固有ルールを
適用しない — 国際標準のフィードを扱うときに JP 固有 ERROR で埋もれないように
するためである。
"""

from __future__ import annotations

from collections.abc import Callable

from app.gtfs.validation import rules_jp, rules_logical, rules_structure
from app.gtfs.validation.codes import RULE_DESCRIPTIONS, Code
from app.gtfs.validation.context import ValidationContext
from app.logging import get_logger

logger = get_logger(__name__)

# ルールセットの版。過去の結果を後から解釈するために保存する（設計書 E-5）
VALIDATOR_VERSION = "1.1.0"

Rule = Callable[[ValidationContext], None]


def rules_for(profile: str) -> tuple[Rule, ...]:
    rules: list[Rule] = [
        *rules_structure.RULES,
        *rules_logical.RULES,
        rules_jp.check_shapes_required_for_continuous,
        rules_jp.check_networks_prohibited,
        rules_jp.check_levels_required_for_elevator,
    ]
    if profile in rules_jp.JP_PROFILES:
        rules.extend(rules_jp.RULES)
    return tuple(rules)


def run_validation(ctx: ValidationContext, *, checkpoint: Callable[[], None] | None = None) -> None:
    """すべてのルールを実行する。

    1 つのルールが例外を投げても他を止めない。Validation は「問題を洗い出す」
    処理なので、途中で止まると全体像が分からなくなる。失敗したルール自体を
    指摘として記録する。
    """
    for rule in rules_for(ctx.spec.profile):
        if checkpoint is not None:
            checkpoint()
        try:
            rule(ctx)
        except Exception:
            logger.exception(
                "validation rule failed",
                extra={"extra_fields": {"rule": rule.__name__, "profile": ctx.spec.profile}},
            )
            ctx.collector.warning(
                "VALIDATION_RULE_FAILED",
                f"検査 {rule.__name__} の実行に失敗しました。"
                "他の検査結果は有効です。管理者に連絡してください。",
            )


def describe_rules(profile: str) -> list[dict[str, str]]:
    """`GET /api/datasets/{id}/validation/rules` の応答（API 設計 5-4）。

    移行作業のチェックリスト UI でルールの意味を説明するために使う。
    """
    applicable = {rule.__name__ for rule in rules_for(profile)}
    jp_only = profile in rules_jp.JP_PROFILES

    entries: list[dict[str, str]] = []
    for code in Code:
        if code.value.startswith("JP_") and not jp_only:
            continue
        entries.append(
            {
                "code": code.value,
                "description": RULE_DESCRIPTIONS.get(code, ""),
            }
        )

    logger.debug(
        "described validation rules",
        extra={"extra_fields": {"profile": profile, "rules": len(applicable)}},
    )
    return entries
