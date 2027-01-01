"""SSRF 対策のテスト（要件10 / 設計書 I-4）。

DNS 解決をモックして、**解決結果の IP で判定していること**を検証する。
ホスト名だけを見る実装だと、`evil.example` が 127.0.0.1 を返す設定で
突破される。
"""

from __future__ import annotations

import socket
from collections.abc import Iterator

import pytest

from app.config import get_settings
from app.gtfs.errors import UrlNotAllowedError
from app.integrations.http_fetcher import _is_public_address, validate_url


@pytest.fixture
def resolve_to(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    """`getaddrinfo` を差し替えて任意の IP を返させる。"""

    def factory(*addresses: str) -> None:
        def fake_getaddrinfo(host: str, port: int, *args: object, **kwargs: object) -> list:
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))
                for address in addresses
            ]

        monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    yield factory


# -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    ["ftp://example.jp/gtfs.zip", "file:///etc/passwd", "gopher://example.jp", "javascript:x"],
)
def test_non_http_scheme_is_rejected(url: str) -> None:
    with pytest.raises(UrlNotAllowedError) as exc_info:
        validate_url(url)

    assert exc_info.value.details["reason"] == "scheme_not_allowed"


@pytest.mark.parametrize(
    "hostname",
    ["localhost", "LOCALHOST", "metadata.google.internal", "foo.local", "bar.internal"],
)
def test_denied_hostnames(hostname: str) -> None:
    """IP 検証の前にホスト名で弾く。名前解決の抜け道を塞ぐ。"""
    with pytest.raises(UrlNotAllowedError) as exc_info:
        validate_url(f"https://{hostname}/gtfs.zip")

    assert exc_info.value.details["reason"] == "denied_hostname"


@pytest.mark.parametrize(
    ("address", "expected_reason"),
    [
        ("127.0.0.1", "loopback"),
        ("10.0.0.5", "private_ip"),
        ("192.168.1.10", "private_ip"),
        ("172.16.0.1", "private_ip"),
        ("169.254.169.254", "metadata_endpoint"),
        ("169.254.1.1", "link_local"),
        # CGNAT。is_private に含まれないので明示的に弾く必要がある
        ("100.64.0.1", "private_ip"),
        ("0.0.0.0", "private_ip"),  # noqa: S104 - 拒否対象として検証する値
    ],
)
def test_private_addresses_are_rejected(
    resolve_to: object, address: str, expected_reason: str
) -> None:
    """**DNS 解決の結果で判定する。**

    ホスト名は普通の名前でも、解決先が内部アドレスなら拒否する
    （DNS Rebinding の前段を塞ぐ）。
    """
    resolve_to(address)  # type: ignore[operator]

    with pytest.raises(UrlNotAllowedError) as exc_info:
        validate_url("https://gtfs.example.jp/feed.zip")

    assert exc_info.value.details["reason"] == expected_reason
    assert exc_info.value.details["address"] == address


def test_any_private_address_among_several_is_rejected(resolve_to: object) -> None:
    """**全ての解決結果を検証する。**

    1 つでも内部アドレスがあれば拒否する。最初の 1 件だけ見る実装だと、
    複数 A レコードで突破される。
    """
    resolve_to("93.184.216.34", "127.0.0.1")  # type: ignore[operator]

    with pytest.raises(UrlNotAllowedError):
        validate_url("https://gtfs.example.jp/feed.zip")


def test_ipv4_mapped_ipv6_loopback_is_rejected(resolve_to: object) -> None:
    """`::ffff:127.0.0.1` のような表記も展開して判定する。"""
    resolve_to("::ffff:127.0.0.1")  # type: ignore[operator]

    with pytest.raises(UrlNotAllowedError):
        validate_url("https://gtfs.example.jp/feed.zip")


