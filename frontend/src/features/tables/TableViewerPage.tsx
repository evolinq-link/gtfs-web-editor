import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from "react";
import { Link, useBlocker, useLocation, useNavigate, useNavigation, useParams, useSearchParams } from "react-router-dom";

import type { ColumnSpec, TableRow, TableSpec } from "../../api/types";
import type { BulkDeleteFailure } from "./useTableMutations";
import { ApiError, api } from "../../api/client";
import { firstDayOfMonth, lastDayOfMonth } from "../../lib/dateUtils";
import { describeError } from "../../lib/errors";
import {
  DEFAULT_VISIBLE_COLUMNS,
  loadTableSettings,
  mergeNewColumns,
  saveTableSettings,
} from "../../lib/tableSettings";
import { disabledReason } from "../../lib/permissionReason";
import { useCancelOnEscape } from "../../lib/useCancelOnEscape";
import { Icon } from "../../components/Icon";
import { SaveModeNotice } from "../../components/SaveModeNotice";
import { TableSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { useDatasetSummary } from "../datasets/useDatasets";
import { READING_LANGUAGE, useMissingReadings } from "../readings/useReadings";
import { CreateShapeForTripDialog } from "../shapes/CreateShapeForTripDialog";
import { CopyTripDialog } from "../trips/CopyTripDialog";
import { HolidayBulkDialog } from "../services/HolidayBulkDialog";
import { DataTable } from "./DataTable";
import { referenceLabel, rowLabel } from "./referenceValue";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { useI18n } from "../../i18n/context";
import { ConflictDialog, DeleteRowDialog } from "./RowEditDialogs";
import { StopsExcelImportExport } from "./StopsExcelImportExport";
import { StopsTableEntry } from "./StopsTableEntry";
import {
  buildCreatePayload,
  buildPayload,
  editableColumns,
  hasDraftChanges,
  isNewRow,
  useRowEditing,
} from "./useRowEditing";
import { useBulkDeleteRows, useCreateRow, useDeleteRow, useUpdateRow } from "./useTableMutations";
import { referenceColumnTo, selfReferenceColumn, useNextId } from "./useNextId";

import { ColumnPicker, FilterBar, Pagination, TripQuickFilters } from "./TableControls";
import {
  filtersToQuery,
  useTableRow,
  useTableRows,
  useTableSpec,
  useTableSpecs,
} from "./useTableData";
import { fieldErrorMap, versionConflict } from "../../lib/errors";
import { parseFilterParams, withFilterParams } from "./filterParams";
import {
  appendCursorParam,
  applyKeywordToParams,
  cursorStackFromParams,
  popCursorParam,
} from "./tableUrlState";
import type { FilterEntry } from "./useTableData";

/**
 * 位置を地図から選ぶダイアログは**遅延読み込み**にする。
 *
 * Leaflet は 190KB 超あり、表を見るだけの人に読ませる理由がない
 * （地図画面と Shape Editor も同じ扱いにしている）。
 */
const LocationPickerDialog = lazy(() => import("./LocationPickerDialog"));

/**
 * S-05 GTFS Table Viewer（UI 設計 6章）。
 *
 * **19 テーブルすべてをこの 1 画面で描く。** 列・型・ラベル・必須区分・
 * 許可演算子は `/api/spec/tables/{table}` から取る（API 設計 6-10）。
 *
 * 巨大テーブル（`keyset_only`）では挙動を変える。
 *   - ページ番号ではなくカーソル（‹ ›）
 *   - 既定では開かない。Trip を選んでから見る導線にする（UI 設計 6-1）
 */

/**
 * 初期表示の列。必須列 → **親を指す列** → 残り の順に、先頭から数列。
 *
 * `stops.parent_station` を優先するのは、**それが無いと親子の構造を作れない**
 * ためである。この製品は同名の複数の標柱を 1 つの停留所としてまとめる形を
 * 勧めており（README「停留所 ID の付け方」）、枝番と `stop_code` の自動採番も
 * 親を選べることが前提になっている。既定で隠れていると、その入口が無い。
 */
function defaultColumns(spec: TableSpec): string[] {
  const isRequired = (column: ColumnSpec) => column.requirement === "必須";
  const isParent = (column: ColumnSpec) =>
    !isRequired(column) && column.reference_table === spec.table;

  const required = spec.columns.filter(isRequired);
  const parent = spec.columns.filter(isParent);
  const rest = spec.columns.filter((column) => !isRequired(column) && !isParent(column));

  return [...required, ...parent, ...rest]
    .slice(0, Math.max(DEFAULT_VISIBLE_COLUMNS, required.length))
    .map((column) => column.name);
}

/**
 * CSV の先頭に付ける BOM。
 *
 * 無いと Excel が UTF-8 と判別できず、日本語が文字化けする。文字として
 * 直接書くとソース上で不可視の文字になるため、エスケープで書く。
 */
const BOM = "\ufeff";

/**
 * 現在の表示内容を CSV にする（UI 設計 6-1）。Export とは別物。
 *
 * **参照列は GTFS ID を書く。** 画面は人が読む名前を主に出すが、CSV は
 * データなので ID でなければ他のツールと突き合わせられない。どの列が ID かは
 * 参照先の spec（`primary_gtfs_id`）で決め、キーの並び順に頼らない。
 */
function toCsv(
  columns: string[],
  rows: TableRow[],
  idColumnOf: (column: string) => string | null,
): string {
  const escape = (value: unknown): string => {
    if (value === null || value === undefined) return "";
    let text: string;
    if (typeof value === "string") {
      text = value;
      // Excel / LibreOffice で数式として解釈されないよう、先頭の演算子を無害化する
      if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
    } else if (typeof value === "number" || typeof value === "boolean") text = String(value);
    else text = JSON.stringify(value);
    return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };

  const header = columns.join(",");
  const body = rows.map((row) =>
    columns
      .map((name) => {
        const value = row[name];
        if (value && typeof value === "object" && !Array.isArray(value)) {
          const record = value as Record<string, unknown>;
          const idColumn = idColumnOf(name);
          if (idColumn !== null && typeof record[idColumn] === "string") {
            return escape(record[idColumn]);
          }
          // spec が引けないときは pk 以外の最初の文字列（従来の挙動）
          const entries = Object.entries(record).filter(
            ([key, item]) => key !== "pk" && typeof item === "string",
          );
          return escape(entries[0]?.[1] ?? "");
        }
        return escape(value);
      })
      .join(","),
  );
  return [header, ...body].join("\r\n");
}

/**
 * 新規行の自動提案バナーに出す参照先の表示名。
 *
 * **内部 pk を画面に出さない。** `routes.agency_id` の提案は `agency_id`
 * ではなく `agency` テーブルの pk なので、そのまま出すと「事業者 = 18」に
 * なる。参照先の行を引いて、表と同じ規則（名前 + ID）で表示する。
 */
function SuggestedReferenceLabel({
  datasetId,
  table,
  targetSpec,
  pk,
}: {
  datasetId: number;
  table: string;
  targetSpec: TableSpec | undefined;
  pk: number;
}) {
  const row = useTableRow(datasetId, targetSpec?.resource, table, pk);
  if (row.data) {
    return <>{referenceLabel(row.data, targetSpec)}</>;
  }
  if (row.isError) return <>（参照先を取得できません）</>;
  return <>…</>;
}

export function TableViewerPage() {
  const params = useParams<{ ds: string; table: string }>();
  const datasetId = Number(params.ds);
  const table = params.table ?? "";

  const [searchParams, navigateSearch] = useSearchParams();
  const location = useLocation();
  const navigation = useNavigation();
  const changingView = navigation.location !== undefined && (
    navigation.location.pathname !== location.pathname || navigation.location.search !== location.search
  );
  const summary = useDatasetSummary(datasetId);
  const profile = summary.data?.dataset.validation_profile ?? undefined;
  const specQuery = useTableSpec(table, profile);
  // 参照先の spec（CSV に GTFS ID を書くため）。一覧はキャッシュ済み
  const specsQuery = useTableSpecs(profile);
  const spec = specQuery.data;
  const readingField = spec?.reading_fields[0]?.field;
  const missingReadings = useMissingReadings(datasetId, {
    language: READING_LANGUAGE,
    tables: table,
    field: readingField,
    enabled: Boolean(readingField),
  });

  // **この Dataset の所属 Project での実効権限を見る。** グローバルな
  // `usePermission()` はシステム管理者かどうかしか見ておらず、Project 内
  // ロール（owner/editor）を反映しない（設計書 E-11）。
  const canEdit = summary.data?.dataset.permissions.edit_gtfs ?? false;
  const { t } = useI18n();
  const toast = useToast();
  const editing = useRowEditing();
  // **編集中はどこにフォーカスがあっても Esc で抜けられる。**
  // 「編集」ボタンを押した直後はフォーカスがボタンにあり、入力欄の
  // onKeyDown だけでは拾えない
  const dirty = hasDraftChanges(editing.edit);
  const [stopsDraftDirty, setStopsDraftDirty] = useState(false);
  const [stopsApplying, setStopsApplying] = useState(false);
  const hasUnsavedChanges = dirty || stopsDraftDirty;
  const editOpen = editing.edit !== null;
  const setSearchParams = (next: URLSearchParams) => {
    if (!editOpen) navigateSearch(next);
  };
  const blocker = useBlocker(hasUnsavedChanges);
  useEffect(() => {
    if (!hasUnsavedChanges) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [hasUnsavedChanges]);
  useEffect(() => {
    if (!dirty && editing.edit !== null) editing.cancel();
    // A completed navigation must not carry a clean row editor to another view.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, datasetId, table]);
  const [deleteTarget, setDeleteTarget] = useState<TableRow | null>(null);
  const [discardEditOpen, setDiscardEditOpen] = useState(false);
  const [pickingLocation, setPickingLocation] = useState(false);
  const [holidayOpen, setHolidayOpen] = useState(false);
  // 便の一覧から「形状を作成」を開いたときの対象行（`trips` 専用 / 要件21）
  const [creatingShapeForTrip, setCreatingShapeForTrip] = useState<TableRow | null>(null);
  // 便の一覧から「複製」を開いたときの対象行（`trips` 専用 / 要件18）
  const [copyingTrip, setCopyingTrip] = useState<TableRow | null>(null);
  const navigate = useNavigate();

  // --- まとめて削除（UI 設計 6-1）--------------------------------------------
  // **行ごとに順番に送る。** `version` の照合・参照チェック・監査ログを 1 行ずつ
  // 通すため（まとめて消す API を作ると、それらを二重に実装することになる）。
  // 途中で失敗しても止めない — どこまで消えたのか分からない状態を作らない。
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkOpen, setBulkOpen] = useState(false);
  const [bulkProgress, setBulkProgress] = useState<{ done: number; total: number } | null>(null);
  const [bulkFailures, setBulkFailures] = useState<(BulkDeleteFailure & { label: string })[]>([]);

  // --- 次の ID の提案（手でフィードを作るとき / API 設計 6-11）---------------
  // **親を選び直したら提案も変わる。** 停留所は親（停留所）の下の標柱として
  // 作ると枝番になる（`1_01`）。発着時刻は選んだ便の中での順序（stop_sequence）
  // になる。どちらも選択中の親を条件に含める。
  const creatingNew = isNewRow(editing.edit);
  const parentColumn = spec
    ? (selfReferenceColumn(spec) ?? (table === "stop_times" ? referenceColumnTo(spec, "trips") : null))
    : null;
  const parentPk =
    creatingNew && parentColumn ? Number(editing.edit?.values[parentColumn]) || null : null;
  /**
   * 入力中の ID。**打ち終わるのを待ってから送る。**
   *
   * `1_01` と打てば `stop_code` が `01` になる（作成時にサーバが埋める値と
   * 同じ規則）。1 文字ごとに問い合わせても意味がないので 400ms 置く。
   */
  const typedId = spec?.primary_gtfs_id ? (editing.edit?.values[spec.primary_gtfs_id] ?? "") : "";
  const [settledId, setSettledId] = useState("");
  useEffect(() => {
    if (!creatingNew) {
      setSettledId("");
      return;
    }
    const timer = window.setTimeout(() => setSettledId(typedId.trim()), 400);
    return () => window.clearTimeout(timer);
  }, [typedId, creatingNew]);

  const suggestion = useNextId(
    datasetId,
    table,
    parentPk,
    settledId,
    creatingNew && spec !== undefined,
  );

  const [conflict, setConflict] = useState<{
    current: TableRow | null;
    attempted: Record<string, unknown>;
  } | null>(null);

  const [visibleColumns, setVisibleColumns] = useState<string[]>([]);

  /**
   * 絞り込みを差し替える。**FilterBar と常時表示のクイックフィルタが
   * 同じ `filters` state を共有する**ため、この 1 か所に揃える
   * （UI 設計 6-1 / 要件18）。絞り込みが変わったら 1 ページ目からやり直す
   * （前のページ番号のまま新しい絞り込みを見せると、存在しないページになりうる）。
   */
  const applyFilters = (next: FilterEntry[]) => {
    const params = withFilterParams(searchParams, next);
    params.set("page", "1");
    // 絞り込みは確定操作。履歴へ残し、戻る・進むで同じ条件に戻れるようにする
    params.delete("after");
    setSearchParams(params);
  };

  const page = Number(searchParams.get("page") ?? "1");
  const sort = searchParams.get("sort") ?? "";
  const pageSize = Number(searchParams.get("page_size") ?? "0");
  const filterParam = searchParams.getAll("f").join("|");
  /**
   * **絞り込みとキーワードは URL を正とする**（`?f=…&q=…`）。画面の state だけで
   * 持つと、行の編集画面や別の表へ移ってから「戻る」で帰ったときに消える。
   * 他の表から「この行の分だけ」を開くリンク（`?f=shape_id:eq:SHP1`）も同じ組み。
   */
  const filters = useMemo(() => parseFilterParams(filterParam), [filterParam]);
  const keyword = searchParams.get("q") ?? "";
  // 入力中の文字列は URL へ確定するまで別に持つ。1 文字ごとに履歴を増やさない
  const [searchDraft, setSearchDraft] = useState(keyword);
  useEffect(() => {
    setSearchDraft(keyword);
  }, [keyword]);
  /**
   * URL で指定された列（`?col=route_color`）。
   *
   * **指摘から飛んだ先でその列が見えないと行き止まりになる。** 既定の列表示は
   * 8 列までなので、「route_color がありません」を読んで路線の表を開いても
   * その列が無い、という状態が起きる。
   */
  const columnParam = searchParams.getAll("col").join(",");

  const settings = useMemo(
    () => (Number.isFinite(datasetId) ? loadTableSettings(datasetId, table) : null),
    [datasetId, table],
  );
  const effectivePageSize = pageSize || settings?.pageSize || 50;

  /** 保存より後に spec へ増えた列。追加したことを 1 度だけ知らせる。 */
  const [addedColumns, setAddedColumns] = useState<string[]>([]);

  // 表を切り替えたら列選択とカーソルを作り直す
  useEffect(() => {
    if (!spec) return;
    const stored = loadTableSettings(datasetId, table);
    const specColumns = spec.columns.map((column) => column.name);
    const known = new Set(specColumns);
    const restored = stored.columns.filter((name) => known.has(name));

    /** URL で指定された列を、spec の順を保って足す。 */
    const withRequested = (names: string[]): string[] => {
      const requested = columnParam.split(",").filter((name) => known.has(name));
      if (requested.length === 0) return names;
      const chosen = new Set([...names, ...requested]);
      return specColumns.filter((name) => chosen.has(name));
    };

    if (restored.length === 0) {
      setVisibleColumns(withRequested(defaultColumns(spec)));
      setAddedColumns([]);
    } else {
      // **後から増えた列を出す。** 保存済みの選択だけを見ると、一度その表を
      // 開いた人には新しい列が永久に出ない（利用者が外した列とは区別する）
      const merged = mergeNewColumns({ ...stored, columns: restored }, specColumns);
      setVisibleColumns(withRequested(merged.columns));
      setAddedColumns(merged.added);
      if (merged.added.length > 0) {
        saveTableSettings(datasetId, table, {
          columns: merged.columns,
          pageSize: stored.pageSize,
          knownColumns: specColumns,
        });
      }
    }

    setSelected(new Set());
  }, [spec, datasetId, table, columnParam]);

  /**
   * 提案のうち、いま入力欄が出ている列だけを採る。
   *
   * **表示していない列を黙って埋めない。** `stop_code` を列から外している人に
   * 「停留所コード = 01 を入れました」と言っても確かめる場所が無く、送られる
   * 値も `buildCreatePayload`（表示中の列だけ）から落ちる。
   */
  const suggestedValues = useMemo(() => {
    const values = suggestion.data?.values ?? {};
    if (!spec) return {};
    const shown = new Set(editableColumns(spec, visibleColumns).map((column) => column.name));
    return Object.fromEntries(Object.entries(values).filter(([name]) => shown.has(name)));
  }, [suggestion.data, spec, visibleColumns]);

  const applySuggestion = editing.applySuggestion;
  useEffect(() => {
    // 既存行の編集に、新規作成用の提案を混ぜない
    if (!creatingNew) return;
    applySuggestion(suggestedValues);
  }, [creatingNew, suggestedValues, applySuggestion]);

  const suggestedNote = useMemo(() => {
    if (!spec) return [];
    return Object.entries(suggestedValues).map(([name, value]) => ({
      name,
      value,
      column: spec.columns.find((column) => column.name === name),
    }));
  }, [suggestedValues, spec]);

  // --- 位置を地図から選ぶ（要件19）------------------------------------------
  // **緯度・経度の列は型で見つける。** テーブル名で分岐すると、座標を持つ表が
  // 増えたときに同じ分岐を足すことになる（spec が型を持っている）。
  const latColumn = spec?.columns.find((column) => column.type === "latitude" && column.editable);
  const lonColumn = spec?.columns.find((column) => column.type === "longitude" && column.editable);
  const canPickLocation =
    editing.edit !== null &&
    latColumn !== undefined &&
    lonColumn !== undefined &&
    visibleColumns.includes(latColumn.name) &&
    visibleColumns.includes(lonColumn.name);

  /** 編集中の座標。片方でも数値でなければ「未指定」として扱う。 */
  const editedLatLon = useMemo(() => {
    if (!latColumn || !lonColumn || editing.edit === null) return null;
    const lat = Number(editing.edit.values[latColumn.name]);
    const lon = Number(editing.edit.values[lonColumn.name]);
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
    if (editing.edit.values[latColumn.name] === "" || editing.edit.values[lonColumn.name] === "") {
      return null;
    }
    return { lat, lon };
  }, [editing.edit, latColumn, lonColumn]);

  /**
   * 親に選んだ行（`parent_station`）の位置。座標が未入力のときの初期表示に使う。
   *
   * **「駅前」の下に 2 本目の標柱を作る**場面のためである。市域全体から始めると
   * 毎回同じ場所まで拡大させることになる。ダイアログを開くまで取りに行かない。
   */
  const focusRow = useTableRow(
    datasetId,
    spec?.resource,
    table,
    pickingLocation && editedLatLon === null ? parentPk : null,
  );
  const focusCenter = useMemo(() => {
    if (!latColumn || !lonColumn) return null;
    const lat = Number(focusRow.data?.[latColumn.name]);
    const lon = Number(focusRow.data?.[lonColumn.name]);
    return Number.isFinite(lat) && Number.isFinite(lon) && (lat !== 0 || lon !== 0)
      ? { lat, lon }
      : null;
  }, [focusRow.data, latColumn, lonColumn]);

  /** 見出しに出す行の名前（`stop_name` など）。 */
  const editedLabel =
    spec?.display_column && editing.edit !== null
      ? (editing.edit.values[spec.display_column] ?? "")
      : "";

  /** 行を編集・作成できない理由（`null` なら操作できる）。 */
  const rowEditReason = disabledReason("edit_gtfs", canEdit, {
    readonly: summary.data?.dataset.is_readonly ?? false,
    busy: summary.data?.dataset.status === "importing",
  });

  const keyset = spec?.keyset_only ?? false;
  // **カーソル式ページ送りも URL を正とする。** 続き位置は `after` の並びで
  // 表し、履歴の戻る・進むで URL と表示行が一致するようにする
  const cursorStack = keyset ? cursorStackFromParams(searchParams) : [];
  const cursor = cursorStack.length > 0 ? cursorStack[cursorStack.length - 1] ?? null : null;

  const rowsQuery = useTableRows(datasetId, spec?.resource, table, {
    page: keyset ? undefined : page,
    pageSize: effectivePageSize,
    sort: sort || undefined,
    q: keyword || undefined,
    after: cursor ?? undefined,
    filters,
  });

  const updateRow = useUpdateRow(datasetId, spec?.resource ?? "", table);
  const deleteRow = useDeleteRow(datasetId, spec?.resource ?? "", table);

  // **表示から外れた行の選択は捨てる。** ページ送り・絞り込み・件数変更で
  // 見えなくなった行を選んだままにすると、「選んだのに消えない」（まとめて削除は
  // 表示中の行だけを対象にする）という食い違いが起きる
  useEffect(() => {
    const items = rowsQuery.data?.items;
    if (!items) return;
    const visible = new Set(items.map((row) => row.pk));
    setSelected((previous) => {
      const next = new Set([...previous].filter((pk) => visible.has(pk)));
      return next.size === previous.size ? previous : next;
    });
  }, [rowsQuery.data]);
  const bulkDelete = useBulkDeleteRows(datasetId, spec?.resource ?? "", table);
  const createRow = useCreateRow(datasetId, spec?.resource ?? "", table);
  const [preparingSave, setPreparingSave] = useState(false);
  const saving = preparingSave || updateRow.isPending || createRow.isPending;
  const cancelEdit = editing.cancel;
  const requestCancelEdit = useCallback(() => {
    if (saving) return;
    if (dirty) setDiscardEditOpen(true);
    else cancelEdit();
  }, [cancelEdit, dirty, saving]);
  useCancelOnEscape(editing.edit !== null && !saving, requestCancelEdit);
  useEffect(() => {
    if (editing.edit === null) setDiscardEditOpen(false);
  }, [editing.edit]);
  const editColumnNames = Object.keys(editing.edit?.values ?? {});
  const displayColumns = editing.edit === null
    ? visibleColumns : [...new Set([...visibleColumns, ...editColumnNames])];

  /**
   * 新規行を作る。
   *
   * **順番に必要なデータを作れるようにするための入口。** 取り込む GTFS が
   * 無い場合、事業者 → 運行日 → 停留所 → 路線 → 便 → 停車時刻 の順に
   * ここから作る（参照先が先に無いと行を作れないため、順序は業務側で守る）。
   */
  /**
   * 行の追加を始める。
   *
   * **必須の列を隠したまま始めさせない。** 列の表示を絞っている状態で追加を
   * 始めると、`start_date` のように入力欄が無い必須列が残り、送っても
   * 「必須の列が指定されていません」で必ず失敗する（欄が無いので直せない）。
   * 足りない必須列はここで表示に加え、加えたことを知らせる。
   */
  const startNewRow = () => {
    if (!spec) return;

    const required = spec.columns
      .filter((column) => column.requirement === "必須" && column.editable)
      .map((column) => column.name);
    const hidden = required.filter((name) => !visibleColumns.includes(name));

    const columns = hidden.length > 0 ? [...visibleColumns, ...hidden] : visibleColumns;
    if (hidden.length > 0) {
      // 並びは spec の順に戻す（後ろへ寄せると入力の順が仕様と違って見える）
      const order = spec.columns.map((column) => column.name);
      const merged = order.filter((name) => columns.includes(name));
      setVisibleColumns(merged);
      saveTableSettings(datasetId, table, {
        columns: merged,
        pageSize: effectivePageSize,
        knownColumns: order,
      });
      const labels = hidden
        .map((name) => spec.columns.find((column) => column.name === name)?.label ?? name)
        .join("、");
      toast.showSuccess(`必須の列を表示に加えました: ${labels}`);
      editing.startNew(editableColumns(spec, merged));
      return;
    }

    editing.startNew(editableColumns(spec, columns));
  };

  const createNewRow = async (afterSave?: () => void) => {
    if (!spec || editing.edit === null || saving) return;
    if (Object.keys(editing.edit.errors).length > 0) return;

    const columns = editableColumns(spec, editColumnNames);
    const payload = buildCreatePayload(columns, editing.edit);
    if (!validateCalendarDates()) return;

    // stop_times の追加は親 Trip の version が必須（同じ便への同時変更を防ぐ）。
    // 表から追加するときも、選んだ便の現在の version を取得して一緒に送る
    if (spec.table === "stop_times" && typeof payload.trip_id_pk === "number") {
      setPreparingSave(true);
      try {
        const parent = await api.get<TableRow>(
          `/api/datasets/${datasetId}/trips/${payload.trip_id_pk}`,
        );
        payload.version = parent.version ?? 0;
      } catch (error) {
        reportSaveError(error, columns);
        return;
      } finally {
        setPreparingSave(false);
      }
    }

    // `useCreateRow` は payload をそのまま送る（`{values: …}` で包まない）
    createRow.mutate(payload, {
      onSuccess: (created) => {
        editing.cancel();
        afterSave?.();
        toast.showSuccess(
          "作成しました",
          spec.primary_gtfs_id && typeof created[spec.primary_gtfs_id] === "string"
            ? String(created[spec.primary_gtfs_id])
            : undefined,
        );
      },
      onError: (error) => reportSaveError(error, columns),
    });
  };

  /**
   * 保存・作成の失敗を画面へ返す。
   *
   * **どこにも出ないエラーを作らない。** 指摘された列に入力欄があればその場に
   * 出すが、無い列（表示していない列・派生列・内部の属性名）を指されることが
   * ある。その場合はトーストで本文を出す — 入力欄に入れただけでは、赤い印が
   * どこにも見えないまま「保存できない」状態になる。
   */
  const reportSaveError = (error: unknown, columns: ColumnSpec[]) => {
    const fields = fieldErrorMap(error);
    const names = new Set(columns.map((column) => column.name));
    const inline = Object.fromEntries(Object.entries(fields).filter(([name]) => names.has(name)));
    const orphan = Object.keys(fields).filter((name) => !names.has(name));

    if (Object.keys(inline).length > 0) editing.setServerErrors(inline);
    if (orphan.length > 0 || Object.keys(inline).length === 0) toast.showError(error);
  };

  const validateCalendarDates = () => {
    if (spec?.table !== "calendar" || !editing.edit) return true;
    const { start_date: start, end_date: end } = editing.edit.values;
    if (start && end && start <= end) return true;
    editing.setServerErrors({ end_date: "開始日と終了日を入力し、終了日を開始日以降にしてください。" });
    return false;
  };

  const saveRow = (overrideVersion?: number, afterSave?: () => void) => {
    if (!spec || editing.edit === null) return;
    const original = editing.edit.original;
    if (!original) return;

    const columns = editableColumns(spec, editColumnNames);
    const payload = buildPayload(columns, editing.edit, original);

    if (Object.keys(payload).length === 0 || saving || !validateCalendarDates()) return;
    if (Object.keys(editing.edit.errors).length > 0) return;

    updateRow.mutate(
      {
        pk: editing.edit.pk,
        values: payload,
        version: overrideVersion ?? editing.edit.version,
      },
      {
        onSuccess: () => {
          editing.cancel();
          setConflict(null);
          afterSave?.();
          toast.showSuccess("保存しました");
        },
        onError: (error) => {
          // 409 は相手の値を見せて選ばせる（UI 設計 1-9）
          const conflictDetails = versionConflict<TableRow>(error);
          if (conflictDetails?.current) {
            setConflict({ current: conflictDetails.current, attempted: payload });
            return;
          }
          // 422 は該当セルにインラインで出す（UI 設計 6-2）
          reportSaveError(error, columns);
        },
      },
    );
  };

  const saveDraft = (afterSave?: () => void) => {
    if (isNewRow(editing.edit)) void createNewRow(afterSave);
    else saveRow(undefined, afterSave);
  };
  const canSave = dirty && !saving && Object.keys(editing.edit?.errors ?? {}).length === 0;

  const updateSearch = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    // 検索・並び・件数を変えたらカーソルの続き位置は無効になる
    if (!("after" in patch)) next.delete("after");
    setSearchParams(next);
  };

  /** 検索語を確定して履歴へ残す（Enter / 検索ボタン）。 */
  const commitKeyword = (value: string = searchDraft) => {
    const next = applyKeywordToParams(searchParams, value);
    setSearchDraft(value.trim());
    if (next.toString() === searchParams.toString()) return;
    setSearchParams(next);
  };

  const clearKeyword = () => {
    setSearchDraft("");
    commitKeyword("");
  };

  const clearSearchAndFilters = () => {
    const next = new URLSearchParams(searchParams);
    next.delete("q");
    next.delete("f");
    next.set("page", "1");
    next.delete("after");
    setSearchDraft("");
    setSearchParams(next);
  };

  const changeColumns = (columns: string[]) => {
    setVisibleColumns(columns);
    setAddedColumns([]);
    saveTableSettings(datasetId, table, {
      columns,
      pageSize: effectivePageSize,
      // 「見たうえで外した列」を記録する。次に spec が増えたときの判断材料
      knownColumns: spec?.columns.map((column) => column.name) ?? [],
    });
  };

  const changePageSize = (size: number) => {
    saveTableSettings(datasetId, table, {
      columns: visibleColumns,
      pageSize: size,
      knownColumns: spec?.columns.map((column) => column.name) ?? [],
    });
    updateSearch({ page_size: String(size), page: "1" });
  };

  const downloadCsv = () => {
    if (!spec || !rowsQuery.data) return;
    const csv = toCsv(visibleColumns, rowsQuery.data.items, (name) => {
      const column = spec?.columns.find((item) => item.name === name);
      const target = column?.reference_table
        ? specsQuery.data?.tables.find((item) => item.table === column.reference_table)
        : undefined;
      return target?.primary_gtfs_id ?? null;
    });
    const blob = new Blob([BOM + csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${table}_page${page}.csv`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  if (specQuery.isPending || summary.isPending) {
    return <TableSkeleton rows={8} columns={7} label="テーブルを読み込み中…" />;
  }

  if (specQuery.isError || summary.isError || !spec) {
    const error = specQuery.error ?? summary.error;
    const tables = specsQuery.data?.tables.filter((item) => !item.menu_hidden) ?? [];
    const projectId = summary.data?.dataset.project?.id;
    const backTo = projectId ? `/projects/${projectId}` : "/dashboard";
    const backLabel = projectId ? "Dataset 一覧へ" : "ダッシュボードへ";
    return (
      <div className="space-y-3">
        <div
          role="alert"
          className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] p-3 text-sm text-[var(--state-error-text)]"
        >
          {ApiError.is(error) ? describeError(error).message : "テーブルを読み込めませんでした。"}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <button
            type="button"
            onClick={() => {
              if (specQuery.isError) void specQuery.refetch();
              if (summary.isError) void summary.refetch();
            }}
            className="rounded border border-[var(--ui-border)] px-2 py-1 hover:bg-[var(--ui-surface-subtle)]"
          >
            再試行
          </button>
          <Link
            to={`/datasets/${datasetId}`}
            className="rounded border border-[var(--ui-border)] px-2 py-1 text-[var(--ui-accent)] hover:bg-[var(--ui-surface-subtle)]"
          >
            Dataset の概要へ
          </Link>
          <Link
            to={backTo}
            className="text-[var(--ui-accent)] underline hover:no-underline"
          >
            {backLabel}
          </Link>
        </div>
        {!summary.isError && tables.length > 0 && (
          <details className="rounded border border-[var(--ui-border)] p-2 text-sm">
            <summary className="cursor-pointer text-[var(--ui-text)]">
              テーブル一覧から選ぶ
            </summary>
            <ul className="mt-2 grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
              {tables.map((item) => (
                <li key={item.table}>
                  <Link
                    to={
                      item.single_row
                        ? `/datasets/${datasetId}/${item.resource}`
                        : `/datasets/${datasetId}/tables/${item.table}`
                    }
                    className="text-[var(--ui-accent)] hover:underline"
                  >
                    {item.label}（{item.table}）
                  </Link>
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    );
  }

  const data = changingView ? undefined : rowsQuery.data;
  // **初回取得・再取得・成功・失敗を分ける。** 初回取得中は件数も行もまだ無いので
  // 「0 件」「行がありません」を出さず、骨格行を見せる。再取得中は前の行を
  // 残したまま「更新中」だけを示す。
  const initialLoading = changingView || (data === undefined && !rowsQuery.isError);
  const refreshing = rowsQuery.isFetching && data !== undefined;
  const toggleSelect = (pk: number) => {
    setSelected((previous) => {
      const next = new Set(previous);
      if (next.has(pk)) next.delete(pk);
      else next.add(pk);
      return next;
    });
  };

  const toggleAll = (pks: number[]) => {
    setSelected((previous) => {
      const all = pks.every((pk) => previous.has(pk));
      return all ? new Set() : new Set(pks);
    });
  };

  /**
   * 選択した行を消す。進行と結果だけを画面が持ち、送信はフックに任せる。
   *
   * **消せなかった行を黙って落とさない** — 何が残ったのかを一覧に出す（要件16）。
   */
  const runBulkDelete = async () => {
    const targets = (data?.items ?? []).filter((row) => selected.has(row.pk));
    setBulkFailures([]);
    setBulkProgress({ done: 0, total: targets.length });

    const parentKeyOf = (row: TableRow): string | number | null => {
      for (const field of ["trip_pk", "service_pk", "shape_pk"]) {
        const value = row[field];
        if (typeof value === "number") return `${field}:${value}`;
      }
      return null;
    };
    const outcome = await bulkDelete.mutateAsync({
      rows: targets.map((row) => ({
        pk: row.pk,
        version: row.version ?? 0,
        parentKey: parentKeyOf(row),
      })),
      onProgress: (done) => setBulkProgress({ done, total: targets.length }),
    });

    setBulkProgress(null);
    // **内部 pk では利用者に伝わらない。** どの行が残ったのかは GTFS の ID
    // （無ければ名前）で示す
    setBulkFailures(
      outcome.failures.map((failure) => {
        const row = targets.find((item) => item.pk === failure.pk);
        return {
          ...failure,
          label: row ? rowLabel(row, spec) : `#${failure.pk}`,
        };
      }),
    );
    setSelected(new Set());
    setBulkOpen(false);
    if (outcome.failures.length === 0) {
      toast.showSuccess(t("common.deleteResult", { ok: outcome.deleted }));
    }
  };

  const rowCountCache = summary.data?.row_counts[table];
  const filterQuery = filtersToQuery(filters);
  const hasActiveQuery = keyword !== "" || filters.length > 0;
  const emptyResults = data !== undefined && data.items.length === 0 && hasActiveQuery;
  const filteredTotal = hasActiveQuery ? (data?.total ?? null) : null;
  // 件数は行と同じ応答（`rowsQuery.data.total`）から取る。概要の集計は
  // 別クエリなので、作成・削除直後に片方だけ先に新しくなると「古い件数と
  // 新しい行」が混在して見える。行と件数を同じタイミングで切り替える。
  const displayedRowCount =
    (!hasActiveQuery ? data?.total : undefined) ?? rowCountCache;
  const countBusy = refreshing || saving;

  return (
    <div className="table-workspace space-y-3">
      {/* --- 1 段目: 見出し・件数・列/CSV ------------------------------- */}
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-xl font-bold">
          {spec.label}
          <span className="ml-2 font-mono text-sm font-normal text-[var(--ui-text-muted)]">
            {spec.table}
          </span>
        </h1>
        <span className="num text-sm text-[var(--ui-text-muted)]">
          {displayedRowCount !== undefined && !countBusy
            ? `全 ${displayedRowCount.toLocaleString()} 行`
            : ""}
          {filteredTotal !== null && !countBusy
            ? ` / 条件一致 ${filteredTotal.toLocaleString()} 件`
            : ""}
        </span>
        {refreshing && (
          <span role="status" className="text-xs text-[var(--ui-text-muted)]">
            更新中…
          </span>
        )}
        <span className="badge badge-neutral">Tier {spec.tier}</span>
        {spec.gtfs_file ? (
          <span className="font-mono text-xs text-[var(--ui-text-muted)]">{spec.gtfs_file}</span>
        ) : (
          <span
            className="text-xs text-[var(--ui-text-muted)]"
            title="GTFS のファイルに対応しない内部テーブルです（設計書 D-7 / D-8）"
          >
            内部テーブル
          </span>
        )}
        <span className="text-xs text-[var(--ui-text-muted)]">
          表示中 {visibleColumns.length}列／全{spec.columns.length}列
        </span>
        {spec.description && (
          <details className="relative">
            <summary
              className="flex h-6 w-6 cursor-pointer list-none items-center justify-center rounded-full border border-[var(--ui-border)] text-[var(--ui-text-muted)] hover:bg-[var(--ui-surface-subtle)]"
              aria-label="この表の説明"
              title="この表の説明"
            >
              <Icon name="info" size={14} />
            </summary>
            <p className="absolute left-0 top-full z-20 mt-1 w-80 rounded-[var(--radius-card)] border border-[var(--ui-border)] bg-[var(--ui-surface)] p-3 text-xs leading-relaxed text-[var(--ui-text)] shadow-[var(--ui-shadow-overlay)]">
              {spec.description}
            </p>
          </details>
        )}

        <div className="ml-auto flex items-center gap-2">
          <ColumnPicker spec={spec} visible={visibleColumns} onChange={changeColumns} />
          <button
            type="button"
            onClick={downloadCsv}
            title="いま表示している列・絞り込み・並び順のまま CSV に書き出します（GTFS の Export とは別です）"
            className="inline-flex items-center gap-1 rounded border border-[var(--ui-border)] px-2 py-1 text-sm hover:bg-[var(--ui-surface-subtle)]"
          >
            <Icon name="download" size={14} />
            表示中を CSV
          </button>
        </div>
      </div>

      {/* **停留所が 1 件も無くても、表だけで作り始められる入口。**
          表形式の直接編集が主な入口で、Excel は従来の方法として折りたたむ */}
      {spec.table === "stops" && (
        <details className="rounded border border-[var(--ui-border)] p-2 text-xs">
          <summary className="cursor-pointer text-[var(--ui-text-muted)]">
            Excel ファイルで出し入れする（従来の方法）
          </summary>
          <div className="mt-2">
            <StopsExcelImportExport
              datasetId={datasetId}
              editable={
                rowEditReason === null &&
                editing.edit === null &&
                !stopsDraftDirty &&
                !stopsApplying
              }
              hasExistingStops={(displayedRowCount ?? 0) > 0}
              onApplied={() => {
                void rowsQuery.refetch();
                void summary.refetch();
              }}
            />
          </div>
        </details>
      )}

      {/* --- 検索・フィルタ ----------------------------------------------- */}
      <fieldset disabled={editOpen} className="flex min-w-0 flex-wrap items-center gap-2">
        {spec.keyword_search_columns.length > 0 && (
          <form
            className="flex items-center gap-1"
            onSubmit={(event) => {
              event.preventDefault();
              commitKeyword();
            }}
          >
            <input
              type="search"
              value={searchDraft}
              onChange={(event) => setSearchDraft(event.target.value)}
              aria-label="キーワード検索"
              placeholder={`${spec.keyword_search_columns.join(" / ")} を検索`}
              className="w-72 rounded border border-[var(--ui-border)] px-2 py-1 text-sm bg-[var(--ui-surface)]"
            />
            <button
              type="submit"
              className="rounded border border-[var(--ui-border)] px-2 py-1 text-sm hover:bg-[var(--ui-surface-subtle)]"
            >
              検索
            </button>
            {(keyword !== "" || searchDraft !== "") && !emptyResults && (
              <button
                type="button"
                onClick={clearKeyword}
                className="rounded border border-[var(--ui-border)] px-2 py-1 text-xs hover:bg-[var(--ui-surface-subtle)]"
              >
                検索を解除
              </button>
            )}
          </form>
        )}
        {keyword && spec.keyword_search_columns.some((column) => !visibleColumns.includes(column)) && (
          <p className="w-full text-sm text-[var(--ui-text)]">
            検索には非表示の列も含まれます。
            {" "}{spec.columns.filter((column) =>
              spec.keyword_search_columns.includes(column.name) && !visibleColumns.includes(column.name)
            ).map((column) => column.label).join("、")}
          </p>
        )}
        {/* **列を選ばずにかけたい絞り込み。** ルート・運行日・方向は便を
            探すときに毎回使うため、「＋ 絞り込み」で列を選ぶ手間を挟まず
            常時出しておく（要件18）。同じ `filters` state を共有するので、
            下の FilterBar のチップとしても見え、✕ で外せば連動して空になる */}
        {spec.table === "trips" && (
          <TripQuickFilters
            spec={spec}
            filters={filters}
            onChange={applyFilters}
            datasetId={datasetId}
            profile={profile}
          />
        )}
        <FilterBar
          spec={spec}
          filters={filters}
          onChange={applyFilters}
          datasetId={datasetId}
          profile={profile}
        />
        <div className="ml-auto flex items-center gap-2">
          {/* **順番にデータを作れるようにする入口。** 取り込む GTFS が無い場合、
              事業者 → 運行日 → 停留所 → 路線 → 便 の順にここから作る */}
          {spec.editable && (spec.table !== "stops" || rowEditReason !== null) && (
            <button
              type="button"
              onClick={startNewRow}
              disabled={rowEditReason !== null || editing.edit !== null || stopsDraftDirty}
              title={
                rowEditReason ??
                (editing.edit !== null
                  ? "編集中です。保存または取消してから追加してください"
                  : `${spec.label}に行を追加します`)
              }
              aria-label="+ 新規"
              className="inline-flex items-center gap-1 rounded border border-[var(--ui-border)] px-2 py-1 text-sm hover:bg-[var(--ui-surface-subtle)]"
            >
              <Icon name="plus" size={14} />
              新規
            </button>
          )}
          {/* **年16日×2運行日を手で入れさせない。** calendar_dates はここが
              主な入口なので、行を1件ずつ足す代わりの手段をここに置く */}
          {spec.table === "calendar_dates" && (
            <button
              type="button"
              onClick={() => setHolidayOpen(true)}
              disabled={rowEditReason !== null}
              title={rowEditReason ?? "日本の祝日をまとめて例外日に設定します"}
              className="rounded border border-[var(--ui-border)] px-2 py-1 text-sm hover:bg-[var(--ui-surface-subtle)]"
            >
              祝日をまとめて設定
            </button>
          )}
        </div>
      </fieldset>

      {missingReadings.data && missingReadings.data.total > 0 && readingField && (
        <div className="banner banner-warning flex flex-wrap items-center gap-2">
          <span>読み未設定 {missingReadings.data.total.toLocaleString()} 件</span>
          <Link
            to={`/datasets/${datasetId}/readings?table=${encodeURIComponent(table)}&field=${encodeURIComponent(readingField)}&lang=${READING_LANGUAGE}`}
            className="font-medium underline"
          >
            読み仮名を設定する
          </Link>
        </div>
      )}

      {/* --- 巨大テーブルの注意 ------------------------------------------- */}
      {keyset && (
        <p className="banner banner-info">
          このテーブルは行数が多いため、ページ番号ではなくカーソルで送ります。
          {table === "shape_points" && (
            <>
              {" "}
              1 形状ずつ見る場合は{" "}
              <Link
                to={`/datasets/${datasetId}/tables/shapes`}
                className="underline hover:no-underline"
              >
                shapes
              </Link>{" "}
              から形状を選んでください。
            </>
          )}
          {table === "stop_times" && (
            <>
              {" "}
              1 便ずつ見る場合は{" "}
              <Link
                to={`/datasets/${datasetId}/tables/trips`}
                className="underline hover:no-underline"
              >
                trips
              </Link>{" "}
              から便を選んでください。
            </>
          )}
        </p>
      )}

      {/* **旧版のファイルであることを編集の前に伝える。** 編集はできるが
          第4.0版の出力には出ないので、作ったのに Export に無いという食い違いが
          起きる。出力の版は Dataset の設定で決まる（設計書 D-14 / G-3） */}
      {spec.legacy_jp && (
        <p className="banner banner-info">
          これは <strong>GTFS-JP 旧版</strong>（初版〜第3版）のファイルです。編集・追加は
          できますが、<strong>第4.0版で出力するときは含まれません</strong>。旧版として
          出力する場合は{" "}
          <Link to={`/datasets/${datasetId}`} className="underline hover:no-underline">
            概要
          </Link>{" "}
          で出力する版を変更してください。取り込んだ行はどちらの設定でも消えません。
        </p>
      )}

      {/* **編集できない理由と行き先を示す。** ボタンが無い理由が分からないと
          「壊れている」と受け取られる（UI 設計 1-6） */}
      {spec && !spec.editable && spec.table === "shape_points" && canEdit && (
        <p className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] px-3 py-2 text-xs bg-[var(--ui-surface)]">
          点列はここでは編集できません。1 点だけ書き換えても地図用の形状
          （`geom`・簡略化・全長）が追従しないためです。編集は{" "}
          <Link
            to={`/datasets/${datasetId}/tables/shapes`}
            className="text-[var(--ui-accent)] underline"
          >
            shapes
          </Link>{" "}
          の行から <strong>形状編集画面</strong> を開いて行ってください（保存のたびに
          形状を作り直します）。
        </p>
      )}

      {/* **列を勝手に足したことを黙らない。** 表の形が変わった理由を伝える */}
      {addedColumns.length > 0 && (
        <p className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] px-3 py-2 text-xs bg-[var(--ui-surface)]">
          この表に列が追加されたため表示に含めました:{" "}
          <strong>
            {addedColumns
              .map((name) => spec?.columns.find((column) => column.name === name)?.label ?? name)
              .join("・")}
          </strong>
          。不要なら「列」から外せます。
        </p>
      )}

      {/* --- 編集中の操作の案内 ------------------------------------------- */}
      {editing.edit !== null && (
        <div className="banner banner-info sticky top-0 z-20 flex flex-wrap items-center gap-2">
          {creatingNew ? "行を追加しています。" : "1 行を編集しています。"}
          {/* **自動で入れた値であることを明かす。** 黙って入っていると
              「既にある値」と誤解され、そのまま保存されうる（UI 設計 1-10） */}
          {creatingNew && suggestedNote.length > 0 && (
            <span>
              {" "}自動で入れた値:{" "}
              {suggestedNote.map((entry, index) => (
                <span key={entry.name}>
                  {index > 0 && " / "}
                  {entry.column?.label ?? entry.name} ={" "}
                  {entry.column?.references &&
                  entry.column.reference_table &&
                  /^\d+$/.test(entry.value) ? (
                    <SuggestedReferenceLabel
                      datasetId={datasetId}
                      table={entry.column.reference_table}
                      targetSpec={specsQuery.data?.tables.find(
                        (item) => item.table === entry.column?.reference_table,
                      )}
                      pk={Number(entry.value)}
                    />
                  ) : (
                    entry.value
                  )}
                </span>
              ))}
              。上書きできます。
            </span>
          )}
          <SaveModeNotice mode="row" creating={creatingNew} extra="検索・絞り込み・ページ移動は保存または取消の後にできます。" />
          <button type="button" disabled={!canSave} onClick={() => saveDraft()} className="ml-auto rounded bg-[var(--ui-accent)] px-3 py-1.5 text-white hover:bg-[var(--ui-accent-hover)] disabled:bg-[var(--ui-disabled-bg)] disabled:text-[var(--ui-disabled-text)]">{creatingNew ? "作成" : "保存"}</button>
          <button type="button" disabled={saving} onClick={requestCancelEdit} className="rounded border border-current px-3 py-1.5">取消</button>
        </div>
      )}

      {blocker.state === "blocked" && (
        <ConfirmDialog open title="未保存の変更があります"
          confirmLabel="破棄して移動" cancelLabel="編集を続ける" destructive busy={saving || stopsApplying}
          onCancel={() => { if (!saving && !stopsApplying) blocker.reset(); }}
          onConfirm={() => { if (!stopsApplying) { editing.cancel(); blocker.proceed(); } }}
          footerActions={!stopsDraftDirty ? (
            <button
              type="button"
              disabled={!canSave || saving}
              onClick={() => saveDraft(blocker.proceed)}
              className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent-hover)] disabled:opacity-50"
            >
              保存して移動
            </button>
          ) : undefined}>
          <p>編集内容を保存するか、破棄して移動してください。</p>
        </ConfirmDialog>
      )}

      <ConfirmDialog
        open={discardEditOpen}
        title="未保存の変更があります"
        confirmLabel="変更を破棄"
        cancelLabel="編集を続ける"
        destructive
        busy={saving}
        onCancel={() => setDiscardEditOpen(false)}
        onConfirm={() => {
          setDiscardEditOpen(false);
          editing.cancel();
        }}
      >
        <p>保存していない変更を破棄して、編集を終了しますか？</p>
      </ConfirmDialog>

      {initialLoading && (
        <p role="status" className="text-sm text-[var(--ui-text-muted)]">
          {spec.gtfs_file ?? spec.table} を読み込み中…
        </p>
      )}

      {!changingView && rowsQuery.isError && (
        <div className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] p-3 text-sm text-[var(--state-error-text)]">
          <p>
            {ApiError.is(rowsQuery.error)
              ? describeError(rowsQuery.error).message
              : "行を読み込めませんでした。"}
          </p>
          {ApiError.is(rowsQuery.error) && rowsQuery.error.requestId && (
            <p className="mt-1 break-all text-sm">リクエストID {rowsQuery.error.requestId}</p>
          )}
          {ApiError.is(rowsQuery.error) && rowsQuery.error.code === "VALIDATION_ERROR" && (
            <p className="mt-1 text-xs">絞り込みまたは並び替えの指定を見直してください。</p>
          )}
          <button
            type="button"
            onClick={() => void rowsQuery.refetch()}
            className="mt-2 rounded border border-[var(--state-error-border)] px-2 py-0.5 text-xs hover:bg-[var(--state-error-bg)]"
          >
            再試行
          </button>
        </div>
      )}

      {selected.size > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded border border-[var(--state-info-border)] bg-[var(--state-info-bg)] px-3 py-2 text-sm">
          <span>{t("common.selected", { count: selected.size })}</span>
          <button
            type="button"
            onClick={() => setBulkOpen(true)}
            disabled={rowEditReason !== null || bulkProgress !== null || stopsDraftDirty}
            title={rowEditReason ?? undefined}
            className="rounded bg-rose-600 px-2 py-1 text-xs font-medium text-white hover:bg-rose-700 disabled:opacity-50"
          >
            {bulkProgress
              ? t("common.deleting", { done: bulkProgress.done, total: bulkProgress.total })
              : t("common.deleteSelected")}
          </button>
          <button
            type="button"
            onClick={() => setSelected(new Set())}
            className="rounded border border-[var(--ui-border)] px-2 py-1 text-xs"
          >
            {t("common.clearSelection")}
          </button>
        </div>
      )}

      {/* **消せなかった行を黙って落とさない。** 参照されている行は残るので、
          どれがなぜ残ったのかを出す（要件16） */}
      {bulkFailures.length > 0 && (
        <div className="rounded border border-[var(--state-warning-border)] bg-[var(--state-warning-bg)] px-3 py-2 text-xs text-[var(--state-warning-text)]">
          <p className="font-medium">{t("common.deleteFailedRows")}</p>
          <ul className="mt-1 space-y-0.5">
            {bulkFailures.map((item) => (
              <li key={item.pk}>
                {item.label}: {item.message}
              </li>
            ))}
          </ul>
        </div>
      )}

      <ConfirmDialog
        open={bulkOpen}
        title={t("common.deleteSelectedTitle", { count: selected.size })}
        confirmLabel={t("common.deleteSelected")}
        destructive
        busy={bulkProgress !== null}
        onConfirm={() => void runBulkDelete()}
        onCancel={() => setBulkOpen(false)}
      >
        <p>{t("common.deleteSelectedBody")}</p>
      </ConfirmDialog>

      {holidayOpen && (
        <HolidayBulkDialog
          datasetId={datasetId}
          defaultFrom={firstDayOfMonth(0)}
          defaultTo={lastDayOfMonth(11)}
          onClose={() => setHolidayOpen(false)}
          onApplied={() => setHolidayOpen(false)}
        />
      )}

      {(initialLoading || data !== undefined) && (
        <section className="table-workspace-results" aria-label="表とページ操作">
          {spec.table === "stops" && rowEditReason === null && data !== undefined ? (
            <StopsTableEntry
              key={`${datasetId}:${location.key}`}
              datasetId={datasetId}
              editable={editing.edit === null}
              disabledReason={
                editing.edit !== null
                  ? "表の行を編集中です。保存または取消してから入力してください。"
                  : null
              }
              visibleStops={data.items}
              allowBlankRows={!hasActiveQuery && (data.total ?? 0) === 0}
              visibleColumns={visibleColumns}
              emptyMessage={
                keyword
                  ? `「${keyword}」に一致する${spec.label}はありません。`
                  : `条件に一致する${spec.label}はありません。`
              }
              onClearSearch={hasActiveQuery ? clearSearchAndFilters : undefined}
              selected={selected}
              onToggleSelect={toggleSelect}
              onToggleAll={toggleAll}
              onRequestDelete={setDeleteTarget}
              onDraftChange={setStopsDraftDirty}
              onApplyingChange={setStopsApplying}
              onApplied={() => {
                void rowsQuery.refetch();
                void summary.refetch();
              }}
            />
          ) : (
          <DataTable
            spec={spec}
            profile={profile}
            rows={editing.edit?.original && !data?.items.some((row) => row.pk === editing.edit?.pk)
              ? [editing.edit.original, ...(data?.items ?? [])] : data?.items ?? []}
            visibleColumns={displayColumns}
            sort={sort}
            onSortChange={(next) => {
              updateSearch({ sort: next, page: "1" });
            }}
            datasetId={datasetId}
            isLoading={initialLoading}
            refreshing={refreshing}
            edit={editing.edit}
            canEdit={canEdit && !summary.data?.dataset.is_readonly && !stopsDraftDirty}
            editReason={stopsDraftDirty ? "表形式の編集を反映または破棄してください。" : rowEditReason}
            onStartEdit={(row) => editing.start(row, editableColumns(spec, [...visibleColumns, ...spec.columns.filter((column) => column.requirement === "必須").map((column) => column.name)]))}
            onChangeCell={editing.change}
            onSave={() => {
              if (isNewRow(editing.edit)) void createNewRow();
              else saveRow();
            }}
            creating={isNewRow(editing.edit)}
            onCancelEdit={requestCancelEdit}
            onRequestDelete={setDeleteTarget}
            saving={saving}
            canSave={canSave}
            onPickLocation={canPickLocation ? () => setPickingLocation(true) : null}
            onCreateShapeForTrip={
              spec.table === "trips" && canEdit ? setCreatingShapeForTrip : undefined
            }
            onCopyTrip={spec.table === "trips" && canEdit && !editOpen ? setCopyingTrip : undefined}
            onCopyStop={spec.table === "stops" && rowEditReason === null && !editOpen && !stopsDraftDirty ? (row) => {
              const columns = spec.columns.filter((column) => column.editable);
              editing.startNew(columns, { ...row, stop_id: "", stop_code: "" });
            } : undefined}
            selected={selected}
            onToggleSelect={toggleSelect}
            onToggleAll={toggleAll}
            emptyMessage={
              keyword
                ? `「${keyword}」に一致する${spec.label}はありません。`
                : `条件に一致する${spec.label}はありません。`
            }
            onClearSearch={hasActiveQuery ? clearSearchAndFilters : undefined}
          />
          )}
          <fieldset disabled={editOpen || stopsApplying} className="table-workspace-pagination flex min-w-0 flex-wrap items-center gap-3 px-3 py-2">
            <Pagination
              page={page}
              pageSize={effectivePageSize}
              total={data?.total ?? null}
              hasMore={data?.has_more ?? false}
              rowCount={data?.items.length ?? 0}
              loading={initialLoading || refreshing || saving}
              keyset={keyset}
              canGoBack={keyset ? cursorStack.length > 0 : page > 1}
              onPageChange={(next) => updateSearch({ page: String(next) })}
              onNext={() => {
                if (keyset) {
                  const nextCursor = data?.next_cursor ?? null;
                  if (nextCursor === null) return;
                  setSearchParams(appendCursorParam(searchParams, nextCursor));
                } else {
                  updateSearch({ page: String(page + 1) });
                }
              }}
              onPrevious={() => {
                if (keyset) {
                  setSearchParams(popCursorParam(searchParams));
                } else {
                  updateSearch({ page: String(Math.max(1, page - 1)) });
                }
              }}
            />

            <label className="ml-auto flex items-center gap-1 text-xs text-[var(--ui-text-muted)]">
              表示件数
              <select
                value={effectivePageSize}
                onChange={(event) => changePageSize(Number(event.target.value))}
                className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1 py-0.5 bg-[var(--ui-surface)]"
              >
                {[25, 50, 100, 200].map((size) => (
                  <option key={size} value={size}>
                    {size}
                  </option>
                ))}
              </select>
            </label>
          </fieldset>
          {Object.keys(filterQuery).length > 0 && data?.total === null && (
            <p className="px-3 pb-2 text-xs text-[var(--ui-text-muted)]">
              絞り込み後の総件数は表示していません（大規模テーブルでは数えるのに時間がかかるため）。
            </p>
          )}
        </section>
      )}

      {/* **形状は便に対して割り当てるもの。** 便の一覧からその場で作れる
          ようにする（要件21）。作成後は Shape Editor を自動生成の下書き
          付きで開く（`?seed=1`） */}
      {creatingShapeForTrip && (
        <CreateShapeForTripDialog
          datasetId={datasetId}
          tripPk={creatingShapeForTrip.pk}
          tripVersion={
            typeof creatingShapeForTrip["version"] === "number"
              ? creatingShapeForTrip["version"]
              : null
          }
          onClose={() => setCreatingShapeForTrip(null)}
          onCreated={(shapePk) => {
            const tripPk = creatingShapeForTrip.pk;
            setCreatingShapeForTrip(null);
            void navigate(`/datasets/${datasetId}/shapes/${shapePk}?trip_pk=${tripPk}&seed=1`);
          }}
        />
      )}

      {/* **白紙から埋めるより、似た便を複製して時刻だけ直すほうが早い
          ことが多い（要件18）。** 便の一覧からその場で複製できるようにする */}
      {copyingTrip && (
        <CopyTripDialog
          datasetId={datasetId}
          tripPk={copyingTrip.pk}
          onClose={() => setCopyingTrip(null)}
          onCopied={(newPk, newTripId) => {
            setCopyingTrip(null);
            toast.showSuccess("便を複製しました", newTripId);
            void navigate(`/datasets/${datasetId}/trips/${newPk}`);
          }}
        />
      )}

      {/* **座標は地図から選べる。** `36.695123` と `36.965123` の違いは
          数字を読んでも気付けない（要件19 / UI 設計 7章）。
          Leaflet は重いので、開くまで読み込まない */}
      {pickingLocation && latColumn && lonColumn && (
        <Suspense fallback={null}>
          <LocationPickerDialog
            open={pickingLocation}
            datasetId={datasetId}
            current={editedLatLon}
            initialCenter={focusCenter}
            label={editedLabel}
            excludePk={editing.edit !== null && !isNewRow(editing.edit) ? editing.edit.pk : null}
            onCancel={() => setPickingLocation(false)}
            onPick={(value) => {
              // 行の入力欄へ戻すだけ。**サーバへはここで書かない**
              // （保存の作法を画面の中で揃える / SaveModeNotice の row）
              editing.change(latColumn, String(value.lat));
              editing.change(lonColumn, String(value.lon));
              setPickingLocation(false);
            }}
          />
        </Suspense>
      )}

      {conflict !== null && (
        <ConflictDialog
          open
          spec={spec}
          current={conflict.current}
          attempted={conflict.attempted}
          busy={updateRow.isPending}
          onDiscard={() => {
            setConflict(null);
            editing.cancel();
            void rowsQuery.refetch();
          }}
          onOverwrite={(currentVersion) => saveRow(currentVersion)}
        />
      )}

      {deleteTarget !== null && (
        <DeleteRowDialog
          open
          datasetId={datasetId}
          resource={spec.resource}
          spec={spec}
          row={deleteTarget}
          busy={deleteRow.isPending}
          error={deleteRow.error}
          onCancel={() => {
            setDeleteTarget(null);
            deleteRow.reset();
          }}
          onConfirm={(cascade) => {
            deleteRow.mutate(
              {
                pk: deleteTarget.pk,
                version: deleteTarget.version ?? 0,
                cascade,
              },
              {
                onSuccess: (result) => {
                  setDeleteTarget(null);
                  const cascaded = Object.entries(result.cascaded)
                    .map(([name, count]) => `${name} ${count}件`)
                    .join("、");
                  toast.showSuccess("削除しました", cascaded ? `連鎖削除: ${cascaded}` : undefined);
                },
              },
            );
          }}
        />
      )}

    </div>
  );
}
