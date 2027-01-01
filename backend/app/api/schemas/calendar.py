"""運行日（calendar / calendar_dates）編集のスキーマ（API 設計 6-5）。"""

from __future__ import annotations

from pydantic import BaseModel, Field

WEEKDAY_FIELDS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)


class CalendarWriteRequest(BaseModel):
    """曜日と期間の設定。

    曜日は GTFS と同じ 0/1 で受ける。真偽値にしないのは、Export で
    そのまま書き戻す値であり、変換を挟むと 1 箇所ずれたときに気付きにくい
    ためである。
    """

    version: int = Field(description="services の version（楽観ロック）")

    monday: int = Field(default=0, ge=0, le=1)
    tuesday: int = Field(default=0, ge=0, le=1)
    wednesday: int = Field(default=0, ge=0, le=1)
    thursday: int = Field(default=0, ge=0, le=1)
    friday: int = Field(default=0, ge=0, le=1)
    saturday: int = Field(default=0, ge=0, le=1)
    sunday: int = Field(default=0, ge=0, le=1)

    start_date: str = Field(pattern=r"^\d{8}$", description="YYYYMMDD")
    end_date: str = Field(pattern=r"^\d{8}$", description="YYYYMMDD")

    def weekdays(self) -> dict[str, int]:
        return {name: getattr(self, name) for name in WEEKDAY_FIELDS}


class CalendarDateInput(BaseModel):
    date: str = Field(pattern=r"^\d{8}$", description="YYYYMMDD")
    exception_type: int = Field(ge=1, le=2, description="1=運行 / 2=運休")


class CalendarDatesRequest(BaseModel):
    version: int
    dates: list[CalendarDateInput] = Field(min_length=1)


__all__ = [
    "WEEKDAY_FIELDS",
    "CalendarDateInput",
    "CalendarDatesRequest",
    "CalendarWriteRequest",
]


class HolidayExceptionsRequest(BaseModel):
    """祝日の一括登録。

    **2 つの運行日を受ける。** 実務の単位が「平日ダイヤは運休、休日ダイヤは
    追加運行」であり、1 運行日ずつ 2 回送らせると片方だけ入った状態が起きる。

    版（`version`）は受けない。ここは「いまの内容へ足す」操作で、同じ日を
    二重に入れても結果が変わらない（UPSERT）。2 つの運行日それぞれの版を
    画面に持たせる負担に見合わない。
    """

    date_from: str = Field(alias="from", pattern=r"^\d{8}$", description="YYYYMMDD")
    date_to: str = Field(alias="to", pattern=r"^\d{8}$", description="YYYYMMDD")

    include_year_end: bool = Field(
        default=False,
        description="年末年始（12/29〜1/3）も含める。**法定祝日ではない**ので既定は false",
    )
    closed_service_pk: int | None = Field(
        default=None, description="祝日を運休(2)にする運行日（平日ダイヤ）"
    )
    open_service_pk: int | None = Field(
        default=None, description="祝日を追加運行(1)にする運行日（休日ダイヤ）"
    )
    refresh: bool = Field(default=False, description="祝日表を取り直してから当てる")

    model_config = {"populate_by_name": True}
