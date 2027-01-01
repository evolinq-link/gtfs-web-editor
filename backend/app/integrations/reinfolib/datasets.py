"""不動産情報ライブラリのデータセット定義とタイル計算。

実 API を調査して確認した、`GisLayerType` ごとのデータセットコード・
ズーム範囲・都道府県特定に使える属性(実装計画「不動産情報ライブラリからの
GISレイヤ自動取得」の調査結果を参照)。`elevation_slope_mesh` は対応する
一括ダウンロード手段が無いため、自動取得の対象外(エントリを持たない)。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from app.services.geo_service import BBox


@dataclass(frozen=True, slots=True)
class ReinfolibDatasetSpec:
    dataset_code: str
    # 13〜15 または 11〜15 の範囲内で選ぶ。値が大きいほどタイル数が増える
    # ため、都道府県ぶんの取得が現実的な時間で終わるよう最小値を使う。
    zoom: int
    # GeoJSON の属性名。行政区域コード(JIS X0402、先頭2桁がJIS X0401の
    # 都道府県コード)を持つ場合のみ設定する。無い種別(medical_facility/
    # station_ridership)は取得時の bbox のみで絞り込む(実装計画のスコープ外:
    # 隣接都道府県のデータがごく僅かに混入しうることを明示的に許容する)。
    admin_code_property: str | None
    # メッシュコードを持つ場合(population_mesh)のみ設定する
    mesh_code_property: str | None = None
    # レイヤ種別に固定のリクエストパラメータ(例: 地価情報区分)
    extra_params: dict[str, str] = field(default_factory=dict)
    # 呼び出し時に年度指定が必須か(地価系のみ)
    requires_year: bool = False


REINFOLIB_DATASET_SPECS: dict[str, ReinfolibDatasetSpec] = {
    "school": ReinfolibDatasetSpec(dataset_code="XKT006", zoom=13, admin_code_property="P29_001"),
    "medical_facility": ReinfolibDatasetSpec(
        dataset_code="XKT010", zoom=13, admin_code_property=None
    ),
    "land_price_public": ReinfolibDatasetSpec(
        dataset_code="XPT002",
        zoom=13,
        admin_code_property="prefecture_code",
        extra_params={"priceClassification": "0"},
        requires_year=True,
    ),
    "land_price_prefectural": ReinfolibDatasetSpec(
        dataset_code="XPT002",
        zoom=13,
        admin_code_property="prefecture_code",
        extra_params={"priceClassification": "1"},
        requires_year=True,
    ),
    "population_mesh": ReinfolibDatasetSpec(
        dataset_code="XKT013",
        zoom=13,
        admin_code_property="SHICODE",
        mesh_code_property="MESH_ID",
    ),
    "station_ridership": ReinfolibDatasetSpec(
        dataset_code="XKT015", zoom=13, admin_code_property=None
    ),
}


# 都道府県の**近似**外接矩形(JIS X0401コード → BBox)。タイル列挙と、
# 行政区域コードを持たない2種別の絞り込みの両方に使う。精緻な行政境界
# ではなく、意図的に少し広めに取った矩形である(境界付近の取りこぼしを
# 避けるため)。
#
# **東京都は本土・伊豆諸島までとし、小笠原諸島・南鳥島・沖ノ鳥島は含めない。**
# これらを含めると矩形が太平洋のほぼ全域に広がり、ほぼ空のタイルを
# 何万件も取得することになる(学校・医療機関・駅は実質的に存在しない)。
PREFECTURE_BBOX: dict[str, BBox] = {
    "01": BBox(min_lon=139.3, min_lat=41.3, max_lon=145.9, max_lat=45.6),  # 北海道
    "02": BBox(min_lon=139.9, min_lat=40.2, max_lon=141.7, max_lat=41.6),  # 青森県
    "03": BBox(min_lon=140.6, min_lat=38.7, max_lon=142.1, max_lat=40.5),  # 岩手県
    "04": BBox(min_lon=140.3, min_lat=37.8, max_lon=141.7, max_lat=39.0),  # 宮城県
    "05": BBox(min_lon=139.7, min_lat=38.9, max_lon=140.9, max_lat=40.5),  # 秋田県
    "06": BBox(min_lon=139.4, min_lat=37.7, max_lon=140.7, max_lat=39.2),  # 山形県
    "07": BBox(min_lon=139.4, min_lat=36.8, max_lon=141.0, max_lat=37.9),  # 福島県
    "08": BBox(min_lon=139.7, min_lat=35.7, max_lon=140.9, max_lat=36.9),  # 茨城県
    "09": BBox(min_lon=139.3, min_lat=36.2, max_lon=140.3, max_lat=37.2),  # 栃木県
    "10": BBox(min_lon=138.4, min_lat=35.9, max_lon=139.7, max_lat=37.1),  # 群馬県
    "11": BBox(min_lon=138.7, min_lat=35.7, max_lon=139.9, max_lat=36.3),  # 埼玉県
    "12": BBox(min_lon=139.7, min_lat=34.9, max_lon=140.9, max_lat=36.1),  # 千葉県
    "13": BBox(min_lon=138.9, min_lat=33.0, max_lon=139.9, max_lat=35.9),  # 東京都(本土+伊豆諸島)
    "14": BBox(min_lon=138.9, min_lat=35.1, max_lon=139.8, max_lat=35.7),  # 神奈川県
    "15": BBox(min_lon=137.6, min_lat=36.8, max_lon=139.8, max_lat=38.6),  # 新潟県
    "16": BBox(min_lon=136.8, min_lat=36.3, max_lon=137.7, max_lat=36.9),  # 富山県
    "17": BBox(min_lon=136.2, min_lat=36.2, max_lon=137.4, max_lat=37.9),  # 石川県
    "18": BBox(min_lon=135.4, min_lat=35.3, max_lon=136.8, max_lat=36.3),  # 福井県
    "19": BBox(min_lon=138.2, min_lat=35.2, max_lon=139.2, max_lat=35.9),  # 山梨県
    "20": BBox(min_lon=137.3, min_lat=35.2, max_lon=138.8, max_lat=37.0),  # 長野県
    "21": BBox(min_lon=136.3, min_lat=35.2, max_lon=137.7, max_lat=36.5),  # 岐阜県
    "22": BBox(min_lon=137.5, min_lat=34.6, max_lon=139.2, max_lat=35.7),  # 静岡県
    "23": BBox(min_lon=136.7, min_lat=34.6, max_lon=137.8, max_lat=35.4),  # 愛知県
    "24": BBox(min_lon=135.8, min_lat=33.7, max_lon=136.9, max_lat=35.3),  # 三重県
    "25": BBox(min_lon=135.8, min_lat=34.8, max_lon=136.5, max_lat=35.6),  # 滋賀県
    "26": BBox(min_lon=134.8, min_lat=34.7, max_lon=136.0, max_lat=35.8),  # 京都府
    "27": BBox(min_lon=135.1, min_lat=34.3, max_lon=135.7, max_lat=34.9),  # 大阪府
    "28": BBox(min_lon=134.2, min_lat=34.2, max_lon=135.5, max_lat=35.7),  # 兵庫県
    "29": BBox(min_lon=135.6, min_lat=33.8, max_lon=136.2, max_lat=34.8),  # 奈良県
    "30": BBox(min_lon=135.0, min_lat=33.4, max_lon=136.0, max_lat=34.4),  # 和歌山県
    "31": BBox(min_lon=133.2, min_lat=35.1, max_lon=134.5, max_lat=35.6),  # 鳥取県
    "32": BBox(min_lon=131.6, min_lat=34.2, max_lon=133.4, max_lat=36.5),  # 島根県
    "33": BBox(min_lon=133.3, min_lat=34.3, max_lon=134.4, max_lat=35.3),  # 岡山県
    "34": BBox(min_lon=132.0, min_lat=34.0, max_lon=133.5, max_lat=34.9),  # 広島県
    "35": BBox(min_lon=130.7, min_lat=33.7, max_lon=132.4, max_lat=34.8),  # 山口県
    "36": BBox(min_lon=133.6, min_lat=33.5, max_lon=134.8, max_lat=34.4),  # 徳島県
    "37": BBox(min_lon=133.5, min_lat=34.0, max_lon=134.5, max_lat=34.6),  # 香川県
    "38": BBox(min_lon=132.0, min_lat=32.9, max_lon=133.7, max_lat=34.3),  # 愛媛県
    "39": BBox(min_lon=132.5, min_lat=32.7, max_lon=134.3, max_lat=33.9),  # 高知県
    "40": BBox(min_lon=129.9, min_lat=33.0, max_lon=131.2, max_lat=34.0),  # 福岡県
    "41": BBox(min_lon=129.7, min_lat=32.9, max_lon=130.5, max_lat=33.6),  # 佐賀県
    "42": BBox(min_lon=128.6, min_lat=32.5, max_lon=130.5, max_lat=34.7),  # 長崎県
    "43": BBox(min_lon=129.9, min_lat=32.0, max_lon=131.3, max_lat=33.2),  # 熊本県
    "44": BBox(min_lon=130.8, min_lat=32.7, max_lon=132.1, max_lat=33.8),  # 大分県
    "45": BBox(min_lon=130.7, min_lat=31.3, max_lon=131.9, max_lat=32.9),  # 宮崎県
    "46": BBox(min_lon=128.4, min_lat=27.0, max_lon=131.2, max_lat=32.3),  # 鹿児島県
    "47": BBox(min_lon=122.9, min_lat=24.0, max_lon=131.4, max_lat=27.9),  # 沖縄県
}


def lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[int, int]:
    """経度緯度をXYZタイル座標へ(標準のWeb Mercatorスリッピータイル式)。"""
    lat_rad = math.radians(lat)
    n = 2**z
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n)
    return max(0, min(n - 1, x)), max(0, min(n - 1, y))


def tiles_covering_bbox(bbox: BBox, z: int) -> list[tuple[int, int]]:
    """矩形を覆うタイル(x, y)の一覧。

    タイルのy座標は北(緯度が高い)ほど小さいため、`max_lat` がy最小・
    `min_lat` がy最大になる。
    """
    x_min, y_min = lonlat_to_tile(bbox.min_lon, bbox.max_lat, z)
    x_max, y_max = lonlat_to_tile(bbox.max_lon, bbox.min_lat, z)
    return [(x, y) for x in range(x_min, x_max + 1) for y in range(y_min, y_max + 1)]


def admin_code_prefecture(admin_code: object) -> str | None:
    """行政区域コード(JIS X0402)から先頭2桁(JIS X0401都道府県コード)を取る。

    実 API のレスポンスは項目により文字列/数値のどちらもありうるため、
    ゼロ埋めしてから切り出す(例: 1101 のような先頭ゼロ落ちを防ぐ)。
    """
    if admin_code is None:
        return None
    text = str(admin_code).strip()
    if not text.isdigit():
        return None
    return text.zfill(5)[:2]


__all__ = [
    "PREFECTURE_BBOX",
    "REINFOLIB_DATASET_SPECS",
    "ReinfolibDatasetSpec",
    "admin_code_prefecture",
    "lonlat_to_tile",
    "tiles_covering_bbox",
]
