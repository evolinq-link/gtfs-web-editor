import { useCallback, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";

import { ApiError, NetworkError } from "../../api/client";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Icon } from "../../components/Icon";
import { SaveModeNotice } from "../../components/SaveModeNotice";
import { BlockSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import { useImeGuard } from "../../lib/imeEnter";
import { disabledReason } from "../../lib/permissionReason";
import { queryKeys } from "../../lib/queryKeys";
import { useCancelOnEscape } from "../../lib/useCancelOnEscape";
import { useDatasetSummary } from "../datasets/useDatasets";
import { useTripMap } from "../map/useGeoData";
import type { TripMap } from "../map/useGeoData";
import { CreateShapeForTripDialog } from "../shapes/CreateShapeForTripDialog";
import { ReferencePicker } from "../tables/ReferencePicker";
import { useBulkDeleteRows, useUpdateRow } from "../tables/useTableMutations";
import { CopyTripDialog } from "./CopyTripDialog";
import { StopTimesEditor } from "./StopTimesEditor";
import {
  followingDelta as computeFollowingDelta,
  followingUnavailableReason,
  formatSeconds,
  toSeconds,
  validateTimes,
} from "./stopTimeEdit";
import { useTripRow } from "./useTripRow";
import { useTimeShift, useUpdateStopTime } from "./useTripEdit";
import type { TimeShiftResult } from "./useTripEdit";

/**
 * S-07 Trip Editor（UI 設計 8章）。
 *
 * `GET /trips/{pk}/map` の 1 リクエストで便の情報・停車列・形状が揃う
 * （API 設計 6-8）。停車列の表と、複製・時刻シフトの操作をここに置く。
 *
 * **時刻シフトは必ず dry_run を先に実行する**（UI 設計 8-2）。24 時間超を
 * またぐ結果は直感に反するため、前後の値を見てから確定させる。
 */
interface StopTimeEdit {
  pk: number;
  sequence: number;
  arrival: string;
  departure: string;
  /** 編集を始めたときの値。どれだけずらしたか（差）を出すのに使う。 */
  originalArrival: string;
  originalDeparture: string;
  errors: { arrival: string | null; departure: string | null };
}

function hasError(edit: StopTimeEdit): boolean {
  return edit.errors.arrival !== null || edit.errors.departure !== null;
}

/** 時刻の入力欄。Enter で保存、Esc で取消。 */
function TimeInput({
  label,
  value,
  error,
  autoFocus = false,
  onChange,
  onSave,
  onCancel,
}: {
  label: string;
  value: string;
  error: string | null;
  autoFocus?: boolean;
  onChange: (value: string) => void;
  onSave: () => void;
  onCancel: () => void;
}) {
  // 時刻でも IME が有効なことがある。変換確定の Enter で保存しない
  const ime = useImeGuard();

  return (
    <span className="inline-block">
      <input
        type="text"
        inputMode="numeric"
        aria-label={label}
        aria-invalid={error !== null}
        autoFocus={autoFocus}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onCompositionEnd={ime.onCompositionEnd}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            if (!ime.isCommitKey(event)) return;
            event.preventDefault();
            onSave();
          }
          if (event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            onCancel();
          }
        }}
        className={`w-24 rounded border px-1 py-0.5 text-sm tabular-nums ${
          error
            ? "border-[var(--state-error-border)]"
            : "border-[var(--ui-border)]"
        } bg-[var(--ui-surface)]`}
      />
      {error && (
        <span className="block text-xs text-[var(--state-error-text)]">
          {error}
        </span>
      )}
    </span>
  );
}

/**
 * Trip を切り替えたら編集状態をすべて捨てる。
 *
 * 同じルート定義のまま `pk` だけが変わると React はインスタンスを再利用するため、
 * 選択中の停車時刻や全置換エディタの下書きが前の便のまま残り、別の便へ
 * 保存・削除してしまう。`key` で丸ごと作り直す。
 */
export function TripEditorPage() {
  const params = useParams<{ ds: string; pk: string }>();
  return <TripEditorPageContent key={`${params.ds ?? ""}:${params.pk ?? ""}`} />;
}

