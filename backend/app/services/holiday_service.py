"""日本の祝日（運行日の例外を一括設定するための材料）。

**祝日を手で 1 日ずつ入れさせない。** 平日ダイヤを運休にし、休日ダイヤを追加
運行にする作業は年 16 日 × 2 運行日あり、改正のたびに繰り返される。

出どころは**設定で決めた URL のみ**（既定は内閣府「国民の祝日について」の CSV）。
利用者に URL を指定させると SSRF の入口になるため、取得先は設定に閉じる。
取得そのものは SSRF 対策済みの fetcher を通す（要件10）。

**取れなかったときに 0 件として扱わない。** 「祝日が無い」と「取得できなかった」
を混ぜると、運休のはずの日が運行のまま出力される。取得失敗は明示的な失敗にする。
"""

from __future__ import annotations

import csv
import io
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.config import get_settings
from app.errors import AppError, ValidationError
from app.gtfs.errors import DownloadFailedError, UploadTooLargeError
from app.integrations.http_fetcher import fetch_text
from app.logging import get_logger

logger = get_logger(__name__)

# 年末年始。**法定祝日ではない**が、休日ダイヤにする事業者が多い。
# 既定では含めず、利用者が選んだときだけ足す。
YEAR_END_MONTH_DAYS = ((12, 29), (12, 30), (12, 31), (1, 1), (1, 2), (1, 3))

# 1 回の一括設定で扱える日数。`calendar_service.MAX_RANGE_DAYS` と同じ考え方で、
# 誤って 100 年分を指定したときに DB を埋めないための上限。
MAX_RANGE_DAYS = 3_650


class HolidaySourceUnavailableError(AppError):
    """祝日表を取得できなかった。

    **502 ではなく 503 にする。** 利用者から見た意味は「いまは使えない、
    あとで試すか手で入れてほしい」であり、こちらの実装の誤りではない。
    """

    code = "HOLIDAY_SOURCE_UNAVAILABLE"
    http_status = 503
    message = "祝日表を取得できませんでした。"


@dataclass(frozen=True, slots=True)
class Holiday:
    """1 日ぶん。`kind` は由来（画面で区別して見せるため）。"""

    date: date
    name: str
    # "holiday"（法定祝日）/ "year_end"（年末年始）
    kind: str


@dataclass
class _Cache:
    fetched_at: datetime
    source_url: str
    holidays: dict[date, str]


_cache: _Cache | None = None
_lock = threading.Lock()


def _parse_csv(raw: bytes) -> dict[date, str]:
    """内閣府 CSV を解釈する。

    **文字コードは Shift_JIS（cp932）である。** HTTP の charset を信じると
    化けるため、こちらで決める。UTF-8 で配られる場合にも備えて順に試す。

    列は「国民の祝日・休日月日, 国民の祝日・休日名称」で、日付は `YYYY/M/D`。
    見出し行の文言は年によって変わるため、**1 行目を見出しと決めつけず**、
    日付として読めない行を飛ばす方式にする。
    """
    text: str | None = None
    for encoding in ("cp932", "utf-8-sig", "utf-8"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise HolidaySourceUnavailableError(
            "祝日表の文字コードを判別できませんでした。",
            details={"encodings": ["cp932", "utf-8"]},
        )

    holidays: dict[date, str] = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 2:
            continue
        raw_date = row[0].strip()
        name = row[1].strip()
        parsed: date | None = None
        for pattern in ("%Y/%m/%d", "%Y-%m-%d", "%Y/%m/%d "):
            try:
                parsed = datetime.strptime(raw_date, pattern.strip()).date()
                break
            except ValueError:
                continue
        if parsed is None:
            continue
        holidays[parsed] = name or "祝日"

    if not holidays:
        # 形式が変わった場合。**空の表を「祝日なし」として通さない。**
        raise HolidaySourceUnavailableError(
            "祝日表を解釈できませんでした（形式が変わった可能性があります）。",
            details={"rows": 0},
        )
    return holidays


def load_holidays(*, refresh: bool = False) -> dict[date, str]:
    """祝日表を返す（取得結果は一定時間覚えておく）。

    `refresh=True` で覚えている内容を捨てて取り直す（画面の「取り直す」用）。
    """
    global _cache
    settings = get_settings()
    ttl = timedelta(hours=settings.jp_holiday_cache_hours)

    with _lock:
        cached = _cache
        if (
            not refresh
            and cached is not None
            and cached.source_url == settings.jp_holiday_csv_url
            and datetime.now() - cached.fetched_at < ttl
        ):
            return cached.holidays

    try:
        raw = fetch_text(
            settings.jp_holiday_csv_url,
            max_bytes=settings.jp_holiday_max_bytes,
        )
    except (DownloadFailedError, UploadTooLargeError, AppError) as exc:
        if isinstance(exc, HolidaySourceUnavailableError):
            raise
        logger.warning(
            "holiday source unavailable",
            extra={"extra_fields": {"reason": type(exc).__name__}},
        )
        # **URL を応答に載せない**（内部の設定を外へ出さない / 要件39）
        raise HolidaySourceUnavailableError(
            "祝日表を取得できませんでした。時間をおいて試すか、例外日を手で入れてください。",
            details={"reason": type(exc).__name__},
        ) from exc

    holidays = _parse_csv(raw)

    with _lock:
        _cache = _Cache(
            fetched_at=datetime.now(),
            source_url=settings.jp_holiday_csv_url,
            holidays=holidays,
        )
    return holidays


def clear_cache() -> None:
    """覚えている祝日表を捨てる（テストと設定変更のため）。"""
    global _cache
    with _lock:
        _cache = None


def year_end_dates(start: date, end: date) -> list[date]:
    """期間に含まれる年末年始（12/29〜1/3）。"""
    days: list[date] = []
    for year in range(start.year, end.year + 1):
        for month, day in YEAR_END_MONTH_DAYS:
            candidate = date(year, month, day)
            if start <= candidate <= end:
                days.append(candidate)
    return sorted(days)


def holidays_in_range(
    start: date,
    end: date,
    *,
    include_year_end: bool = False,
    refresh: bool = False,
) -> list[Holiday]:
    """期間内の祝日（必要なら年末年始も）を日付順で返す。

    **同じ日が両方に当たる場合は祝日を優先する**（1/1 は元日であり、名前を
    「年末年始」に置き換えると何の日か分からなくなる）。
    """
    if end < start:
        raise ValidationError("終了日が開始日より前です。", details={"field": "to"})
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise ValidationError(
            f"期間が長すぎます（{MAX_RANGE_DAYS} 日まで）。",
            details={"field": "to", "limit": MAX_RANGE_DAYS},
        )

    table = load_holidays(refresh=refresh)
    found: dict[date, Holiday] = {
        day: Holiday(date=day, name=name, kind="holiday")
        for day, name in table.items()
        if start <= day <= end
    }

    if include_year_end:
        for day in year_end_dates(start, end):
            found.setdefault(day, Holiday(date=day, name="年末年始", kind="year_end"))

    return [found[day] for day in sorted(found)]
