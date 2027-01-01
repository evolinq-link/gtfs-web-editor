"""rt-scheduler の healthcheck。

このプロセスはポートを開かないため、heartbeat ファイルの鮮度で判定する。
`docker compose` の healthcheck から `python -m app.scheduler.healthcheck` として
呼ばれ、終了コードで結果を返す。
"""

from __future__ import annotations

import sys
import time

from app.scheduler.main import HEARTBEAT_INTERVAL_SECONDS, HEARTBEAT_PATH

# tick が数回抜けても許容する。DB 一時断で unhealthy にはしない。
STALE_THRESHOLD_SECONDS = HEARTBEAT_INTERVAL_SECONDS * 6


def main() -> int:
    if not HEARTBEAT_PATH.exists():
        print(f"heartbeat file not found: {HEARTBEAT_PATH}", file=sys.stderr)
        return 1

    age = time.time() - HEARTBEAT_PATH.stat().st_mtime
    if age > STALE_THRESHOLD_SECONDS:
        print(
            f"heartbeat is stale: {age:.0f}s > {STALE_THRESHOLD_SECONDS}s",
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
