"""Exercise the actual backup shell with deterministic Docker/curl substitutes."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("pg_dump.sh").resolve()
DOCKER = r'''#!/usr/bin/env python3
import os, sys
from pathlib import Path
args = sys.argv[1:]
failure = os.environ.get("BACKUP_TEST_FAILURE", "")
if "app.ops.maintenance" in args:
    if failure == "gate": sys.exit(1)
    print("READY", flush=True)
    for line in sys.stdin:
        if failure == "lost_gate": sys.exit(1)
        print("LOCKED", flush=True)
elif any("pg_dump" in a for a in args):
    if failure == "dump": sys.exit(1)
    sys.stdout.buffer.write(b"test dump")
elif "tar" in args:
    if failure == "tar": sys.exit(1)
    Path(os.environ["BACKUP_TEST_TAR_ARGS"]).write_text(chr(10).join(args))
    directory = next(a[:-8] for a in args if a.endswith(":/backup"))
    name = next(a.split("/backup/")[1] for a in args if a.startswith("/backup/filestore"))
    Path(directory, name).write_bytes(b"test archive")
elif any(".backup-last-success" in a for a in args):
    Path(os.environ["BACKUP_TEST_MARKER"]).write_text("marker")
else:
    raise RuntimeError(args)
'''
# Records each upload as "<url>\t<file>"; the URL arrives on stdin via --config -.
CURL = r'''#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
assert "--config" in args and args[args.index("--config") + 1] == "-", args
assert not any("sig=" in a for a in args), "SAS must not appear in argv"
url = sys.stdin.read().split('"')[1]
upload = args[args.index("--upload-file") + 1]
with open(os.environ["CURL_LOG"], "a") as log:
    log.write(f"{url}\t{upload}\n")
if os.environ.get("BACKUP_TEST_UPLOAD_FAILURE") and "filestore_" in url:
    sys.exit(22)
'''
# GPG の代替。ここでは暗号化そのものではなく、シェル側の順序・検証・
# 平文削除・manifest の対象をテストする。実暗号化は別途 gpg で確認する。
GPG = r'''#!/usr/bin/env python3
import shutil, sys
from pathlib import Path
args = sys.argv[1:]
if "--list-keys" in args:
    sys.exit(0)
if "--encrypt" in args:
    src = args[args.index("--encrypt") + 1]
    dst = args[args.index("--output") + 1]
    shutil.copyfile(src, dst)
    sys.exit(0)
if "--decrypt" in args:
    data = Path(args[-1]).read_bytes()
    sys.stdout.buffer.write(data)
    sys.exit(0)
sys.exit(2)
'''
SAS_URL = "https://acct.blob.core.windows.net/gtfs-backups?sv=2022-11-02&sp=cwl&sig=SECRETSIG"


class BackupScriptTest(unittest.TestCase):
    def run_backup(
        self, failure: str, *, sas: bool = False, upload_failure: bool = False
    ) -> tuple[subprocess.CompletedProcess[bytes], Path, list[list[str]]]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name, body in (("docker", DOCKER), ("curl", CURL), ("gpg", GPG)):
            executable = root / name
            executable.write_text(body)
            executable.chmod(0o755)
        gnupg_home = root / "gnupg"
        gnupg_home.mkdir(mode=0o700)
        recipient_file = root / "recipient"
        recipient_file.write_text("TEST-FINGERPRINT\n")
        output = root / "output with spaces"
        curl_log = root / "curl.log"
        self.marker = root / "marker"
        self.tar_args = root / "tar_args"
        env = dict(
            os.environ,
            PATH=f"{root}:{os.environ['PATH']}",
            GNUPGHOME=str(gnupg_home),
            BACKUP_GPG_RECIPIENT_FILE=str(recipient_file),
            BACKUP_TEST_FAILURE=failure,
            CURL_LOG=str(curl_log),
            BACKUP_TEST_MARKER=str(self.marker),
            BACKUP_TEST_TAR_ARGS=str(self.tar_args),
        )
        if sas:
            sas_file = root / "sas"
            sas_file.write_text(SAS_URL + "\n")
            env["BACKUP_SAS_URL_FILE"] = str(sas_file)
        if upload_failure:
            env["BACKUP_TEST_UPLOAD_FAILURE"] = "1"
        result = subprocess.run(
            ["bash", str(SCRIPT), str(output)], env=env, capture_output=True, timeout=10
        )
        uploads = (
            [line.split("\t") for line in curl_log.read_text().splitlines()]
            if curl_log.exists()
            else []
        )
        return result, output, uploads

    def test_success(self):
        result, output, uploads = self.run_backup("")
        manifests = list(output.glob("manifest_*.sha256"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(manifests), 1)
        self.assertEqual(len(manifests[0].read_text().splitlines()), 2)
        # 平文は残さず、暗号化済みファイルだけを成果物にする。
        self.assertEqual(list(output.glob("db_*.dump")), [])
        self.assertEqual(list(output.glob("filestore_*.tar.gz")), [])
        self.assertEqual(len(list(output.glob("db_*.dump.gpg"))), 1)
        self.assertEqual(len(list(output.glob("filestore_*.tar.gz.gpg"))), 1)
        self.assertEqual(uploads, [], "No upload without BACKUP_SAS_URL_FILE")
        self.assertTrue(self.marker.exists(), "A complete backup records its success")
        self.assertIn("--exclude=.backup-last-success", self.tar_args.read_text().splitlines())
        self.assertIn(b"bash ops/backup/restore.sh", result.stdout)
        self.assertNotIn(b"DROP DATABASE", result.stdout)
        command = next(
            line.strip()
            for line in result.stdout.decode().splitlines()
            if line.strip().startswith("bash ops/backup/restore.sh")
        )
        self.assertEqual(
            shlex.split(command),
            ["bash", "ops/backup/restore.sh", str(output), manifests[0].name[9:-7]],
        )

    def test_failures_never_publish_manifest(self):
        for failure in ("gate", "dump", "tar", "lost_gate"):
            with self.subTest(failure=failure):
                result, output, uploads = self.run_backup(failure, sas=True)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(list(output.glob("manifest_*.sha256")), [])
                self.assertEqual(uploads, [], "Incomplete backups are never uploaded")
                self.assertFalse(self.marker.exists(), "Failures never look like success")

    def test_complete_backup_is_uploaded_without_leaking_sas(self):
        result, output, uploads = self.run_backup("", sas=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        stamp = next(output.glob("manifest_*.sha256")).name[9:-7]
        expected = [
            f"db_{stamp}.dump.gpg",
            f"filestore_{stamp}.tar.gz.gpg",
            f"manifest_{stamp}.sha256",
        ]
        self.assertEqual(
            [url for url, _ in uploads],
            [
                f"https://acct.blob.core.windows.net/gtfs-backups/{name}"
                "?sv=2022-11-02&sp=cwl&sig=SECRETSIG"
                for name in expected
            ],
        )
        self.assertEqual([Path(path).name for _, path in uploads], expected)
        self.assertNotIn(b"SECRETSIG", result.stdout + result.stderr)
        self.assertTrue(self.marker.exists())

    def test_upload_failure_fails_run_but_keeps_local_generation(self):
        result, output, uploads = self.run_backup("", sas=True, upload_failure=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(list(output.glob("manifest_*.sha256"))), 1)
        self.assertEqual(len(uploads), 3, "Other files are still attempted")
        self.assertNotIn(b"SECRETSIG", result.stdout + result.stderr)
        self.assertFalse(self.marker.exists(), "An offsite failure must stay visible to /api/health")


if __name__ == "__main__":
    unittest.main()
