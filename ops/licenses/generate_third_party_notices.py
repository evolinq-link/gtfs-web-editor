#!/usr/bin/env python3
"""第三者ライセンス通知（THIRD_PARTY_NOTICES.md）を生成・検査する。

- 画面のバンドルに含まれる npm パッケージ（package-lock.json の実行時依存）
- backend 本番イメージに含まれる Python パッケージ（このスクリプトを動かす venv）
- IPAex ゴシック

使い方:
    python ops/licenses/generate_third_party_notices.py
    python ops/licenses/generate_third_party_notices.py --check

`--check` は生成結果とリポジトリの内容を比べ、差分があれば終了コード 1 にする。
ライセンス許可リストに合わないパッケージがあれば、どちらのモードでも失敗する。
backend のパッケージを調べるには、本番と同じ実行時依存だけを入れた Python で
実行すること（例: `pip install --constraint constraints.txt .` した venv）。
"""

from __future__ import annotations

import argparse
import importlib.metadata as metadata
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
OUTPUTS = (
    ROOT / "THIRD_PARTY_NOTICES.md",
    FRONTEND / "public" / "manual" / "third-party-licenses.md",
)

# 許可リスト（仕様書 5 章）。MIT などの表記揺れは normalize した後に比較する。
ALLOWED_BASE_LICENSES = frozenset(
    {
        "0BSD",
        "MIT",
        "MIT-0",
        "ISC",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "Apache-2.0",
        "BlueOak-1.0.0",
        "PSF-2.0",
        "Python-2.0",
    }
)

# パッケージを指定して個別に許可するもの。理由もここに残す。
PACKAGE_LICENSE_EXCEPTIONS: dict[str, tuple[frozenset[str], str]] = {
    "psycopg": (
        frozenset({"LGPL-3.0-only"}),
        "PostgreSQL 接続ドライバ。動的リンクのまま利用し、ライセンス上認められる LGPL。",
    ),
    "psycopg-binary": (
        frozenset({"LGPL-3.0-only"}),
        "psycopg のバイナリ配布物。LGPL-3.0-only。",
    ),
    "certifi": (
        frozenset({"MPL-2.0"}),
        "CA 証明書バンドル。ファイル単位の弱いコピーレフトである MPL-2.0。",
    ),
    "caniuse-lite": (
        frozenset({"CC-BY-4.0"}),
        "ブラウザ対応データ。ビルド時に使うデータで、CC-BY-4.0。",
    ),
    "pillow": (
        frozenset({"MIT-CMU"}),
        "画像処理ライブラリ。MIT-CMU は、OSI 承認済みの HPND とほぼ同じ条件の寛容なライセンス。",
    ),
    "email-validator": (
        frozenset({"Unlicense"}),
        "メールアドレス検証。Unlicense はパブリックドメイン相当の寛容なライセンス。",
    ),
    "numpy": (
        frozenset({"0BSD", "CC0-1.0", "Zlib"}),
        "数値計算。BSD-3-Clause に寛容な 0BSD・CC0-1.0・Zlib の成果物が含まれる。",
    ),
}

# lightningcss はプラットフォーム別のパッケージ名になる。
PACKAGE_PREFIX_EXCEPTIONS: dict[str, tuple[frozenset[str], str]] = {
    "lightningcss": (
        frozenset({"MPL-2.0"}),
        "CSS 変換器。ビルド時依存で、MPL-2.0。",
    ),
}

EXCLUDED_PYTHON_PACKAGES = frozenset({"gtfs-server-backend", "pip", "setuptools", "wheel"})

OWN_PROJECT = "GTFS WEB Editor"
FONT_NAME = "IPAexゴシック (IPAexGothic)"
FONT_VERSION = "004.01"
FONT_LICENSE = "IPA Font License Agreement v1.0"
FONT_COPYRIGHT = "Copyright 2010-2019 Information-technology Promotion Agency, Japan."
FONT_SOURCE = "https://moji.or.jp/ipafont/"
FONT_LICENSE_FILE = "/usr/share/doc/fonts-ipaexfont-gothic/copyright"


@dataclass(frozen=True)
class PackageNotice:
    name: str
    version: str
    license: str
    copyright: str
    source: str
    license_text: str


class LicenseViolation(RuntimeError):
    pass


# 「BSD」だけでは条項数が分からない。許可リストに無い値のまま扱い、
# ライセンス本文から判別できなければ検査を失敗させる。
AMBIGUOUS_BSD = "BSD"


