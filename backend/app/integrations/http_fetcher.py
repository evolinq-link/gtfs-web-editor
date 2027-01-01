"""SSRF に安全なダウンローダ（要件10 / 設計書 I-4）。

対策の要点:
  1. scheme を http / https に限る
  2. ホスト名の拒否リスト（localhost / *.local / metadata endpoint）
  3. **DNS を解決して、得られた全 IP を検証する**
  4. **解決済み IP へ接続し、Host ヘッダをピン留めする**（DNS Rebinding 対策）
  5. リダイレクトは毎回 1〜4 を再実行する
  6. ストリーミング受信でサイズ上限とタイムアウトを課す

3 と 4 が肝である。ホスト名だけ検査して普通に接続すると、検査の後に DNS が
別の IP を返す（Rebinding）攻撃が通ってしまう。
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.config import get_settings
from app.gtfs.errors import (
    ArchiveUnsafeError,
    DownloadFailedError,
    UploadTooLargeError,
    UrlNotAllowedError,
)
from app.integrations.archive import looks_like_zip
from app.logging import get_logger

logger = get_logger(__name__)

ALLOWED_SCHEMES = frozenset({"http", "https"})

MAX_REDIRECTS = 3
CHUNK_SIZE = 256 * 1024

# ホスト名での拒否。IP 検証をすり抜ける名前解決の抜け道を塞ぐ。
DENIED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata",
        "metadata.google.internal",
        "instance-data",
        "169.254.169.254",
    }
)
DENIED_HOST_SUFFIXES = ("localhost", ".local", ".internal", ".localdomain")

# クラウドのメタデータ endpoint
METADATA_ADDRESSES = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),
        ipaddress.ip_address("fd00:ec2::254"),
    }
)


@dataclass(frozen=True, slots=True)
class DownloadResult:
    path: Path
    url: str
    final_url: str
    byte_size: int
    content_type: str | None
    filename: str


# NAT64（RFC 6052 の Well-Known Prefix）。IPv6 only の環境では DNS64 が
# `64:ff9b::<IPv4>` を返す。**中身は IPv4 なので、その IPv4 を検査する。**
NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")


def _embedded_ipv4(
    address: ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | None:
    """IPv6 に埋め込まれた IPv4 を取り出す（IPv4-mapped / NAT64）。

    **取り出さないと 2 つの取り違えが起きる。**

      1. `64:ff9b::<公開 IPv4>` を弾いてしまう。Python 3.12 はこの範囲を
         `is_reserved` とするため、DNS64 環境では正当な取り込みが
         「内部ネットワークのアドレス」として拒否される
      2. `64:ff9b::7f00:1`（= 127.0.0.1）を通してしまいうる。埋め込み先を
         見ずに範囲だけで判定していると、将来の分類変更で穴になる

    実際に接続されるのは埋め込まれた IPv4 なので、それを検査するのが正しい。
    """
    if address.ipv4_mapped is not None:
        return address.ipv4_mapped
    if address in NAT64_WELL_KNOWN:
        return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return None


def _is_public_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """公開レンジかどうか。

    `is_global` だけに頼らず、共有アドレス（CGNAT）とメタデータ endpoint も
    明示的に弾く。IPv4 を埋め込んだ IPv6（`::ffff:127.0.0.1` / NAT64 の
    `64:ff9b::7f00:1`）は**展開してから**判定する。
    """
    if isinstance(address, ipaddress.IPv6Address):
        embedded = _embedded_ipv4(address)
        if embedded is not None:
            address = embedded

    if address in METADATA_ADDRESSES:
        return False

    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    ):
        return False

    # CGNAT（100.64.0.0/10）は is_private に含まれないので明示的に弾く
    return not (
        isinstance(address, ipaddress.IPv4Address)
        and address in ipaddress.ip_network("100.64.0.0/10")
    )


def _hostname_denied(hostname: str) -> bool:
    lowered = hostname.lower().rstrip(".")
    if lowered in DENIED_HOSTNAMES:
        return True
    return any(lowered.endswith(suffix) for suffix in DENIED_HOST_SUFFIXES)


def _resolve_addresses(hostname: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise UrlNotAllowedError(
            "dns_failed",
            f"ホスト名を解決できません: {hostname}",
            hostname=hostname,
        ) from exc
    except UnicodeError as exc:
        raise UrlNotAllowedError(
            "invalid_url",
            f"ホスト名が不正です: {hostname}",
            hostname=hostname,
        ) from exc

    # 重複を除いて順序を保つ
    seen: dict[str, None] = {}
    for info in infos:
        address = info[4][0]
        if isinstance(address, str):
            seen.setdefault(address, None)
    return list(seen)


@dataclass(frozen=True, slots=True)
class ValidatedUrl:
    """検証を通った URL と、接続に使う IP。"""

    url: str
    hostname: str
    port: int
    addresses: tuple[str, ...]
    scheme: str


def validate_url(url: str) -> ValidatedUrl:
    """URL を検証する。問題があれば `UrlNotAllowedError`。

    **同期的に呼べることが重要である。** 明らかに不正な URL に対して
    「Job が失敗するのを待つ」体験を避けるため、API はリクエスト時点で
    これを呼ぶ（API 設計 5-2）。
    """
    settings = get_settings()
    try:
        parts = urlsplit(url.strip())
        hostname = parts.hostname
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except (ValueError, UnicodeError) as exc:
        raise UrlNotAllowedError(
            "invalid_url",
            "URL の形式が正しくありません。",
        ) from exc

    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UrlNotAllowedError(
            "scheme_not_allowed",
            f"http または https のみ利用できます（指定: {parts.scheme or 'なし'}）。",
            scheme=parts.scheme,
        )

    if not hostname:
        raise UrlNotAllowedError("no_hostname", "URL にホスト名がありません。")

    # 明示的に許可された社内ホストは検証を通す（レンジ開放は用意しない）
    allowed_hosts = {host.lower() for host in settings.gtfs_allowed_private_hosts}
    if hostname.lower() in allowed_hosts:
        logger.info(
            "url allowed by explicit allowlist",
            extra={"extra_fields": {"hostname": hostname}},
        )
        return ValidatedUrl(
            url=url,
            hostname=hostname,
            port=port,
            addresses=tuple(_resolve_addresses(hostname, port)),
            scheme=parts.scheme.lower(),
        )

    if _hostname_denied(hostname):
        raise UrlNotAllowedError(
            "denied_hostname",
            f"このホストへはアクセスできません: {hostname}",
            hostname=hostname,
        )

    addresses = _resolve_addresses(hostname, port)

    for raw in addresses:
        address = ipaddress.ip_address(raw)
        if _is_public_address(address):
            continue

        reason = "private_ip"
        if address.is_loopback:
            reason = "loopback"
        elif address.is_link_local:
            reason = "link_local"
        if address in METADATA_ADDRESSES:
            reason = "metadata_endpoint"

        raise UrlNotAllowedError(
            reason,
            f"内部ネットワークのアドレスへはアクセスできません（{hostname} → {raw}）。",
            hostname=hostname,
            address=raw,
        )

    return ValidatedUrl(
        url=url,
        hostname=hostname,
        port=port,
        addresses=tuple(addresses),
        scheme=parts.scheme.lower(),
    )


def _pinned_url(url: str, address: str) -> str:
    """解決済み IP へ向けた URL を作る（Host はヘッダで渡す）。

    これが DNS Rebinding 対策の実装である。検証した IP そのものへ接続するため、
    検証後に DNS が別の IP を返しても影響を受けない。
    """
    parts = urlsplit(url)
    try:
        literal = ipaddress.ip_address(address)
    except ValueError:
        return url

    host = f"[{address}]" if literal.version == 6 else address
    netloc = f"{host}:{parts.port}" if parts.port else host
    return urlunsplit(parts._replace(netloc=netloc))


def _filename_from_url(url: str, content_disposition: str | None) -> str:
    if content_disposition and "filename=" in content_disposition:
        raw = content_disposition.split("filename=", 1)[1].strip().strip('"; ')
        candidate = Path(raw.replace("\\", "/")).name
        if candidate:
            return candidate

    candidate = Path(urlsplit(url).path).name
    return candidate or "gtfs.zip"


def download_gtfs_zip(url: str, destination: Path) -> DownloadResult:
    """GTFS ZIP を取得して `destination` へ保存する。

    リダイレクトは自動追従せず、**毎回 URL 検証をやり直す**。httpx の
    `follow_redirects=True` に任せると、検証を経ていないホストへ飛べてしまう。
    """
    settings = get_settings()
    max_bytes = settings.gtfs_max_upload_size
    timeout = httpx.Timeout(connect=5.0, read=30.0, write=30.0, pool=5.0)

    current_url = url
    visited: list[str] = []

    for _ in range(MAX_REDIRECTS + 1):
        validated = validate_url(current_url)
        visited.append(current_url)

        target = _pinned_url(current_url, validated.addresses[0])
        headers = {
            # Host をピン留めする。IP へ接続しても仮想ホストが正しく解決される。
            "Host": validated.hostname
            if validated.port in (80, 443)
            else f"{validated.hostname}:{validated.port}",
            "Accept": "application/zip, application/octet-stream, */*",
            "User-Agent": settings.user_agent,
        }

        try:
            with (
                httpx.Client(
                    timeout=timeout,
                    follow_redirects=False,
                    # TLS 検証は元のホスト名に対して行う
                    verify=True,
                ) as client,
                client.stream(
                    "GET",
                    target,
                    headers=headers,
                    extensions={"sni_hostname": validated.hostname},
                ) as response,
            ):
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise DownloadFailedError(
                            "リダイレクト先が示されていません。", url=current_url
                        )
                    # 相対 URL も元の URL 基準で解決してから再検証する
                    try:
                        current_url = str(httpx.URL(current_url).join(location))
                    except httpx.InvalidURL as exc:
                        raise DownloadFailedError(
                            "リダイレクト先の URL が不正です。", url=current_url
                        ) from exc
                    continue

                if response.status_code >= 400:
                    raise DownloadFailedError(
                        f"取得に失敗しました（HTTP {response.status_code}）。",
                        url=current_url,
                        status_code=response.status_code,
                    )

                declared = response.headers.get("content-length")
                if declared is not None:
                    try:
                        declared_bytes = int(declared)
                    except ValueError:
                        declared_bytes = None
                    if declared_bytes is not None and declared_bytes > max_bytes:
                        raise UploadTooLargeError(max_bytes, declared_bytes)

                return _stream_to_file(
                    response=response,
                    destination=destination,
                    max_bytes=max_bytes,
                    source_url=current_url,
                    original_url=url,
                )
        except httpx.TimeoutException as exc:
            raise DownloadFailedError("取得がタイムアウトしました。", url=current_url) from exc
        except httpx.HTTPError as exc:
            raise DownloadFailedError(
                f"取得に失敗しました: {type(exc).__name__}", url=current_url
            ) from exc

    raise DownloadFailedError(
        f"リダイレクトが {MAX_REDIRECTS} 回を超えました。", url=url, chain=visited
    )


def fetch_text(url: str, *, max_bytes: int, accept: str = "text/csv, */*") -> bytes:
    """小さなテキスト資料を取得して**バイト列のまま**返す（要件10）。

    ZIP のダウンローダと同じ守り（scheme / ホスト / 解決済み IP の検証、Host
    ピン留め、リダイレクトごとの再検証、サイズ上限、タイムアウト）を使う。
    **文字コードはここで決めない** — 内閣府の祝日 CSV は Shift_JIS であり、
    HTTP ヘッダの charset を信じると化ける。復号は呼び出し側が行う。

    ファイルへ書かずに返すのは、対象が数十 KB の資料に限られるためである
    （`max_bytes` で必ず上限を課す）。
    """
    settings = get_settings()
    timeout = httpx.Timeout(connect=5.0, read=15.0, write=15.0, pool=5.0)

    current_url = url
    visited: list[str] = []

    for _ in range(MAX_REDIRECTS + 1):
        validated = validate_url(current_url)
        visited.append(current_url)

        target = _pinned_url(current_url, validated.addresses[0])
        headers = {
            "Host": validated.hostname
            if validated.port in (80, 443)
            else f"{validated.hostname}:{validated.port}",
            "Accept": accept,
            "User-Agent": settings.user_agent,
        }

        try:
            with (
                httpx.Client(timeout=timeout, follow_redirects=False, verify=True) as client,
                client.stream(
                    "GET",
                    target,
                    headers=headers,
                    extensions={"sni_hostname": validated.hostname},
                ) as response,
            ):
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise DownloadFailedError(
                            "リダイレクト先が示されていません。", url=current_url
                        )
                    try:
                        current_url = str(httpx.URL(current_url).join(location))
                    except httpx.InvalidURL as exc:
                        raise DownloadFailedError(
                            "リダイレクト先の URL が不正です。", url=current_url
                        ) from exc
                    continue

                if response.status_code >= 400:
                    raise DownloadFailedError(
                        f"取得に失敗しました（HTTP {response.status_code}）。",
                        url=current_url,
                        status_code=response.status_code,
                    )

                body = bytearray()
                for chunk in response.iter_bytes(CHUNK_SIZE):
                    body += chunk
                    # 申告値ではなく実測で打ち切る
                    if len(body) > max_bytes:
                        raise UploadTooLargeError(max_bytes, len(body))

                if not body:
                    raise DownloadFailedError("取得した内容が空でした。", url=current_url)
                return bytes(body)
        except httpx.TimeoutException as exc:
            raise DownloadFailedError("取得がタイムアウトしました。", url=current_url) from exc
        except httpx.HTTPError as exc:
            raise DownloadFailedError(
                f"取得に失敗しました: {type(exc).__name__}", url=current_url
            ) from exc

    raise DownloadFailedError(
        f"リダイレクトが {MAX_REDIRECTS} 回を超えました。", url=url, chain=visited
    )


def _stream_to_file(
    *,
    response: httpx.Response,
    destination: Path,
    max_bytes: int,
    source_url: str,
    original_url: str,
) -> DownloadResult:
    """受信しながらサイズ上限と ZIP らしさを検査する。"""
    destination.parent.mkdir(parents=True, exist_ok=True)

    written = 0
    head = b""

    with destination.open("wb") as handle:
        for chunk in response.iter_bytes(CHUNK_SIZE):
            if not chunk:
                continue

            if len(head) < 4:
                head += chunk[: 4 - len(head)]

            written += len(chunk)
            # **申告値ではなく実測で打ち切る。**
            if written > max_bytes:
                handle.close()
                destination.unlink(missing_ok=True)
                raise UploadTooLargeError(max_bytes, written)

            handle.write(chunk)

    if written == 0:
        destination.unlink(missing_ok=True)
        raise DownloadFailedError("取得した内容が空でした。", url=source_url)

    # Content-Type を信用せず先頭バイトで判定する（設計書 I-3）
    if not looks_like_zip(head):
        destination.unlink(missing_ok=True)
        raise ArchiveUnsafeError(
            "not_a_zip",
            "取得した内容が ZIP ファイルではありません。URL を確認してください。",
            content_type=response.headers.get("content-type"),
        )

    return DownloadResult(
        path=destination,
        url=original_url,
        final_url=source_url,
        byte_size=written,
        content_type=response.headers.get("content-type"),
        filename=_filename_from_url(source_url, response.headers.get("content-disposition")),
    )
