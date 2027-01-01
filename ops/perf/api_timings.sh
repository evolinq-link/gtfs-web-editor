#!/bin/bash
# 性能検証: 画面と同じ API をバックエンドへ直接呼び、各 5 回の所要時間の中央値を出す。
# 1 回目は温めとして捨てる。
#
#   PERF_USER=... PERF_PASSWORD=... bash ops/perf/api_timings.sh <dataset_id>
#
# データは ops/perf/build_feed.py で作ったフィードを想定している（停留所名・便 ID の形）。
set -u
DS="${1:?dataset id}"
BASE="${PERF_BASE_URL:-http://127.0.0.1:8000}"
JAR=$(mktemp)
curl -s -c "$JAR" -X POST "$BASE/api/auth/login" -H 'Content-Type: application/json' \
  -d "{\"username\":\"${PERF_USER:?}\",\"password\":\"${PERF_PASSWORD:?}\"}" >/dev/null

first() {
  curl -s -b "$JAR" "$BASE$1" |
    python3 -c 'import json,sys; d=json.load(sys.stdin); print((d.get("items") or [d])[0].get("pk", d.get("id")))'
}
STOP_PK=$(first "/api/datasets/$DS/stops?page_size=1&q=%E5%81%9C%E7%95%99%E6%89%8013000")
TRIP_PK=$(first "/api/datasets/$DS/trips?page_size=1&trip_id=eq:T150_50")
ROUTE_PK=$(first "/api/datasets/$DS/routes?page_size=1&route_id=eq:R150")
SERVICE_PK=$(first "/api/datasets/$DS/services?page_size=1")
RUN_ID=$(first "/api/datasets/$DS/validation/latest")

call() {
  local label="$1" path="$2" code t
  curl -s -o /dev/null -b "$JAR" "$BASE$path"
  local times=()
  for _ in 1 2 3 4 5; do
    read -r code t < <(curl -s -o /dev/null -w '%{http_code} %{time_total}\n' -b "$JAR" "$BASE$path")
    times+=("$t")
  done
  local median
  median=$(printf '%s\n' "${times[@]}" | sort -n | sed -n 3p)
  printf '%s\t%s\t%s\t%s\n' "$label" "$code" "$median" "$path"
}

call "stops 一覧（1 ページ目）"   "/api/datasets/$DS/stops?page=1&page_size=50"
call "stops 一覧（5 ページ目）"   "/api/datasets/$DS/stops?page=5&page_size=50"
call "stops 使用便数で並び替え"   "/api/datasets/$DS/stops?page=1&page_size=50&sort=-trip_count"
call "stops キーワード検索"       "/api/datasets/$DS/stops?page=1&page_size=50&q=%E5%81%9C%E7%95%99%E6%89%8012345"
call "stop_times 先頭（keyset）"  "/api/datasets/$DS/stop-times?page_size=50"
call "stop_times 便で絞る"        "/api/datasets/$DS/stop-times?page_size=100&trip_id=eq:T150_50"
call "trips 路線で絞る"           "/api/datasets/$DS/trips?page=1&page_size=50&route_id=eq:R150"
call "地図 停留所（狭い bbox）"   "/api/datasets/$DS/geo/stops?bbox=137.10,36.55,137.15,36.60"
call "地図 停留所（広い bbox）"   "/api/datasets/$DS/geo/stops?bbox=136.9,36.4,137.6,36.9"
call "地図 便 1 本"               "/api/datasets/$DS/trips/$TRIP_PK/map"
call "地図 路線 1 本"             "/api/datasets/$DS/routes/$ROUTE_PK/map"
call "Dataset 概要（summary）"    "/api/datasets/$DS/summary"
call "運行日カレンダー（1 か月）" "/api/datasets/$DS/calendar-overview?from=20260601&to=20260630"
call "運行日の展開（1 年）"       "/api/datasets/$DS/services/$SERVICE_PK/effective-dates?from=20260401&to=20270331"
call "バス停時刻表"               "/api/datasets/$DS/stops/$STOP_PK/timetable"
call "品質チェック 最新"          "/api/datasets/$DS/validation/latest"
call "品質チェック 指摘一覧"      "/api/datasets/$DS/validation/runs/$RUN_ID/issues?page=1&page_size=50"
rm -f "$JAR"
