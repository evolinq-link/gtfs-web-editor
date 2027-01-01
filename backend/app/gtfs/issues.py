"""Validation 指摘の収集（設計書 E-5）。

**code ごとに保存上限を設ける**のが要点である。数百万行の全行に同じ ERROR が
立つフィードは実在し、無制限に保存すると DB を溢れさせる。打ち切った事実は
`truncated` として記録し、UI で「4,213 件のうち 1,000 件のみ保存」と明示する
（隠さない）。

件数（error_count 等）は**保存件数ではなく総数**を返す。打ち切りがあっても
「ERROR 3 件」という表示が実態と合うようにするため、severity は code ごとに
別途覚えておく。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings
from app.gtfs.spec import Severity


@dataclass(slots=True)
class Issue:
    severity: Severity
    code: str
    message: str
    entity_table: str | None = None
    entity_pk: int | None = None
    entity_gtfs_id: str | None = None
    filename: str | None = None
    line_number: int | None = None
    column_name: str | None = None
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TruncatedCode:
    code: str
    stored: int
    total: int


class IssueCollector:
    def __init__(self, max_per_code: int | None = None) -> None:
        self._max_per_code = max_per_code or get_settings().validation_max_issues_per_code
        self._issues: list[Issue] = []
        self._total_by_code: Counter[str] = Counter()
        self._stored_by_code: Counter[str] = Counter()
        # 打ち切られた code でも severity を答えられるようにする
        self._severity_by_code: dict[str, Severity] = {}

    # -------------------------------------------------------------------------
    def add(self, severity: Severity, code: str, message: str, **fields: Any) -> None:
        self._total_by_code[code] += 1
        self._severity_by_code.setdefault(code, severity)

        if self._stored_by_code[code] >= self._max_per_code:
            return

        self._stored_by_code[code] += 1
        self._issues.append(Issue(severity=severity, code=code, message=message, **fields))

    def error(self, code: str, message: str, **fields: Any) -> None:
        self.add(Severity.ERROR, code, message, **fields)

    def warning(self, code: str, message: str, **fields: Any) -> None:
        self.add(Severity.WARNING, code, message, **fields)

    def info(self, code: str, message: str, **fields: Any) -> None:
        self.add(Severity.INFO, code, message, **fields)

    # -------------------------------------------------------------------------
    @property
    def issues(self) -> list[Issue]:
        return self._issues

    def count(self, severity: Severity) -> int:
        return sum(
            total
            for code, total in self._total_by_code.items()
            if self._severity_by_code.get(code) is severity
        )

    @property
    def error_count(self) -> int:
        return self.count(Severity.ERROR)

    @property
    def warning_count(self) -> int:
        return self.count(Severity.WARNING)

    @property
    def info_count(self) -> int:
        return self.count(Severity.INFO)

    def has_errors(self) -> bool:
        return self.error_count > 0

    def truncated(self) -> list[TruncatedCode]:
        return [
            TruncatedCode(code=code, stored=self._stored_by_code[code], total=total)
            for code, total in sorted(self._total_by_code.items())
            if total > self._stored_by_code[code]
        ]

    def totals_by_code(self) -> dict[str, int]:
        return dict(self._total_by_code)

    def summary_by_code(self) -> list[dict[str, Any]]:
        """UI の code グループ表示（UI 設計 11章）用。"""
        return [
            {
                "code": code,
                "severity": self._severity_by_code.get(code, Severity.INFO).value,
                "count": total,
                "stored": self._stored_by_code[code],
            }
            for code, total in sorted(
                self._total_by_code.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ]

    # -------------------------------------------------------------------------
    def extend(self, other: IssueCollector) -> None:
        """別のコレクタを取り込む（Parser 段と DB 段の合流）。

        保存済みの指摘は上限に従って取り込み、打ち切られていた分は総数だけを
        加算する。総数を失うと「実は 4,213 件だった」が言えなくなる。
        """
        for issue in other.issues:
            self.add(
                issue.severity,
                issue.code,
                issue.message,
                entity_table=issue.entity_table,
                entity_pk=issue.entity_pk,
                entity_gtfs_id=issue.entity_gtfs_id,
                filename=issue.filename,
                line_number=issue.line_number,
                column_name=issue.column_name,
                context=issue.context,
            )

        for code, other_total in other.totals_by_code().items():
            other_stored = other._stored_by_code[code]
            dropped = other_total - other_stored
            if dropped > 0:
                self._total_by_code[code] += dropped
                self._severity_by_code.setdefault(
                    code, other._severity_by_code.get(code, Severity.INFO)
                )
