"""Exercise ops/monitor/check_host.py without docker, network or mail."""

import contextlib
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
from pathlib import Path
import smtplib
import ssl
import subprocess
import tempfile
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location(
    "check_host", Path(__file__).with_name("check_host.py")
)
monitor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(monitor)

ENV = """# comment
PUBLIC_BASE_URL="https://gtfs.example.test/"
SES_SMTP_HOST=smtp.example.test
SES_SMTP_PORT=587
SES_SMTP_USERNAME=user
SES_SMTP_PASSWORD=pa=ss#word
SES_FROM_ADDRESS=from@example.test
MONITOR_ALERT_TO=a@example.test,b@example.test
"""


def boom():
    raise OSError("secret detail")


class EvaluateTest(unittest.TestCase):
    def setUp(self):
        stderr = contextlib.redirect_stderr(io.StringIO())
        self.stderr = stderr.__enter__()
        self.addCleanup(stderr.__exit__, None, None, None)

    def step(self, check, state, now):
        return monitor.evaluate({"disk": check}, state, now)

    def test_notifies_once_then_reminds_then_recovers(self):
        state, lines = self.step(lambda: "90%", {}, 0)
        self.assertEqual(len(lines), 1)
        self.assertIn("発生", lines[0])
        self.assertIn("90%", lines[0])
        state, lines = self.step(lambda: "91%", state, 300)
        self.assertEqual(lines, [])
        state, lines = self.step(lambda: "92%", state, monitor.REMIND_SECONDS)
        self.assertIn("継続", lines[0])
        state, lines = self.step(lambda: "93%", state, monitor.REMIND_SECONDS + 300)
        self.assertEqual(lines, [])
        state, lines = self.step(lambda: None, state, monitor.REMIND_SECONDS + 600)
        self.assertIn("復旧", lines[0])
        state, lines = self.step(lambda: None, state, monitor.REMIND_SECONDS + 900)
        self.assertEqual(lines, [])

    def test_unknown_is_reported_only_when_it_continues(self):
        state = {}
        for _ in range(monitor.UNKNOWN_RUNS - 1):
            state, lines = self.step(boom, state, 0)
            self.assertEqual(lines, [])
        state, lines = self.step(boom, state, 0)
        self.assertIn("確認できない", lines[0])
        self.assertNotIn("secret", lines[0] + self.stderr.getvalue())

    def test_one_unknown_does_not_look_like_recovery(self):
        state, _ = self.step(lambda: "90%", {}, 0)
        state, lines = self.step(boom, state, 300)
        self.assertEqual(lines, [])
        _, lines = self.step(lambda: "90%", state, 600)
        self.assertEqual(lines, [])

    def test_failing_check_does_not_stop_the_others(self):
        _, lines = monitor.evaluate({"workers": boom, "disk": lambda: "90%"}, {}, 0)
        self.assertEqual(len(lines), 1)