def test_nat64_public_address_is_allowed(resolve_to: object) -> None:
    """**DNS64 環境の `64:ff9b::<公開 IPv4>` を弾かない。**

    IPv6 only のネットワークでは名前解決がこの形を返す。Python 3.12 はこの
    範囲を `is_reserved` とするため、埋め込み先を見ないと正当な取り込みが
    「内部ネットワークのアドレス」として拒否される（実際に起きた）。
    """
    # 64:ff9b::39b6:ecd5 = 57.182.236.213（公開アドレス）
    resolve_to("64:ff9b::39b6:ecd5")  # type: ignore[operator]

    validated = validate_url("https://gtfs.example.jp/feed.zip")

    assert validated.hostname == "gtfs.example.jp"


@pytest.mark.parametrize(
    ("address", "embedded"),
    [
        ("64:ff9b::7f00:1", "127.0.0.1"),
        ("64:ff9b::a00:1", "10.0.0.1"),
        ("64:ff9b::c0a8:1", "192.168.0.1"),
        ("64:ff9b::a9fe:a9fe", "169.254.169.254"),
        ("64:ff9b::6440:1", "100.64.0.1"),
    ],
)
def test_nat64_private_address_is_rejected(resolve_to: object, address: str, embedded: str) -> None:
    """**NAT64 に内部アドレスを埋め込んだ迂回を通さない。**

    範囲だけで弾いていると分類の変更で穴になる。埋め込まれた IPv4 を
    展開して判定していることを、この 5 件で固定する。
    """
    resolve_to(address)  # type: ignore[operator]

    with pytest.raises(UrlNotAllowedError):
        validate_url("https://gtfs.example.jp/feed.zip")


def test_public_address_is_allowed(resolve_to: object) -> None:
    resolve_to("93.184.216.34")  # type: ignore[operator]

    validated = validate_url("https://gtfs.example.jp/feed.zip")

    assert validated.hostname == "gtfs.example.jp"
    assert validated.addresses == ("93.184.216.34",)
    assert validated.port == 443


def test_dns_failure_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing(*args: object, **kwargs: object) -> list:
        raise socket.gaierror("no such host")

    monkeypatch.setattr(socket, "getaddrinfo", failing)

    with pytest.raises(UrlNotAllowedError) as exc_info:
        validate_url("https://does-not-exist.example/feed.zip")

    assert exc_info.value.details["reason"] == "dns_failed"


def test_url_without_hostname_is_rejected() -> None:
    with pytest.raises(UrlNotAllowedError) as exc_info:
        validate_url("https:///gtfs.zip")

    assert exc_info.value.details["reason"] == "no_hostname"


