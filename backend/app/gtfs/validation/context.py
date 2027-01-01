"""Validation ルールが共有する文脈。"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import literal, select
from sqlalchemy.orm import Session

from app.gtfs.csv_reader import FileMeta
from app.gtfs.issues import IssueCollector
from app.gtfs.spec import FieldSpec, GtfsSpec
from app.gtfs.tables import get_table


@dataclass(slots=True)
class ValidationContext:
    session: Session
    dataset_id: int
    spec: GtfsSpec
    collector: IssueCollector
    # ZIP に含まれていたファイル名（Import 時のみ。再検証では dataset_files から復元）
    present_files: frozenset[str] = frozenset()
    # 取り込み時のファイルメタ（列構成・エンコーディング）
    file_metas: dict[str, FileMeta] = field(default_factory=dict)
    # 各テーブルの行数
    row_counts: dict[str, int] = field(default_factory=dict)
    # 取り込み元の仕様版（設計書 A-5-0）
    gtfs_jp_version: str | None = None
    # GTFS-JP 4.0 の「表現できない複雑な運賃のみ」の申告（fare_attributes 不要）
    fare_attributes_exempt: bool = False

    def has_rows(self, table: str) -> bool:
        return self.row_counts.get(table, 0) > 0

    def _scoped(self, table: str):  # type: ignore[no-untyped-def]
        """その表を Dataset で絞った SELECT の骨組み（無ければ None）。

        `stop_times` / `shape_points` は `dataset_id` を持たないので親を辿る
        （設計書 D-10）。`_files_with_rows` と同じ判断である。
        """
        info = get_table(table)
        if info is None:
            return None, None

        model = info.model
        if hasattr(model, "dataset_id"):
            return model, select(literal(1)).select_from(model).where(
                model.dataset_id == self.dataset_id
            )
        if info.parent_attr and info.parent_table:
            parent = get_table(info.parent_table)
            if parent is None:
                return None, None
            return model, (
                select(literal(1))
                .select_from(model)
                .join(parent.model, parent.model.pk == getattr(model, info.parent_attr))
                .where(parent.model.dataset_id == self.dataset_id)
            )
        return None, None

    def table_has_rows(self, table: str | None) -> bool:
        """**いま**行があるか（取り込み台帳ではなく DB を見る）。

        取り込み後に画面から行を足した場合、台帳の行数は 0 のままである。
        台帳だけを見ると「データ行がありません」が消えない。
        """
        if table is None:
            return False
        model, statement = self._scoped(table)
        if model is None or statement is None:
            return False
        return self.session.scalar(statement.limit(1)) is not None

    def column_has_values(self, table: str | None, field_spec: FieldSpec) -> bool:
        """その列に値が入っている行が 1 行でもあるか。

        **Export が書く列は「ある」列である。** 出力は値を持つ列を書き出すので
        （`writer/exporter._columns_with_values`）、取り込み時のヘッダだけを見ると
        「画面で設定したのに指摘が消えない」状態になる。判定を出力に合わせる。

        空文字は「無い」とみなす（Export も空だけの列は書かない）。
        """
        if table is None:
            return False
        model, statement = self._scoped(table)
        if model is None or statement is None:
            return False

        attr = field_spec.model_attr or field_spec.name
        column = getattr(model, attr, None)
        if column is None:
            return False

        # **空文字の除外は文字列の列だけ。** 数値や真偽値へ `!= ''` を投げると
        # PostgreSQL が型で落ちる（`smallint <> character varying`）
        conditions = [column.isnot(None)]
        try:
            if column.type.python_type is str:
                conditions.append(column != "")
        except NotImplementedError:
            # 型が Python 型を持たない列（geometry など）はそのまま
            pass

        return self.session.scalar(statement.where(*conditions).limit(1)) is not None

    def header_of(self, filename: str) -> frozenset[str]:
        meta = self.file_metas.get(filename)
        return frozenset(meta.header_columns) if meta else frozenset()
