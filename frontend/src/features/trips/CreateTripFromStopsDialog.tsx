import { useEffect, useMemo, useState } from "react";

import { ApiError } from "../../api/client";
import type { TableRow } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { FilterableSelect } from "../../components/FilterableSelect";
import { describeError } from "../../lib/errors";
import type { StopPoint } from "../map/mapPoints";
import { useAllTableRows } from "../tables/useTableData";
import { useNextId } from "../tables/useNextId";
import { useCreateTripFromStops } from "./useTripEdit";

function asText(value: unknown): string {
  return typeof value === "string"
    ? value
    : typeof value === "number"
      ? String(value)
      : "";
}

function routeLabel(row: TableRow): string {
  const name = [row["route_short_name"], row["route_long_name"]]
    .filter((value): value is string => typeof value === "string" && value !== "")
    .join(" ");
  return name || asText(row["route_id"]) || `#${row.pk}`;
}

/**
 * 地図で選んだ停留所の順に、新しい便を作るダイアログ。
 *
 * 停留所を選んだだけでは時刻が決まらないため、到着・出発時刻は空欄で作る。
 * 作成後に便編集画面を開き、時刻を入力してもらう。
 */
export function CreateTripFromStopsDialog({
  datasetId,
  shapePk,
  shapeId,
  stops,
  onClose,
  onCreated,
}: {
  datasetId: number;
  shapePk: number;
  shapeId: string;
  stops: StopPoint[];
  onClose: () => void;
  onCreated: (tripPk: number) => void;
}) {
  const suggestion = useNextId(datasetId, "trips", null, "", true);
  const routes = useAllTableRows(datasetId, "routes", "routes", { sort: "route_id" });
  const services = useAllTableRows(datasetId, "services", "services", {
    sort: "service_id",
  });
  const create = useCreateTripFromStops(datasetId);

  const [tripId, setTripId] = useState("");
  const [routePk, setRoutePk] = useState("");
  const [servicePk, setServicePk] = useState("");
  const [headsign, setHeadsign] = useState("");
  const [directionId, setDirectionId] = useState("");
  const [assignShape, setAssignShape] = useState(true);

  useEffect(() => {
    const suggested = suggestion.data?.values["trip_id"];
    if (suggested) setTripId(suggested);
  }, [suggestion.data]);

  const routeOptions = useMemo(
    () =>
      (routes.data ?? []).map((row) => ({
        value: row.pk,
        label: routeLabel(row),
      })),
    [routes.data],
  );
  const serviceOptions = useMemo(
    () =>
      (services.data ?? []).map((row) => ({
        value: row.pk,
        label: asText(row["service_id"]) || `#${row.pk}`,
      })),
    [services.data],
  );

  const disabledReason =
    stops.length < 2
      ? "停留所を 2 つ以上選んでください。"
      : tripId.trim() === ""
        ? "便 ID を入力してください。"
        : routes.isPending || services.isPending
          ? "路線と運行日の候補を読み込んでいます…"
          : routeOptions.length === 0
            ? "路線がありません。先に「路線」の表で路線を作成してください。"
            : serviceOptions.length === 0
              ? "運行日がありません。先に「運行日」の表で運行日を作成してください。"
              : routePk === ""
                ? "路線を選んでください。"
                : servicePk === ""
                  ? "運行日を選んでください。"
                  : null;

  const submit = () => {
    if (disabledReason !== null) return;
    create.mutate(
      {
        trip_id: tripId.trim(),
        route_pk: Number(routePk),
        service_pk: Number(servicePk),
        trip_headsign: headsign.trim() || null,
        direction_id: directionId === "" ? null : Number(directionId),
        shape_pk: assignShape ? shapePk : null,
        stop_pks: stops.map((stop) => stop.pk),
      },
      {
        onSuccess: (result) => onCreated(result.trip.pk),
      },
    );
  };

  return (
    <ConfirmDialog
      open
      title="停留所から便を保存"
      confirmLabel="保存する"
      busy={create.isPending}
      disabledReason={disabledReason}
      onCancel={onClose}
      onConfirm={submit}
    >
      <div className="space-y-2 text-sm">
        <label className="block">
          便 ID
          <input
            value={tripId}
            onChange={(event) => setTripId(event.target.value)}
            autoFocus
            className="mt-0.5 w-full rounded border border-[var(--ui-border)] px-2 py-1 bg-[var(--ui-surface)]"
          />
        </label>

        <label className="block">
          路線
          <FilterableSelect
            className="mt-0.5"
            options={routeOptions}
            value={routePk}
            onChange={setRoutePk}
            allLabel="路線を選んでください"
            placeholder="路線を検索"
            ariaLabel="路線"
            disabled={routes.isPending}
          />
        </label>

        <label className="block">
          運行日
          <FilterableSelect
            className="mt-0.5"
            options={serviceOptions}
            value={servicePk}
            onChange={setServicePk}
            allLabel="運行日を選んでください"
            placeholder="運行日を検索"
            ariaLabel="運行日"
            disabled={services.isPending}
          />
        </label>

        <label className="block">
          行先（任意）
          <input
            value={headsign}
            onChange={(event) => setHeadsign(event.target.value)}
            className="mt-0.5 w-full rounded border border-[var(--ui-border)] px-2 py-1 bg-[var(--ui-surface)]"
          />
        </label>

        <label className="block">
          方向（任意）
          <select
            value={directionId}
            onChange={(event) => setDirectionId(event.target.value)}
            className="mt-0.5 w-full rounded border border-[var(--ui-border)] px-1 py-1 bg-[var(--ui-surface)]"
          >
            <option value="">未設定</option>
            <option value="1">往路（1）</option>
            <option value="0">復路（0）</option>
          </select>
        </label>

        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            checked={assignShape}
            onChange={(event) => setAssignShape(event.target.checked)}
            className="mt-0.5"
          />
          <span>この形状（{shapeId}）を割り当てる</span>
        </label>

        <div className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] p-2">
          <p className="text-xs font-medium">
            選択した停留所（{stops.length} か所・この順に停車）
          </p>
          <ol className="mt-1 max-h-32 list-decimal space-y-0.5 overflow-y-auto pl-5 text-xs">
            {stops.map((stop, index) => (
              <li key={`${stop.pk}-${index}`}>
                {stop.stopName || "(名称なし)"}
                <span className="ml-1 text-[var(--ui-text-muted)]">
                  {stop.stopId}
                </span>
              </li>
            ))}
          </ol>
        </div>

        <p className="text-xs text-[var(--ui-text-muted)]">
          「保存する」を押すまで便は作成されません。到着・出発時刻は空欄で保存し、
          保存後に開く便編集画面で入力してください。
        </p>

        {create.isError && (
          <p className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-2 py-1 text-xs text-[var(--state-error-text)]">
            {ApiError.is(create.error)
              ? describeError(create.error).message
              : "便を作成できませんでした。"}
          </p>
        )}
      </div>
    </ConfirmDialog>
  );
}

export default CreateTripFromStopsDialog;
