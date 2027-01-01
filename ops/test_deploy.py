"""Exercise ops/deploy.sh against a real git origin/clone with fake docker/curl."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("deploy.sh").resolve()

# `compose up` records APP_COMMIT as the now-running commit unless told to fail.
DOCKER = r"""#!/usr/bin/env python3
import os, sys
state = os.environ["FAKE_STATE"]
args = sys.argv[1:]
with open(state + ".docker", "a") as log:
    log.write(" ".join(args) + f" APP_COMMIT={os.environ.get('APP_COMMIT','')}\n")
if "build" in args and os.environ.get("FAKE_BUILD_FAIL"):
    sys.exit(1)
if "up" in args:
    if os.environ.get("FAKE_UP_FAIL"):
        sys.exit(1)
    open(state, "w").write(os.environ["APP_COMMIT"])
"""
# /api/health reports whatever commit is "running".
CURL = r"""#!/usr/bin/env python3
import os
commit = os.environ.get("FAKE_HEALTH_COMMIT") or open(os.environ["FAKE_STATE"]).read().strip()
status = os.environ.get("FAKE_HEALTH_STATUS", "ok")
print('{"status":"%s","version":"0.1.0","commit":"%s"}' % (status, commit))
"""
BACKUP_STUB = """#!/usr/bin/env bash
set -euo pipefail
[[ -z "${FAKE_BACKUP_FAIL:-}" ]] || exit 1
mkdir -p "$1"
echo "${BACKUP_SAS_URL_FILE:-none}" > "$1/manifest_20261006_000000_1.sha256"
"""


def git(cwd: Path, *args: str) -> str:
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.test",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.test",
    )
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


class DeployScriptTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        for name, body in (("docker", DOCKER), ("curl", CURL)):
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o755)

        # origin with commit A (deployed) then B (new, adds a migration)
        work = self.root / "work"
        work.mkdir()
        git(work, "init", "-q", "-b", "main")
        (work / "ops" / "backup").mkdir(parents=True)
        shutil.copy(SCRIPT, work / "ops" / "deploy.sh")
        (work / "ops" / "backup" / "pg_dump.sh").write_text(BACKUP_STUB)
        (work / "docker-compose.yml").write_text("services: {}\n")
        (work / "docker-compose.prod.yml").write_text("services: {}\n")
        (work / ".gitignore").write_text(".env\n")
        git(work, "add", ".")
        git(work, "commit", "-q", "-m", "A")
        self.commit_a = git(work, "rev-parse", "HEAD")
        self.origin = self.root / "origin.git"
        git(self.root, "clone", "-q", "--bare", str(work), str(self.origin))
        self.vps = self.root / "vps"
        git(self.root, "clone", "-q", "-b", "main", str(self.origin), str(self.vps))
        (self.vps / ".env").write_text("APP_PORT=8091\n")

        migration = work / "backend" / "migrations" / "versions" / "0099_new.py"
        migration.parent.mkdir(parents=True)
        migration.write_text("# new\n")
        git(work, "add", ".")
        git(work, "commit", "-q", "-m", "B")
        git(work, "push", "-q", str(self.origin), "main")
        self.commit_b = git(work, "rev-parse", "HEAD")

        self.state = self.root / "running"
        self.state.write_text(self.commit_a)
        self.backups = self.root / "backups"
        self.env = dict(
            os.environ,
            PATH=f"{bin_dir}:{os.environ['PATH']}",
            FAKE_STATE=str(self.state),
            BACKUP_DIR=str(self.backups),
            BACKUP_SAS_URL_FILE=str(self.root / "no-such-sas"),
        )

    def deploy(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(self.vps / "ops" / "deploy.sh"), *args],
            env=dict(self.env, **extra),
            capture_output=True,
            text=True,
            timeout=60,
        )

    def docker_calls(self) -> list[str]:
        log = Path(str(self.state) + ".docker")
        return log.read_text().splitlines() if log.exists() else []

    def test_pull_build_and_verify_new_commit(self):
        result = self.deploy()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(git(self.vps, "rev-parse", "HEAD"), self.commit_b)
        self.assertEqual(self.state.read_text(), self.commit_b)
        calls = self.docker_calls()
        build = [
            i
            for i, c in enumerate(calls)
            if c.startswith("compose -f docker-compose.yml -f docker-compose.prod.yml build")
        ]
        up = [
            i
            for i, c in enumerate(calls)
            if c.startswith("compose -f docker-compose.yml -f docker-compose.prod.yml up")
        ]
        self.assertEqual((len(build), len(up)), (1, 1))
        self.assertLess(build[0], up[0], "Build first, so a failed build leaves containers alone")
        self.assertIn("--pull", calls[build[0]], "Base images are refreshed on every deploy")
        self.assertIn(f"APP_COMMIT={self.commit_b}", calls[build[0]])
        self.assertIn("--wait", calls[up[0]])
        self.assertNotIn("--pull", calls[up[0]], "postgres/redis images are not upgraded")
        self.assertIn(f"{self.commit_a[:7]} -> {self.commit_b[:7]}", result.stdout)
        self.assertIn("0099_new.py", result.stdout, "Migration in the release is announced")

    def test_server_specific_compose_file_is_kept(self):
        """本番だけの追加ファイルを外すと、Redis のパスワード設定が消えて接続できなくなる。"""
        extra = self.root / "hardening.yml"
        extra.write_text("services: {}\n")
        (self.vps / ".env").write_text(
            f"COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml:{extra}\n"
        )
        files = f"-f docker-compose.yml -f docker-compose.prod.yml -f {extra}"
        result = self.deploy()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.docker_calls()
        self.assertTrue(any(c.startswith(f"compose {files} build") for c in calls), calls)
        self.assertTrue(any(c.startswith(f"compose {files} up") for c in calls), calls)

        failed = self.deploy("--skip-pull", FAKE_UP_FAIL="1")
        self.assertIn(f"docker compose {files} up", failed.stderr)

    def test_unsafe_compose_file_aborts_before_backup(self):
        for value in ("docker-compose.yml", "docker-compose.prod.yml:/no/such.yml"):
            with self.subTest(value):
                (self.vps / ".env").write_text(f"COMPOSE_FILE={value}\n")
                self.assertNotEqual(self.deploy().returncode, 0)
                self.assertFalse(self.backups.exists())
                self.assertEqual(self.docker_calls(), [])

    def test_skip_pull_takes_previous_from_the_running_commit(self):
        git(self.vps, "pull", "-q", "--ff-only")  # operator already pulled
        result = self.deploy("--skip-pull")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"{self.commit_a[:7]} -> {self.commit_b[:7]}", result.stdout)
        self.assertIn("0099_new.py", result.stdout)

    def test_dirty_tree_aborts_before_backup(self):
        (self.vps / "stray.txt").write_text("x")
        result = self.deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.backups.exists(), "No backup, no pull, no build")
        self.assertEqual(self.docker_calls(), [])
        self.assertEqual(git(self.vps, "rev-parse", "HEAD"), self.commit_a)

    def test_backup_failure_changes_nothing(self):
        result = self.deploy(FAKE_BACKUP_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.docker_calls(), [])
        self.assertEqual(git(self.vps, "rev-parse", "HEAD"), self.commit_a)

    def test_wrong_commit_in_health_fails_with_rollback_material(self):
        result = self.deploy(FAKE_HEALTH_COMMIT="0" * 40)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(self.commit_a, result.stderr)
        self.assertIn("manifest_20261006_000000_1.sha256", result.stderr)
        self.assertIn("Migration", result.stderr, "Warns that code rollback won't undo the DB")

    def test_failed_build_leaves_running_containers_untouched(self):
        result = self.deploy(FAKE_BUILD_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([c for c in self.docker_calls() if " up " in f" {c} "], [])
        self.assertEqual(self.state.read_text(), self.commit_a)
        self.assertIn(f"git checkout --detach {self.commit_a}", result.stderr)

    def test_unhealthy_containers_fail_with_rollback_material(self):
        result = self.deploy(FAKE_UP_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"git checkout --detach {self.commit_a}", result.stderr)

    def test_degraded_health_fails(self):
        result = self.deploy(FAKE_HEALTH_STATUS="degraded")
        self.assertNotEqual(result.returncode, 0)

    def test_sas_file_is_passed_to_backup_when_readable(self):
        sas = self.root / "sas"
        sas.write_text("https://example.invalid/c?sig=x")
        result = self.deploy(BACKUP_SAS_URL_FILE=str(sas))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        manifest = self.backups / "manifest_20261006_000000_1.sha256"
        self.assertEqual(manifest.read_text().strip(), str(sas))


if __name__ == "__main__":
    unittest.main()
