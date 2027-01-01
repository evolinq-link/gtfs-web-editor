/**
 * 地図タイルの設定（設計書 Q5 / UI 設計 7章）。
 *
 * **OSM の公式タイルは本番利用できない**（タイル利用規約）。開発では手軽さの
 * ために既定にしているが、本番は国土地理院タイルを既定にし、環境変数で
 * 差し替えられるようにしている。
 *
 *   VITE_TILE_URL          … タイルの URL テンプレート
 *   VITE_TILE_ATTRIBUTION  … 出典表記（**消してはいけない**。利用条件である）
 *   VITE_TILE_MAX_ZOOM     … タイルが存在する最大ズーム
 */

const FALLBACK_TILE_URL = "https://cyberjapandata.gsi.go.jp/xyz/pale/{z}/{x}/{y}.png";
const FALLBACK_ATTRIBUTION =
  '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noreferrer">地理院タイル</a>';

export const tileConfig = {
  url: import.meta.env.VITE_TILE_URL || FALLBACK_TILE_URL,
  attribution: import.meta.env.VITE_TILE_ATTRIBUTION || FALLBACK_ATTRIBUTION,
  maxZoom: Number(import.meta.env.VITE_TILE_MAX_ZOOM ?? "18") || 18,
  // 画面の失敗案内などに出す提供元の呼び名。URL や出典表記と一緒に管理する
  provider: "国土地理院タイル",
} as const;

/** 日本全体。Dataset に座標が無いときの初期表示。 */
export const JAPAN_CENTER: [number, number] = [36.2048, 138.2529];
export const JAPAN_ZOOM = 5;

/**
 * クラスタリングを使うズーム閾値（UI 設計 7章）。
 *
 * これ以下では個々の点を描かず束ねる。5,000 点を広域で個別描画すると
 * 操作が重くなる（設計書 C-4 の性能対策）。
 */
export const CLUSTER_MAX_ZOOM = 13;

/** 地図移動後に再取得するまでの待ち時間（ミリ秒）。移動中は取得しない。 */
export const BBOX_DEBOUNCE_MS = 250;
