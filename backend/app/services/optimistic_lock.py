"""楽観的ロックの検証（API 設計 1-7）。

M2 以降、GTFS の 20 近いテーブルが同じ検証を必要とする。各 Service に
`if entity.version != version: raise ...` を書くと、409 のレスポンス形（現在値を
`details.current` に載せる契約）が実装ごとにずれる。ここに一元化する。
"""

from __future__ import annotations

from typing import Any, Protocol

from app.errors import VersionConflictError


class Versioned(Protocol):
    version: int


def check_version(
    *,
    entity: Versioned,
    expected_version: int,
    entity_name: str,
    current: dict[str, Any] | None = None,
) -> None:
    """版数が一致しなければ 409 VERSION_CONFLICT。

    `details.current` に現在のリソースを載せるのが契約である（API 設計 1-7）。
    フロントが再取得なしに差分を表示できるようにするため。`current` を渡さない
    場合は版数だけを返すので、呼び出し側は可能なら整形済みの現在値を渡す。
    """
    if entity.version == expected_version:
        return

    details: dict[str, Any] = {
        "expected_version": expected_version,
        "current_version": entity.version,
    }
    if current is not None:
        details["current"] = current

    raise VersionConflictError(
        f"{entity_name}は他のユーザーによって更新されています。"
        "最新の内容を確認してから操作してください。",
        details=details,
    )
