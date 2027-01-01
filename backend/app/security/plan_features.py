"""料金プラン(free/basic)による機能の判定。

`project_scope.py` が持つ役割(owner/editor/viewer)の軸とは**独立の別の軸**。
あえて別ファイルにしているのは、この2つを1つの判定関数に混ぜると
「role が足りないのか plan が足りないのか」が呼び出し側から読み取れなく
なるためである。
"""

from __future__ import annotations

from enum import StrEnum

from app.models.project import Project
from app.models.user import User


class PlanFeature(StrEnum):
    """free/basic のどちらで有効かはプランごとに異なる機能。

    `ROUTE_SHAPE`(経路探索)は free でも使える。`GIS_ANALYSIS` のみ
    basic プラン限定。
    """

    ROUTE_SHAPE = "route_shape"
    GIS_ANALYSIS = "gis_analysis"


PLAN_FEATURES: dict[str, frozenset[PlanFeature]] = {
    "free": frozenset({PlanFeature.ROUTE_SHAPE}),
    "basic": frozenset({PlanFeature.ROUTE_SHAPE, PlanFeature.GIS_ANALYSIS}),
}


def has_plan_feature(project: Project, feature: PlanFeature, *, user: User) -> bool:
    """この Project でこの機能が有効か。

    システム管理者は Project の実際の plan に関わらず常に true にする
    （`project_scope.has_project_permission` が `is_system_admin` を
    バイパスするのと同じ理由 — 全事業者を横断できる運用者が、個々の
    Project の課金状態によって機能を制限される理由がない）。
    """
    if user.is_system_admin:
        return True
    return feature in PLAN_FEATURES.get(project.plan, frozenset())


def plan_feature_flags(project: Project, *, user: User) -> dict[str, bool]:
    """`ProjectRead`/`DatasetRead` の `plan_features` フィールド用。"""
    return {feature.value: has_plan_feature(project, feature, user=user) for feature in PlanFeature}


__all__ = ["PLAN_FEATURES", "PlanFeature", "has_plan_feature", "plan_feature_flags"]