def test_explicit_allowlist_permits_internal_host(
    resolve_to: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """社内 GTFS サーバは**明示的な allowlist のみ**で許可する。

    レンジ全開放のフラグは用意しない（設計書 I-4）。
    """
    monkeypatch.setenv("GTFS_ALLOWED_PRIVATE_HOSTS", "gtfs.internal.example")
    get_settings.cache_clear()
    resolve_to("10.1.2.3")  # type: ignore[operator]

    validated = validate_url("http://gtfs.internal.example/feed.zip")

    assert validated.hostname == "gtfs.internal.example"


def test_allowlist_does_not_permit_other_hosts(
    resolve_to: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GTFS_ALLOWED_PRIVATE_HOSTS", "gtfs.internal.example")
    get_settings.cache_clear()
    resolve_to("10.1.2.3")  # type: ignore[operator]

    with pytest.raises(UrlNotAllowedError):
        validate_url("http://other.internal.example/feed.zip")


# -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("93.184.216.34", True),
        ("8.8.8.8", True),
        # ドキュメント用レンジ（RFC 5737）は経路を持たない。Python の
        # `is_private` が True を返すため拒否側になる。これは正しい挙動なので
        # ここで固定する（テスト用の IP に使うと通らない、という注意も兼ねる）。
        ("203.0.113.10", False),
        ("198.51.100.5", False),
        ("127.0.0.1", False),
        ("10.0.0.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("224.0.0.1", False),
    ],
)
def test_is_public_address(address: str, expected: bool) -> None:
    import ipaddress

    assert _is_public_address(ipaddress.ip_address(address)) is expected


# -----------------------------------------------------------------------------
# リダイレクト（受入条件 AC-07）
#
# 実際の通信はせず、httpx の MockTransport で応答を組み立てる。ホスト名ごとに
# 解決先の IP を決め、リダイレクトのたびに検証がやり直されることを確かめる。
# -----------------------------------------------------------------------------

ZIP_BYTES = b"PK\x03\x04" + b"\x00" * 64


@pytest.fixture
def fake_web(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """`hosts` にホスト名 → IP、`routes` に (Host, path) → 応答を登録して使う。"""
    import httpx

    from app.integrations import http_fetcher

    web: dict[str, object] = {"hosts": {}, "routes": {}, "requests": []}
    hosts: dict[str, str] = web["hosts"]  # type: ignore[assignment]
    routes: dict[tuple[str, str], httpx.Response] = web["routes"]  # type: ignore[assignment]
    requests: list[str] = web["requests"]  # type: ignore[assignment]

    def fake_getaddrinfo(host: str, port: int, *args: object, **kwargs: object) -> list:
        if host not in hosts:
            raise socket.gaierror(f"unknown host {host}")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (hosts[host], port))]

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.headers["host"]
        requests.append(f"{host}{request.url.path}")
        return routes.get((host, request.url.path), httpx.Response(404))

    real_client = httpx.Client

    def client_factory(**kwargs: object) -> httpx.Client:
        kwargs.pop("verify", None)
        return real_client(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(http_fetcher.httpx, "Client", client_factory)
    return web


def _redirect(location: str | None) -> object:
    import httpx

    headers = {"location": location} if location is not None else {}
    return httpx.Response(302, headers=headers)


def test_redirect_to_public_host_is_followed(fake_web: dict, tmp_path) -> None:  # type: ignore[no-untyped-def]
    import httpx

    from app.integrations.http_fetcher import download_gtfs_zip

    fake_web["hosts"].update(
        {"feeds.example.jp": "93.184.216.34", "cdn.example.jp": "93.184.216.35"}
    )
    fake_web["routes"][("feeds.example.jp", "/gtfs.zip")] = _redirect(
        "https://cdn.example.jp/real.zip"
    )
    fake_web["routes"][("cdn.example.jp", "/real.zip")] = httpx.Response(200, content=ZIP_BYTES)

    result = download_gtfs_zip("https://feeds.example.jp/gtfs.zip", tmp_path / "out.zip")

    assert result.final_url == "https://cdn.example.jp/real.zip"
    assert result.byte_size == len(ZIP_BYTES)


@pytest.mark.parametrize(
    ("location", "internal_ip"),
    [
        ("http://intranet.example.jp/secret.zip", "10.0.0.5"),
        ("http://meta.example.jp/latest/meta-data", "169.254.169.254"),
        ("http://loop.example.jp/admin", "127.0.0.1"),
    ],
)
def test_redirect_to_internal_address_is_rejected(
    fake_web: dict,
    tmp_path,
    location: str,
    internal_ip: str,  # type: ignore[no-untyped-def]
) -> None:
    from app.integrations.http_fetcher import download_gtfs_zip

    host = location.split("/")[2]
    fake_web["hosts"].update({"feeds.example.jp": "93.184.216.34", host: internal_ip})
    fake_web["routes"][("feeds.example.jp", "/gtfs.zip")] = _redirect(location)

    with pytest.raises(UrlNotAllowedError):
        download_gtfs_zip("https://feeds.example.jp/gtfs.zip", tmp_path / "out.zip")

    # 内部アドレスへは 1 度も接続していない
    assert fake_web["requests"] == ["feeds.example.jp/gtfs.zip"]
    assert not (tmp_path / "out.zip").exists()


def test_redirect_to_denied_hostname_is_rejected(fake_web: dict, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from app.integrations.http_fetcher import download_gtfs_zip

    fake_web["hosts"]["feeds.example.jp"] = "93.184.216.34"
    fake_web["routes"][("feeds.example.jp", "/gtfs.zip")] = _redirect("http://localhost:8000/x")

    with pytest.raises(UrlNotAllowedError):
        download_gtfs_zip("https://feeds.example.jp/gtfs.zip", tmp_path / "out.zip")
    assert fake_web["requests"] == ["feeds.example.jp/gtfs.zip"]


def test_too_many_redirects_are_rejected(fake_web: dict, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from app.gtfs.errors import DownloadFailedError
    from app.integrations.http_fetcher import MAX_REDIRECTS, download_gtfs_zip

    fake_web["hosts"]["feeds.example.jp"] = "93.184.216.34"
    for index in range(MAX_REDIRECTS + 2):
        fake_web["routes"][("feeds.example.jp", f"/{index}")] = _redirect(f"/{index + 1}")

    with pytest.raises(DownloadFailedError, match="リダイレクト"):
        download_gtfs_zip("https://feeds.example.jp/0", tmp_path / "out.zip")
    assert len(fake_web["requests"]) == MAX_REDIRECTS + 1


def test_redirect_without_location_is_rejected(fake_web: dict, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from app.gtfs.errors import DownloadFailedError
    from app.integrations.http_fetcher import download_gtfs_zip

    fake_web["hosts"]["feeds.example.jp"] = "93.184.216.34"
    fake_web["routes"][("feeds.example.jp", "/gtfs.zip")] = _redirect(None)

    with pytest.raises(DownloadFailedError, match="リダイレクト先"):
        download_gtfs_zip("https://feeds.example.jp/gtfs.zip", tmp_path / "out.zip")


def test_fetch_text_redirect_to_internal_address_is_rejected(fake_web: dict) -> None:  # type: ignore[no-untyped-def]
    from app.integrations.http_fetcher import fetch_text

    fake_web["hosts"].update({"www.example.jp": "93.184.216.34", "lan.example.jp": "192.168.1.10"})
    fake_web["routes"][("www.example.jp", "/holidays.csv")] = _redirect(
        "http://lan.example.jp/x.csv"
    )

    with pytest.raises(UrlNotAllowedError):
        fetch_text("https://www.example.jp/holidays.csv", max_bytes=1024)
    assert fake_web["requests"] == ["www.example.jp/holidays.csv"]


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com:abc/feed.zip",
        "http://example.com:70000/feed.zip",
        "http://[::1/feed.zip",
    ],
)
def test_malformed_url_is_invalid_url(url: str) -> None:
    with pytest.raises(UrlNotAllowedError) as exc_info:
        validate_url(url)

    assert exc_info.value.details["reason"] == "invalid_url"


def test_hostname_unicode_error_is_invalid_url(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing(*args: object, **kwargs: object) -> list:
        raise UnicodeError("bad hostname")

    monkeypatch.setattr(socket, "getaddrinfo", failing)

    with pytest.raises(UrlNotAllowedError) as exc_info:
        validate_url("https://example.com/feed.zip")

    assert exc_info.value.details["reason"] == "invalid_url"


@pytest.mark.parametrize("fetcher", ["download", "text"])
def test_invalid_redirect_location_is_download_failed(
    fake_web: dict,
    tmp_path,
    fetcher: str,  # type: ignore[no-untyped-def]
) -> None:
    from app.gtfs.errors import DownloadFailedError
    from app.integrations.http_fetcher import download_gtfs_zip, fetch_text

    fake_web["hosts"]["feeds.example.jp"] = "93.184.216.34"
    fake_web["routes"][("feeds.example.jp", "/feed")] = _redirect("http://[::1")

    with pytest.raises(DownloadFailedError):
        if fetcher == "download":
            download_gtfs_zip("https://feeds.example.jp/feed", tmp_path / "out.zip")
        else:
            fetch_text("https://feeds.example.jp/feed", max_bytes=1024)


def test_malformed_content_length_is_ignored(fake_web: dict, tmp_path) -> None:  # type: ignore[no-untyped-def]
    import httpx

    from app.integrations.http_fetcher import download_gtfs_zip

    fake_web["hosts"]["feeds.example.jp"] = "93.184.216.34"
    fake_web["routes"][("feeds.example.jp", "/gtfs.zip")] = httpx.Response(
        200, content=ZIP_BYTES, headers={"content-length": "not-a-number"}
    )

    result = download_gtfs_zip("https://feeds.example.jp/gtfs.zip", tmp_path / "out.zip")

    assert result.byte_size == len(ZIP_BYTES)