function TripEditorPageContent() {
  const params = useParams<{ ds: string; pk: string }>();
  const datasetId = Number(params.ds);
  const tripPk = Number(params.pk);
  const navigate = useNavigate();
  const toast = useToast();

  const summary = useDatasetSummary(datasetId);
  // **この Dataset の所属 Project での実効権限を見る。** グローバルな
  // `usePermission()` はシステム管理者かどうかしか見ておらず、Project 内
  // ロール（owner/editor）を反映しない（設計書 E-11）。
  const canEdit = summary.data?.dataset.permissions.edit_gtfs ?? false;
  const tripMap = useTripMap(datasetId, tripPk);
  const [copyOpen, setCopyOpen] = useState(false);
  const [shiftOpen, setShiftOpen] = useState(false);
  // **並べ替え・追加・削除は別モード。** 時刻だけの直しより重い操作
  // （全置換）なので、ふだんは軽い一覧+時刻編集のままにしておく
  const [structuralEditOpen, setStructuralEditOpen] = useState(false);

  // --- 停車時刻の行編集（要件18）--------------------------------------------
  // **到着と出発は 1 行として保存する。** 到着 ≦ 出発 の整合が列どうしに
  // あるため、片方だけ保存すると一時的に壊れた行が残る（UI 設計 1-2）。
  const tripRow = useTripRow(datasetId, tripPk);
  const updateStopTime = useUpdateStopTime(datasetId, tripPk);
  const [editing, setEditing] = useState<StopTimeEdit | null>(null);
  const [discardEditOpen, setDiscardEditOpen] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  // **1 件直したら、それより後ろの停車も同じ差でずらす。** 途中の停留所で
  // 遅れを足したとき、以降を 1 件ずつ直す手間を省く。対象停車の更新と後続の
  // シフトはサーバで 1 トランザクションにまとめて保存する
  const [shiftFollowing, setShiftFollowing] = useState(false);
  // **到着を変えたら出発も同じだけずらす。** 停車時間（到着〜出発）を保つ
  const [keepDwell, setKeepDwell] = useState(false);

  // --- 形状（経路）が無い便への導線（要件21）---------------------------------
  // **「形状なし」を行き止まりにしない。** 既存の形状を選ぶか、この便の
  // 停留所を初期値にした Shape Editor をその場で開けるようにする。
  const [pickingShape, setPickingShape] = useState(false);
  const [pickedShapePk, setPickedShapePk] = useState("");
  const [createShapeOpen, setCreateShapeOpen] = useState(false);
  const updateTripShape = useUpdateRow(datasetId, "trips", "trips");
  const editingDirty =
    editing !== null &&
    (editing.arrival !== editing.originalArrival ||
      editing.departure !== editing.originalDeparture);
  const closeEditing = useCallback(() => {
    setEditing(null);
    setSaveError(null);
    setDiscardEditOpen(false);
  }, []);
  const requestCancelEdit = useCallback(() => {
    if (editing === null || updateStopTime.isPending) return;
    if (editingDirty) setDiscardEditOpen(true);
    else closeEditing();
  }, [closeEditing, editing, editingDirty, updateStopTime.isPending]);
  // 入力欄の外にフォーカスがあっても Esc で編集をやめられるようにする。
  // ただし変更があるときは確認してから破棄する。
  useCancelOnEscape(
    editing !== null && !updateStopTime.isPending,
    requestCancelEdit,
  );

  const readonly = summary.data?.dataset.is_readonly ?? false;
  const canEditTimes = canEdit && !readonly;
  const editReason = disabledReason("edit_gtfs", canEdit, { readonly });

  // --- 停車の複数選択・削除（急行便・区間便を作る / 要件18）----------------
  // **この一覧の上で直接外せるようにする。** 停車列エディタ（並べ替え）へ
  // 切り替えなくても、通過する停留所を選んで外すだけの操作はここで完結する。
  // 削除は行ごとの DELETE（親 Trip の version で守る）なので、他の行の
  // 乗車・降車・走行距離のような値には触れない（全置換とは違い安全）。
  const queryClient = useQueryClient();
  const bulkDeleteStopTimes = useBulkDeleteRows(
    datasetId,
    "stop-times",
    "stop_times",
  );
  const [selectedStopTimes, setSelectedStopTimes] = useState<Set<number>>(
    new Set(),
  );

  const toggleStopTimeSelected = (pk: number, checked: boolean) =>
    setSelectedStopTimes((previous) => {
      const next = new Set(previous);
      if (checked) next.add(pk);
      else next.delete(pk);
      return next;
    });

  const removeSelectedStopTimes = () => {
    if (tripRow.version === null || selectedStopTimes.size === 0) return;
    const version = tripRow.version;
    const pks = [...selectedStopTimes];
    bulkDeleteStopTimes.mutate(
      {
        rows: pks.map((pk) => ({
          pk,
          version,
          // 同じ便の複数行を消すと親 version が都度進むため、まとめて削除でも
          // 最新 version を引き継ぐ（`useBulkDeleteRows` の parentKey 単位）。
          parentKey: tripPk,
        })),
      },
      {
        onSuccess: (result) => {
          setSelectedStopTimes(new Set());
          const failedPks = new Set(result.failures.map((failure) => failure.pk));
          const removedPks = new Set(pks.filter((pk) => !failedPks.has(pk)));
          if (removedPks.size > 0) {
            // 再取得を待たずに行を消し、古い行が残って見える状態を避ける。
            // 取得結果が戻れば invalidate でサーバの内容に揃える。
            queryClient.setQueryData<TripMap>(
              queryKeys.tripMap(datasetId, tripPk),
              (previous) =>
                previous
                  ? {
                      ...previous,
                      stops: previous.stops.filter(
                        (stop) => !removedPks.has(stop.stop_time_pk),
                      ),
                    }
                  : previous,
            );
          }
          // `useBulkDeleteRows` は汎用の一覧しか無効化しない。この画面は
          // `trips/{pk}/map` を見ているので、これも合わせて捨てる。
          // 削除で親 Trip の version が進むため、version を取得する単行も捨てる
          void queryClient.invalidateQueries({
            queryKey: queryKeys.tripMap(datasetId, tripPk),
          });
          void queryClient.invalidateQueries({
            queryKey: queryKeys.tableAll(datasetId, "trips"),
          });
          void queryClient.invalidateQueries({
            queryKey: queryKeys.datasetSummary(datasetId),
          });
          void queryClient.invalidateQueries({
            queryKey: queryKeys.tripStopTimes(datasetId, tripPk),
          });
          void queryClient.invalidateQueries({
            queryKey: queryKeys.tableAll(datasetId, "stop_times"),
          });
          if (result.failures.length > 0) {
            toast.showError(
              new Error(
                `${result.deleted} 件を外しました。${result.failures.length} 件は外せません` +
                  `でした: ${result.failures[0]?.message ?? ""}`,
              ),
            );
          } else {
            toast.showSuccess(`${result.deleted} 件の停車を外しました`);
          }
        },
      },
    );
  };

  const startEdit = (item: {
    stop_time_pk: number;
    stop_sequence: number;
    arrival_time: string;
    departure_time: string;
  }) => {
    setSaveError(null);
    // 元の到着・出発のどちらかが空欄なら、後続追従は無効にする
    if (followingUnavailableReason(item.arrival_time, item.departure_time) !== null) {
      setShiftFollowing(false);
    }
    setEditing({
      pk: item.stop_time_pk,
      sequence: item.stop_sequence,
      arrival: item.arrival_time,
      departure: item.departure_time,
      originalArrival: item.arrival_time,
      originalDeparture: item.departure_time,
      errors: { arrival: null, departure: null },
    });
  };

  /**
   * 到着の入力。「出発も合わせてずらす」なら、出発を元の値から同じ差だけ動かす。
   * 到着がまだ読めない（入力途中）あいだは出発に触らない。
   */
  const changeArrival = (row: StopTimeEdit, value: string) => {
    let departure = row.departure;
    if (keepDwell) {
      const next = toSeconds(value);
      const originalArrival = toSeconds(row.originalArrival);
      const originalDeparture = toSeconds(row.originalDeparture);
      if (next !== null && originalArrival !== null && originalDeparture !== null) {
        const shifted = originalDeparture + (next - originalArrival);
        if (shifted >= 0) departure = formatSeconds(shifted);
      }
    }
    setSaveError(null);
    setEditing({
      ...row,
      arrival: value,
      departure,
      errors: validateTimes(value, departure),
    });
  };

  const save = () => {
    if (editing === null) return;
    const errors = validateTimes(editing.arrival, editing.departure);
    if (errors.arrival !== null || errors.departure !== null) {
      setEditing({ ...editing, errors });
      return;
    }
    if (tripRow.version === null) {
      toast.showError(
        new Error(
          "便の version を取得できていません。再読み込みしてください。",
        ),
      );
      return;
    }

    // 元の到着・出発のどちらかが空欄なら追従しない（画面でも無効化済み）
    const blockedReason = followingUnavailableReason(
      editing.originalArrival,
      editing.originalDeparture,
    );
    const useFollowing = shiftFollowing && blockedReason === null;
    const delta = useFollowing
      ? computeFollowingDelta(
          editing.originalArrival,
          editing.originalDeparture,
          editing.arrival,
          editing.departure,
        )
      : 0;
    if (useFollowing && delta === null) {
      const message =
        "後続の停車をずらすには、到着・出発の両方の時刻を入力してください（空欄は 0 時として扱いません）。";
      setSaveError(message);
      toast.showError(new Error(message));
      return;
    }

    const version = tripRow.version;
    setSaveError(null);
    updateStopTime.mutate(
      {
        stopTimePk: editing.pk,
        version,
        arrival_time: editing.arrival.trim() || null,
        departure_time: editing.departure.trim() || null,
        shift_following: useFollowing,
      },
      {
        onSuccess: (result) => {
          setEditing(null);
          setSaveError(null);
          if (result.shifted_stop_times > 0 && result.delta_seconds !== 0) {
            toast.showSuccess(
              `順 ${editing.sequence} の時刻を更新しました`,
              `後ろの停車 ${result.shifted_stop_times} 件を ${
                result.delta_seconds > 0 ? "+" : "−"
              }${formatSeconds(Math.abs(result.delta_seconds))} ずらしました`,
            );
          } else {
            toast.showSuccess(`順 ${editing.sequence} の時刻を更新しました`);
          }
        },
        onError: (error) => {
          // **入力を閉じない。** 保存に失敗したら直した値をそのまま残し、
          // 競合なら再取得、通信断なら成否の確認を案内する
          let message: string;
          if (ApiError.is(error) && error.code === "VERSION_CONFLICT") {
            message =
              "他の利用者がこの便を更新しました。最新の内容を読み込んでから、もう一度編集してください。";
            // 背後で最新を取り直しておく（編集欄の入力は保持する）
            void queryClient.invalidateQueries({
              queryKey: queryKeys.tripMap(datasetId, tripPk),
            });
            void queryClient.invalidateQueries({
              queryKey: queryKeys.tableAll(datasetId, "trips"),
            });
          } else if (error instanceof NetworkError) {
            message =
              "通信が途切れたため、保存できたか確認できません。最新の内容を確認してから、もう一度操作してください。";
            void queryClient.invalidateQueries({
              queryKey: queryKeys.tripMap(datasetId, tripPk),
            });
            void queryClient.invalidateQueries({
              queryKey: queryKeys.tableAll(datasetId, "trips"),
            });
          } else if (ApiError.is(error)) {
            message = describeError(error).message;
            const details = error.details;
            if (
              details !== null &&
              typeof details === "object" &&
              !Array.isArray(details)
            ) {
              const field = (details as { field?: unknown }).field;
              if (field === "arrival_time" || field === "departure_time") {
                setEditing((previous) => {
                  if (previous === null) return previous;
                  return field === "arrival_time"
                    ? { ...previous, errors: { ...previous.errors, arrival: message } }
                    : { ...previous, errors: { ...previous.errors, departure: message } };
                });
              }
            }
          } else {
            message = String(error);
          }
          setSaveError(message);
          toast.showError(new Error(message));
        },
      },
    );
  };

  if (tripMap.isPending) {
    return (
      <div className="space-y-4">
        <BlockSkeleton lines={5} label="便を読み込み中…" />
      </div>
    );
  }
  if (tripMap.isError || !tripMap.data) {
    return (
      <div className="space-y-2">
        <p className="text-sm text-[var(--state-error-text)]">
          {ApiError.is(tripMap.error)
            ? describeError(tripMap.error).message
            : "便を読み込めませんでした。"}
        </p>
        <Link
          to={`/datasets/${datasetId}/tables/trips`}
          className="text-sm text-[var(--ui-accent)] hover:underline"
        >
          便の一覧へ
        </Link>
      </div>
    );
  }

  const { trip, shape, stops, stops_truncated: truncated } = tripMap.data;
  // 編集中の停車の元の到着・出発に空欄があれば後続追従は無効（理由を画面に出す）
  const followingBlockedReason =
    editing === null
      ? null
      : followingUnavailableReason(
          editing.originalArrival,
          editing.originalDeparture,
        );

  const routeLabel = trip.route
    ? trip.route.route_short_name ?? trip.route.route_long_name ?? trip.route.route_id
    : null;
  const firstTime = (stops[0]?.departure_time ?? stops[0]?.arrival_time ?? "").slice(0, 5);
  const headingParts = [
    routeLabel,
    trip.trip_headsign,
    firstTime ? `${firstTime}発` : null,
  ].filter(Boolean);

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-center gap-3">
        <div className="min-w-0">
          <h1 className="text-xl font-bold">
            {headingParts.length > 0 ? headingParts.join(" ") : trip.trip_id}
            <span className="ml-2 font-mono text-sm font-normal text-[var(--ui-text-muted)]">
              （便ID: {trip.trip_id}）
            </span>
          </h1>
          <p className="mt-0.5 flex flex-wrap items-center gap-2 text-sm text-[var(--ui-text-muted)]">
            {trip.route ? (
              <Link
                to={`/datasets/${datasetId}/tables/routes?f=route_id:eq:${encodeURIComponent(
                  trip.route.route_id,
                )}`}
                className="hover:underline"
              >
                {trip.route.route_short_name ??
                  trip.route.route_long_name ??
                  trip.route.route_id}
              </Link>
            ) : (
              "（路線未解決）"
            )}
            {trip.direction_id !== null && <span>方向 {trip.direction_id}</span>}
          </p>
        </div>

        <div className="ml-auto flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setStructuralEditOpen((open) => !open)}
            disabled={editReason !== null}
            title={
              editReason ?? "停車の並べ替え・追加・削除をこの画面で行います"
            }
            className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent-hover)]"
          >
            {structuralEditOpen
              ? "並べ替えをやめる"
              : "停車を並べ替え・追加・削除"}
          </button>
          <Link
            to={`/datasets/${datasetId}/map?trip_pk=${tripPk}${
              trip.route ? `&route_pk=${trip.route.pk}` : ""
            }`}
            className="rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
          >
            地図で見る
          </Link>
          {shape && (
            <Link
              to={`/datasets/${datasetId}/shapes/${shape.pk}?trip_pk=${tripPk}`}
              className="rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
            >
              形状を編集
            </Link>
          )}
          {/* **押せない理由を出す。** ボタンを消すと「機能が無い」と受け取られる */}
          <button
            type="button"
            onClick={() => setCopyOpen(true)}
            disabled={editReason !== null}
            title={editReason ?? "停車列と運行日を引き継いだ便を作ります"}
            className="rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
          >
            この便を複製
          </button>
          <button
            type="button"
            onClick={() => setShiftOpen(true)}
            disabled={editReason !== null}
            title={
              editReason ??
              "この便の全時刻をまとめてずらします（先に試算を見せます）"
            }
            className="rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
          >
            時刻をシフト
          </button>
        </div>
      </header>

      {trip.jp_trip_desc && (
        <p className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] px-3 py-2 text-sm bg-[var(--ui-surface)]">
          注記: {trip.jp_trip_desc}
          {trip.jp_pattern_id ? `（停車パターン ${trip.jp_pattern_id}）` : ""}
        </p>
      )}

      {/* --- 停車列 -------------------------------------------------------- */}
      {structuralEditOpen ? (
        <StopTimesEditor
          datasetId={datasetId}
          tripPk={tripPk}
          tripVersion={tripRow.version}
          onCancel={() => setStructuralEditOpen(false)}
          onSaved={(count) => {
            setStructuralEditOpen(false);
            toast.showSuccess("停車列を保存しました", `${count} 件`);
          }}
        />
      ) : (
        <>
          {canEditTimes && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <button
                type="button"
                onClick={removeSelectedStopTimes}
                disabled={
                  selectedStopTimes.size === 0 ||
                  tripRow.version === null ||
                  bulkDeleteStopTimes.isPending
                }
                title={
                  selectedStopTimes.size === 0
                    ? "外す停留所を選んでください"
                    : "選んだ停車をまとめて外します（急行便・区間便を作るときなど）"
                }
                className="rounded border border-[var(--state-error-border)] px-2 py-1 text-xs text-[var(--state-error-text)] disabled:opacity-40"
              >
                {bulkDeleteStopTimes.isPending
                  ? "外しています…"
                  : `選択した停留所を外す${selectedStopTimes.size > 0 ? `（${selectedStopTimes.size} 件）` : ""}`}
              </button>
              {/* --- 時刻を直すときの追従 ------------------------------------ */}
              <label
                className={`ml-2 flex items-center gap-1 ${
                  followingBlockedReason !== null
                    ? "cursor-not-allowed text-[var(--ui-disabled-text)] dark:text-[var(--ui-text-muted)]"
                    : ""
                }`}
                title={
                  followingBlockedReason ??
                  "時刻を直した停車より後ろの停車を、同じ差だけまとめてずらします（間隔を保つ）"
                }
              >
                <input
                  type="checkbox"
                  checked={shiftFollowing && followingBlockedReason === null}
                  disabled={followingBlockedReason !== null}
                  onChange={(event) => setShiftFollowing(event.target.checked)}
                />
                以降の停車も同じ差でずらす
              </label>
              <label
                className="flex items-center gap-1"
                title="到着時刻を変えると、出発時刻も同じだけ動かします（停車時間を保つ）"
              >
                <input
                  type="checkbox"
                  checked={keepDwell}
                  onChange={(event) => setKeepDwell(event.target.checked)}
                />
                到着を変えたら出発も合わせてずらす
              </label>
              {followingBlockedReason !== null && (
                <span
                  role="status"
                  className="basis-full text-xs text-[var(--state-warning-text)]"
                >
                  {followingBlockedReason}
                </span>
              )}
              {saveError !== null && (
                <p
                  role="alert"
                  className="basis-full rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-2 py-1 text-xs text-[var(--state-error-text)]"
                >
                  {saveError}
                </p>
              )}
            </div>
          )}
          <div className="overflow-x-auto rounded border border-[var(--ui-border)]">
            <table className="w-full text-sm">
              <thead className="bg-[var(--ui-surface-subtle)] text-left bg-[var(--ui-surface)]">
                <tr>
                  {canEditTimes && (
                    <th className="px-2 py-1.5">
                      <input
                        type="checkbox"
                        aria-label="すべての停車を選択"
                        checked={
                          stops.length > 0 &&
                          stops.every((item) =>
                            selectedStopTimes.has(item.stop_time_pk),
                          )
                        }
                        onChange={(event) =>
                          setSelectedStopTimes(
                            event.target.checked
                              ? new Set(stops.map((item) => item.stop_time_pk))
                              : new Set(),
                          )
                        }
                      />
                    </th>
                  )}
                  <th className="px-2 py-1.5">順</th>
                  <th className="px-2 py-1.5">停留所</th>
                  <th className="px-2 py-1.5">到着</th>
                  <th className="px-2 py-1.5">出発</th>
                  <th className="px-2 py-1.5">時刻点</th>
                  <th className="px-2 py-1.5">行先表示</th>
                  {canEditTimes && <th className="px-2 py-1.5" />}
                </tr>
              </thead>
              <tbody>
                {stops.map((item) => {
                  const row =
                    editing?.pk === item.stop_time_pk ? editing : null;
                  return (
                    <tr
                      key={item.stop_time_pk}
                      onDoubleClick={() => {
                        if (canEditTimes && row === null) startEdit(item);
                      }}
                      className={`border-t border-[var(--ui-border)] ${
                        row
                          ? "bg-[var(--ui-accent-soft)]"
                          : selectedStopTimes.has(item.stop_time_pk)
                            ? "bg-[var(--state-error-bg)]"
                            : ""
                      }`}
                    >
                      {canEditTimes && (
                        <td className="px-2 py-1">
                          <input
                            type="checkbox"
                            aria-label={`順 ${item.stop_sequence} を選択`}
                            checked={selectedStopTimes.has(item.stop_time_pk)}
                            onChange={(event) =>
                              toggleStopTimeSelected(
                                item.stop_time_pk,
                                event.target.checked,
                              )
                            }
                          />
                        </td>
                      )}
                      <td className="px-2 py-1 tabular-nums">
                        {item.stop_sequence}
                      </td>
                      <td className="px-2 py-1">
                        {item.stop ? (
                          <Link
                            to={`/datasets/${datasetId}/tables/stops?f=stop_id:eq:${encodeURIComponent(
                              item.stop.stop_id,
                            )}`}
                            className="hover:underline"
                          >
                            {item.stop.stop_name ?? item.stop.stop_id}
                          </Link>
                        ) : (
                          // **未解決参照を空欄にしない**（設計書 D-1 原則2）
                          <span
                            className="inline-flex items-center gap-1 text-[var(--state-warning-text)]"
                            title="この stop_id は stops.txt に存在しません"
                          >
                            <Icon name="alertTriangle" size={14} />
                            {item.raw_stop_id ?? "（未設定）"}（未解決）
                          </span>
                        )}
                      </td>
                      {row ? (
                        <>
                          <td className="px-2 py-1">
                            <TimeInput
                              label={`順 ${item.stop_sequence} の到着時刻`}
                              value={row.arrival}
                              error={row.errors.arrival}
                              autoFocus
                              onChange={(value) => changeArrival(row, value)}
                              onSave={save}
                              onCancel={requestCancelEdit}
                            />
                          </td>
                          <td className="px-2 py-1">
                            <TimeInput
                              label={`順 ${item.stop_sequence} の出発時刻`}
                              value={row.departure}
                              error={row.errors.departure}
                              onChange={(value) => {
                                setSaveError(null);
                                setEditing({
                                  ...row,
                                  departure: value,
                                  errors: validateTimes(row.arrival, value),
                                });
                              }}
                              onSave={save}
                              onCancel={requestCancelEdit}
                            />
                          </td>
                        </>
                      ) : (
                        <>
                          <td className="px-2 py-1 tabular-nums">
                            {item.arrival_time}
                          </td>
                          <td className="px-2 py-1 tabular-nums">
                            {item.departure_time}
                          </td>
                        </>
                      )}
                      <td className="px-2 py-1 text-center">
                        {item.timepoint === 1 && (
                          <span
                            aria-hidden
                            className="inline-block h-2 w-2 rounded-full bg-[var(--ui-accent)]"
                          />
                        )}
                      </td>
                      <td className="px-2 py-1">{item.stop_headsign ?? ""}</td>
                      {canEditTimes && (
                        <td className="whitespace-nowrap px-2 py-1 text-right">
                          {row ? (
                            <span className="inline-flex gap-1">
                              <button
                                type="button"
                                onClick={save}
                                disabled={
                                  hasError(row) ||
                                  updateStopTime.isPending
                                }
                                className="rounded bg-[var(--ui-accent)] px-2 py-0.5 text-xs font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
                              >
                                {updateStopTime.isPending ? "保存中…" : "保存"}
                              </button>
                              <button
                                type="button"
                                onClick={requestCancelEdit}
                                className="rounded border border-[var(--ui-border)] px-2 py-0.5 text-xs"
                              >
                                取消
                              </button>
                            </span>
                          ) : (
                            <button
                              type="button"
                              onClick={() => startEdit(item)}
                              className="rounded border border-[var(--ui-border)] px-2 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
                            >
                              時刻を編集
                            </button>
                          )}
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}

      <p className="flex flex-wrap items-center gap-2 text-xs text-[var(--ui-text-muted)]">
        <span>
          停車 {stops.length} 件{truncated && "（上限で打ち切っています）"}
          {shape &&
            ` / 形状 ${shape.shape_id}（${shape.point_count} 点・${Math.round(
              shape.total_distance_m ?? 0,
            ).toLocaleString()} m）`}
        </span>
        {!shape && (
          <>
            <span>/ 形状なし</span>
            {pickingShape ? (
              <ReferencePicker
                datasetId={datasetId}
                table="shapes"
                emit="pk"
                value={pickedShapePk}
                onChange={setPickedShapePk}
                onCommit={(shapePkValue) => {
                  if (tripRow.version === null) return;
                  updateTripShape.mutate(
                    {
                      pk: tripPk,
                      values: { shape_id_pk: Number(shapePkValue) },
                      version: tripRow.version,
                    },
                    {
                      onSuccess: () => {
                        toast.showSuccess("経路を設定しました");
                        void navigate(
                          `/datasets/${datasetId}/shapes/${shapePkValue}?trip_pk=${tripPk}`,
                        );
                      },
                      onError: (error) => toast.showError(error),
                    },
                  );
                }}
              />
            ) : (
              <button
                type="button"
                onClick={() => setPickingShape(true)}
                disabled={editReason !== null}
                title={editReason ?? undefined}
                className="rounded border border-[var(--ui-border)] px-1.5 py-0.5 hover:bg-[var(--ui-surface-subtle)] disabled:opacity-40"
              >
                既存の経路を選ぶ
              </button>
            )}
            <button
              type="button"
              onClick={() => setCreateShapeOpen(true)}
              disabled={editReason !== null}
              title={editReason ?? "この便の停留所を初期値にした経路編集を開きます"}
              className="rounded border border-[var(--ui-border)] px-1.5 py-0.5 hover:bg-[var(--ui-surface-subtle)] disabled:opacity-40"
            >
              この便の停留所から新しく作る
            </button>
          </>
        )}
      </p>

      {canEditTimes && !structuralEditOpen && <SaveModeNotice mode="row" />}

      {!structuralEditOpen && (
        <p className="text-xs text-[var(--ui-text-muted)]">
          {canEditTimes ? (
            <>
              時刻は「時刻を編集」または行をダブルクリックで直せます。
              <strong>24 時間超（25:30:00）もそのまま入力できます。</strong>
              便全体をずらすときは「時刻をシフト」を使ってください。停車の並べ替え・
              追加・削除は上の「停車を並べ替え・追加・削除」からこの画面のまま行えます。
            </>
          ) : (
            <>時刻の編集には編集権限が必要です。</>
          )}{" "}
          乗車・降車の可否や走行距離まで直したいときは{" "}
          <Link
            to={`/datasets/${datasetId}/tables/stop_times?f=trip_id_pk:eq:${tripPk}`}
            className="text-[var(--ui-accent)] hover:underline"
          >
            停車時刻の表
          </Link>{" "}
          も使えます。
        </p>
      )}

      <TripRoutePreview
        mapPath={`/datasets/${datasetId}/map?trip_pk=${tripPk}${
          trip.route ? `&route_pk=${trip.route.pk}` : ""
        }`}
        routeColor={trip.route?.route_color}
        shape={shape}
        stops={stops}
      />

      <ConfirmDialog
        open={discardEditOpen}
        title="未保存の変更があります"
        confirmLabel="変更を破棄"
        cancelLabel="編集を続ける"
        destructive
        busy={updateStopTime.isPending}
        onCancel={() => setDiscardEditOpen(false)}
        onConfirm={closeEditing}
      >
        <p>保存していない時刻の変更を破棄して、編集を終了しますか？</p>
      </ConfirmDialog>

      {copyOpen && (
        <CopyTripDialog
          datasetId={datasetId}
          tripPk={tripPk}
          onClose={() => setCopyOpen(false)}
          onCopied={(newPk, newTripId) => {
            setCopyOpen(false);
            toast.showSuccess("便を複製しました", newTripId);
            void navigate(`/datasets/${datasetId}/trips/${newPk}`);
          }}
        />
      )}

      {shiftOpen && (
        <TimeShiftDialog
          datasetId={datasetId}
          tripPk={tripPk}
          onClose={() => setShiftOpen(false)}
          onApplied={() => {
            setShiftOpen(false);
            toast.showSuccess("時刻をシフトしました");
          }}
        />
      )}

      {createShapeOpen && (
        <CreateShapeForTripDialog
          datasetId={datasetId}
          tripPk={tripPk}
          tripVersion={tripRow.version}
          onClose={() => setCreateShapeOpen(false)}
          onCreated={(shapePk) => {
            setCreateShapeOpen(false);
            void navigate(`/datasets/${datasetId}/shapes/${shapePk}?trip_pk=${tripPk}&seed=1`);
          }}
        />
      )}
    </div>
  );
}

/**
 * 便の経路（形状）と停留所を軽量な SVG で示すプレビュー。
 *
 * 便詳細ページは停車が少ないと下半分が大きく空くため、地図画面を開かずに
 * 経路の向きと停留所の位置を確認できる入口を置く。Leaflet を読み込まず、
 * 取得済みの `tripMap` の座標だけを使う。
 */
function TripRoutePreview({
  mapPath,
  routeColor,
  shape,
  stops,
}: {
  mapPath: string;
  routeColor: string | null | undefined;
  shape: TripMap["shape"];
  stops: TripMap["stops"];
}) {
  const rawLine = shape?.geometry?.coordinates ?? [];
  const line =
    rawLine.length > 600
      ? rawLine.filter(
          (_, index) => index % Math.ceil(rawLine.length / 600) === 0,
        )
      : rawLine;
  const stopPoints = stops.flatMap((item) => {
    const coordinate = item.geometry?.coordinates;
    if (!coordinate) return [];
    const label = item.stop?.stop_name ?? item.stop?.stop_id ?? item.raw_stop_id ?? "";
    return [{ coordinate, label }];
  });
  const allPoints = [
    ...line.map((coordinate) => ({ coordinate })),
    ...stopPoints,
  ];
  if (allPoints.length === 0) return null;

  const lons = allPoints.map((item) => item.coordinate[0]);
  const lats = allPoints.map((item) => item.coordinate[1]);
  const minLon = Math.min(...lons);
  const maxLon = Math.max(...lons);
  const minLat = Math.min(...lats);
  const maxLat = Math.max(...lats);
  const midLat = (minLat + maxLat) / 2;
  const lonScale = Math.cos((midLat * Math.PI) / 180);
  const width = 640;
  const padding = 24;
  const spanX = Math.max((maxLon - minLon) * lonScale, 1e-6);
  const spanY = Math.max(maxLat - minLat, 1e-6);
  // 経路の縦横比に合わせてカードの高さを内容に合わせる（固定の余白を作らない）
  const height = Math.max(120, Math.min(240, (width * spanY) / spanX + padding * 2));
  const scale = Math.min(
    (width - padding * 2) / spanX,
    (height - padding * 2) / spanY,
  );
  const offsetX = (width - spanX * scale) / 2;
  const offsetY = (height - spanY * scale) / 2;
  const project = ([lon, lat]: [number, number]): [number, number] => [
    offsetX + (lon - minLon) * lonScale * scale,
    height - (offsetY + (lat - minLat) * scale),
  ];
  const path = line.map((coordinate) => project(coordinate).join(",")).join(" ");
  const lineColor = /^[0-9a-fA-F]{6}$/.test(routeColor ?? "")
    ? `#${routeColor}`
    : "var(--ui-accent)";
  const firstStop = stopPoints[0];
  const lastStop = stopPoints[stopPoints.length - 1];
  const endpointLabel = (label: string) =>
    label.length > 14 ? `${label.slice(0, 13)}…` : label;

  return (
    <section className="app-card p-3">
      <div className="mb-2 flex flex-wrap items-baseline gap-2">
        <h2 className="app-card-title">経路プレビュー</h2>
        <span className="text-xs text-[var(--ui-text-muted)]">
          {shape
            ? `形状 ${shape.shape_id} / ${shape.point_count.toLocaleString()} 点`
            : "形状なし（停留所の位置のみ）"}
        </span>
        <Link
          to={mapPath}
          className="ml-auto text-xs text-[var(--ui-accent)] hover:underline"
        >
          地図で見る
        </Link>
      </div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="block h-auto w-full rounded-[var(--radius-control)]"
        style={{ aspectRatio: `${width} / ${height}` }}
        role="img"
        aria-label="便の経路プレビュー"
      >
        <defs>
          <pattern
            id="trip-route-preview-grid"
            width="24"
            height="24"
            patternUnits="userSpaceOnUse"
          >
            <path
              d="M 24 0 L 0 0 0 24"
              fill="none"
              stroke="var(--ui-border)"
              strokeWidth="1"
              opacity="0.55"
            />
          </pattern>
        </defs>
        <rect
          width={width}
          height={height}
          fill="var(--ui-surface-subtle)"
          rx="6"
        />
        <rect
          width={width}
          height={height}
          fill="url(#trip-route-preview-grid)"
          rx="6"
        />
        {line.length > 1 && (
          <>
            <polyline
              points={path}
              fill="none"
              stroke="#ffffff"
              strokeWidth={7}
              strokeLinecap="round"
              strokeLinejoin="round"
              opacity={0.9}
            />
            <polyline
              points={path}
              fill="none"
              stroke={lineColor}
              strokeWidth={3.5}
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </>
        )}
        {stopPoints.map((point, index) => {
          const [cx, cy] = project(point.coordinate);
          const endpoint = index === 0 || index === stopPoints.length - 1;
          return (
            <circle
              key={`${index}-${point.label}`}
              cx={cx}
              cy={cy}
              r={endpoint ? 6 : 4}
              fill={endpoint ? lineColor : "var(--ui-surface)"}
              stroke={endpoint ? "#ffffff" : lineColor}
              strokeWidth={2}
            >
              <title>{`${index + 1}. ${point.label}`}</title>
            </circle>
          );
        })}
        {firstStop && (
          <text
            x={project(firstStop.coordinate)[0]}
            y={Math.max(14, project(firstStop.coordinate)[1] - 10)}
            textAnchor={project(firstStop.coordinate)[0] < width * 0.65 ? "start" : "end"}
            fontSize="11"
            fontWeight="600"
            fill="var(--ui-text)"
            stroke="var(--ui-surface-subtle)"
            strokeWidth="3"
            paintOrder="stroke"
          >
            {`起点 ${endpointLabel(firstStop.label)}`}
          </text>
        )}
        {lastStop && (
          <text
            x={project(lastStop.coordinate)[0]}
            y={Math.min(height - 6, project(lastStop.coordinate)[1] + 18)}
            textAnchor={project(lastStop.coordinate)[0] < width * 0.65 ? "start" : "end"}
            fontSize="11"
            fontWeight="600"
            fill="var(--ui-text)"
            stroke="var(--ui-surface-subtle)"
            strokeWidth="3"
            paintOrder="stroke"
          >
            {`終点 ${endpointLabel(lastStop.label)}`}
          </text>
        )}
      </svg>
    </section>
  );
}

// -----------------------------------------------------------------------------
/**
 * 時刻シフトダイアログ（UI 設計 8-2）。**dry_run 必須。**
 */
function TimeShiftDialog({
  datasetId,
  tripPk,
  onClose,
  onApplied,
}: {
  datasetId: number;
  tripPk: number;
  onClose: () => void;
  onApplied: () => void;
}) {
  const shift = useTimeShift(datasetId);
  const [minutes, setMinutes] = useState("10");
  const [includeFrequencies, setIncludeFrequencies] = useState(true);
  const [preview, setPreview] = useState<TimeShiftResult | null>(null);
  const { version } = useTripRow(datasetId, tripPk);

  const run = (dryRun: boolean) => {
    if (version === null) return;
    const value = Number(minutes);
    if (!Number.isFinite(value) || value === 0) return;

    shift.mutate(
      {
        tripPk,
        version,
        delta_minutes: value,
        include_frequencies: includeFrequencies,
        dry_run: dryRun,
      },
      {
        onSuccess: (result) => {
          if (result.applied) onApplied();
          else setPreview(result);
        },
      },
    );
  };

  return (
    <ConfirmDialog
      open
      title="時刻をシフト"
      confirmLabel={preview === null ? "結果を確認する" : "この内容で適用する"}
      busy={shift.isPending}
      disabledReason={version === null ? "便の情報を取得しています…" : null}
      onCancel={onClose}
      onConfirm={() => run(preview !== null)}
    >
      <div className="space-y-2 text-sm">
        <label className="block">
          シフトする分数（負の値で前倒し）
          <input
            type="number"
            value={minutes}
            onChange={(event) => {
              setMinutes(event.target.value);
              setPreview(null);
            }}
            className="mt-0.5 w-full rounded border border-[var(--ui-border)] px-2 py-1 bg-[var(--ui-surface)]"
          />
        </label>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={includeFrequencies}
            onChange={(event) => {
              setIncludeFrequencies(event.target.checked);
              setPreview(null);
            }}
          />
          運行頻度（frequencies）の時刻も合わせる
        </label>

        {preview !== null && (
          <>
            <p className="text-xs text-[var(--ui-text-muted)]">
              停車 {preview.affected.stop_times} 件 / 運行頻度{" "}
              {preview.affected.frequencies} 件が対象です。
            </p>
            {preview.warnings.map((warning) => (
              <p
                key={warning.code}
                className="rounded border border-[var(--state-warning-border)] bg-[var(--state-warning-bg)] px-2 py-1 text-xs text-[var(--state-warning-text)]"
              >
                {warning.message}
              </p>
            ))}
            <div className="max-h-56 overflow-y-auto rounded border border-[var(--ui-border)]">
              <table className="w-full text-xs">
                <thead className="bg-[var(--ui-surface-subtle)] text-left bg-[var(--ui-surface)]">
                  <tr>
                    <th className="px-2 py-1">順</th>
                    <th className="px-2 py-1">停留所</th>
                    <th className="px-2 py-1">到着（前 → 後）</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.preview.map((row) => (
                    <tr
                      key={row.stop_sequence}
                      className="border-t border-[var(--ui-border)]"
                    >
                      <td className="px-2 py-1 tabular-nums">
                        {row.stop_sequence}
                      </td>
                      <td className="px-2 py-1">{row.stop_name ?? ""}</td>
                      <td className="px-2 py-1 tabular-nums">
                        {row.arrival_time.before} → {row.arrival_time.after}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {preview.preview_truncated && (
              <p className="text-xs text-[var(--ui-text-muted)]">先頭のみ表示しています。</p>
            )}
          </>
        )}

        {shift.isError && (
          <div className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-2 py-1 text-xs text-[var(--state-error-text)]">
            {ApiError.is(shift.error)
              ? describeError(shift.error).message
              : "シフトできませんでした。"}
            {/* 負の時刻になる場合は該当停車を示す（設計書 H-5） */}
            {ApiError.is(shift.error) && <ViolationList error={shift.error} />}
          </div>
        )}
      </div>
    </ConfirmDialog>
  );
}

function ViolationList({ error }: { error: ApiError }) {
  const details = error.details as
    | { violations?: { stop_sequence: number; arrival_time: string }[] }
    | undefined;
  const violations = details?.violations ?? [];
  if (violations.length === 0) return null;

  return (
    <ul className="mt-1 list-disc pl-4">
      {violations.slice(0, 5).map((item) => (
        <li key={item.stop_sequence}>
          順序 {item.stop_sequence}（{item.arrival_time}）が 0
          時より前になります
        </li>
      ))}
    </ul>
  );
}
