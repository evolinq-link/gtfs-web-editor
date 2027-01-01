"""認可の迂回を静的に検出する（複数事業者対応 / 設計書 E-11 / レビュー指摘①）。

`app/api/routers/` 配下のルーターは、Dataset/Project を **`app/api/deps.py` の
`RequireDatasetAccess`/`RequireDatasetXxx`/`RequireProjectAccess`/`RequireProjectXxx`
（または、1リクエストで複数 ID を同時に扱うなど依存関係に乗らない場合は
`app/security/project_scope.py` の `get_accessible_dataset`/`get_accessible_project`）
だけを経由して取得する**という規約になっている。

`dataset_service.get_dataset()` / `project_service.get_project()` / 生の
`session.get(Dataset, ...)` / `session.get(Project, ...)` をルーターへ直接
書くと、テナントの所属確認を経由しないまま Dataset/Project を返してしまう
（複数事業者の壁を素通りする）。レビューで指摘された、いちばん起きやすい
事故がこれである — `tests/test_permissions.py` の「全エンドポイントが表に
載っていること」と同じ発想で、これも**注意力ではなく機械的に**検出する。

新しいルーターを足すときにこのテストへ引っかかったら、以下のいずれかを検討する:

  1. `RequireDatasetAccess`/`RequireDatasetXxx`（`dataset_id` が1つだけの
     パスパラメータのとき）
  2. `RequireProjectAccess`/`RequireProjectXxx`（`project_id` が1つだけの
     パスパラメータのとき）
  3. `project_scope.get_accessible_dataset`/`get_accessible_project`
     （1リクエストで複数 ID を扱う・body から ID が来る、など依存関係に
     乗らない場合。`dataset_diff.py`/`diffs.py`/`dataset_service.create_dataset`
     が実例）
  4. 本当に例外なら、`ALLOWED_RAW_LOOKUPS` に理由付きで追記する
     （黙って見逃さない — 要件16 と同じ考え方）。
"""

from __future__ import annotations

import re
from pathlib import Path

ROUTERS_DIR = Path(__file__).parent.parent / "app" / "api" / "routers"

# 生の引き当てを許す箇所。**理由を書かずに追加しない。**
#
# diffs.py: `DiffSet` は `diff_set_id` だけをパスに持ち、`dataset_id` を
# 持たない（由来の Dataset が消えても差分自体は残す設計のため）。由来の
# Dataset から Project を逆引きする `_diff_set_project_id` だけがこの生の
# 引き当てを行い、結果は必ず `project_scope.can_access_project`/
# `has_project_permission` に通してから使う（`_ensure_diff_set_access`/
# `_ensure_diff_set_permission` 経由）。
ALLOWED_RAW_LOOKUPS = frozenset(
    {
        "diffs.py",
    }
)

_RAW_LOOKUP_PATTERN = re.compile(
    r"dataset_service\.get_dataset\(|project_service\.get_project\(|"
    r"(?:session|db)\.get\(\s*(?:Dataset|Project)\b"
)


def test_routers_do_not_bypass_project_scoped_dependencies() -> None:
    violations: list[str] = []

    for path in sorted(ROUTERS_DIR.glob("*.py")):
        if path.name in ALLOWED_RAW_LOOKUPS:
            continue
        text = path.read_text(encoding="utf-8")
        for match in _RAW_LOOKUP_PATTERN.finditer(text):
            line_number = text.count("\n", 0, match.start()) + 1
            violations.append(f"{path.name}:{line_number}: {match.group(0)}")

    assert not violations, (
        "Router が Dataset/Project を認可の依存関係を経由せず直接取得しています。\n"
        "RequireDatasetAccess/RequireDatasetXxx（または RequireProjectAccess/"
        "RequireProjectXxx、複数 ID なら project_scope.get_accessible_*）に"
        "置き換えるか、意図的なら ALLOWED_RAW_LOOKUPS に理由付きで追記してください:\n  "
        + "\n  ".join(violations)
    )


def test_allowed_raw_lookups_still_exist() -> None:
    """許可リストが古くなっていないか（該当ファイルが消えていないか）を確認する。"""
    existing = {path.name for path in ROUTERS_DIR.glob("*.py")}
    stale = ALLOWED_RAW_LOOKUPS - existing
    assert not stale, f"ALLOWED_RAW_LOOKUPS に存在しないファイルが残っています: {sorted(stale)}"
