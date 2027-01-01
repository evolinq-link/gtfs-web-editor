import { useQuery } from "@tanstack/react-query";

import { api, downloadFile } from "../../api/client";

/**
 * バス停時刻表・マイ時刻表のデータ取得。
 *
 * 表示は `backend/app/services/timetable_service.py` が組み立てた構造を
 * そのまま描画するだけにする（系統・方向・運行日パターンの分け方はサーバ側の
 * 判断を正とし、画面側で作り直さない）。
 */

export interface Departure {
  minute: number;
  trip_pk: number;
  note_symbol: string | null;
}

export interface HourBlock {
  hour: number;
  departures: Departure[];
}

export interface DayPattern {
  label: string;
  service_pks: number[];
  hours: HourBlock[];
  headways: { start_time: string; end_time: string; headway_secs: number }[];
}

export interface TimetableNote {
  symbol: string;
  text: string;
}

export interface RouteDirectionGroup {
  group_key: string;
  route_pks: number[];
  route_short_name: string | null;
  route_long_name: string | null;
  route_display_name: string | null;
  direction_id: number | null;
  headsign: string | null;
  day_patterns: DayPattern[];
  notes: TimetableNote[];
}

export interface StopTimetable {
  stop_pk: number;
  stop_id: string;
  stop_name: string | null;
  groups: RouteDirectionGroup[];
}

export function useStopTimetable(datasetId: number, stopPk: number | null) {
  return useQuery({
    queryKey: ["dataset", datasetId, "stop-timetable", stopPk],
    queryFn: () =>
      api.get<StopTimetable>(
        `/api/datasets/${datasetId}/stops/${stopPk}/timetable`,
      ),
    enabled: stopPk !== null,
  });
}

export function downloadStopTimetablePdf(
  datasetId: number,
  stopPk: number,
  stopId: string,
): Promise<void> {
  return downloadFile(
    `/api/datasets/${datasetId}/stops/${stopPk}/timetable.pdf`,
    {
      filename: `timetable_${stopId}.pdf`,
    },
  );
}

export function downloadStopTimetableExcel(
  datasetId: number,
  stopPk: number,
  stopId: string,
): Promise<void> {
  return downloadFile(
    `/api/datasets/${datasetId}/stops/${stopPk}/timetable.xlsx`,
    {
      filename: `timetable_${stopId}.xlsx`,
    },
  );
}

export interface MyTimetableItemInput {
  stop_pk: number;
  group_key: string;
}

export function downloadMyTimetablePdf(
  datasetId: number,
  title: string,
  items: MyTimetableItemInput[],
): Promise<void> {
  return downloadFile(`/api/datasets/${datasetId}/my-timetable/pdf`, {
    method: "POST",
    body: { title, items },
    filename: "my_timetable.pdf",
  });
}

export function downloadMyTimetableExcel(
  datasetId: number,
  title: string,
  items: MyTimetableItemInput[],
): Promise<void> {
  return downloadFile(`/api/datasets/${datasetId}/my-timetable/xlsx`, {
    method: "POST",
    body: { title, items },
    filename: "my_timetable.xlsx",
  });
}

/**
 * 系統・方向の表示名（見出しに使う）。
 *
 * **route_short_name / route_long_name が両方とも空でも「路線不明」にしない。**
 * サーバの `route_display_name` は route_id まで落ちて必ず何か返す
 * （`timetable_service._route_identity` 参照）ので、それを使う。
 */
export function groupLabel(group: RouteDirectionGroup): string {
  const name = group.route_display_name ?? "路線不明";
  return group.headsign ? `${name} → ${group.headsign}` : name;
}
