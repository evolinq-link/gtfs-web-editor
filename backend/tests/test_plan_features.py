"""`app/security/plan_features.py` の単体テスト(料金プラン free/basic 対応)。

`tests/test_project_scope.py` が役割(owner/editor/viewer)の軸を直接
テストするのに対し、ここでは独立のもう1つの軸(プラン)を直接叩く。
HTTP 経由の統合的な確認は `tests/test_plan_gating.py` で行う。
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.models.project import Project
from app.security.plan_features import PlanFeature, has_plan_feature, plan_feature_flags
from tests.conftest import requires_db
from tests.factories import make_project, make_user

pytestmark = requires_db


@pytest.fixture
def free_project(db_session: Session) -> Project:
    return make_project(db_session, name="plan_features free", plan="free")


@pytest.fixture
def basic_project(db_session: Session) -> Project:
    return make_project(db_session, name="plan_features basic", plan="basic")


def test_free_plan_has_route_shape_but_not_gis_analysis(
    db_session: Session, free_project: Project
) -> None:
    user = make_user(db_session, username="plan_flags_free_user", is_system_admin=False)
    db_session.commit()

    assert has_plan_feature(free_project, PlanFeature.ROUTE_SHAPE, user=user) is True
    assert has_plan_feature(free_project, PlanFeature.GIS_ANALYSIS, user=user) is False


def test_basic_plan_has_both_features(db_session: Session, basic_project: Project) -> None:
    user = make_user(db_session, username="plan_flags_basic_user", is_system_admin=False)
    db_session.commit()

    assert has_plan_feature(basic_project, PlanFeature.ROUTE_SHAPE, user=user) is True
    assert has_plan_feature(basic_project, PlanFeature.GIS_ANALYSIS, user=user) is True


def test_system_admin_bypasses_free_plan(db_session: Session, free_project: Project) -> None:
    """全事業者を横断できる運用者は、個々の Project の課金状態に縛られない。

    `GIS_ANALYSIS`で確認する(`ROUTE_SHAPE`は free でも通るようになったため、
    bypass 無しでも True になってしまい、この経路を検証できない)。"""
    admin = make_user(db_session, username="plan_flags_admin", role="admin", is_system_admin=True)
    db_session.commit()

    assert has_plan_feature(free_project, PlanFeature.GIS_ANALYSIS, user=admin) is True


def test_plan_feature_flags_shape_for_free(db_session: Session, free_project: Project) -> None:
    user = make_user(db_session, username="plan_flags_free_shape", is_system_admin=False)
    db_session.commit()

    flags = plan_feature_flags(free_project, user=user)
    assert flags == {"route_shape": True, "gis_analysis": False}


def test_plan_feature_flags_shape_for_basic(db_session: Session, basic_project: Project) -> None:
    user = make_user(db_session, username="plan_flags_basic_shape", is_system_admin=False)
    db_session.commit()

    flags = plan_feature_flags(basic_project, user=user)
    assert flags == {"route_shape": True, "gis_analysis": True}
