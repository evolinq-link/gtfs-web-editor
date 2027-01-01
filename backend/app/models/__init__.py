"""モデルの集約。

**Alembic の autogenerate はここで import されたモデルしか見ない。**
新しいモデルを追加したら必ずここへ足す。忘れると Migration が生成されず、
`alembic check` も差分を検出しない（テーブルが metadata に存在しないため）。
"""

from __future__ import annotations

# 編集のたびに Dataset の有効期間を追従させる flush フックを登録する（import の副作用）。
from app.models import feed_period as _feed_period  # noqa: F401
from app.models.base import Base
from app.models.dataset import Dataset, DatasetFile
from app.models.diff import DiffEntry, DiffSet
from app.models.export import Export
from app.models.gis_layer import (
    GIS_LAYER_GEOMETRY_KIND,
    GIS_LAYER_TYPES,
    GisFeature,
    GisImportBatch,
    ProjectGisLayer,
)
from app.models.gtfs import (
    Agency,
    Attribution,
    Calendar,
    CalendarDate,
    FareAttribute,
    FareRule,
    FeedInfo,
    Frequency,
    JpAgencyInfo,
    JpOffice,
    JpPattern,
    JpRouteInfo,
    Level,
    Pathway,
    Route,
    Service,
    Shape,
    ShapePoint,
    Stop,
    StopTime,
    Transfer,
    Translation,
    Trip,
)
from app.models.operations import AppSetting, AuditLog, Job
from app.models.project import PROJECT_PLANS, Project, ProjectAgencyProfile
from app.models.project_member import PROJECT_ROLES, ProjectMember
from app.models.user import (
    ROLES,
    MfaRecoveryCode,
    MfaTrustedDevice,
    PasswordResetToken,
    SignupRequest,
    User,
    UserSession,
)
from app.models.validation import ValidationIssue, ValidationRun

__all__ = [
    "GIS_LAYER_GEOMETRY_KIND",
    "GIS_LAYER_TYPES",
    "PROJECT_PLANS",
    "PROJECT_ROLES",
    "ROLES",
    "Agency",
    "AppSetting",
    "Attribution",
    "AuditLog",
    "Base",
    "Calendar",
    "CalendarDate",
    "Dataset",
    "DatasetFile",
    "DiffEntry",
    "DiffSet",
    "Export",
    "FareAttribute",
    "FareRule",
    "FeedInfo",
    "Frequency",
    "GisFeature",
    "GisImportBatch",
    "Job",
    "JpAgencyInfo",
    "JpOffice",
    "JpPattern",
    "JpRouteInfo",
    "Level",
    "MfaRecoveryCode",
    "MfaTrustedDevice",
    "PasswordResetToken",
    "Pathway",
    "Project",
    "ProjectAgencyProfile",
    "ProjectGisLayer",
    "ProjectMember",
    "Route",
    "Service",
    "Shape",
    "ShapePoint",
    "SignupRequest",
    "Stop",
    "StopTime",
    "Transfer",
    "Translation",
    "Trip",
    "User",
    "UserSession",
    "ValidationIssue",
    "ValidationRun",
]
