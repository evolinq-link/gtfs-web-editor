import { useEffect, useState } from "react";

import { QueryError } from "../../components/QueryError";
import { ListSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { disabledReason } from "../../lib/permissionReason";
import {
  GIS_LAYER_AREA_KIND,
  GIS_LAYER_LABELS,
  GIS_LAYER_TYPES,
  PREFECTURES,
} from "./gisLayerTypes";
import type { GisLayerBBox, ProjectGisLayer } from "./useGisLayers";
import { useProjectGisLayers, useUpdateProjectGisLayer } from "./useGisLayers";

/**
 * GIS分析データ設定(Basicプラン向け / 実装計画 3章)。
 *
 * **`gis_features` そのものは Project に属さない全国共通データ。** ここで
 * 決めるのは「どの種別を」「どの都道府県まで」「(メッシュ系は)どの矩形まで」
 * この Project の地図に出すか、という表示設定だけである。データそのものの
 * 取り込みは管理者専用の別画面（GISレイヤの取り込み）で行う。
 *
 * `AgencyProfileCard` と同じ型（折りたたみ、`canEdit` を親から受け取る）を
 * 踏襲する。
 */
export function GisLayersCard({
  projectId,
  canEdit,
}: {
  projectId: number;
  canEdit: boolean;
}) {
  const query = useProjectGisLayers(projectId);
  const [open, setOpen] = useState(false);

  if (query.isError) {
    return (
      <QueryError
        message="GIS分析データの設定を取得できませんでした。"
        error={query.error}
        onRetry={() => void query.refetch()}
        compact
      />
    );
  }

  const layers = query.data ?? [];
  const enabledCount = layers.filter((layer) => layer.enabled).length;

  return (
    <section className="rounded border border-[var(--ui-border)]">
      <div className="flex flex-wrap items-center gap-2 px-4 py-2">
        <h2 className="text-sm font-semibold">GIS分析データ</h2>
        <span className="text-xs text-[var(--ui-text-muted)]">
          {enabledCount > 0
            ? `${enabledCount} / ${GIS_LAYER_TYPES.length} 種類を表示中`
            : "Basicプランの機能。地図に人口・学校・医療機関等を重ねて表示できます"}
        </span>
        <button
          type="button"
          onClick={() => setOpen((previous) => !previous)}
          className="ml-auto rounded border border-[var(--ui-border)] px-2 py-1 text-xs hover:bg-[var(--ui-surface-subtle)]"
        >
          {open ? "閉じる" : "設定する"}
        </button>
      </div>

      {open && (
        <div className="space-y-2 border-t border-[var(--ui-border)] px-4 py-3">
          <p className="rounded border border-[var(--ui-accent)] bg-[var(--ui-accent-soft)] px-3 py-2 text-xs text-[var(--ui-accent)]">
            対象データは全国共通で管理されています。ここでは、この Project の地図で
            どの種別・どの都道府県までを表示するかだけを決めます。
          </p>

          {query.isPending
            ? <ListSkeleton rows={GIS_LAYER_TYPES.length} label="GIS 分析データを読み込み中…" />
            : GIS_LAYER_TYPES.map((layerType) => {
                const layer = layers.find((item) => item.layer_type === layerType) ?? {
                  layer_type: layerType,
                  enabled: false,
                  prefecture_codes: [],
                  bbox: null,
                  updated_at: null,
                };
                return (
                  <GisLayerRow
                    key={layerType}
                    projectId={projectId}
                    layer={layer}
                    canEdit={canEdit}
                  />
                );
              })}
        </div>
      )}
    </section>
  );
}

function GisLayerRow({
  projectId,
  layer,
  canEdit,
}: {
  projectId: number;
  layer: ProjectGisLayer;
  canEdit: boolean;
}) {
  const update = useUpdateProjectGisLayer(projectId);
  const toast = useToast();
  const reason = disabledReason("edit_gtfs", canEdit);

  const areaKind = GIS_LAYER_AREA_KIND[layer.layer_type];
  const [expanded, setExpanded] = useState(false);
  const [enabled, setEnabled] = useState(layer.enabled);
  const [prefectureCodes, setPrefectureCodes] = useState<string[]>(layer.prefecture_codes);
  const [bbox, setBbox] = useState<GisLayerBBox | null>(layer.bbox);

  // サーバから取り直したら編集用の状態へ写す(保存するまで送らない)
  useEffect(() => {
    setEnabled(layer.enabled);
    setPrefectureCodes(layer.prefecture_codes);
    setBbox(layer.bbox);
  }, [layer.enabled, layer.prefecture_codes, layer.bbox]);

  const togglePrefecture = (code: string) => {
    setPrefectureCodes((previous) =>
      previous.includes(code) ? previous.filter((item) => item !== code) : [...previous, code],
    );
  };

  const dirty =
    enabled !== layer.enabled ||
    JSON.stringify([...prefectureCodes].sort()) !==
      JSON.stringify([...layer.prefecture_codes].sort()) ||
    JSON.stringify(bbox) !== JSON.stringify(layer.bbox);

  const save = () => {
    update.mutate(
      { layerType: layer.layer_type, enabled, prefectureCodes, bbox },
      {
        onSuccess: () => toast.showSuccess(`${GIS_LAYER_LABELS[layer.layer_type]}を保存しました`),
        onError: (error) => toast.showError(error),
      },
    );
  };

  return (
    <div className="rounded border border-[var(--ui-border)]">
      <div className="flex flex-wrap items-center gap-2 px-3 py-2">
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={enabled}
            disabled={!canEdit}
            onChange={(event) => setEnabled(event.target.checked)}
          />
          {GIS_LAYER_LABELS[layer.layer_type]}
        </label>
        <span className="text-xs text-[var(--ui-text-muted)]">
          {layer.enabled
            ? layer.prefecture_codes.length > 0
              ? `${layer.prefecture_codes.length} 都道府県`
              : "都道府県 未選択（表示されません）"
            : "無効"}
        </span>
        <button
          type="button"
          onClick={() => setExpanded((previous) => !previous)}
          className="ml-auto rounded border border-[var(--ui-border)] px-2 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
        >
          {expanded ? "閉じる" : "エリアを選ぶ"}
        </button>
      </div>

      {expanded && (
        <div className="space-y-2 border-t border-[var(--ui-border)] px-3 py-2">
          <div>
            <p className="mb-1 text-xs text-[var(--ui-text-muted)]">
              対象の都道府県（{prefectureCodes.length} 件選択中）
            </p>
            <div className="grid max-h-48 grid-cols-2 gap-x-3 gap-y-0.5 overflow-y-auto rounded border border-[var(--ui-border)] p-2 sm:grid-cols-3">
              {PREFECTURES.map((pref) => (
                <label key={pref.code} className="flex items-center gap-1.5 text-xs">
                  <input
                    type="checkbox"
                    checked={prefectureCodes.includes(pref.code)}
                    disabled={!canEdit}
                    onChange={() => togglePrefecture(pref.code)}
                  />
                  {pref.name}
                </label>
              ))}
            </div>
          </div>

          {areaKind === "prefecture_and_bbox" && (
            <div>
              <label className="flex items-center gap-2 text-xs">
                <input
                  type="checkbox"
                  checked={bbox !== null}
                  disabled={!canEdit}
                  onChange={(event) =>
                    setBbox(
                      event.target.checked
                        ? (bbox ?? { min_lon: 0, min_lat: 0, max_lon: 0, max_lat: 0 })
                        : null,
                    )
                  }
                />
                さらに矩形で絞り込む（メッシュ数が多い都道府県向け）
              </label>
              {bbox && (
                <div className="mt-1 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {(
                    [
                      ["min_lon", "西端(経度)"],
                      ["min_lat", "南端(緯度)"],
                      ["max_lon", "東端(経度)"],
                      ["max_lat", "北端(緯度)"],
                    ] as const
                  ).map(([field, label]) => (
                    <label key={field} className="block text-xs">
                      <span className="text-[var(--ui-text-muted)]">{label}</span>
                      <input
                        type="number"
                        step="0.0001"
                        value={bbox[field]}
                        disabled={!canEdit}
                        onChange={(event) =>
                          setBbox({ ...bbox, [field]: Number(event.target.value) })
                        }
                        className="mt-0.5 w-full rounded border border-[var(--ui-border)] px-1.5 py-1 text-xs bg-[var(--ui-surface)]"
                      />
                    </label>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={save}
              disabled={!canEdit || !dirty || update.isPending}
              title={reason ?? undefined}
              className="rounded bg-[var(--ui-accent)] px-3 py-1 text-xs font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
            >
              {update.isPending ? "保存中…" : "保存"}
            </button>
            {reason && <span className="text-xs text-[var(--ui-text-muted)]">{reason}</span>}
          </div>
        </div>
      )}
    </div>
  );
}
