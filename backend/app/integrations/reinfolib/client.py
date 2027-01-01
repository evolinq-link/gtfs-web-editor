"""不動産情報ライブラリ（www.reinfolib.mlit.go.jp）Client。

実 API を調査して確認した契約(2026-08 時点):

  GET {base_url}/{データセットコード}
    ?response_format=geojson&z={z}&x={x}&y={y}(+データセット固有パラメータ)
    ヘッダ: Ocp-Apim-Subscription-Key: {APIキー}
    → タイル1枚ぶんのGeoJSON FeatureCollection

**都道府県コードではなく XYZ タイル座標で問い合わせる。** 都道府県ぶんを
取るには、対象の矩形を覆うタイルを列挙して1枚ずつ問い合わせる
（`app/integrations/reinfolib/datasets.py::tiles_covering_bbox` を使う）。

**対象ホストは固定の政府ホストであり、利用者が任意の URL を指定できる
経路ではない。** GTFS の URL 取り込み（`app/integrations/http_fetcher.py`）
のような SSRF 検証は不要（`feed_registry/gtfs_data_jp.py` と同じ判断）。
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.errors import AppError
from app.logging import get_logger

logger = get_logger(__name__)

DEFAULT_BASE_URL = "https://www.reinfolib.mlit.go.jp/ex-api/external"

# 一時的なエラー(5xx・タイムアウト)への再試行回数と待機
MAX_ATTEMPTS = 3
RETRY_BACKOFF_S = 0.5


class ReinfolibUnavailableError(AppError):
    """不動産情報ライブラリへ到達できない、または応答が不正。"""

    code = "REINFOLIB_UNAVAILABLE"
    http_status = 502
    message = "不動産情報ライブラリに接続できません。"


class ReinfolibNotConfiguredError(AppError):
    code = "REINFOLIB_NOT_CONFIGURED"
    http_status = 409
    message = "GISレイヤの自動取得は無効化されています(APIキー未設定)。"


class ReinfolibClient:
    """タイル単位でGeoJSONを取得する薄いラッパ。"""

    def __init__(
        self, *, api_key: str, base_url: str = DEFAULT_BASE_URL, timeout: float = 30.0
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    def fetch_tile(
        self,
        dataset_code: str,
        *,
        z: int,
        x: int,
        y: int,
        extra_params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """1タイルぶんのGeoJSON FeatureCollectionを取得する。"""
        params: dict[str, Any] = {
            "response_format": "geojson",
            "z": z,
            "x": x,
            "y": y,
            **(extra_params or {}),
        }

        last_error: Exception | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = httpx.get(
                    f"{self._base_url}/{dataset_code}",
                    params=params,
                    headers={"Ocp-Apim-Subscription-Key": self._api_key},
                    timeout=self._timeout,
                )
            except httpx.HTTPError as exc:
                last_error = exc
                logger.warning(
                    "reinfolib request failed",
                    extra={
                        "extra_fields": {
                            "dataset_code": dataset_code,
                            "z": z,
                            "x": x,
                            "y": y,
                            "attempt": attempt,
                            "error": type(exc).__name__,
                        }
                    },
                )
                if attempt < MAX_ATTEMPTS:
                    time.sleep(RETRY_BACKOFF_S * attempt)
                continue

            if response.status_code >= 500:
                last_error = None
                logger.warning(
                    "reinfolib server error",
                    extra={
                        "extra_fields": {
                            "dataset_code": dataset_code,
                            "status": response.status_code,
                            "attempt": attempt,
                        }
                    },
                )
                if attempt < MAX_ATTEMPTS:
                    time.sleep(RETRY_BACKOFF_S * attempt)
                continue

            if response.status_code >= 400:
                # 4xx は再試行しても変わらない(認証・パラメータ不正)
                logger.warning(
                    "reinfolib client error",
                    extra={
                        "extra_fields": {
                            "dataset_code": dataset_code,
                            "status": response.status_code,
                        }
                    },
                )
                raise ReinfolibUnavailableError(
                    f"不動産情報ライブラリがエラーを返しました(status={response.status_code})。"
                )

            try:
                payload = response.json()
            except ValueError as exc:
                raise ReinfolibUnavailableError("応答を解釈できませんでした。") from exc

            if not isinstance(payload, dict) or payload.get("type") != "FeatureCollection":
                raise ReinfolibUnavailableError("応答の形式が想定と異なります。")

            return payload

        raise ReinfolibUnavailableError() from last_error


__all__ = [
    "DEFAULT_BASE_URL",
    "ReinfolibClient",
    "ReinfolibNotConfiguredError",
    "ReinfolibUnavailableError",
]
