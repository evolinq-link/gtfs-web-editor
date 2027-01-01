"""Run the editor regression suites against the existing local E2E stack."""

from __future__ import annotations

import argparse
import ipaddress
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def local_url(raw: str) -> str:
    url = urlsplit(raw)
    try:
        loopback = (
            url.hostname == "localhost"
            or ipaddress.ip_address(url.hostname or "").is_loopback
        )
    except ValueError:
        loopback = False
    if (
        not loopback
        or url.scheme not in {"http", "https"}
        or url.username
        or url.password
    ):
        raise SystemExit("Use a loopback URL for the local editor harness.")
    return raw


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["doctor", "unit", "browser"])
    parser.add_argument("--base-url", default="http://127.0.0.1:5173")
    args = parser.parse_args()
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm or not (ROOT / "frontend" / "node_modules").is_dir():
        parser.error("Node/npm and frontend dependencies are required.")
    if args.suite == "doctor":
        docker = shutil.which("docker")
        if not docker:
            parser.error("Docker is required for the local E2E stack.")
        return subprocess.run(
            [docker, "info", "--format", "{{.ServerVersion}}"], check=False
        ).returncode
    env = os.environ.copy()
    if args.suite == "unit":
        command = [npm, "test", "--", "--configLoader", "runner"]
    else:
        if not env.get("E2E_ROLE_PASSWORD"):
            parser.error("E2E_ROLE_PASSWORD is required for the seeded editor account.")
        env["E2E_BASE_URL"] = local_url(args.base_url)
        command = [npm, "run", "e2e", "--", "editor-harness.spec.ts"]
    return subprocess.run(
        command, cwd=ROOT / "frontend", env=env, check=False
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
