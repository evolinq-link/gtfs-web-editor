/**
 * GIS分析レイヤ(Basicプラン向け)の種別定義。
 *
 * `app/models/gis_layer.py::GIS_LAYER_TYPES` と同じ 7 種類・同じ順序を保つ。
 * 表示名・色・幾何タイプ・エリア選択の形はバックエンドが返す種別コードに
 * フロント側で対応付ける（サーバはコードしか持たない）。
 */

export const GIS_LAYER_TYPES = [
  "population_mesh",
  "school",
  "medical_facility",
  "land_price_public",
  "land_price_prefectural",
  "elevation_slope_mesh",
  "station_ridership",
] as const;

export type GisLayerType = (typeof GIS_LAYER_TYPES)[number];

export const GIS_LAYER_LABELS: Record<GisLayerType, string> = {
  population_mesh: "250m 人口メッシュ",
  school: "学校",
  medical_facility: "医療機関",
  land_price_public: "地価公示",
  land_price_prefectural: "都道府県地価調査",
  elevation_slope_mesh: "標高・傾斜度3次メッシュ",
  station_ridership: "駅別乗降客数",
};

export type GisGeometryKind = "point" | "polygon";

export const GIS_LAYER_GEOMETRY_KIND: Record<GisLayerType, GisGeometryKind> = {
  population_mesh: "polygon",
  school: "point",
  medical_facility: "point",
  land_price_public: "point",
  land_price_prefectural: "point",
  elevation_slope_mesh: "polygon",
  station_ridership: "point",
};

/**
 * エリア選択の形。点系5種は都道府県のみ、メッシュ系2種は都道府県 + 矩形
 * （実装計画の方針）。
 */
export type GisAreaKind = "prefecture" | "prefecture_and_bbox";

export const GIS_LAYER_AREA_KIND: Record<GisLayerType, GisAreaKind> = {
  population_mesh: "prefecture_and_bbox",
  school: "prefecture",
  medical_facility: "prefecture",
  land_price_public: "prefecture",
  land_price_prefectural: "prefecture",
  elevation_slope_mesh: "prefecture_and_bbox",
  station_ridership: "prefecture",
};

/**
 * 不動産情報ライブラリ(自動取得)に対応する種別。標高・傾斜度メッシュは
 * 対応する一括取得手段が無いため対象外(Shapefileアップロードのみ)。
 */
export const REINFOLIB_SUPPORTED_LAYER_TYPES: GisLayerType[] = GIS_LAYER_TYPES.filter(
  (layerType) => layerType !== "elevation_slope_mesh",
);

/** 地価公示・地価調査のみ、取得時に年度指定が必須。 */
export const REINFOLIB_REQUIRES_YEAR: Record<GisLayerType, boolean> = {
  population_mesh: false,
  school: false,
  medical_facility: false,
  land_price_public: true,
  land_price_prefectural: true,
  elevation_slope_mesh: false,
  station_ridership: false,
};

/** 地図での色分け。種別ごとに固定し、凡例と一致させる。 */
export const GIS_LAYER_COLORS: Record<GisLayerType, string> = {
  population_mesh: "#7c3aed",
  school: "#2563eb",
  medical_facility: "#dc2626",
  land_price_public: "#059669",
  land_price_prefectural: "#0d9488",
  elevation_slope_mesh: "#b45309",
  station_ridership: "#db2777",
};

/** JIS X0401（都道府県コード）。全国共通データの取り込み単位・絞り込みに使う。 */
export const PREFECTURES: { code: string; name: string }[] = [
  { code: "01", name: "北海道" },
  { code: "02", name: "青森県" },
  { code: "03", name: "岩手県" },
  { code: "04", name: "宮城県" },
  { code: "05", name: "秋田県" },
  { code: "06", name: "山形県" },
  { code: "07", name: "福島県" },
  { code: "08", name: "茨城県" },
  { code: "09", name: "栃木県" },
  { code: "10", name: "群馬県" },
  { code: "11", name: "埼玉県" },
  { code: "12", name: "千葉県" },
  { code: "13", name: "東京都" },
  { code: "14", name: "神奈川県" },
  { code: "15", name: "新潟県" },
  { code: "16", name: "富山県" },
  { code: "17", name: "石川県" },
  { code: "18", name: "福井県" },
  { code: "19", name: "山梨県" },
  { code: "20", name: "長野県" },
  { code: "21", name: "岐阜県" },
  { code: "22", name: "静岡県" },
  { code: "23", name: "愛知県" },
  { code: "24", name: "三重県" },
  { code: "25", name: "滋賀県" },
  { code: "26", name: "京都府" },
  { code: "27", name: "大阪府" },
  { code: "28", name: "兵庫県" },
  { code: "29", name: "奈良県" },
  { code: "30", name: "和歌山県" },
  { code: "31", name: "鳥取県" },
  { code: "32", name: "島根県" },
  { code: "33", name: "岡山県" },
  { code: "34", name: "広島県" },
  { code: "35", name: "山口県" },
  { code: "36", name: "徳島県" },
  { code: "37", name: "香川県" },
  { code: "38", name: "愛媛県" },
  { code: "39", name: "高知県" },
  { code: "40", name: "福岡県" },
  { code: "41", name: "佐賀県" },
  { code: "42", name: "長崎県" },
  { code: "43", name: "熊本県" },
  { code: "44", name: "大分県" },
  { code: "45", name: "宮崎県" },
  { code: "46", name: "鹿児島県" },
  { code: "47", name: "沖縄県" },
];

