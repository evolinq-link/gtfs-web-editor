"""Trip 編集のスキーマ（API 設計 6-3 / 6-4）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator

# 1 日の秒数。シフト量の妥当な範囲を決めるために使う
SECONDS_PER_DAY = 86_400


class _ShiftMixin(BaseModel):
    """シフト量を秒または分で受ける。

    要件18 は分単位だが、**秒単位のずれを直したい実務がある**ため両方受ける
    （内部は秒 / 設計書 D-1 原則3）。
    """

    delta_seconds: int | None = Field(default=None, description="シフト量（秒）")
    delta_minutes: int | None = Field(default=None, description="シフト量（分）")

    @model_validator(mode="after")
    def _check_exclusive(self) -> _ShiftMixin:
        if self.delta_seconds is not None and self.delta_minutes is not None:
            raise ValueError("delta_seconds と delta_minutes は同時に指定できません。")
        return self

    def shift_seconds(self) -> int:
        if self.delta_seconds is not None:
            return self.delta_seconds
        if self.delta_minutes is not None:
            return self.delta_minutes * 60
        return 0


class TripCopyRequest(_ShiftMixin):
    version: int = Field(description="複製元 Trip の version（楽観ロック）")
    new_trip_id: str | None = Field(
        default=None,
        max_length=255,
        description="省略すると {元 ID}_copy を自動採番（衝突時は _copy_2, _copy_3…）",
    )
    service_pk: int | None = Field(
        default=None, description="省略すると元 Trip と同じ運行日を共有する"
    )
    shape_pk: int | None = Field(default=None, description="省略すると元 Trip と同じ形状を共有する")
    copy_frequencies: bool = Field(default=True, description="運行頻度も複製するか")
    # `time_shift_minutes` の別名（設計書 H-5 の例に合わせる）
    time_shift_minutes: int | None = Field(default=None, description="複製と同時にシフトする分数")

    def shift_seconds(self) -> int:
        if self.time_shift_minutes is not None:
            return self.time_shift_minutes * 60
        return super().shift_seconds()


class IdGeneration(BaseModel):
    rule: str = Field(description="採番規則（suffix_copy / explicit）")
    attempts: int


class TripCopyResponse(BaseModel):
    trip: dict[str, Any]
    copied: dict[str, int]
    id_generation: IdGeneration


class TimeShiftRequest(_ShiftMixin):
    version: int
    include_frequencies: bool = Field(
        default=True, description="frequencies.start_time / end_time も同期させるか"
    )
    dry_run: bool = Field(
        default=True,
        description="既定は true（適用しない）。false を明示したときだけ書き換える",
    )
    after_stop_sequence: int | None = Field(
        default=None,
        ge=0,
        description=(
            "指定すると、この stop_sequence より後ろの停車だけをずらす"
            "（frequencies は動かさない）。省略すると便全体"
        ),
    )


class TimeChange(BaseModel):
    before: str
    after: str


class TimeShiftPreviewRow(BaseModel):
    stop_sequence: int
    stop_name: str | None
    arrival_time: TimeChange
    departure_time: TimeChange


class TimeShiftWarning(BaseModel):
    code: str
    message: str


class TimeShiftResponse(BaseModel):
    dry_run: bool
    delta_seconds: int
    affected: dict[str, int]
    preview: list[TimeShiftPreviewRow]
    preview_truncated: bool
    warnings: list[TimeShiftWarning]
    applied: bool = False
    trip_version: int | None = None


class UpdateStopTimeRequest(BaseModel):
    """停車 1 件の時刻編集（後続シフトと同一トランザクション）。

    到着・出発はキーを必須にする（空欄は null または空文字で明示させる）。
    """

    version: int = Field(description="親 Trip の version（必須）")
    arrival_time: str | None = Field(description='到着時刻。空欄は null / ""')
    departure_time: str | None = Field(description='出発時刻。空欄は null / ""')
    shift_following: bool = Field(
        default=False,
        description=(
            "true なら、この停車の差と同じだけ後ろの停車をずらす。"
            "元の到着・出発のどちらかが未設定なら 422 で拒否する"
        ),
    )


class UpdateStopTimeResponse(BaseModel):
    stop_time: dict[str, Any]
    trip_version: int = Field(description="保存後の親 Trip の version")
    shifted_stop_times: int = Field(description="後続シフトした停車の件数")
    delta_seconds: int = Field(description="後続へ適用したシフト量（秒）")


class StopTimeInput(BaseModel):
    """置換する停車 1 件。

    `stop_sequence` は受け取らない（配列順から採番する）。指定させると
    「配列順と番号が食い違う」入力を許してしまう。
    """

    model_config = {"extra": "allow"}

    stop_pk: int | None = Field(default=None, description="停留所の内部 pk")
    arrival_time: str | None = Field(default=None, description="HH:MM:SS（24 時間超可）")
    departure_time: str | None = None
    stop_headsign: str | None = None
    pickup_type: int | None = None
    drop_off_type: int | None = None
    timepoint: int | None = None
    shape_dist_traveled: float | None = None


class ReplaceStopTimesRequest(BaseModel):
    version: int = Field(description="親 Trip の version")
    stop_times: list[StopTimeInput] = Field(min_length=1)


class ReplaceStopTimesResponse(BaseModel):
    trip_pk: int
    trip_version: int
    stop_times: int = Field(description="置換後の件数")
    replaced: int = Field(description="置換前の件数")


class TripFromStopsRequest(BaseModel):
    """停留所を選んで便を作る API の入力。

    停車時刻は作成しない（時刻は空欄のまま作る）。時刻は作成後に便編集で入れる。
    """

    trip_id: str = Field(min_length=1, max_length=255, description="便 ID")
    route_pk: int = Field(description="路線の内部 pk")
    service_pk: int = Field(description="運行日の内部 pk")
    trip_headsign: str | None = Field(default=None, max_length=255, description="行先")
    direction_id: int | None = Field(default=None, ge=0, le=1, description="方向（0/1）")
    shape_pk: int | None = Field(default=None, description="割り当てる形状の内部 pk")
    stop_pks: list[int] = Field(
        min_length=2,
        max_length=5000,
        description="停車する停留所の内部 pk（選んだ順に stop_sequence を採番）",
    )


class TripFromStopsResponse(BaseModel):
    trip: dict[str, Any]
    stop_times: int = Field(description="作成した停車の件数")


class StopLocationRequest(BaseModel):
    """地図ドラッグ用（API 設計 6-2）。

    全属性を送らせないための専用スキーマ。`geom` は生成列なので自動追従する
    （設計書 D-5）。
    """

    version: int
    stop_lat: float = Field(ge=-90, le=90)
    stop_lon: float = Field(ge=-180, le=180)


__all__ = [
    "IdGeneration",
    "ReplaceStopTimesRequest",
    "ReplaceStopTimesResponse",
    "StopLocationRequest",
    "StopTimeInput",
    "TimeChange",
    "TimeShiftPreviewRow",
    "TimeShiftRequest",
    "TimeShiftResponse",
    "TimeShiftWarning",
    "TripCopyRequest",
    "TripCopyResponse",
    "TripFromStopsRequest",
    "TripFromStopsResponse",
    "UpdateStopTimeRequest",
    "UpdateStopTimeResponse",
]
