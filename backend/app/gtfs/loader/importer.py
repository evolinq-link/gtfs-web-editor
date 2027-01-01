"""GTFS ZIP を DB へ積み込む（設計書 G-1）。

方式は plan.py の冒頭に記した通り「Python 側で参照解決して最終テーブルへ
直接 COPY」である。

処理の流れ:
  1. ZIP のエントリを列挙し、既知 / 未知に分ける
  2. trips / routes のヘッダを覗いて仕様版を判定する
  3. 依存順（spec の IMPORT_ORDER）にファイルを読み、COPY する
     - 親を読んだ直後に `(gtfs_id → pk)` の辞書を作る
     - 子の参照はその辞書で解決し、解決できなければ `raw_*_id` へ退避する
  4. dataset_files を記録し、Dataset のメタ（版・行数・有効期間）を更新する
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.gtfs.csv_reader import FileMeta, GtfsCsvFile
from app.gtfs.issues import IssueCollector
from app.gtfs.loader.copy_writer import as_jsonb, copy_rows
from app.gtfs.loader.values import ValueParser
from app.gtfs.spec import GtfsSpec, get_spec
from app.gtfs.spec.definitions import CEMV_SUPPORT_VALUES
from app.gtfs.validation.codes import Code
from app.gtfs.version_detect import VersionDetection, detect_version
from app.integrations.archive import SafeZipArchive
from app.logging import get_logger

logger = get_logger(__name__)

ProgressCallback = Callable[[str, int], None]

# 同一 Trip 内の stop_sequence 重複検出に使うビット幅。
# stop_sequence は 20bit（約 100 万）まで想定する。
_SEQ_BITS = 20

# Shape の簡略化の許容誤差（度）。約 20m 相当（日本の緯度で 0.0002度 ≒ 22m）。
# 広域表示で形が分かる程度に落とす値であり、**編集や Export には使わない**
# （真実は shape_points 側 / 設計書 D-8）。
SIMPLIFY_TOLERANCE_DEG = 0.0002


@dataclass(slots=True)
class ImportResult:
    version: VersionDetection
    row_counts: dict[str, int] = field(default_factory=dict)
    file_metas: dict[str, FileMeta] = field(default_factory=dict)
    unknown_files: list[str] = field(default_factory=list)
    feed_start_date: date | None = None
    feed_end_date: date | None = None
    has_passthrough_extensions: bool = False


class GtfsImporter:
    def __init__(
        self,
        session: Session,
        *,
        dataset_id: int,
        archive: SafeZipArchive,
        collector: IssueCollector,
        profile: str = "gtfs_jp_4",
        progress: ProgressCallback | None = None,
    ) -> None:
        self._session = session
        self._dataset_id = dataset_id
        self._archive = archive
        self._collector = collector
        self._spec: GtfsSpec = get_spec(profile)
        self._progress = progress or (lambda step, percent: None)

        self._present = frozenset(archive.entry_names())
        self._known = self._spec.known_filenames()

        # (gtfs_id → pk) の辞書。親を読んだ直後に作る。
        self._ids: dict[str, dict[str, int]] = {}
        self._result = ImportResult(version=VersionDetection("unknown", "", False))

    # =========================================================================
    def run(self) -> ImportResult:
        self._result.unknown_files = sorted(self._present - self._known)
        self._result.has_passthrough_extensions = bool(self._result.unknown_files)

        self._detect_version()

        steps: list[tuple[str, Callable[[], None]]] = [
            ("feed_info", self._load_feed_info),
            ("agency", self._load_agency),
            ("agency_jp", self._load_agency_jp),
            ("levels", self._load_levels),
            ("stops", self._load_stops),
            ("pathways", self._load_pathways),
            ("routes", self._load_routes),
            ("routes_jp", self._load_routes_jp),
            ("services / calendar", self._load_services),
            ("shapes", self._load_shapes),
            ("office_jp", self._load_office_jp),
            ("pattern_jp", self._load_pattern_jp),
            ("trips", self._load_trips),
            ("stop_times", self._load_stop_times),
            ("frequencies", self._load_frequencies),
            ("transfers", self._load_transfers),
            ("fare_attributes", self._load_fare_attributes),
            ("fare_rules", self._load_fare_rules),
            ("translations", self._load_translations),
            ("licenses", self._load_licenses),
            ("attributions", self._load_attributions),
        ]

        for index, (label, loader) in enumerate(steps):
            # 全体の 10〜85% を積み込みに割り当てる（残りは Validation）
            percent = 10 + int(75 * index / len(steps))
            self._progress(f"{label} を取り込み中", percent)
            loader()

        self._progress("参照を解決中", 86)
        self._resolve_parent_stations()
        self._finalize_shapes()
        self._derive_feed_period()

        return self._result

    # =========================================================================
    # ファイル読み取りの共通処理
    # =========================================================================
    def _open(self, filename: str) -> GtfsCsvFile | None:
        """ファイルを開く。存在しなければ None。メタ情報を記録する。"""
        if filename not in self._present:
            return None

        file_spec = self._spec.get_file(filename)
        known_columns = frozenset(file_spec.field_names()) if file_spec else frozenset()

        data = self._archive.read(filename)
        csv_file = GtfsCsvFile(filename, data, known_columns=known_columns)
        self._result.file_metas[filename] = csv_file.meta

        if csv_file.meta.encoding == "cp932":
            self._collector.warning(
                Code.NON_UTF8_ENCODING,
                f"{filename} は CP932（Shift_JIS）として読み込みました。"
                "GTFS は UTF-8 を規定しています。",
                filename=filename,
            )

        for column in csv_file.meta.duplicate_columns:
            self._collector.error(
                Code.DUPLICATE_COLUMN,
                f"{filename} に同じ列名が複数あります: {column}",
                filename=filename,
                column_name=column,
            )

        for column in csv_file.meta.unknown_columns:
            self._collector.info(
                Code.UNKNOWN_COLUMN,
                f"{filename} の {column} は仕様に無い列です。値は保持します。",
                filename=filename,
                column_name=column,
            )

        return csv_file

    def _report_malformed(self, meta: FileMeta) -> None:
        for line in meta.malformed_lines:
            self._collector.error(
                Code.MALFORMED_ROW,
                f"{meta.filename} の {line} 行目は列数がヘッダと一致しません。",
                filename=meta.filename,
                line_number=line,
            )

    def _copy(self, table: str, columns: Sequence[str], rows: Iterator[Sequence[Any]]) -> int:
        count = copy_rows(self._session, table, columns, rows)
        if count:
            self._result.row_counts[table] = self._result.row_counts.get(table, 0) + count
        return count

    def _build_ids(self, table: str, id_column: str, *, key: str | None = None) -> None:
        """`(gtfs_id → pk)` の辞書を作る。

        COPY は RETURNING を使えないため、投入後に SELECT で引く。
        親テーブルは Dataset 内で数千〜数万件なのでコストは無視できる。
        """
        rows = self._session.execute(
            text(f"SELECT {id_column}, pk FROM {table} WHERE dataset_id = :ds"),  # noqa: S608
            {"ds": self._dataset_id},
        ).all()
        self._ids[key or table] = {str(row[0]): int(row[1]) for row in rows if row[0] is not None}

    def _lookup(
        self,
        map_name: str,
        value: str | None,
        *,
        code: Code,
        filename: str,
        line: int,
        column: str,
        table: str,
        gtfs_id: str | None,
        required: bool = True,
    ) -> tuple[int | None, str | None]:
        """参照を解決する。戻り値は `(pk, 未解決なら元の文字列)`。

        解決できない場合に例外を投げず `raw_*_id` へ退避するのが要点である
        （設計書 D-1 原則2）。壊れたフィードも読み取り専用で確認できるようにする。
        """
        if value is None:
            return None, None

        pk = self._ids.get(map_name, {}).get(value)
        if pk is not None:
            return pk, None

        if required:
            self._collector.error(
                code,
                f"{filename}: {column} = {value!r} が {map_name} に存在しません。",
                filename=filename,
                line_number=line,
                column_name=column,
                entity_table=table,
                entity_gtfs_id=gtfs_id,
            )
        return None, value

    def _dedupe(
        self, seen: set[str], value: str | None, *, filename: str, line: int, column: str
    ) -> bool:
        """ID の重複を検出する。重複なら True（その行を捨てる）。

        UNIQUE 制約に任せると COPY 全体が失敗するため、Python 側で弾く。
        """
        if value is None:
            return False
        if value in seen:
            self._collector.error(
                Code.DUPLICATE_ID,
                f"{filename}: {column} = {value!r} が重複しています。最初の行のみ取り込みます。",
                filename=filename,
                line_number=line,
                column_name=column,
            )
            return True
        seen.add(value)
        return False

    # =========================================================================
    def _detect_version(self) -> None:
        """trips / routes のヘッダを覗いて版を判定する（設計書 G-1）。"""
        trips_columns: frozenset[str] = frozenset()
        routes_columns: frozenset[str] = frozenset()

        for filename, target in (("trips.txt", "trips"), ("routes.txt", "routes")):
            if filename not in self._present:
                continue
            data = self._archive.read(filename)
            with GtfsCsvFile(filename, data, known_columns=frozenset()) as probe:
                columns = frozenset(probe.meta.header_columns)
            if target == "trips":
                trips_columns = columns
            else:
                routes_columns = columns

        detection = detect_version(
            filenames=self._present,
            trips_columns=trips_columns,
            routes_columns=routes_columns,
        )
        self._result.version = detection

        logger.info(
            "gtfs version detected",
            extra={
                "extra_fields": {
                    "version": detection.version,
                    "confident": detection.confident,
                }
            },
        )

    # =========================================================================
    # 各ファイル
    # =========================================================================
    def _load_feed_info(self) -> None:
        csv_file = self._open("feed_info.txt")
        if csv_file is None:
            return

        parser = ValueParser("feed_info.txt", self._collector, table="feed_info")
        columns = [
            "dataset_id",
            "feed_publisher_name",
            "feed_publisher_url",
            "feed_lang",
            "default_lang",
            "feed_start_date",
            "feed_end_date",
            "feed_version",
            "feed_contact_email",
            "feed_contact_url",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    parser.at(row.line_number)
                    values = row.values
                    yield (
                        self._dataset_id,
                        values.get("feed_publisher_name") or "",
                        values.get("feed_publisher_url") or "",
                        values.get("feed_lang") or "",
                        values.get("default_lang"),
                        parser.date(values.get("feed_start_date"), "feed_start_date"),
                        parser.date(values.get("feed_end_date"), "feed_end_date"),
                        values.get("feed_version"),
                        values.get("feed_contact_email"),
                        values.get("feed_contact_url"),
                        as_jsonb(row.extra),
                    )

        count = self._copy("feed_info", columns, rows())
        self._report_malformed(csv_file.meta)

        if count > 1:
            self._collector.warning(
                Code.FEED_INFO_MULTIPLE_ROWS,
                f"feed_info.txt に {count} 行あります。通常は 1 行です。",
                filename="feed_info.txt",
            )

    # -------------------------------------------------------------------------
    def _load_agency(self) -> None:
        csv_file = self._open("agency.txt")
        if csv_file is None:
            return

        parser = ValueParser("agency.txt", self._collector, table="agency")
        seen: set[str] = set()
        columns = [
            "dataset_id",
            "agency_id",
            "agency_name",
            "agency_url",
            "agency_timezone",
            "agency_lang",
            "agency_phone",
            "agency_fare_url",
            "agency_email",
            "cemv_support",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    agency_id = values.get("agency_id")
                    parser.at(row.line_number, agency_id)

                    if self._dedupe(
                        seen,
                        agency_id,
                        filename="agency.txt",
                        line=row.line_number,
                        column="agency_id",
                    ):
                        continue

                    yield (
                        self._dataset_id,
                        agency_id,
                        parser.required(values.get("agency_name"), "agency_name") or "",
                        parser.required(values.get("agency_url"), "agency_url") or "",
                        parser.required(values.get("agency_timezone"), "agency_timezone") or "",
                        values.get("agency_lang"),
                        values.get("agency_phone"),
                        values.get("agency_fare_url"),
                        values.get("agency_email"),
                        parser.enum(
                            values.get("cemv_support"), "cemv_support", CEMV_SUPPORT_VALUES
                        ),
                        as_jsonb(row.extra),
                    )

        self._copy("agency", columns, rows())
        self._report_malformed(csv_file.meta)
        self._build_ids("agency", "agency_id")

        # agency_id を省略できるのは 1 件のときだけ。routes.agency_id が空でも
        # 解決できるよう、単一事業者のときは空文字キーでも引けるようにする。
        agency_map = self._ids.get("agency", {})
        if len(agency_map) == 0:
            row = self._session.execute(
                text("SELECT pk FROM agency WHERE dataset_id = :ds LIMIT 1"),
                {"ds": self._dataset_id},
            ).first()
            if row is not None:
                self._ids["agency"] = {"": int(row[0])}

    def _load_agency_jp(self) -> None:
        csv_file = self._open("agency_jp.txt")
        if csv_file is None:
            return

        self._collector.info(
            Code.JP_DEPRECATED_EXTENSION_FILE,
            "agency_jp.txt は第4.0版では作成不要です。読み込みは行っています。",
            filename="agency_jp.txt",
        )

        columns = [
            "agency_pk",
            "dataset_id",
            "agency_official_name",
            "agency_zip_number",
            "agency_address",
            "agency_president_pos",
            "agency_president_name",
            "extra_fields",
        ]
        seen_pks: set[int] = set()

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    agency_pk, _raw = self._lookup(
                        "agency",
                        values.get("agency_id") or "",
                        code=Code.UNRESOLVED_AGENCY_ID,
                        filename="agency_jp.txt",
                        line=row.line_number,
                        column="agency_id",
                        table="jp_agency_info",
                        gtfs_id=values.get("agency_id"),
                    )
                    if agency_pk is None or agency_pk in seen_pks:
                        continue
                    seen_pks.add(agency_pk)

                    yield (
                        agency_pk,
                        self._dataset_id,
                        values.get("agency_official_name"),
                        values.get("agency_zip_number"),
                        values.get("agency_address"),
                        values.get("agency_president_pos"),
                        values.get("agency_president_name"),
                        as_jsonb(row.extra),
                    )

        self._copy("jp_agency_info", columns, rows())
        self._report_malformed(csv_file.meta)

    # -------------------------------------------------------------------------
    def _load_levels(self) -> None:
        csv_file = self._open("levels.txt")
        if csv_file is None:
            return

        parser = ValueParser("levels.txt", self._collector, table="levels")
        seen: set[str] = set()
        columns = ["dataset_id", "level_id", "level_index", "level_name", "extra_fields"]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    level_id = values.get("level_id")
                    parser.at(row.line_number, level_id)

                    if level_id is None or self._dedupe(
                        seen,
                        level_id,
                        filename="levels.txt",
                        line=row.line_number,
                        column="level_id",
                    ):
                        continue

                    index = parser.number(values.get("level_index"), "level_index")
                    yield (
                        self._dataset_id,
                        level_id,
                        index if index is not None else 0.0,
                        values.get("level_name"),
                        as_jsonb(row.extra),
                    )

        self._copy("levels", columns, rows())
        self._report_malformed(csv_file.meta)
        self._build_ids("levels", "level_id")

    def _load_stops(self) -> None:
        csv_file = self._open("stops.txt")
        if csv_file is None:
            return

        parser = ValueParser("stops.txt", self._collector, table="stops")
        seen: set[str] = set()
        columns = [
            "dataset_id",
            "stop_id",
            "stop_code",
            "stop_name",
            "tts_stop_name",
            "stop_desc",
            "stop_lat",
            "stop_lon",
            "zone_id",
            "stop_url",
            "location_type",
            "raw_parent_station",
            "stop_timezone",
            "stop_access",
            "wheelchair_boarding",
            "level_pk",
            "raw_level_id",
            "platform_code",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    stop_id = values.get("stop_id")
                    parser.at(row.line_number, stop_id)

                    if stop_id is None:
                        parser.required(None, "stop_id")
                        continue
                    if self._dedupe(
                        seen,
                        stop_id,
                        filename="stops.txt",
                        line=row.line_number,
                        column="stop_id",
                    ):
                        continue

                    level_pk, raw_level = self._lookup(
                        "levels",
                        values.get("level_id"),
                        code=Code.UNRESOLVED_LEVEL_ID,
                        filename="stops.txt",
                        line=row.line_number,
                        column="level_id",
                        table="stops",
                        gtfs_id=stop_id,
                        required=False,
                    )

                    yield (
                        self._dataset_id,
                        stop_id,
                        values.get("stop_code"),
                        values.get("stop_name"),
                        values.get("tts_stop_name"),
                        values.get("stop_desc"),
                        parser.latitude(values.get("stop_lat"), "stop_lat"),
                        parser.longitude(values.get("stop_lon"), "stop_lon"),
                        values.get("zone_id"),
                        values.get("stop_url"),
                        parser.enum(
                            values.get("location_type"),
                            "location_type",
                            frozenset({0, 1, 2, 3, 4}),
                            default=0,
                        ),
                        # 親駅は自己参照なので、全行を入れた後に解決する
                        values.get("parent_station"),
                        values.get("stop_timezone"),
                        parser.enum(values.get("stop_access"), "stop_access", frozenset({0, 1})),
                        parser.enum(
                            values.get("wheelchair_boarding"),
                            "wheelchair_boarding",
                            frozenset({0, 1, 2}),
                        ),
                        level_pk,
                        raw_level,
                        values.get("platform_code"),
                        as_jsonb(row.extra),
                    )

        self._copy("stops", columns, rows())
        self._report_malformed(csv_file.meta)
        self._build_ids("stops", "stop_id")

    def _resolve_parent_stations(self) -> None:
        """親駅の自己参照を集合演算で解決する。

        自己参照は「全行を入れてから解決する」しかない。SQL 1 文で済む。
        """
        if "stops" not in self._result.row_counts:
            return

        self._session.execute(
            text(
                """
                UPDATE stops AS child
                   SET parent_station_pk = parent.pk,
                       raw_parent_station = NULL
                  FROM stops AS parent
                 WHERE child.dataset_id = :ds
                   AND parent.dataset_id = :ds
                   AND child.raw_parent_station IS NOT NULL
                   AND parent.stop_id = child.raw_parent_station
                """
            ),
            {"ds": self._dataset_id},
        )

        unresolved = self._session.execute(
            text(
                "SELECT pk, stop_id, raw_parent_station FROM stops "
                "WHERE dataset_id = :ds AND raw_parent_station IS NOT NULL"
            ),
            {"ds": self._dataset_id},
        ).all()

        for pk, stop_id, raw in unresolved:
            self._collector.error(
                Code.UNRESOLVED_PARENT_STATION,
                f"stops.txt: parent_station = {raw!r} が存在しません（stop_id={stop_id}）。",
                filename="stops.txt",
                column_name="parent_station",
                entity_table="stops",
                entity_pk=int(pk),
                entity_gtfs_id=str(stop_id),
            )

    def _load_pathways(self) -> None:
        csv_file = self._open("pathways.txt")
        if csv_file is None:
            return

        parser = ValueParser("pathways.txt", self._collector, table="pathways")
        seen: set[str] = set()
        columns = [
            "dataset_id",
            "pathway_id",
            "from_stop_pk",
            "raw_from_stop_id",
            "to_stop_pk",
            "raw_to_stop_id",
            "pathway_mode",
            "is_bidirectional",
            "length",
            "traversal_time",
            "stair_count",
            "max_slope",
            "min_width",
            "signposted_as",
            "reversed_signposted_as",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    pathway_id = values.get("pathway_id")
                    parser.at(row.line_number, pathway_id)

                    if pathway_id is None or self._dedupe(
                        seen,
                        pathway_id,
                        filename="pathways.txt",
                        line=row.line_number,
                        column="pathway_id",
                    ):
                        continue

                    from_pk, raw_from = self._lookup(
                        "stops",
                        values.get("from_stop_id"),
                        code=Code.UNRESOLVED_STOP_ID,
                        filename="pathways.txt",
                        line=row.line_number,
                        column="from_stop_id",
                        table="pathways",
                        gtfs_id=pathway_id,
                    )
                    to_pk, raw_to = self._lookup(
                        "stops",
                        values.get("to_stop_id"),
                        code=Code.UNRESOLVED_STOP_ID,
                        filename="pathways.txt",
                        line=row.line_number,
                        column="to_stop_id",
                        table="pathways",
                        gtfs_id=pathway_id,
                    )

                    mode = parser.enum(
                        values.get("pathway_mode"),
                        "pathway_mode",
                        frozenset({1, 2, 3, 4, 5, 6, 7}),
                    )
                    bidirectional = parser.enum(
                        values.get("is_bidirectional"), "is_bidirectional", frozenset({0, 1})
                    )
                    if mode is None or bidirectional is None:
                        continue

                    yield (
                        self._dataset_id,
                        pathway_id,
                        from_pk,
                        raw_from,
                        to_pk,
                        raw_to,
                        mode,
                        bidirectional,
                        parser.number(values.get("length"), "length"),
                        parser.integer(values.get("traversal_time"), "traversal_time"),
                        parser.integer(values.get("stair_count"), "stair_count"),
                        parser.number(values.get("max_slope"), "max_slope"),
                        parser.number(values.get("min_width"), "min_width"),
                        values.get("signposted_as"),
                        values.get("reversed_signposted_as"),
                        as_jsonb(row.extra),
                    )

        self._copy("pathways", columns, rows())
        self._report_malformed(csv_file.meta)

    # -------------------------------------------------------------------------
    def _load_routes(self) -> None:
        csv_file = self._open("routes.txt")
        if csv_file is None:
            return

        parser = ValueParser("routes.txt", self._collector, table="routes")
        seen: set[str] = set()
        columns = [
            "dataset_id",
            "route_id",
            "agency_pk",
            "raw_agency_id",
            "route_short_name",
            "route_long_name",
            "route_desc",
            "route_type",
            "route_url",
            "route_color",
            "route_text_color",
            "route_sort_order",
            "continuous_pickup",
            "continuous_drop_off",
            "network_id",
            "cemv_support",
            "jp_parent_route_id",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    route_id = values.get("route_id")
                    parser.at(row.line_number, route_id)

                    if route_id is None:
                        parser.required(None, "route_id")
                        continue
                    if self._dedupe(
                        seen,
                        route_id,
                        filename="routes.txt",
                        line=row.line_number,
                        column="route_id",
                    ):
                        continue

                    # agency_id が空でも、単一事業者なら解決する（GTFS 仕様）
                    agency_key = values.get("agency_id") or ""
                    agency_pk, raw_agency = self._lookup(
                        "agency",
                        agency_key,
                        code=Code.UNRESOLVED_AGENCY_ID,
                        filename="routes.txt",
                        line=row.line_number,
                        column="agency_id",
                        table="routes",
                        gtfs_id=route_id,
                        required=values.get("agency_id") is not None,
                    )

                    route_type = parser.integer(values.get("route_type"), "route_type")
                    if route_type is None:
                        parser.required(values.get("route_type"), "route_type")
                        continue

                    if not values.get("route_short_name") and not values.get("route_long_name"):
                        self._collector.error(
                            Code.ROUTE_WITHOUT_NAME,
                            f"routes.txt: route_id={route_id} は "
                            "route_short_name と route_long_name の両方が空です。",
                            filename="routes.txt",
                            line_number=row.line_number,
                            entity_table="routes",
                            entity_gtfs_id=route_id,
                        )

                    yield (
                        self._dataset_id,
                        route_id,
                        agency_pk,
                        raw_agency if values.get("agency_id") is not None else None,
                        values.get("route_short_name"),
                        values.get("route_long_name"),
                        values.get("route_desc"),
                        route_type,
                        values.get("route_url"),
                        parser.color(values.get("route_color"), "route_color"),
                        parser.color(values.get("route_text_color"), "route_text_color"),
                        parser.integer(values.get("route_sort_order"), "route_sort_order"),
                        parser.enum(
                            values.get("continuous_pickup"),
                            "continuous_pickup",
                            frozenset({0, 1, 2, 3}),
                        ),
                        parser.enum(
                            values.get("continuous_drop_off"),
                            "continuous_drop_off",
                            frozenset({0, 1, 2, 3}),
                        ),
                        values.get("network_id"),
                        parser.enum(
                            values.get("cemv_support"), "cemv_support", CEMV_SUPPORT_VALUES
                        ),
                        values.get("jp_parent_route_id"),
                        as_jsonb(row.extra),
                    )

        self._copy("routes", columns, rows())
        self._report_malformed(csv_file.meta)
        self._build_ids("routes", "route_id")

    def _load_routes_jp(self) -> None:
        csv_file = self._open("routes_jp.txt")
        if csv_file is None:
            return

        self._collector.info(
            Code.JP_DEPRECATED_EXTENSION_FILE,
            "routes_jp.txt は第3版で pattern_jp.txt へ統合され廃止されました。"
            "読み込みは行っています。",
            filename="routes_jp.txt",
        )

        parser = ValueParser("routes_jp.txt", self._collector, table="jp_route_info")
        columns = [
            "route_pk",
            "dataset_id",
            "route_update_date",
            "origin_stop",
            "via_stop",
            "destination_stop",
            "extra_fields",
        ]
        seen_pks: set[int] = set()

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    parser.at(row.line_number, values.get("route_id"))
                    route_pk, _raw = self._lookup(
                        "routes",
                        values.get("route_id"),
                        code=Code.UNRESOLVED_ROUTE_ID,
                        filename="routes_jp.txt",
                        line=row.line_number,
                        column="route_id",
                        table="jp_route_info",
                        gtfs_id=values.get("route_id"),
                    )
                    if route_pk is None or route_pk in seen_pks:
                        continue
                    seen_pks.add(route_pk)

                    yield (
                        route_pk,
                        self._dataset_id,
                        parser.date(values.get("route_update_date"), "route_update_date"),
                        values.get("origin_stop"),
                        values.get("via_stop"),
                        values.get("destination_stop"),
                        as_jsonb(row.extra),
                    )

        self._copy("jp_route_info", columns, rows())
        self._report_malformed(csv_file.meta)

    # -------------------------------------------------------------------------
    def _load_services(self) -> None:
        """services / calendar / calendar_dates（設計書 D-7）。

        **services は GTFS に存在しないテーブルである。** calendar.txt と
        calendar_dates.txt の service_id の**和集合**から作り、`source` で
        どちらに現れたかを持たせる。これにより Export 時の書き分けと、
        「どちらにも定義が無い service」の検出ができる。
        """
        calendar_ids: dict[str, None] = {}
        dates_ids: dict[str, None] = {}

        if "calendar.txt" in self._present:
            data = self._archive.read("calendar.txt")
            with GtfsCsvFile(
                "calendar.txt", data, known_columns=frozenset({"service_id"})
            ) as probe:
                for row in probe.rows():
                    value = row.values.get("service_id")
                    if value:
                        calendar_ids.setdefault(value, None)

        if "calendar_dates.txt" in self._present:
            data = self._archive.read("calendar_dates.txt")
            with GtfsCsvFile(
                "calendar_dates.txt", data, known_columns=frozenset({"service_id"})
            ) as probe:
                for row in probe.rows():
                    value = row.values.get("service_id")
                    if value:
                        dates_ids.setdefault(value, None)

        all_ids = list(dict.fromkeys([*calendar_ids, *dates_ids]))
        if all_ids:

            def service_rows() -> Iterator[Sequence[Any]]:
                for service_id in all_ids:
                    in_calendar = service_id in calendar_ids
                    in_dates = service_id in dates_ids
                    source = (
                        "both"
                        if in_calendar and in_dates
                        else "calendar"
                        if in_calendar
                        else "calendar_dates"
                    )
                    yield (self._dataset_id, service_id, source, as_jsonb({}))

            self._copy(
                "services",
                ["dataset_id", "service_id", "source", "extra_fields"],
                service_rows(),
            )

        self._build_ids("services", "service_id")

        self._load_calendar()
        self._load_calendar_dates()

    def _load_calendar(self) -> None:
        csv_file = self._open("calendar.txt")
        if csv_file is None:
            return

        parser = ValueParser("calendar.txt", self._collector, table="calendar")
        days = (
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        )
        columns = ["service_pk", "dataset_id", *days, "start_date", "end_date", "extra_fields"]
        seen_pks: set[int] = set()

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    service_id = values.get("service_id")
                    parser.at(row.line_number, service_id)

                    service_pk = self._ids.get("services", {}).get(service_id or "")
                    if service_pk is None or service_pk in seen_pks:
                        continue
                    seen_pks.add(service_pk)

                    start = parser.date(values.get("start_date"), "start_date")
                    end = parser.date(values.get("end_date"), "end_date")
                    if start is None or end is None:
                        parser.required(values.get("start_date"), "start_date")
                        continue
                    if end < start:
                        self._collector.error(
                            Code.INVALID_DATE,
                            f"calendar.txt: service_id={service_id} の end_date が "
                            "start_date より前です。",
                            filename="calendar.txt",
                            line_number=row.line_number,
                            entity_table="calendar",
                            entity_gtfs_id=service_id,
                        )
                        continue

                    weekdays = [
                        parser.enum(values.get(day), day, frozenset({0, 1}), default=0) or 0
                        for day in days
                    ]

                    yield (
                        service_pk,
                        self._dataset_id,
                        *weekdays,
                        start,
                        end,
                        as_jsonb(row.extra),
                    )

        self._copy("calendar", columns, rows())
        self._report_malformed(csv_file.meta)

    def _load_calendar_dates(self) -> None:
        csv_file = self._open("calendar_dates.txt")
        if csv_file is None:
            return

        parser = ValueParser("calendar_dates.txt", self._collector, table="calendar_dates")
        columns = ["service_pk", "dataset_id", "date", "exception_type", "extra_fields"]
        seen: set[tuple[int, date]] = set()

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    service_id = values.get("service_id")
                    parser.at(row.line_number, service_id)

                    service_pk = self._ids.get("services", {}).get(service_id or "")
                    if service_pk is None:
                        continue

                    exception_date = parser.date(values.get("date"), "date")
                    exception_type = parser.enum(
                        values.get("exception_type"), "exception_type", frozenset({1, 2})
                    )
                    if exception_date is None or exception_type is None:
                        continue

                    key = (service_pk, exception_date)
                    if key in seen:
                        self._collector.error(
                            Code.DUPLICATE_ID,
                            f"calendar_dates.txt: service_id={service_id} と "
                            f"date={values.get('date')} の組が重複しています。",
                            filename="calendar_dates.txt",
                            line_number=row.line_number,
                            entity_table="calendar_dates",
                            entity_gtfs_id=service_id,
                        )
                        continue
                    seen.add(key)

                    yield (
                        service_pk,
                        self._dataset_id,
                        exception_date,
                        exception_type,
                        as_jsonb(row.extra),
                    )

        self._copy("calendar_dates", columns, rows())
        self._report_malformed(csv_file.meta)

    # -------------------------------------------------------------------------
    def _load_shapes(self) -> None:
        """shapes.txt から shapes（ID の実体）と shape_points を作る。"""
        csv_file = self._open("shapes.txt")
        if csv_file is None:
            return

        # 先に shape_id を集めて shapes 行を作る（点は shape_pk を要する）
        data = self._archive.read("shapes.txt")
        shape_ids: dict[str, None] = {}
        with GtfsCsvFile("shapes.txt", data, known_columns=frozenset({"shape_id"})) as probe:
            for row in probe.rows():
                value = row.values.get("shape_id")
                if value:
                    shape_ids.setdefault(value, None)

        if shape_ids:
            self._copy(
                "shapes",
                ["dataset_id", "shape_id", "extra_fields"],
                ((self._dataset_id, shape_id, as_jsonb({})) for shape_id in shape_ids),
            )
        self._build_ids("shapes", "shape_id")

        parser = ValueParser("shapes.txt", self._collector, table="shape_points")
        seen: set[int] = set()
        columns = [
            "shape_pk",
            "shape_pt_sequence",
            "shape_pt_lat",
            "shape_pt_lon",
            "shape_dist_traveled",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    shape_id = values.get("shape_id")
                    parser.at(row.line_number, shape_id)

                    shape_pk = self._ids.get("shapes", {}).get(shape_id or "")
                    if shape_pk is None:
                        continue

                    sequence = parser.integer(values.get("shape_pt_sequence"), "shape_pt_sequence")
                    lat = parser.latitude(values.get("shape_pt_lat"), "shape_pt_lat")
                    lon = parser.longitude(values.get("shape_pt_lon"), "shape_pt_lon")
                    if sequence is None or lat is None or lon is None or sequence < 0:
                        continue

                    key = (shape_pk << _SEQ_BITS) | (sequence & ((1 << _SEQ_BITS) - 1))
                    if key in seen:
                        self._collector.error(
                            Code.DUPLICATE_SHAPE_PT_SEQUENCE,
                            f"shapes.txt: shape_id={shape_id} の "
                            f"shape_pt_sequence={sequence} が重複しています。",
                            filename="shapes.txt",
                            line_number=row.line_number,
                            entity_table="shape_points",
                            entity_gtfs_id=shape_id,
                        )
                        continue
                    seen.add(key)

                    yield (
                        shape_pk,
                        sequence,
                        lat,
                        lon,
                        parser.number(values.get("shape_dist_traveled"), "shape_dist_traveled"),
                        as_jsonb(row.extra),
                    )

        self._copy("shape_points", columns, rows())
        self._report_malformed(csv_file.meta)

    def _finalize_shapes(self) -> None:
        """shapes の集計値とキャッシュ幾何を作る（設計書 D-8）。

        `geom` は派生データなので SQL 1 文で作る。距離単位の推定もここで行う
        （要件23 の「距離単位の一貫性」を保つため / 設計書 H-4）。
        """
        if "shapes" not in self._result.row_counts:
            return

        self._session.execute(
            text(
                """
                WITH agg AS (
                    SELECT p.shape_pk,
                           count(*) AS point_count,
                           ST_MakeLine(
                               ST_SetSRID(ST_MakePoint(p.shape_pt_lon, p.shape_pt_lat), 4326)
                               ORDER BY p.shape_pt_sequence
                           ) AS line,
                           max(p.shape_dist_traveled) AS max_dist
                      FROM shape_points AS p
                      JOIN shapes AS s ON s.pk = p.shape_pk
                     WHERE s.dataset_id = :ds
                     GROUP BY p.shape_pk
                )
                UPDATE shapes AS s
                   SET point_count = agg.point_count,
                       geom = CASE WHEN agg.point_count >= 2 THEN agg.line END,
                       -- 広域表示用の簡略化ジオメトリ（設計書 D-8 / C-4）。
                       -- 1 本で数千点になる Shape をそのまま地図へ流すと
                       -- 広域表示が重い。`PreserveTopology` を使うのは
                       -- 自己交差を作らないため（描画が破綻する）。
                       geom_simplified = CASE
                           WHEN agg.point_count >= 2
                           THEN ST_SimplifyPreserveTopology(agg.line, :simplify_tolerance)
                       END,
                       total_distance_m = CASE
                           WHEN agg.point_count >= 2
                           THEN ST_Length(agg.line::geography)
                       END,
                       dist_unit = CASE
                           WHEN agg.max_dist IS NULL THEN NULL
                           WHEN agg.point_count < 2 THEN 'unknown'
                           -- 最終点の値 ÷ 測地距離(m) の比で単位を推定する
                           WHEN ST_Length(agg.line::geography) = 0 THEN 'unknown'
                           WHEN agg.max_dist / ST_Length(agg.line::geography)
                                BETWEEN 0.5 AND 2 THEN 'm'
                           WHEN agg.max_dist / ST_Length(agg.line::geography)
                                BETWEEN 0.0005 AND 0.002 THEN 'km'
                           WHEN agg.max_dist / ST_Length(agg.line::geography)
                                BETWEEN 0.0003 AND 0.0009 THEN 'mi'
                           WHEN agg.max_dist / ST_Length(agg.line::geography)
                                BETWEEN 2 AND 5 THEN 'ft'
                           ELSE 'unknown'
                       END,
                       geom_stale = false
                  FROM agg
                 WHERE s.pk = agg.shape_pk
                """
            ),
            {"ds": self._dataset_id, "simplify_tolerance": SIMPLIFY_TOLERANCE_DEG},
        )

        empty = self._session.execute(
            text("SELECT pk, shape_id FROM shapes WHERE dataset_id = :ds AND point_count < 2"),
            {"ds": self._dataset_id},
        ).all()
        for pk, shape_id in empty:
            self._collector.warning(
                Code.SHAPE_WITHOUT_POINTS,
                f"shape_id={shape_id} の点が 2 点未満です。線として描画できません。",
                filename="shapes.txt",
                entity_table="shapes",
                entity_pk=int(pk),
                entity_gtfs_id=str(shape_id),
            )

    # -------------------------------------------------------------------------
    def _load_office_jp(self) -> None:
        csv_file = self._open("office_jp.txt")
        if csv_file is None:
            return

        self._collector.info(
            Code.JP_DEPRECATED_EXTENSION_FILE,
            "office_jp.txt は第4.0版では作成不要です（attributions.txt で表現できます）。"
            "自動移行はせず、そのまま読み込んでいます。",
            filename="office_jp.txt",
        )

        seen: set[str] = set()
        columns = [
            "dataset_id",
            "office_id",
            "office_name",
            "office_url",
            "office_phone",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    office_id = values.get("office_id")
                    if office_id is None or self._dedupe(
                        seen,
                        office_id,
                        filename="office_jp.txt",
                        line=row.line_number,
                        column="office_id",
                    ):
                        continue
                    yield (
                        self._dataset_id,
                        office_id,
                        values.get("office_name"),
                        values.get("office_url"),
                        values.get("office_phone"),
                        as_jsonb(row.extra),
                    )

        self._copy("jp_offices", columns, rows())
        self._report_malformed(csv_file.meta)
        self._build_ids("jp_offices", "office_id")

    def _load_pattern_jp(self) -> None:
        csv_file = self._open("pattern_jp.txt")
        if csv_file is None:
            return

        self._collector.info(
            Code.JP_DEPRECATED_EXTENSION_FILE,
            "pattern_jp.txt は第4.0版で廃止されました（jp_pattern_id は trips.txt に残ります）。"
            "読み込みは行っています。",
            filename="pattern_jp.txt",
        )

        parser = ValueParser("pattern_jp.txt", self._collector, table="jp_patterns")
        seen: set[str] = set()
        columns = [
            "dataset_id",
            "jp_pattern_id",
            "route_update_date",
            "origin_stop",
            "via_stop",
            "destination_stop",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    pattern_id = values.get("jp_pattern_id")
                    parser.at(row.line_number, pattern_id)
                    if pattern_id is None or self._dedupe(
                        seen,
                        pattern_id,
                        filename="pattern_jp.txt",
                        line=row.line_number,
                        column="jp_pattern_id",
                    ):
                        continue
                    yield (
                        self._dataset_id,
                        pattern_id,
                        parser.date(values.get("route_update_date"), "route_update_date"),
                        values.get("origin_stop"),
                        values.get("via_stop"),
                        values.get("destination_stop"),
                        as_jsonb(row.extra),
                    )

        self._copy("jp_patterns", columns, rows())
        self._report_malformed(csv_file.meta)
        self._build_ids("jp_patterns", "jp_pattern_id")

    # -------------------------------------------------------------------------
    def _load_trips(self) -> None:
        csv_file = self._open("trips.txt")
        if csv_file is None:
            return

        parser = ValueParser("trips.txt", self._collector, table="trips")
        seen: set[str] = set()
        columns = [
            "dataset_id",
            "trip_id",
            "route_pk",
            "raw_route_id",
            "service_pk",
            "raw_service_id",
            "shape_pk",
            "raw_shape_id",
            "trip_headsign",
            "trip_short_name",
            "direction_id",
            "block_id",
            "wheelchair_accessible",
            "safe_duration_factor",
            "safe_duration_offset",
            "bikes_allowed",
            "cars_allowed",
            "jp_pattern_id",
            "jp_pattern_pk",
            "jp_trip_desc",
            "jp_trip_desc_symbol",
            "jp_office_id",
            "jp_office_pk",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    trip_id = values.get("trip_id")
                    parser.at(row.line_number, trip_id)

                    if trip_id is None:
                        parser.required(None, "trip_id")
                        continue
                    if self._dedupe(
                        seen,
                        trip_id,
                        filename="trips.txt",
                        line=row.line_number,
                        column="trip_id",
                    ):
                        continue

                    route_pk, raw_route = self._lookup(
                        "routes",
                        values.get("route_id"),
                        code=Code.UNRESOLVED_ROUTE_ID,
                        filename="trips.txt",
                        line=row.line_number,
                        column="route_id",
                        table="trips",
                        gtfs_id=trip_id,
                    )
                    service_pk, raw_service = self._lookup(
                        "services",
                        values.get("service_id"),
                        code=Code.UNRESOLVED_SERVICE_ID,
                        filename="trips.txt",
                        line=row.line_number,
                        column="service_id",
                        table="trips",
                        gtfs_id=trip_id,
                    )
                    shape_pk, raw_shape = self._lookup(
                        "shapes",
                        values.get("shape_id"),
                        code=Code.UNRESOLVED_SHAPE_ID,
                        filename="trips.txt",
                        line=row.line_number,
                        column="shape_id",
                        table="trips",
                        gtfs_id=trip_id,
                    )

                    # jp_pattern_id / jp_office_id は TEXT を正とし、
                    # マスタがあれば pk も埋める（無いのが第4.0版の正常な状態）
                    pattern_id = values.get("jp_pattern_id")
                    office_id = values.get("jp_office_id")

                    yield (
                        self._dataset_id,
                        trip_id,
                        route_pk,
                        raw_route,
                        service_pk,
                        raw_service,
                        shape_pk,
                        raw_shape,
                        values.get("trip_headsign"),
                        values.get("trip_short_name"),
                        parser.enum(values.get("direction_id"), "direction_id", frozenset({0, 1})),
                        values.get("block_id"),
                        parser.enum(
                            values.get("wheelchair_accessible"),
                            "wheelchair_accessible",
                            frozenset({0, 1, 2}),
                        ),
                        parser.number(values.get("safe_duration_factor"), "safe_duration_factor"),
                        parser.number(values.get("safe_duration_offset"), "safe_duration_offset"),
                        parser.enum(
                            values.get("bikes_allowed"), "bikes_allowed", frozenset({0, 1, 2})
                        ),
                        parser.enum(
                            values.get("cars_allowed"), "cars_allowed", frozenset({0, 1, 2})
                        ),
                        pattern_id,
                        self._ids.get("jp_patterns", {}).get(pattern_id or ""),
                        values.get("jp_trip_desc"),
                        values.get("jp_trip_desc_symbol"),
                        office_id,
                        self._ids.get("jp_offices", {}).get(office_id or ""),
                        as_jsonb(row.extra),
                    )

        self._copy("trips", columns, rows())
        self._report_malformed(csv_file.meta)
        self._build_ids("trips", "trip_id")

    def _load_stop_times(self) -> None:
        """**最大のファイル。** 数百万行を想定してストリームのまま COPY する。"""
        csv_file = self._open("stop_times.txt")
        if csv_file is None:
            return

        parser = ValueParser("stop_times.txt", self._collector, table="stop_times")
        trips = self._ids.get("trips", {})
        stops = self._ids.get("stops", {})
        # (trip_pk, stop_sequence) の重複検出。int に詰めてメモリを抑える。
        seen: set[int] = set()

        columns = [
            "trip_pk",
            "stop_sequence",
            "stop_pk",
            "raw_stop_id",
            "arrival_time",
            "departure_time",
            "stop_headsign",
            "pickup_type",
            "drop_off_type",
            "continuous_pickup",
            "continuous_drop_off",
            "shape_dist_traveled",
            "timepoint",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    trip_id = values.get("trip_id")
                    parser.at(row.line_number, trip_id)

                    trip_pk = trips.get(trip_id or "")
                    if trip_pk is None:
                        self._collector.error(
                            Code.UNRESOLVED_TRIP_ID,
                            f"stop_times.txt: trip_id = {trip_id!r} が trips に存在しません。",
                            filename="stop_times.txt",
                            line_number=row.line_number,
                            column_name="trip_id",
                            entity_table="stop_times",
                            entity_gtfs_id=trip_id,
                        )
                        continue

                    sequence = parser.integer(values.get("stop_sequence"), "stop_sequence")
                    if sequence is None or sequence < 0:
                        parser.required(values.get("stop_sequence"), "stop_sequence")
                        continue

                    key = (trip_pk << _SEQ_BITS) | (sequence & ((1 << _SEQ_BITS) - 1))
                    if key in seen:
                        self._collector.error(
                            Code.DUPLICATE_STOP_SEQUENCE,
                            f"stop_times.txt: trip_id={trip_id} の "
                            f"stop_sequence={sequence} が重複しています。",
                            filename="stop_times.txt",
                            line_number=row.line_number,
                            entity_table="stop_times",
                            entity_gtfs_id=trip_id,
                        )
                        continue
                    seen.add(key)

                    stop_id = values.get("stop_id")
                    stop_pk = stops.get(stop_id or "")
                    raw_stop = None
                    if stop_pk is None and stop_id is not None:
                        raw_stop = stop_id
                        self._collector.error(
                            Code.UNRESOLVED_STOP_ID,
                            f"stop_times.txt: stop_id = {stop_id!r} が stops に存在しません。",
                            filename="stop_times.txt",
                            line_number=row.line_number,
                            column_name="stop_id",
                            entity_table="stop_times",
                            entity_gtfs_id=trip_id,
                        )

                    arrival = parser.time(values.get("arrival_time"), "arrival_time")
                    departure = parser.time(values.get("departure_time"), "departure_time")
                    if arrival is not None and departure is not None and departure < arrival:
                        self._collector.warning(
                            Code.ARRIVAL_AFTER_DEPARTURE,
                            f"stop_times.txt: trip_id={trip_id} 順序{sequence} の "
                            "出発時刻が到着時刻より前です。",
                            filename="stop_times.txt",
                            line_number=row.line_number,
                            entity_table="stop_times",
                            entity_gtfs_id=trip_id,
                        )

                    yield (
                        trip_pk,
                        sequence,
                        stop_pk,
                        raw_stop,
                        arrival,
                        departure,
                        values.get("stop_headsign"),
                        parser.enum(
                            values.get("pickup_type"), "pickup_type", frozenset({0, 1, 2, 3})
                        ),
                        parser.enum(
                            values.get("drop_off_type"), "drop_off_type", frozenset({0, 1, 2, 3})
                        ),
                        parser.enum(
                            values.get("continuous_pickup"),
                            "continuous_pickup",
                            frozenset({0, 1, 2, 3}),
                        ),
                        parser.enum(
                            values.get("continuous_drop_off"),
                            "continuous_drop_off",
                            frozenset({0, 1, 2, 3}),
                        ),
                        parser.number(values.get("shape_dist_traveled"), "shape_dist_traveled"),
                        parser.enum(values.get("timepoint"), "timepoint", frozenset({0, 1})),
                        as_jsonb(row.extra),
                    )

        self._copy("stop_times", columns, rows())
        self._report_malformed(csv_file.meta)

    # -------------------------------------------------------------------------
    def _load_frequencies(self) -> None:
        csv_file = self._open("frequencies.txt")
        if csv_file is None:
            return

        parser = ValueParser("frequencies.txt", self._collector, table="frequencies")
        seen: set[tuple[int, int]] = set()
        columns = [
            "dataset_id",
            "trip_pk",
            "raw_trip_id",
            "start_time",
            "end_time",
            "headway_secs",
            "exact_times",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    trip_id = values.get("trip_id")
                    parser.at(row.line_number, trip_id)

                    trip_pk, raw_trip = self._lookup(
                        "trips",
                        trip_id,
                        code=Code.UNRESOLVED_TRIP_ID,
                        filename="frequencies.txt",
                        line=row.line_number,
                        column="trip_id",
                        table="frequencies",
                        gtfs_id=trip_id,
                    )

                    start = parser.time(values.get("start_time"), "start_time")
                    end = parser.time(values.get("end_time"), "end_time")
                    headway = parser.integer(values.get("headway_secs"), "headway_secs")
                    if start is None or end is None or headway is None or headway <= 0:
                        parser.required(values.get("headway_secs"), "headway_secs")
                        continue
                    if end < start:
                        continue
                    if trip_pk is not None:
                        key = (trip_pk, start)
                        if key in seen:
                            continue
                        seen.add(key)

                    yield (
                        self._dataset_id,
                        trip_pk,
                        raw_trip,
                        start,
                        end,
                        headway,
                        parser.enum(values.get("exact_times"), "exact_times", frozenset({0, 1})),
                        as_jsonb(row.extra),
                    )

        self._copy("frequencies", columns, rows())
        self._report_malformed(csv_file.meta)

    def _load_transfers(self) -> None:
        csv_file = self._open("transfers.txt")
        if csv_file is None:
            return

        parser = ValueParser("transfers.txt", self._collector, table="transfers")
        columns = [
            "dataset_id",
            "from_stop_pk",
            "raw_from_stop_id",
            "to_stop_pk",
            "raw_to_stop_id",
            "from_route_pk",
            "raw_from_route_id",
            "to_route_pk",
            "raw_to_route_id",
            "from_trip_pk",
            "raw_from_trip_id",
            "to_trip_pk",
            "raw_to_trip_id",
            "transfer_type",
            "min_transfer_time",
            "extra_fields",
        ]

        def resolve(
            map_name: str, value: str | None, column: str, code: Code, line: int
        ) -> tuple[int | None, str | None]:
            return self._lookup(
                map_name,
                value,
                code=code,
                filename="transfers.txt",
                line=line,
                column=column,
                table="transfers",
                gtfs_id=None,
                required=value is not None,
            )

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    parser.at(row.line_number)
                    line = row.line_number

                    from_stop = resolve(
                        "stops",
                        values.get("from_stop_id"),
                        "from_stop_id",
                        Code.UNRESOLVED_STOP_ID,
                        line,
                    )
                    to_stop = resolve(
                        "stops",
                        values.get("to_stop_id"),
                        "to_stop_id",
                        Code.UNRESOLVED_STOP_ID,
                        line,
                    )
                    from_route = resolve(
                        "routes",
                        values.get("from_route_id"),
                        "from_route_id",
                        Code.UNRESOLVED_ROUTE_ID,
                        line,
                    )
                    to_route = resolve(
                        "routes",
                        values.get("to_route_id"),
                        "to_route_id",
                        Code.UNRESOLVED_ROUTE_ID,
                        line,
                    )
                    from_trip = resolve(
                        "trips",
                        values.get("from_trip_id"),
                        "from_trip_id",
                        Code.UNRESOLVED_TRIP_ID,
                        line,
                    )
                    to_trip = resolve(
                        "trips",
                        values.get("to_trip_id"),
                        "to_trip_id",
                        Code.UNRESOLVED_TRIP_ID,
                        line,
                    )

                    transfer_type = parser.enum(
                        values.get("transfer_type"),
                        "transfer_type",
                        frozenset({0, 1, 2, 3, 4, 5}),
                        default=0,
                    )
                    min_transfer_time = parser.integer(
                        values.get("min_transfer_time"), "min_transfer_time"
                    )
                    if min_transfer_time is not None and min_transfer_time < 0:
                        parser.reject(
                            Code.INVALID_INTEGER,
                            "min_transfer_time に負の数は指定できません。",
                            "min_transfer_time",
                        )
                        continue

                    yield (
                        self._dataset_id,
                        *from_stop,
                        *to_stop,
                        *from_route,
                        *to_route,
                        *from_trip,
                        *to_trip,
                        transfer_type if transfer_type is not None else 0,
                        min_transfer_time,
                        as_jsonb(row.extra),
                    )

        self._copy("transfers", columns, rows())
        self._report_malformed(csv_file.meta)

    # -------------------------------------------------------------------------
    def _load_fare_attributes(self) -> None:
        csv_file = self._open("fare_attributes.txt")
        if csv_file is None:
            return

        parser = ValueParser("fare_attributes.txt", self._collector, table="fare_attributes")
        seen: set[str] = set()
        columns = [
            "dataset_id",
            "fare_id",
            "price",
            "currency_type",
            "payment_method",
            "transfers",
            "agency_pk",
            "raw_agency_id",
            "transfer_duration",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    fare_id = values.get("fare_id")
                    parser.at(row.line_number, fare_id)

                    if fare_id is None or self._dedupe(
                        seen,
                        fare_id,
                        filename="fare_attributes.txt",
                        line=row.line_number,
                        column="fare_id",
                    ):
                        continue

                    price = parser.decimal(
                        values.get("price"),
                        "price",
                        max_integer_digits=8,
                        scale=4,
                        non_negative=True,
                    )
                    payment = parser.enum(
                        values.get("payment_method"), "payment_method", frozenset({0, 1})
                    )
                    currency = parser.bounded_text(
                        values.get("currency_type") or "JPY",
                        "currency_type",
                        max_length=3,
                    )
                    if price is None:
                        parser.required(values.get("price"), "price")
                        continue
                    if payment is None:
                        parser.required(values.get("payment_method"), "payment_method")
                        continue
                    if currency is None:
                        continue

                    agency_pk, raw_agency = self._lookup(
                        "agency",
                        values.get("agency_id"),
                        code=Code.UNRESOLVED_AGENCY_ID,
                        filename="fare_attributes.txt",
                        line=row.line_number,
                        column="agency_id",
                        table="fare_attributes",
                        gtfs_id=fare_id,
                        required=values.get("agency_id") is not None,
                    )

                    yield (
                        self._dataset_id,
                        fare_id,
                        price,
                        currency,
                        payment,
                        # 空欄は「乗換回数無制限」を意味する。0 と区別する。
                        parser.enum(values.get("transfers"), "transfers", frozenset({0, 1, 2})),
                        agency_pk,
                        raw_agency,
                        parser.integer(values.get("transfer_duration"), "transfer_duration"),
                        as_jsonb(row.extra),
                    )

        self._copy("fare_attributes", columns, rows())
        self._report_malformed(csv_file.meta)
        self._build_ids("fare_attributes", "fare_id")

    def _load_fare_rules(self) -> None:
        csv_file = self._open("fare_rules.txt")
        if csv_file is None:
            return

        columns = [
            "dataset_id",
            "fare_pk",
            "raw_fare_id",
            "route_pk",
            "raw_route_id",
            "origin_id",
            "destination_id",
            "contains_id",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    fare_pk, raw_fare = self._lookup(
                        "fare_attributes",
                        values.get("fare_id"),
                        code=Code.UNRESOLVED_FARE_ID,
                        filename="fare_rules.txt",
                        line=row.line_number,
                        column="fare_id",
                        table="fare_rules",
                        gtfs_id=values.get("fare_id"),
                    )
                    route_pk, raw_route = self._lookup(
                        "routes",
                        values.get("route_id"),
                        code=Code.UNRESOLVED_ROUTE_ID,
                        filename="fare_rules.txt",
                        line=row.line_number,
                        column="route_id",
                        table="fare_rules",
                        gtfs_id=values.get("fare_id"),
                        required=values.get("route_id") is not None,
                    )

                    yield (
                        self._dataset_id,
                        fare_pk,
                        raw_fare,
                        route_pk,
                        raw_route,
                        values.get("origin_id"),
                        values.get("destination_id"),
                        values.get("contains_id"),
                        as_jsonb(row.extra),
                    )

        self._copy("fare_rules", columns, rows())
        self._report_malformed(csv_file.meta)

    # -------------------------------------------------------------------------
    def _load_licenses(self) -> None:
        csv_file = self._open("licenses.txt")
        if csv_file is None:
            return

        columns = [
            "dataset_id",
            "licensed_table_name",
            "license_spdx_id",
            "custom_license_url",
            "extra_fields",
        ]
        seen: set[str | None] = set()

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    table_name = row.values.get("licensed_table_name") or None
                    if table_name in seen:
                        self._collector.error(
                            Code.LICENSE_DUPLICATE_TABLE,
                            "同じ対象に複数のライセンス行があります。",
                            filename="licenses.txt",
                            line_number=row.line_number,
                            column_name="licensed_table_name",
                        )
                        continue
                    seen.add(table_name)
                    yield (
                        self._dataset_id,
                        table_name,
                        row.values.get("license_spdx_id"),
                        row.values.get("custom_license_url"),
                        as_jsonb(row.extra),
                    )

        self._copy("licenses", columns, rows())
        self._report_malformed(csv_file.meta)

    def _load_translations(self) -> None:
        csv_file = self._open("translations.txt")
        if csv_file is None:
            return

        columns = [
            "dataset_id",
            "table_name",
            "field_name",
            "language",
            "translation",
            "record_id",
            "record_sub_id",
            "field_value",
            "extra_fields",
        ]
        translation_parser = ValueParser("translations.txt", self._collector, table="translations")
        seen: set[tuple[str, str, str, str | None, str | None, str | None]] = set()

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    translation_parser.at(row.line_number)
                    table_name = translation_parser.bounded_text(
                        values.get("table_name"), "table_name", max_length=64
                    )
                    field_name = translation_parser.bounded_text(
                        values.get("field_name"), "field_name", max_length=64
                    )
                    language = translation_parser.bounded_text(
                        values.get("language"), "language", max_length=32
                    )
                    translation = values.get("translation")
                    record_id = values.get("record_id")
                    field_value = values.get("field_value")

                    if not (table_name and field_name and language and translation is not None):
                        if not (
                            values.get("table_name")
                            and values.get("field_name")
                            and values.get("language")
                            and values.get("translation") is not None
                        ):
                            self._collector.error(
                                Code.MISSING_REQUIRED_VALUE,
                                "translations.txt: table_name / field_name / language / "
                                "translation のいずれかが空です。",
                                filename="translations.txt",
                                line_number=row.line_number,
                                entity_table="translations",
                            )
                        continue

                    # record_id 方式と field_value 方式は排他（GTFS 仕様）。
                    # DB の CHECK に到達させると COPY 全体が失敗する。
                    if (record_id is None) == (field_value is None):
                        self._collector.error(
                            Code.MISSING_REQUIRED_VALUE,
                            "translations.txt: record_id と field_value は"
                            "どちらか一方だけを指定します。",
                            filename="translations.txt",
                            line_number=row.line_number,
                            entity_table="translations",
                        )
                        continue

                    key = (
                        table_name,
                        field_name,
                        language,
                        record_id,
                        values.get("record_sub_id"),
                        field_value,
                    )
                    if key in seen:
                        continue
                    seen.add(key)

                    yield (
                        self._dataset_id,
                        table_name,
                        field_name,
                        language,
                        translation,
                        record_id,
                        values.get("record_sub_id"),
                        field_value,
                        as_jsonb(row.extra),
                    )

        self._copy("translations", columns, rows())
        self._report_malformed(csv_file.meta)

    def _load_attributions(self) -> None:
        csv_file = self._open("attributions.txt")
        if csv_file is None:
            return

        parser = ValueParser("attributions.txt", self._collector, table="attributions")
        seen: set[str] = set()
        columns = [
            "dataset_id",
            "attribution_id",
            "agency_pk",
            "raw_agency_id",
            "route_pk",
            "raw_route_id",
            "trip_pk",
            "raw_trip_id",
            "organization_name",
            "is_producer",
            "is_operator",
            "is_authority",
            "attribution_url",
            "attribution_email",
            "attribution_phone",
            "extra_fields",
        ]

        def rows() -> Iterator[Sequence[Any]]:
            with csv_file:
                for row in csv_file.rows():
                    values = row.values
                    attribution_id = values.get("attribution_id")
                    parser.at(row.line_number, attribution_id)

                    if attribution_id is not None and self._dedupe(
                        seen,
                        attribution_id,
                        filename="attributions.txt",
                        line=row.line_number,
                        column="attribution_id",
                    ):
                        continue

                    organization = values.get("organization_name")
                    if organization is None:
                        parser.required(None, "organization_name")
                        continue

                    producer = parser.enum(
                        values.get("is_producer"), "is_producer", frozenset({0, 1})
                    )
                    operator = parser.enum(
                        values.get("is_operator"), "is_operator", frozenset({0, 1})
                    )
                    authority = parser.enum(
                        values.get("is_authority"), "is_authority", frozenset({0, 1})
                    )
                    # 少なくとも 1 つの役割が必要（GTFS 仕様 / DB の CHECK）
                    if 1 not in (producer, operator, authority):
                        self._collector.error(
                            Code.MISSING_REQUIRED_VALUE,
                            "attributions.txt: is_producer / is_operator / is_authority の"
                            "いずれか 1 つは 1 である必要があります。",
                            filename="attributions.txt",
                            line_number=row.line_number,
                            entity_table="attributions",
                            entity_gtfs_id=attribution_id,
                        )
                        continue

                    agency_pk, raw_agency = self._lookup(
                        "agency",
                        values.get("agency_id"),
                        code=Code.UNRESOLVED_AGENCY_ID,
                        filename="attributions.txt",
                        line=row.line_number,
                        column="agency_id",
                        table="attributions",
                        gtfs_id=attribution_id,
                        required=values.get("agency_id") is not None,
                    )
                    route_pk, raw_route = self._lookup(
                        "routes",
                        values.get("route_id"),
                        code=Code.UNRESOLVED_ROUTE_ID,
                        filename="attributions.txt",
                        line=row.line_number,
                        column="route_id",
                        table="attributions",
                        gtfs_id=attribution_id,
                        required=values.get("route_id") is not None,
                    )
                    trip_pk, raw_trip = self._lookup(
                        "trips",
                        values.get("trip_id"),
                        code=Code.UNRESOLVED_TRIP_ID,
                        filename="attributions.txt",
                        line=row.line_number,
                        column="trip_id",
                        table="attributions",
                        gtfs_id=attribution_id,
                        required=values.get("trip_id") is not None,
                    )

                    yield (
                        self._dataset_id,
                        attribution_id,
                        agency_pk,
                        raw_agency,
                        route_pk,
                        raw_route,
                        trip_pk,
                        raw_trip,
                        organization,
                        producer,
                        operator,
                        authority,
                        values.get("attribution_url"),
                        values.get("attribution_email"),
                        values.get("attribution_phone"),
                        as_jsonb(row.extra),
                    )

        self._copy("attributions", columns, rows())
        self._report_malformed(csv_file.meta)

    # =========================================================================
    def _derive_feed_period(self) -> None:
        """フィードの有効期間を導く（規則は `app.models.feed_period` と共通）。

        feed_info.txt の値を優先し、無ければ calendar と calendar_dates から
        最小・最大を取る。Dataset 一覧で「いつのダイヤか」を示すために使う。
        """
        from app.models.feed_period import derive_feed_period

        start, end = derive_feed_period(self._session, self._dataset_id)
        self._result.feed_start_date = start
        self._result.feed_end_date = end
