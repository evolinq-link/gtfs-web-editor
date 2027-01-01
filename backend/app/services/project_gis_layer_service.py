"""Project 単位の GIS分析レイヤ表示設定(Basicプランでのみ意味を持つ)。

`gis_features` 自体は全国共通の参照データで Project に属さない。ここで
扱うのは「どの種別を」「どの都道府県まで」「(メッシュ系は)どの矩形まで」
有効にするか、という Project ごとの薄い設定だけである。地図配信は
`gis_layer_service.py` がこの設定と地図の bbox の両方で絞り込む。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import ValidationError
from app.models.gis_layer import GIS_LAYER_TYPES, ProjectGisLayer
from app.models.project import Project
from app.models.user import User
from app.services import audit_service
from app.services.gis_import_service import validate_layer_type, validate_prefecture_code


def _validate_bbox(bbox: dict[str, float] | None) -> None:
    if bbox is None:
        return
    if bbox["min_lon"] > bbox["max_lon"] or bbox["min_lat"] > bbox["max_lat"]:
        raise ValidationError(
            "bbox の最小値が最大値を超えています。", details={"field": "bbox", "value": bbox}
        )


def get_layers(session: Session, project: Project) -> list[ProjectGisLayer]:
    """7種別ぶんの設定を返す。行が無い種別は既定値(無効)として補う。"""
    existing = {
        row.layer_type: row
        for row in session.scalars(
            select(ProjectGisLayer).where(ProjectGisLayer.project_id == project.id)
        )
    }
    return [
        existing.get(
            layer_type,
            ProjectGisLayer(
                project_id=project.id, layer_type=layer_type, enabled=False, prefecture_codes=[]
            ),
        )
        for layer_type in GIS_LAYER_TYPES
    ]


def update_layer(
    session: Session,
    project: Project,
    layer_type: str,
    *,
    enabled: bool,
    prefecture_codes: list[str],
    bbox: dict[str, float] | None,
    actor: User,
) -> ProjectGisLayer:
    validate_layer_type(layer_type)
    for code in prefecture_codes:
        validate_prefecture_code(code)
    _validate_bbox(bbox)

    row = session.scalar(
        select(ProjectGisLayer).where(
            ProjectGisLayer.project_id == project.id, ProjectGisLayer.layer_type == layer_type
        )
    )
    before_snapshot = _audit_snapshot(row) if row is not None else None
    if row is None:
        row = ProjectGisLayer(project_id=project.id, layer_type=layer_type, created_by=actor.id)
        session.add(row)

    row.enabled = enabled
    # 重複・順序を気にせず一定の形で保存する(比較・表示を安定させる)
    row.prefecture_codes = sorted(set(prefecture_codes))
    row.bbox = bbox
    row.updated_by = actor.id
    session.flush()

    before, after = audit_service.changed_fields(before_snapshot or {}, _audit_snapshot(row))
    if after:
        audit_service.record(
            session,
            action="UPDATE" if before_snapshot is not None else "CREATE",
            actor=actor,
            project_id=project.id,
            entity_type="project_gis_layers",
            entity_id=row.id,
            summary=f"GIS分析レイヤ {layer_type} の表示設定を変更",
            before=before if before_snapshot is not None else None,
            after=after,
        )
    return row


def _audit_snapshot(row: ProjectGisLayer) -> dict[str, object]:
    return {
        "enabled": row.enabled,
        "prefecture_codes": row.prefecture_codes,
        "bbox": row.bbox,
    }


def enabled_layer_types(project_layers: list[ProjectGisLayer]) -> list[str]:
    """有効化されている種別のみ(フロントの初期表示・地図配信の両方で使う)。"""
    return [layer.layer_type for layer in project_layers if layer.enabled]


__all__ = ["enabled_layer_types", "get_layers", "update_layer"]
