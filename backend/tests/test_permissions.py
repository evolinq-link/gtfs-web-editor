"""Permission Test（要件43 / API 設計 12章）。

`permissions.yaml` を仕様とし、以下 2 つを機械的に検証する。

  1. **網羅**: アプリの全ルートが表に載っていること。載っていなければ失敗する。
     新しいエンドポイントを追加したときに認可の設計を強制的に考えさせる。
  2. **一致**: 表で許可していない Role が呼ぶと 401 / 403 になること。
     許可している Role では 403 にならないこと。

「許可」の判定を「403 でないこと」にしているのは、ダミーの ID と空ボディで
叩くため 404 や 422 が正常に起こりうるからである。認可を通過したかどうかだけを
見ている。
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.dataset import Dataset
from app.models.diff import DiffSet
from app.models.operations import Job
from tests.conftest import requires_db
from tests.factories import login, make_project, make_project_member, make_user

pytestmark = requires_db

PERMISSIONS_FILE = Path(__file__).parent / "permissions.yaml"

ALL_ROLES = ("viewer", "editor", "admin")
IGNORED_METHODS = frozenset({"HEAD", "OPTIONS"})

# グローバルな role(admin/editor/viewer)を、同じ意味の Project 内 role へ
# 対応させる（`project_members.role` は `owner`/`editor`/`viewer`。`admin`
# という文字列を使わない理由は `app/models/project_member.py` 参照）。
_PROJECT_ROLE_FOR = {"admin": "owner", "editor": "editor", "viewer": "viewer"}

# OpenAPI などの FastAPI 内蔵ルートは対象外
IGNORED_PATHS = frozenset(
    {"/api/openapi.json", "/api/docs", "/api/redoc", "/api/docs/oauth2-redirect"}
)

# パスパラメータに埋めるダミー値。存在しない ID を使うことで、
# 認可を通った先で 404 になり、実データを壊さない。
DUMMY_PATH_VALUE = "999999"

# 呼ぶと自分のセッションを壊すエンドポイント。全経路を順に叩く検査では
# 除外する（これを踏んだ以降が全部 401 になり、認可の検査にならない）。
# 認可そのものは permissions.yaml の網羅チェックで押さえ、振る舞いは
# test_auth_api.py が個別に検証している。
SESSION_DESTROYING = frozenset({"POST /api/auth/logout"})


def _load_spec() -> dict[str, set[str]]:
    """permissions.yaml を {"METHOD /path": {roles}} へ読み込む。"""
    raw: dict[str, Any] = yaml.safe_load(PERMISSIONS_FILE.read_text(encoding="utf-8"))
    spec: dict[str, set[str]] = {}
    for entry in raw["endpoints"]:
        key = f"{entry['method']} {entry['path']}"
        if key in spec:
            raise AssertionError(f"permissions.yaml に重複した定義があります: {key}")
        spec[key] = set(entry["roles"])
    return spec


def _iter_api_routes(node: object) -> Iterator[APIRoute]:
    """ルータ木を再帰的にたどって APIRoute を列挙する。

    `app.routes` は平坦なリストではない。FastAPI 0.141 では `include_router`
    した分が `_IncludedRouter` として入り、実際のルートは `original_router`
    の下にある。版によって `routes` を直接持つ場合もあるため、両方をたどる。

    `app.openapi()` から取る方法もあるが、`include_in_schema=False` の
    ルートが見えなくなる。認可の検査で見落としが出るのは避けたいので、
    ルータ木を直接歩く。
    """
    routes = getattr(node, "routes", None)
    if routes is None:
        inner = getattr(node, "original_router", None)
        if inner is not None:
            yield from _iter_api_routes(inner)
        return

    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        else:
            yield from _iter_api_routes(route)


def _app_endpoints(app: FastAPI) -> dict[str, APIRoute]:
    """アプリが公開している {"METHOD /path": route}。"""
    endpoints: dict[str, APIRoute] = {}
    for route in _iter_api_routes(app):
        if route.path in IGNORED_PATHS:
            continue
        for method in route.methods:
            if method in IGNORED_METHODS:
                continue
            endpoints[f"{method} {route.path}"] = route
    return endpoints


def _fill_path(
    path: str,
    *,
    dataset_id: int,
    project_id: int,
    job_id: int | None = None,
    diff_set_id: int | None = None,
) -> str:
    """パスパラメータをダミー値で埋める。

    **`dataset_id`/`project_id`/`job_id`/`diff_set_id` だけは実在する値を
    使う。** 複数事業者対応の認可は「Dataset/Project/Job/DiffSet が実在し、
    かつ所属している」ことを確認してから権限を見るため、ここがダミー ID の
    ままだと認可の判定に届く前に 404 になり、Role ごとの許可・不許可が検査
    できなくなる（それ以外のパスパラメータ、例えば `export_id` はダミーの
    ままでよい — 認可の後段で 404/422 になるのは元々許容されている）。
    """

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in ("dataset_id", "other_dataset_id"):
            # `other_dataset_id`（Dataset 同士の比較 API）も同じ Dataset を
            # 指させる。比較結果の正しさは見ないので、実在してさえいればよい。
            return str(dataset_id)
        if name == "project_id":
            return str(project_id)
        if name == "job_id" and job_id is not None:
            return str(job_id)
        if name == "diff_set_id" and diff_set_id is not None:
            return str(diff_set_id)
        return DUMMY_PATH_VALUE

    return re.sub(r"\{([^}]+)\}", replace, path)


# -----------------------------------------------------------------------------
def test_every_endpoint_is_listed_in_permissions_yaml(db_app: FastAPI) -> None:
    """網羅の検証。**新しいエンドポイントは必ず表へ追記する。**"""
    spec = _load_spec()
    actual = set(_app_endpoints(db_app))

    missing = sorted(actual - set(spec))
    obsolete = sorted(set(spec) - actual)

    assert not missing, (
        "permissions.yaml に載っていないエンドポイントがあります。\n"
        "認可を設計して tests/permissions.yaml へ追記してください:\n  " + "\n  ".join(missing)
    )
    assert not obsolete, (
        "permissions.yaml に、存在しないエンドポイントの定義が残っています:\n  "
        + "\n  ".join(obsolete)
    )


def test_route_enumeration_matches_openapi(db_app: FastAPI) -> None:
    """ルータ木の走査結果が OpenAPI と一致することを確認する。

    `_iter_api_routes` は FastAPI の内部構造に依存する。版が上がって構造が
    変わると静かに 0 件になり、網羅チェックが「全部 obsolete」という形で
    しか壊れを教えてくれない。公開仕様である OpenAPI と突き合わせて、
    走査そのものが機能していることを独立に保証する。
    """
    walked = set(_app_endpoints(db_app))

    from_openapi = {
        f"{method.upper()} {path}"
        for path, operations in db_app.openapi()["paths"].items()
        for method in operations
    }

    assert walked, "ルータ木の走査が 0 件です。FastAPI の内部構造が変わった可能性があります。"
    assert walked == from_openapi, (
        f"走査結果と OpenAPI が不一致です。\n"
        f"  走査のみ: {sorted(walked - from_openapi)}\n"
        f"  OpenAPI のみ: {sorted(from_openapi - walked)}"
    )


def test_permissions_yaml_uses_known_roles() -> None:
    valid = {"anonymous", *ALL_ROLES}
    for key, roles in _load_spec().items():
        unknown = roles - valid
        assert not unknown, f"{key} に未知の Role があります: {sorted(unknown)}"


@pytest.mark.parametrize("role", ALL_ROLES)
def test_role_can_only_reach_permitted_endpoints(
    db_app: FastAPI, db_session: Session, role: str
) -> None:
    """表で許可していない Role が呼ぶと 403 になることを全経路で確認する。

    **Dataset/Project は実在させ、テスト用ユーザーはシステム管理者にしない。**
    複数事業者対応の認可は「Dataset/Project が実在し、かつ所属している」こと
    を確認してから権限を見る。ダミー ID・システム管理者バイパスのままだと、
    権限そのものではなく別の理由（存在しない/全権限）で通ってしまい、この
    表の検査にならない。Project 内 role はグローバル role と同じ意味の
    ものへ対応させる（`_PROJECT_ROLE_FOR`）ので、期待される許可・不許可の
    行列はグローバル版とまったく同じになる。
    """
    spec = _load_spec()
    endpoints = _app_endpoints(db_app)

    project = make_project(db_session, name=f"perm テスト {role}")
    dataset = Dataset(
        project_id=project.id, name=f"perm テスト {role}", source_type="upload", status="ready"
    )
    db_session.add(dataset)
    db_session.flush()
    job = Job(type="EXPORT", status="queued", dataset_id=dataset.id, project_id=project.id)
    db_session.add(job)
    diff_set = DiffSet(name=f"perm テスト {role}", source_dataset_id=dataset.id)
    db_session.add(diff_set)
    db_session.flush()

    # **`role="admin"` は必ず `is_system_admin=True`。** `users` の CHECK 制約
    # （`role != 'admin' OR is_system_admin = true`）がそれを強制する — グローバル
    # admin は元々「全事業者を横断できる」という意味だからである。そのため
    # admin だけは Project 内メンバーシップに関係なくシステム管理者側の分岐を通る
    # （メンバーシップ行自体は作っても害はないが、判定には使われない）。
    user = make_user(
        db_session, username=f"perm_{role}", role=role, is_system_admin=(role == "admin")
    )
    make_project_member(db_session, project=project, user=user, role=_PROJECT_ROLE_FOR[role])
    db_session.commit()

    client = TestClient(db_app, raise_server_exceptions=False)
    login(client, f"perm_{role}")

    failures: list[str] = []

    for key, _route in sorted(endpoints.items()):
        if key in SESSION_DESTROYING:
            continue
        method, path = key.split(" ", 1)
        allowed = role in spec[key]

        # **`project_id`/`source_dataset_id` が body から来る例外**
        # （`POST /api/datasets` / `POST /api/diff-sets`）。空ボディだと
        # 権限チェックへ届く前に 422 になるため、ここだけ実在の ID を持つ
        # 最小限の有効なボディを送る。
        body: dict[str, object] = {}
        if key == "POST /api/datasets":
            body = {"project_id": project.id, "name": f"perm-{role}"}
        elif key == "POST /api/diff-sets":
            body = {"name": f"perm-{role}", "source_dataset_id": dataset.id}
        elif key == "POST /api/projects/{project_id}/members":
            body = {"user_id": 999999, "role": "viewer"}
        elif key == "PATCH /api/projects/{project_id}/members/{member_id}":
            body = {"version": 1, "role": "viewer"}

        response = client.request(
            method,
            _fill_path(
                path,
                dataset_id=dataset.id,
                project_id=project.id,
                job_id=job.id,
                diff_set_id=diff_set.id,
            ),
            json=body,
        )

        if allowed and response.status_code == 403:
            failures.append(
                f"{key}: {role} は許可されているが 403 "
                f"({response.json().get('error', {}).get('code')})"
            )
        if not allowed and response.status_code != 403:
            failures.append(
                f"{key}: {role} は許可されていないが {response.status_code} (403 を期待)"
            )

    assert not failures, "権限の実装と permissions.yaml が一致しません:\n  " + "\n  ".join(failures)


def test_anonymous_is_rejected_on_protected_endpoints(db_app: FastAPI) -> None:
    """未認証は 401。403 ではないことも確認する。

    401 と 403 を混同すると、フロントが「ログイン画面へ送る」か
    「権限がない」と表示するかを判断できない。
    """
    spec = _load_spec()
    endpoints = _app_endpoints(db_app)
    client = TestClient(db_app, raise_server_exceptions=False)

    failures: list[str] = []

    for key in sorted(endpoints):
        method, path = key.split(" ", 1)
        if "anonymous" in spec[key]:
            continue

        response = client.request(
            method,
            _fill_path(path, dataset_id=int(DUMMY_PATH_VALUE), project_id=int(DUMMY_PATH_VALUE)),
            json={},
        )
        if response.status_code != 401:
            failures.append(f"{key}: 未認証で {response.status_code} (401 を期待)")

    assert not failures, "未認証アクセスの扱いが不正です:\n  " + "\n  ".join(failures)


def test_public_endpoints_are_reachable_without_auth(db_app: FastAPI) -> None:
    spec = _load_spec()
    client = TestClient(db_app, raise_server_exceptions=False)

    for key, roles in sorted(spec.items()):
        if "anonymous" not in roles:
            continue
        method, path = key.split(" ", 1)
        response = client.request(
            method,
            _fill_path(path, dataset_id=int(DUMMY_PATH_VALUE), project_id=int(DUMMY_PATH_VALUE)),
            json={},
        )
        assert response.status_code not in (401, 403), (
            f"{key} は未認証でも到達できるべきだが {response.status_code}"
        )