def _resolve_ambiguous_bsd(expression: str, license_text: str) -> str:
    """版の無い「BSD」を、ライセンス本文の条項から特定する。"""
    if AMBIGUOUS_BSD not in _license_tokens(expression):
        return expression
    text = " ".join(license_text.lower().split())
    if "redistributions in binary form" not in text and "redistribution in binary form" not in text:
        return expression
    if "advertising materials mentioning" in text:
        # 4 条項の BSD は許可リストに無い。
        return expression
    resolved = "BSD-3-Clause" if "endorse or promote products" in text else "BSD-2-Clause"
    return re.sub(r"(?<![A-Za-z0-9-])BSD(?![A-Za-z0-9-])", resolved, expression)


def _normalize_python_license(metadata_obj: metadata.PackageMetadata) -> str:
    expression = (metadata_obj.get("License-Expression") or "").strip()
    if expression:
        return _canonicalize_expression(expression)

    raw = (metadata_obj.get("License") or "").strip()
    classifiers = metadata_obj.get_all("Classifier") or []
    classifier_licenses = _licenses_from_classifiers(classifiers)

    if raw and raw != "Dual License" and len(raw) < 120 and "\n" not in raw:
        mapped = _map_short_license(raw)
        if mapped:
            return mapped
        if raw == "Unlicense":
            return "Unlicense"
        if raw.startswith("BSD"):
            return AMBIGUOUS_BSD
        if raw in {"MIT License", "New BSD"}:
            return _map_short_license(raw) or raw

    if raw == "Dual License" and classifier_licenses:
        return " OR ".join(sorted(classifier_licenses))

    if classifier_licenses:
        return " OR ".join(sorted(classifier_licenses))

    if raw:
        first_line = raw.splitlines()[0].strip().strip('"')
        if first_line == "MIT License" or (
            "MIT" in first_line and "Permission is hereby granted" in raw
        ):
            return "MIT"
        if "BSD" in first_line and ("3. Neither" in raw or "3-Clause" in first_line):
            return "BSD-3-Clause"
        if "Permission is hereby granted" in raw:
            return "MIT"

    return raw or "UNKNOWN"


def _map_short_license(raw: str) -> str | None:
    value = raw.strip().strip('"')
    aliases = {
        "MIT License": "MIT",
        "The MIT License": "MIT",
        "The MIT License (MIT)": "MIT",
        "Expat": "MIT",
        "New BSD": "BSD-3-Clause",
        "BSD 3-Clause": "BSD-3-Clause",
        "BSD-3-Clause": "BSD-3-Clause",
        "BSD 2-Clause": "BSD-2-Clause",
        "BSD-2-Clause": "BSD-2-Clause",
        "Apache 2.0": "Apache-2.0",
        "Apache-2.0": "Apache-2.0",
        "Apache License 2.0": "Apache-2.0",
        "ISC": "ISC",
        "MPL-2.0": "MPL-2.0",
        "LGPL-3.0-only": "LGPL-3.0-only",
        "Unlicense": "Unlicense",
        "MIT-CMU": "MIT-CMU",
    }
    if value in aliases:
        return aliases[value]
    if value == "BSD":
        return AMBIGUOUS_BSD
    return None


def _licenses_from_classifiers(classifiers: list[str]) -> set[str]:
    result: set[str] = set()
    mapping = (
        ("License :: OSI Approved :: MIT License", "MIT"),
        ("License :: OSI Approved :: ISC License (ISCL)", "ISC"),
        ("License :: OSI Approved :: BSD License", AMBIGUOUS_BSD),
        ("License :: OSI Approved :: Apache Software License", "Apache-2.0"),
        ("License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)", "MPL-2.0"),
        ("License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)", "LGPL-3.0-only"),
        ("License :: OSI Approved :: GNU Lesser General Public License v3 or later (LGPLv3+)", "LGPL-3.0-or-later"),
        ("License :: OSI Approved :: The Unlicense (Unlicense)", "Unlicense"),
        ("License :: OSI Approved :: Python Software Foundation License", "PSF-2.0"),
        ("License :: OSI Approved :: Python License (CNRI Python License)", "Python-2.0"),
    )
    for classifier in classifiers:
        for needle, license_id in mapping:
            if classifier.strip() == needle:
                result.add(license_id)
        if classifier.strip() == "License :: OSI Approved :: MIT No Attribution License (MIT-0)":
            result.add("MIT-0")
    return result