export function prefectureName(code: string): string {
  return PREFECTURES.find((item) => item.code === code)?.name ?? code;
}

/**
 * Popup 表示用に JSONB の属性値(Shapefile 由来・種別ごとに列が違う)を
 * 文字列化する。オブジェクト/配列は `String()` だと `[object Object]` に
 * なるため、`JSON.stringify` を使う。
 */
export function describePropertyValue(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

/**
 * 人口メッシュ(将来推計人口メッシュ / 不動産情報ライブラリ XKT013)の
 * 年代別・男女別の切り替え。
 *
 * **男女別のデータは存在しない**(取得元は男女計のみ)ため、性別の切り替えは
 * 提供しない。年代は「大分類」のみ確認できているものを使う。5歳刻みの
 * 細かい区分(PT00〜PT20)は取得元の記載に矛盾があり確度が低いため含めない。
 */
export const POPULATION_MESH_INDICATORS: { property: string; label: string }[] = [
  { property: "PTN", label: "総数" },
  { property: "PTA", label: "年少人口(0〜14歳相当)" },
  { property: "PTB", label: "生産年齢人口(15〜64歳)" },
  { property: "PTC", label: "高齢者人口(65歳以上)" },
  { property: "PTD", label: "後期高齢者人口(75歳以上)" },
  { property: "PTE", label: "80歳以上人口" },
];

/**
 * 実際に取得できた feature から、指定した指標(PTN 等)で存在する年を探す。
 * プロパティ名は `{指標}_{年}`(例: `PTC_2050`)という形式(サーバのAPI
 * 仕様どおり)。年をハードコードせず、実データから毎回検出する。
 */
export function discoverPopulationMeshYears(
  features: { properties: Record<string, unknown> }[],
  indicatorProperty: string,
): string[] {
  const years = new Set<string>();
  const prefix = `${indicatorProperty}_`;
  for (const feature of features) {
    for (const key of Object.keys(feature.properties)) {
      if (!key.startsWith(prefix)) continue;
      const year = key.slice(prefix.length);
      if (/^\d{4}$/.test(year)) years.add(year);
    }
  }
  return Array.from(years).sort();
}

/**
 * 学校(国土数値情報 P29 / 不動産情報ライブラリ XKT006)の学校種別
 * (小学校・中学校・高等学校…)による絞り込み。
 *
 * 分類コード(`P29_003`)→分類名の対応表は、国土数値情報の公式コード表
 * (SchoolClassCd-v2_0)で確認済み。実データ(`P29_001`〜`P29_003`が
 * "16001"等のShapefile由来)でも同じ対応(16001→小学校 等)であることを
 * 実物のデータで裏取りしてある。
 *
 * 取得元によって列が違う: 不動産情報ライブラリ由来は人が読める名称
 * (`P29_003_name_ja`)を既に持つが、Shapefile手動アップロード由来は
 * コード(`P29_003`)しか持たない。`schoolCategoryLabel` はどちらでも
 * 分類名を返す(表に無いコードは、黙って捨てずコードの値をそのまま返す)。
 */
export const SCHOOL_CLASSIFICATION_CODES: Record<string, string> = {
  "16001": "小学校",
  "16002": "中学校",
  "16003": "中等教育学校",
  "16004": "高等学校",
  "16005": "高等専門学校",
  "16006": "短期大学",
  "16007": "大学",
  "16011": "幼稚園",
  "16012": "特別支援学校",
  "16013": "幼保連携型認定こども園",
  "16014": "義務教育学校",
  "16015": "各種学校",
  "16016": "専修学校",
};

export function schoolCategoryLabel(properties: Record<string, unknown>): string | null {
  const name = properties["P29_003_name_ja"];
  if (typeof name === "string" && name !== "") return name;

  const code = properties["P29_003"];
  if (typeof code === "string" && code !== "") return SCHOOL_CLASSIFICATION_CODES[code] ?? code;
  if (typeof code === "number") {
    const codeText = String(code);
    return SCHOOL_CLASSIFICATION_CODES[codeText] ?? codeText;
  }
  return null;
}

export function discoverCategoryValues(
  features: { properties: Record<string, unknown> }[],
  property: string,
): string[] {
  const values = new Set<string>();
  for (const feature of features) {
    const value = feature.properties[property];
    if (typeof value === "string" && value !== "") values.add(value);
  }
  return Array.from(values).sort();
}

export function discoverSchoolCategories(
  features: { properties: Record<string, unknown> }[],
): string[] {
  const values = new Set<string>();
  for (const feature of features) {
    const label = schoolCategoryLabel(feature.properties);
    if (label !== null) values.add(label);
  }
  return Array.from(values).sort();
}
