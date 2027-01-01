"""第三者ライセンス生成スクリプトの許可リスト検査のテスト。"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from email.message import Message
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "generate_third_party_notices.py"
SPEC = importlib.util.spec_from_file_location("generate_third_party_notices", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
licenses = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = licenses
SPEC.loader.exec_module(licenses)


class AllowlistTest(unittest.TestCase):
    def test_allows_base_licenses(self) -> None:
        for expression in (
            "MIT",
            "MIT-0",
            "ISC",
            "BSD-2-Clause",
            "BSD-3-Clause",
            "Apache-2.0",
            "BlueOak-1.0.0",
            "PSF-2.0",
            "Python-2.0",
            "MIT AND PSF-2.0",
            "Apache-2.0 OR BSD-3-Clause",
        ):
            with self.subTest(expression=expression):
                licenses.check_license("example", expression)

    def test_rejects_unknown_or_disallowed_license(self) -> None:
        for expression in ("", "UNKNOWN", "GPL-3.0-only", "LGPL-3.0-only", "MPL-2.0"):
            with self.subTest(expression=expression):
                with self.assertRaises(licenses.LicenseViolation):
                    licenses.check_license("example", expression)

    def test_allows_package_specific_exceptions(self) -> None:
        licenses.check_license("psycopg", "LGPL-3.0-only")
        licenses.check_license("psycopg-binary", "LGPL-3.0-only")
        licenses.check_license("certifi", "MPL-2.0")
        licenses.check_license("lightningcss", "MPL-2.0")
        licenses.check_license("lightningcss-linux-x64-gnu", "MPL-2.0")
        licenses.check_license("caniuse-lite", "CC-BY-4.0")
        licenses.check_license("pillow", "MIT-CMU")
        licenses.check_license("email-validator", "Unlicense")
        licenses.check_license("numpy", "BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0")

    def test_exception_does_not_leak_to_other_packages(self) -> None:
        with self.assertRaises(licenses.LicenseViolation):
            licenses.check_license("some-mpl-package", "MPL-2.0")
        with self.assertRaises(licenses.LicenseViolation):
            licenses.check_license("psycopg-extra", "LGPL-3.0-only")


class NormalizeTest(unittest.TestCase):
    def _metadata(self, **fields: str) -> Message:
        message = Message()
        for key, value in fields.items():
            message[key.replace("_", "-")] = value
        return message

    def test_normalizes_expression(self) -> None:
        metadata = self._metadata(**{"License-Expression": "MIT AND PSF-2.0"})
        self.assertEqual(licenses._normalize_python_license(metadata), "MIT AND PSF-2.0")

    def test_normalizes_short_names(self) -> None:
        self.assertEqual(
            licenses._normalize_python_license(self._metadata(License="MIT License")), "MIT"
        )
        self.assertEqual(
            licenses._normalize_python_license(self._metadata(License="New BSD")),
            "BSD-3-Clause",
        )
        self.assertEqual(
            licenses._normalize_python_license(self._metadata(License="Unlicense")),
            "Unlicense",
        )

    def test_uses_classifiers_when_license_is_missing_or_generic(self) -> None:
        message = Message()
        message["Classifier"] = "License :: OSI Approved :: BSD License"
        self.assertEqual(licenses._normalize_python_license(message), "BSD")

        dual = Message()
        dual["License"] = "Dual License"
        dual["Classifier"] = "License :: OSI Approved :: BSD License"
        dual["Classifier"] = "License :: OSI Approved :: Apache Software License"
        self.assertEqual(
            licenses._normalize_python_license(dual), "Apache-2.0 OR BSD"
        )

    def test_uses_first_line_for_long_mit_text(self) -> None:
        long_text = "MIT License\n\nCopyright (c) 2024 Example"
        self.assertEqual(
            licenses._normalize_python_license(self._metadata(License=long_text)), "MIT"
        )


class AmbiguousBsdTest(unittest.TestCase):
    TWO_CLAUSE = "Redistributions in source code ...\nRedistributions in binary\nform must ..."
    THIRD_CLAUSE = "\nNeither the name ... to endorse or\npromote products derived ..."

    def test_resolves_from_license_text(self) -> None:
        self.assertEqual(
            licenses._resolve_ambiguous_bsd("BSD", self.TWO_CLAUSE), "BSD-2-Clause"
        )
        self.assertEqual(
            licenses._resolve_ambiguous_bsd(
                "Apache-2.0 OR BSD", self.TWO_CLAUSE + self.THIRD_CLAUSE
            ),
            "Apache-2.0 OR BSD-3-Clause",
        )

    def test_unresolved_bsd_is_rejected(self) -> None:
        advertising = "All advertising materials mentioning features ..."
        for text in ("", "See the website.", self.TWO_CLAUSE + advertising):
            with self.subTest(text=text):
                expression = licenses._resolve_ambiguous_bsd("BSD", text)
                with self.assertRaises(licenses.LicenseViolation):
                    licenses.check_license("example", expression)

    def test_leaves_explicit_expression_unchanged(self) -> None:
        self.assertEqual(
            licenses._resolve_ambiguous_bsd("BSD-3-Clause", self.TWO_CLAUSE), "BSD-3-Clause"
        )


class CopyrightTest(unittest.TestCase):
    def test_extracts_copyright_lines_and_skips_boilerplate(self) -> None:
        text = (
            "MIT License\n"
            "Copyright (c) 2024 Example Author\n"
            "The above copyright notice and this permission notice shall be included.\n"
            "Copyright (c) 2025 Another Author\n"
        )
        result = licenses._copyright_from_text(text)
        self.assertIn("Copyright (c) 2024 Example Author", result)
        self.assertIn("Copyright (c) 2025 Another Author", result)
        self.assertNotIn("permission notice", result)


if __name__ == "__main__":
    unittest.main()