def _canonicalize_expression(expression: str) -> str:
    # 正規化後の表記が元と変わる場合も、演算子と括弧の構造は保てるよう
    # 単純にトークン置換する。
    result = expression
    for token in re.split(r"\s+(?:AND|OR|WITH)\s+|[()]", expression):
        if not token:
            continue
        mapped = _map_short_license(token)
        if mapped and mapped != token:
            result = re.sub(
                rf"(?<![A-Za-z0-9-]){re.escape(token)}(?![A-Za-z0-9-])",
                mapped,
                result,
            )
    return " ".join(result.split())


def _license_tokens(expression: str) -> set[str]:
    tokens = re.split(r"\s+(?:AND|OR|WITH)\s+|[()]", expression)
    return {token.strip() for token in tokens if token.strip() and token not in {"AND", "OR", "WITH"}}


def _package_exception(name: str) -> tuple[frozenset[str], str] | None:
    key = name.lower()
    if key in PACKAGE_LICENSE_EXCEPTIONS:
        return PACKAGE_LICENSE_EXCEPTIONS[key]
    for prefix, value in PACKAGE_PREFIX_EXCEPTIONS.items():
        if key == prefix or key.startswith(prefix + "-"):
            return value
    return None


def check_license(name: str, expression: str) -> None:
    tokens = _license_tokens(expression)
    if not tokens:
        raise LicenseViolation(f"{name}: ライセンスが不明です（{expression!r}）")

    exception = _package_exception(name)
    allowed = set(ALLOWED_BASE_LICENSES)
    if exception is not None:
        allowed.update(exception[0])

    disallowed = sorted(token for token in tokens if token not in allowed)
    if disallowed:
        raise LicenseViolation(
            f"{name}: 許可されていないライセンスです: {', '.join(disallowed)}（{expression}）"
        )


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _copyright_from_text(text: str) -> str:
    lines: list[str] = []
    patterns = (
        re.compile(r"^\s*(?:[#*/;]+\s*)?copyright\b", re.IGNORECASE),
        re.compile(r"^\s*(?:[#*/;]+\s*)?\(c\)\s*\d{4}", re.IGNORECASE),
        re.compile(r"^\s*(?:[#*/;]+\s*)?©", re.IGNORECASE),
    )
    excluded = (
        "copyright notice",
        "copyright holder",
        "copyright, patent",
        "copyright law",
        "copyright license",
        "copyright and related",
        "copyright of this",
        "copyright owner",
        "free software foundation",
    )
    for raw_line in text.splitlines():
        line = re.sub(r"^\s*[#*/;]+\s*", "", raw_line).strip()
        if not line or len(line) > 240:
            continue
        lower = line.lower()
        if any(part in lower for part in excluded):
            continue
        if any(pattern.match(raw_line) for pattern in patterns):
            # ライセンス本文の「Copyright (c) 2000 Copyright Holder」のような
            # 雛形を除き、年号を含むものだけを拾う。
            if re.search(r"\b(19|20)\d{2}\b|©", line):
                cleaned = " ".join(line.split())
                if cleaned not in lines:
                    lines.append(cleaned)
        if len(lines) >= 3:
            break
    return "<br>".join(lines)


def _format_author(author: Any) -> str:
    if isinstance(author, dict):
        name = author.get("name")
        email = author.get("email")
        if name and email:
            return f"{name} <{email}>"
        return str(name or email or "").strip()
    if isinstance(author, list):
        parts = [_format_author(item) for item in author]
        return ", ".join(part for part in parts if part)
    if isinstance(author, str):
        return author.strip()
    return ""


def _normalize_repository_url(value: str) -> str:
    value = value.strip()
    if value.startswith("github:"):
        return "https://github.com/" + value.removeprefix("github:")
    if value.startswith("gitlab:"):
        return "https://gitlab.com/" + value.removeprefix("gitlab:")
    if value.startswith("bitbucket:"):
        return "https://bitbucket.org/" + value.removeprefix("bitbucket:")
    value = value.removeprefix("git+")
    if value.startswith("git://"):
        value = "https://" + value.removeprefix("git://")
    if value.startswith("git@github.com:"):
        value = "https://github.com/" + value.removeprefix("git@github.com:")
    if value.startswith("ssh://git@github.com/"):
        value = "https://github.com/" + value.removeprefix("ssh://git@github.com/")
    if value.endswith(".git"):
        value = value[:-4]
    return value


