"""Celery アプリケーション。

タスク定義はここに書かない。Celery タスクは薄い入口とし、処理は Service 層へ
委譲する（要件51-7）。M0 では疎通確認用の `ping` のみを持つ。

キューを最初から分けておく理由: Import（数十秒〜分）と RT ポーリング（数秒間隔）
が同じキューに並ぶと、Import 中に RT の取得が滞る。M9 で RT を有効化する時点で
分けるのでは遅いため、先に分離しておく。
"""

from __future__ import annotations

from celery import Celery
from kombu import Queue

from app.config import get_settings
from app.logging import configure_logging, get_logger

logger = get_logger(__name__)

settings = get_settings()
configure_logging(level=settings.log_level, fmt=settings.log_format)

celery_app = Celery(
    "gtfs_server",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.jobs.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone=settings.tz,
    enable_utc=True,
    # 結果は jobs テーブルで管理するため、Redis 側は短命でよい（設計書 B-5）
    result_expires=3600,
    # 長時間タスクが多いため、prefetch を絞って偏りを防ぐ
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_default_queue="default",
    task_queues=(
        Queue("default"),
        Queue("gtfs"),  # Import / Export / Validation / Diff
        Queue("realtime"),  # RT ポーリング / 照合 / 削除
    ),
    task_routes={
        "app.jobs.tasks.gtfs.*": {"queue": "gtfs"},
        "app.jobs.tasks.realtime.*": {"queue": "realtime"},
    },
)
