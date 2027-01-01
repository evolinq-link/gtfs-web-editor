/**
 * 画面に出す製品名。**ここ 1 か所で持つ。**
 *
 * 以前はトップページだけ別の名前になっていた。
 * `index.html` の `<title>` は静的なので同じ文字列を手で揃える
 * （CI の compose ジョブが「GTFS WEB Editor」を grep している）。
 */
export const PRODUCT_NAME = "GTFS WEB Editor";
export const PRODUCT_STAGE = "Beta";
export const PRODUCT_TITLE = `${PRODUCT_NAME} (${PRODUCT_STAGE})`;