class CheckTest(unittest.TestCase):
    def test_disk(self):
        usage = mock.Mock(used=84, free=16)
        with mock.patch.object(monitor.shutil, "disk_usage", return_value=usage):
            self.assertIsNone(monitor.check_disk())
            usage.used, usage.free = 85, 15
            self.assertIn("85%", monitor.check_disk())

    def run_workers(self, output, code=0):
        done = subprocess.CompletedProcess([], code, stdout=output)
        with mock.patch.object(monitor.subprocess, "run", return_value=done):
            return monitor.check_workers()

    def test_workers(self):
        self.assertIsNone(self.run_workers("INFO:     Started server process [8]\n"))
        died = "INFO:     Child process [8] died\n"
        self.assertIn("2 回", self.run_workers(died * 2))
        with self.assertRaises(RuntimeError):
            self.run_workers("no such service", code=1)

    def run_cert(self, days=None, error=None):
        tls = mock.MagicMock()
        if days is not None:
            when = datetime.now(timezone.utc) + timedelta(days=days)
            tls.__enter__.return_value.getpeercert.return_value = {
                "notAfter": when.strftime("%b %d %H:%M:%S %Y GMT")
            }
        context = mock.Mock()
        context.wrap_socket = mock.Mock(return_value=tls, side_effect=error)
        with (
            mock.patch.object(monitor.socket, "create_connection", mock.MagicMock()),
            mock.patch.object(monitor.ssl, "create_default_context", return_value=context),
        ):
            return monitor.check_cert("gtfs.example.test")

    def test_cert(self):
        self.assertIsNone(self.run_cert(days=15))
        self.assertIn("残り", self.run_cert(days=13))
        expired = ssl.SSLCertVerificationError()
        expired.verify_message = "certificate has expired"
        self.assertIn("expired", self.run_cert(error=expired))
        with self.assertRaises(ConnectionRefusedError):
            self.run_cert(error=ConnectionRefusedError())

    def test_sas(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sas"

            def check(days):
                when = datetime.now(timezone.utc) + timedelta(days=days)
                expiry = when.strftime("%Y-%m-%dT%H%%3A%MZ")
                path.write_text(f"https://x.example.test/c?sp=cwl&se={expiry}&sig=SECRET\n")
                return monitor.check_sas(path)

            self.assertIsNone(check(31))
            problem = check(20)
            self.assertIn("残り", problem)
            self.assertNotIn("SECRET", problem)
            path.write_text("https://x.example.test/c?sig=SECRET")
            with self.assertRaises(ValueError) as caught:
                monitor.check_sas(path)
            self.assertNotIn("SECRET", str(caught.exception))


class MainTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = Path(tmp.name) / ".env"
        self.env.write_text(ENV)
        self.state = Path(tmp.name) / "new" / "state.json"
        self.checks = {"disk": lambda: "90%"}
        for patcher in (
            mock.patch.object(monitor, "build_checks", lambda env: self.checks),
            mock.patch.object(monitor.smtplib, "SMTP"),
        ):
            started = patcher.start()
            self.addCleanup(patcher.stop)
        self.smtp = started
        self.connection = started.return_value.__enter__.return_value

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = monitor.main(["--env-file", str(self.env), "--state", str(self.state), *args])
        return code, out.getvalue() + err.getvalue()

    def test_sends_over_tls_to_every_recipient(self):
        self.assertEqual(self.run_main()[0], 0)
        self.connection.starttls.assert_called_once()
        self.connection.login.assert_called_once_with("user", "pa=ss#word")
        message = self.connection.send_message.call_args.args[0]
        self.assertEqual(message["To"], "a@example.test, b@example.test")
        self.assertIn("gtfs.example.test", message["Subject"])
        self.assertIn("90%", message.get_content())
        self.run_main()
        self.connection.send_message.assert_called_once()

    def test_mail_failure_is_retried_on_the_next_run(self):
        self.connection.send_message.side_effect = smtplib.SMTPException("a@example.test")
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertNotIn("a@example.test", output)
        self.assertFalse(self.state.exists())
        self.connection.send_message.side_effect = None
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.connection.send_message.call_count, 2)
        self.assertIn("sent", json.loads(self.state.read_text())["disk"])

    def test_no_mail_when_healthy(self):
        self.checks = {"disk": lambda: None}
        self.assertEqual(self.run_main()[0], 0)
        self.smtp.assert_not_called()

    def test_missing_recipient_is_an_error(self):
        self.env.write_text(ENV.replace("MONITOR_ALERT_TO=", "UNUSED="))
        with self.assertRaises(SystemExit) as caught:
            self.run_main()
        self.assertIn("MONITOR_ALERT_TO", str(caught.exception))

    def test_dry_run_neither_sends_nor_records(self):
        code, output = self.run_main("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("90%", output)
        self.smtp.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_test_mail(self):
        self.assertEqual(self.run_main("--test-mail")[0], 0)
        self.connection.send_message.assert_called_once()


class BuildChecksTest(unittest.TestCase):
    def test_optional_checks_depend_on_settings(self):
        with mock.patch.dict(monitor.os.environ, {"BACKUP_SAS_URL_FILE": "/nonexistent"}):
            self.assertEqual(set(monitor.build_checks({})), {"disk", "workers"})
            env = {"PUBLIC_BASE_URL": "https://gtfs.example.test"}
            self.assertIn("cert", monitor.build_checks(env))


if __name__ == "__main__":
    unittest.main()