def _npm_source(pkg: dict[str, Any], name: str) -> str:
    repo = pkg.get("repository")
    if isinstance(repo, str) and repo.strip():
        url = _normalize_repository_url(repo)
        if url.startswith("http://") or url.startswith("https://"):
            return url
    if isinstance(repo, dict):
        raw_url = repo.get("url")
        if isinstance(raw_url, str) and raw_url.strip():
            url = _normalize_repository_url(raw_url)
            if url.startswith("http://") or url.startswith("https://"):
                return url
    homepage = pkg.get("homepage")
    if isinstance(homepage, str) and homepage.startswith(("http://", "https://")):
        return homepage
    return f"https://www.npmjs.com/package/{name}"


def _package_dir_for_lock_entry(frontend: Path, entry_path: str) -> Path:
    return frontend / entry_path


def _find_npm_license_text(package_dir: Path) -> str:
    try:
        files = sorted(package_dir.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return ""
    candidates = [
        p
        for p in files
        if p.is_file()
        and any(
            marker in p.name.upper()
            for marker in ("LICENSE", "LICENCE", "COPYING", "UNLICENSE")
        )
    ]
    for candidate in candidates:
        text = _read_text(candidate)
        if text:
            return text
    return ""


def _resolve_lock_dependency(
    packages: dict[str, Any], importer_key: str, dependency_name: str
) -> str | None:
    base = importer_key
    while True:
        candidate = f"{base}/node_modules/{dependency_name}" if base else f"node_modules/{dependency_name}"
        if candidate in packages:
            return candidate
        if not base:
            return None
        marker = "/node_modules/"
        if marker in base:
            head, _, tail = base.rpartition(marker)
            # スコープ付きパッケージ名（@scope/name）を親ディレクトリと取り違えない。
            if "/" in tail and tail.startswith("@"):
                if marker not in head:
                    base = ""
                    continue
                base, _, _ = head.rpartition(marker)
            else:
                base = head
        else:
            base = ""


def _collect_npm_packages(frontend: Path) -> list[PackageNotice]:
    lock_path = frontend / "package-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    packages: dict[str, Any] = lock.get("packages", {})
    root = packages.get("", {})
    initial = list((root.get("dependencies") or {}).keys())
    initial.extend((root.get("optionalDependencies") or {}).keys())

    pending: list[tuple[str, str]] = [("", name) for name in initial]
    seen: set[str] = set()
    notices: list[PackageNotice] = []

    while pending:
        importer_key, name = pending.pop()
        key = _resolve_lock_dependency(packages, importer_key, name)
        if key is None or key in seen:
            continue
        seen.add(key)
        entry = packages[key] or {}

        # 型定義だけのパッケージは画面のバンドルに含まれない。
        if name.startswith("@types/"):
            continue

        version = str(entry.get("version", ""))
        raw_license = entry.get("license")
        if isinstance(raw_license, dict):
            raw_license = raw_license.get("type")
        expression = str(raw_license or "UNKNOWN")

        package_dir = _package_dir_for_lock_entry(frontend, key)
        pkg_json_path = package_dir / "package.json"
        try:
            pkg_json = json.loads(pkg_json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pkg_json = {}

        if expression == "UNKNOWN":
            pkg_license = pkg_json.get("license")
            if isinstance(pkg_license, dict):
                pkg_license = pkg_license.get("type")
            if pkg_license:
                expression = str(pkg_license)
        check_license(name, expression)

        license_text = _find_npm_license_text(package_dir)
        if not license_text.strip():
            raise LicenseViolation(f"{name}: ライセンス本文が見つかりません")
        copyright_text = _copyright_from_text(license_text)
        if not copyright_text:
            author = _format_author(pkg_json.get("author"))
            copyright_text = f"著者: {author}" if author else "（パッケージに著作権表示なし）"

        notices.append(
            PackageNotice(
                name=name,
                version=version,
                license=_canonicalize_expression(expression),
                copyright=copyright_text,
                source=_npm_source(pkg_json, name),
                license_text=license_text.strip(),
            )
        )

        for dep_name in (entry.get("dependencies") or {}).keys():
            pending.append((key, dep_name))
        for dep_name in (entry.get("optionalDependencies") or {}).keys():
            pending.append((key, dep_name))

    return sorted(notices, key=lambda item: item.name.lower())


def check_all_npm_lock_licenses(frontend: Path) -> None:
    """配布物だけでなく、ビルドに使う devDependencies も許可リストで確認する。"""
    lock = json.loads((frontend / "package-lock.json").read_text(encoding="utf-8"))
    for key, entry in (lock.get("packages") or {}).items():
        if not key:
            continue
        name = key.rsplit("node_modules/", 1)[-1]
        raw = entry.get("license")
        if isinstance(raw, dict):
            raw = raw.get("type")
        expression = str(raw or "UNKNOWN")
        if expression == "UNKNOWN":
            # 型定義パッケージ等は lockfile に license があることが多い。
            pkg_path = frontend / key / "package.json"
            try:
                pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pkg = {}
            pkg_license = pkg.get("license")
            if isinstance(pkg_license, dict):
                pkg_license = pkg_license.get("type")
            if pkg_license:
                expression = str(pkg_license)
        check_license(name, expression)


def _find_python_license_text(dist: metadata.Distribution) -> str:
    candidates: list[Path] = []
    for file in dist.files or []:
        text = str(file).replace("\\", "/")
        upper = text.upper()
        name = Path(text).name.upper()
        if any(
            marker in name
            for marker in ("LICENSE", "LICENCE", "COPYING", "NOTICE", "UNLICENSE")
        ) or "/LICENSES/" in upper:
            if name.startswith(("AUTHORS", "CONTRIBUTORS", "README")):
                continue
            try:
                path = Path(dist.locate_file(file))
            except Exception:
                continue
            if path.is_file():
                candidates.append(path)
    for candidate in sorted(candidates, key=lambda p: (len(p.parts), str(p))):
        text = _read_text(candidate)
        if text:
            return text
    return ""


def _python_source(dist: metadata.Distribution, name: str) -> str:
    project_urls = dist.metadata.get_all("Project-URL") or []
    parsed: list[tuple[str, str]] = []
    for item in project_urls:
        if "," in item:
            label, url = item.split(",", 1)
            parsed.append((label.strip().lower(), url.strip()))
    for preferred in ("source", "repository", "homepage", "home", "code"):
        for label, url in parsed:
            if label == preferred and url.startswith(("http://", "https://")):
                return url
    home = (dist.metadata.get("Home-page") or "").strip()
    if home.startswith(("http://", "https://")):
        return home
    for _, url in parsed:
        if url.startswith(("http://", "https://")):
            return url
    return f"https://pypi.org/project/{name}/"


def _collect_python_packages() -> list[PackageNotice]:
    notices: list[PackageNotice] = []
    for dist in metadata.distributions():
        name = (dist.metadata.get("Name") or "").strip()
        if not name or name.lower() in EXCLUDED_PYTHON_PACKAGES:
            continue
        version = dist.version
        license_text = _find_python_license_text(dist)
        if not license_text.strip():
            raw_license = (dist.metadata.get("License") or "").strip()
            if "\n" in raw_license and len(raw_license) >= 80:
                license_text = raw_license
        if not license_text.strip():
            raise LicenseViolation(f"{name}: ライセンス本文が見つかりません")
        expression = _resolve_ambiguous_bsd(
            _normalize_python_license(dist.metadata), license_text
        )
        check_license(name, expression)

        copyright_text = _copyright_from_text(license_text)
        if not copyright_text:
            copyright_field = (dist.metadata.get("Copyright") or "").strip()
            if copyright_field:
                copyright_text = copyright_field
            else:
                author = (dist.metadata.get("Author") or "").strip()
                author_email = (dist.metadata.get("Author-email") or "").strip()
                if author and author_email and "<" not in author:
                    author = f"{author} <{author_email}>"
                elif not author:
                    author = author_email
                copyright_text = (
                    f"著者: {author}" if author else "（メタデータに著作権表示なし）"
                )

        notices.append(
            PackageNotice(
                name=name,
                version=str(version),
                license=_canonicalize_expression(expression),
                copyright=copyright_text,
                source=_python_source(dist, name),
                license_text=license_text.strip(),
            )
        )
    return sorted(notices, key=lambda item: item.name.lower())


def _escape_cell(value: str) -> str:
    return value.replace("|", "&#124;").replace("\n", " ").strip()


def _table(notices: list[PackageNotice]) -> list[str]:
    lines = [
        "| 名称 | 版 | ライセンス | 著作権表示 | 入手元 |",
        "|---|---|---|---|---|",
    ]
    for item in notices:
        source = f"<{item.source}>"
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{_escape_cell(item.name)}`",
                    _escape_cell(item.version),
                    _escape_cell(item.license),
                    _escape_cell(item.copyright),
                    source,
                ]
            )
            + " |"
        )
    return lines


def _license_texts_section(notices: list[PackageNotice]) -> list[str]:
    """パッケージのライセンス本文を同梱する（同一本文はまとめて 1 回だけ載せる）。"""
    grouped: dict[str, list[str]] = {}
    for item in notices:
        grouped.setdefault(item.license_text, []).append(f"{item.name} {item.version}")

    lines: list[str] = ["## ライセンス本文", ""]
    for text, package_names in sorted(
        grouped.items(), key=lambda pair: pair[1][0].lower()
    ):
        lines.append(
            "### "
            + ", ".join(f"`{name}`" for name in package_names)
        )
        lines.append("")
        longest_backticks = max((len(run) for run in re.findall(r"`+", text)), default=0)
        fence = "`" * max(3, longest_backticks + 1)
        lines.append(f"{fence}text")
        lines.extend(
            line.rstrip()
            for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        )
        lines.append(fence)
        lines.append("")
    return lines


def render_notices() -> str:
    check_all_npm_lock_licenses(FRONTEND)
    npm_packages = _collect_npm_packages(FRONTEND)
    python_packages = _collect_python_packages()

    lines: list[str] = [
        "# 第三者ライセンス通知",
        "",
        "このファイルは `ops/licenses/generate_third_party_notices.py` で生成します。"
        "手で編集しないでください。",
        "",
        f"{OWN_PROJECT} 自体は Apache License 2.0 で提供されています。"
        "そのライセンスは `LICENSE` と `NOTICE` を参照してください。",
        "以下は、配布物に含まれる第三者のソフトウェアとフォントの一覧です。"
        "ソフトウェアのライセンス本文は末尾に同梱しています。",
        "",
        "ライセンス欄は、各パッケージが宣言している内容です。Python パッケージの配布ファイル"
        "（wheel）に同梱された共有ライブラリ（例: `numpy` の GCC 実行時ライブラリ、`shapely` の "
        "GEOS）は、この一覧では個別に示していません。それぞれのライセンスは、配布ファイル内の"
        "ライセンス文書を確認してください。",
        "",
        "## 画面のバンドルに含まれる npm パッケージ",
        "",
        *_table(npm_packages),
        "",
        "## backend 本番イメージに含まれる Python パッケージ",
        "",
        *_table(python_packages),
        "",
        "## フォント",
        "",
        "| 名称 | 版 | ライセンス | 著作権表示 | 入手元 |",
        "|---|---|---|---|---|",
        f"| {_escape_cell(FONT_NAME)} | {FONT_VERSION} | {_escape_cell(FONT_LICENSE)} "
        f"| {_escape_cell(FONT_COPYRIGHT)} | <{FONT_SOURCE}> |",
        "",
        f"backend 本番イメージでは、フォントのライセンス文書を `{FONT_LICENSE_FILE}` "
        "に含めています。",
        "",
    ]

    lines.extend(_license_texts_section([*npm_packages, *python_packages]))

    exception_rows: list[tuple[str, str, str]] = []
    seen_exceptions: set[str] = set()
    for package in (*npm_packages, *python_packages):
        if package.name in seen_exceptions:
            continue
        exception = _package_exception(package.name)
        if exception is None:
            continue
        seen_exceptions.add(package.name)
        exception_rows.append((package.name, package.license, exception[1]))
    if exception_rows:
        lines.extend(
            [
                "## 個別に許可したパッケージ",
                "",
                "許可リストの基本区分に含まれないライセンスは、次のパッケージだけを"
                "個別に許可しています。",
                "",
                "| 名称 | ライセンス | 理由 |",
                "|---|---|---|",
            ]
        )
        for name, license_text, reason in sorted(exception_rows, key=lambda row: row[0].lower()):
            lines.append(f"| `{_escape_cell(name)}` | {_escape_cell(license_text)} | {_escape_cell(reason)} |")
        lines.append("")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="ファイルを書き換えず、生成内容と一致するか確認する",
    )
    args = parser.parse_args(argv)

    try:
        content = render_notices()
    except LicenseViolation as exc:
        print(f"ライセンス検査に失敗しました: {exc}", file=sys.stderr)
        return 1

    if args.check:
        stale = False
        for output in OUTPUTS:
            actual = _read_text(output) if output.exists() else ""
            if actual != content:
                print(f"差分があります: {output.relative_to(ROOT)}", file=sys.stderr)
                stale = True
        if stale:
            print(
                "`python ops/licenses/generate_third_party_notices.py` で再生成してください。",
                file=sys.stderr,
            )
            return 1
        print("第三者ライセンス通知と許可リストを確認しました。")
        return 0

    for output in OUTPUTS:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content, encoding="utf-8", newline="\n")
        print(f"生成しました: {output.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
