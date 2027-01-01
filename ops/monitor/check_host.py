#!/usr/bin/env python3
"""サーバー内の定期監視。異常が起きたとき・続いているとき・直ったときにメールで知らせる。

    python3 ops/monitor/check_host.py              # cron から 5 分おきに実行する
    python3 ops/monitor/check_host.py --dry-run    # 結果を表示するだけ（送信も記録もしない）
    python3 ops/monitor/check_host.py --test-mail  # 確認用のメールを 1 通送る

外形監視（`/api/health` の `"status":"ok"`）では分からないものだけを見る。

  disk     ディスクの使用率
  workers  API ワーカープロセスの異常終了
  cert     公開 URL の TLS 証明書の期限
  sas      バックアップ転送用 SAS の期限

サーバーごと止まるとこのスクリプトも動かないので、外形監視の代わりにはならない。
ホストの python3 で動かすため、標準ライブラリだけを使う。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import smtplib
import socket
import ssl
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[2]

DISK_MAX_PERCENT = 85
WORKER_WINDOW_MINUTES = 60
CERT_MIN_DAYS = 14  # certbot は残り 30 日で更新する。14 日なら更新の失敗が続いている
SAS_MIN_DAYS = 30
REMIND_SECONDS = 24 * 3600
# 一時的な通信失敗や高負荷で騒がないよう、確認できない状態は続いたときだけ知らせる
UNKNOWN_RUNS = 3

WORKER_DIED = re.compile(r"Child process \[\d+\] died")

TITLES = {
    "disk": "ディスクの空き不足",
    "workers": "API ワーカーの異常終了",
    "cert": "TLS 証明書の期限",
    "sas": "バックアップ転送用 SAS の期限",
}

# 問題があれば説明、無ければ None を返す。確認できなければ例外を投げる。
Check = Callable[[], "str | None"]


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


# --- 確認項目 ----------------------------------------------------------------
def check_disk(path: str = "/") -> str | None:
    usage = shutil.disk_usage(path)
    # df と同じく、root 用の予約分を除いた「使える容量」に対する割合で見る
    percent = usage.used * 100 / (usage.used + usage.free)
    if percent < DISK_MAX_PERCENT:
        return None
    return f"使用率 {percent:.0f}%（上限 {DISK_MAX_PERCENT}%）、空き {usage.free / 1024**3:.1f} GB"


def check_workers() -> str | None:
    result = subprocess.run(
        ["docker", "compose", "logs", "--no-log-prefix", "--no-color"]
        + ["--since", f"{WORKER_WINDOW_MINUTES}m", "backend"],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(f"docker compose logs の終了コード {result.returncode}")
    died = len(WORKER_DIED.findall(result.stdout))
    if died == 0:
        return None
    return f"直近 {WORKER_WINDOW_MINUTES} 分に {died} 回"


def check_cert(host: str, port: int = 443) -> str | None:
    context = ssl.create_default_context()
    try:
        with (
            socket.create_connection((host, port), timeout=10) as raw,
            context.wrap_socket(raw, server_hostname=host) as tls,
        ):
            expires = ssl.cert_time_to_seconds(str(tls.getpeercert()["notAfter"]))
    except ssl.SSLCertVerificationError as exc:
        return f"{host}: 検証に失敗（{exc.verify_message}）"
    days = (expires - time.time()) / 86400
    return None if days >= CERT_MIN_DAYS else f"{host}: 残り {days:.0f} 日"


def check_sas(path: Path) -> str | None:
    # 例外に SAS（秘密情報）が入らないよう、値は文言に含めない
    expiry = parse_qs(urlsplit(path.read_text(encoding="utf-8").strip()).query).get("se")
    if not expiry:
        raise ValueError("SAS に期限（se）が無い")
    expires = datetime.fromisoformat(expiry[0])
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    days = (expires.timestamp() - time.time()) / 86400
    return None if days >= SAS_MIN_DAYS else f"残り {days:.0f} 日（{expires:%Y-%m-%d} まで）"


def build_checks(env: Mapping[str, str]) -> dict[str, Check]:
    checks: dict[str, Check] = {"disk": check_disk, "workers": check_workers}
    public = urlsplit(env.get("PUBLIC_BASE_URL", ""))
    if public.scheme == "https" and public.hostname:
        host, port = public.hostname, public.port or 443
        checks["cert"] = lambda: check_cert(host, port)
    sas = Path(os.environ.get("BACKUP_SAS_URL_FILE", "/root/.gtfs-backup-sas"))
    if sas.exists():
        checks["sas"] = lambda: check_sas(sas)
    return checks


# --- 判定と通知 --------------------------------------------------------------
def evaluate(
    checks: Mapping[str, Check], state: Mapping[str, dict], now: float
) -> tuple[dict[str, dict], list[str]]:
    """新しい状態と、知らせる文を返す。知らせることが無ければ空のリスト。"""
    updated: dict[str, dict] = {}
    lines: list[str] = []
    for key, check in checks.items():
        before = state.get(key, {})
        entry = dict(before)
        try:
            problem = check()
            entry["unknown"] = 0
        except Exception as exc:  # 1 項目の失敗で他の確認を止めない
            print(f"{key}: 確認できない（{type(exc).__name__}）", file=sys.stderr)
            entry["unknown"] = before.get("unknown", 0) + 1
            if entry["unknown"] < UNKNOWN_RUNS:
                updated[key] = entry
                continue
            problem = f"{entry['unknown']} 回続けて確認できない（{type(exc).__name__}）"

        title = TITLES.get(key, key)
        if problem:
            if "sent" not in before:
                lines.append(f"[発生] {title}: {problem}")
                entry["sent"] = now
            elif now - before["sent"] >= REMIND_SECONDS:
                lines.append(f"[継続] {title}: {problem}")
                entry["sent"] = now
        elif "sent" in before:
            lines.append(f"[復旧] {title}")
            del entry["sent"]
        updated[key] = entry
    return updated, lines


def send_mail(env: Mapping[str, str], subject: str, body: str) -> None:
    required = ("SES_SMTP_HOST", "SES_SMTP_USERNAME", "SES_SMTP_PASSWORD", "SES_FROM_ADDRESS")
    missing = [key for key in (*required, "MONITOR_ALERT_TO") if not env.get(key)]
    if missing:
        raise SystemExit(f".env に設定がありません: {', '.join(missing)}")
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = env["SES_FROM_ADDRESS"]
    message["To"] = env["MONITOR_ALERT_TO"]
    message.set_content(body)
    port = int(env.get("SES_SMTP_PORT") or 587)
    with smtplib.SMTP(env["SES_SMTP_HOST"], port, timeout=30) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(env["SES_SMTP_USERNAME"], env["SES_SMTP_PASSWORD"])
        smtp.send_message(message)


def load_state(path: Path) -> dict[str, dict]:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def save_state(path: Path, state: Mapping[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state), encoding="utf-8")
    temporary.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="サーバー内の定期監視")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="表示だけ（送信も記録もしない）")
    mode.add_argument("--test-mail", action="store_true", help="確認用のメールを 1 通送る")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--state", type=Path, default=Path("/var/lib/gtfs-monitor/state.json"))
    args = parser.parse_args(argv)

    env = read_env(args.env_file)
    site = urlsplit(env.get("PUBLIC_BASE_URL", "")).hostname or socket.gethostname()
    if args.test_mail:
        send_mail(env, f"[GTFS監視] {site} 送信テスト", "監視メールの送信テストです。\n")
        print("送信しました。")
        return 0

    checks = build_checks(env)
    if args.dry_run:
        for key, check in checks.items():
            try:
                print(f"{key}: {check() or 'ok'}")
            except Exception as exc:
                print(f"{key}: 確認できない（{type(exc).__name__}）")
        return 0

    state, lines = evaluate(checks, load_state(args.state), time.time())
    if lines:
        body = "\n".join(lines) + "\n\n対処: README の「サーバー内の監視」\n"
        # 送れなければ状態を進めない。次の実行でもう一度知らせる。
        try:
            send_mail(env, f"[GTFS監視] {site} {lines[0]}", body)
        except (smtplib.SMTPException, OSError) as exc:
            print(f"メールを送信できません（{type(exc).__name__}）", file=sys.stderr)
            return 1
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} " + " / ".join(lines))
    save_state(args.state, state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
