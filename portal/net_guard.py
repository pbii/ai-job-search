"""Central SSRF-safe HTTP URL validation and fetch transport for the portal."""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
from dataclasses import dataclass
from typing import Any, Iterable, Mapping
from urllib.parse import urljoin, urlsplit, urlunsplit

MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5
ALLOWED_PORTS = (80, 443)
BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".lan",
)


class UnsafeURLError(RuntimeError):
    """Raised when a URL or one of its redirects is not safe to fetch."""


@dataclass(frozen=True)
class SafeFetchResponse:
    status: int
    headers: dict[str, str]
    body: bytes
    final_url: str


def _is_public_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    # Explicitly cover shared/CGNAT and documentation/metadata ranges.
    blocked = (
        ipaddress.ip_network("100.64.0.0/10"),
        ipaddress.ip_network("169.254.0.0/16"),
        ipaddress.ip_network("192.0.0.0/24"),
        ipaddress.ip_network("198.18.0.0/15"),
        ipaddress.ip_network("fc00::/7"),
        ipaddress.ip_network("fe80::/10"),
    )
    return not any(ip in net for net in blocked if ip.version == net.version)


def _resolve(host: str, port: int, resolver) -> list[str]:
    infos = resolver(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for info in infos:
        try:
            addr = str(info[4][0])
        except (IndexError, TypeError):
            continue
        if addr not in addresses:
            addresses.append(addr)
    if not addresses:
        raise UnsafeURLError(f"Host {host!r} tidak memiliki alamat IP.")
    if not all(_is_public_ip(addr) for addr in addresses):
        raise UnsafeURLError(f"Host {host!r} mengarah ke alamat non-publik.")
    return addresses


def validate_public_url(
    url: str,
    *,
    resolve: bool = True,
    allow_unresolved: bool = False,
    resolver=None,
) -> list[str]:
    """Validate scheme/host/port and (optionally) every resolved IP address."""
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError as exc:
        raise UnsafeURLError("URL tidak valid.") from exc
    if parts.scheme not in {"http", "https"}:
        raise UnsafeURLError("Hanya URL http/https yang diizinkan.")
    if not parts.hostname:
        raise UnsafeURLError("URL tidak memiliki host.")
    if parts.username is not None or parts.password is not None:
        raise UnsafeURLError("URL dengan kredensial tidak diizinkan.")
    try:
        port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeURLError("Port URL tidak valid.") from exc
    if port not in ALLOWED_PORTS:
        raise UnsafeURLError("Port URL tidak diizinkan.")
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(tuple(suffix.rstrip(".") for suffix in BLOCKED_HOST_SUFFIXES)):
        raise UnsafeURLError("Host lokal/internal tidak diizinkan.")
    if host in {"metadata.google.internal", "metadata", "instance-data"}:
        raise UnsafeURLError("Host metadata cloud tidak diizinkan.")
    addresses: list[str] = []
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not _is_public_ip(host):
            raise UnsafeURLError("Alamat IP non-publik tidak diizinkan.")
        addresses = [host]
    elif resolve:
        resolver_fn = resolver or socket.getaddrinfo
        try:
            addresses = _resolve(host, port, resolver_fn)
        except socket.gaierror as exc:
            if not allow_unresolved:
                raise UnsafeURLError(f"Host {host!r} tidak dapat di-resolve.") from exc
            addresses = []
    return addresses


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, *, pinned_ip: str, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self):
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, *, pinned_ip: str, timeout: float, context: ssl.SSLContext):
        super().__init__(host, port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip

    def connect(self):
        raw = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def _request_once(
    url: str,
    headers: Mapping[str, str],
    timeout: float,
    max_bytes: int,
    resolver=None,
) -> tuple[SafeFetchResponse, str | None]:
    addresses = validate_public_url(url, resolve=True, resolver=resolver)
    parts = urlsplit(url)
    host = (parts.hostname or "").strip()
    port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
    pinned_ip = addresses[0]
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    req_headers = {str(k): str(v) for k, v in headers.items()}
    req_headers["Host"] = parts.netloc
    req_headers.setdefault("Connection", "close")
    if parts.scheme == "https":
        conn: http.client.HTTPConnection = _PinnedHTTPSConnection(
            host,
            port,
            pinned_ip=pinned_ip,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
    else:
        conn = _PinnedHTTPConnection(
            host,
            port,
            pinned_ip=pinned_ip,
            timeout=timeout,
        )
    try:
        conn.request("GET", path, headers=req_headers)
        resp = conn.getresponse()
        status = int(resp.status)
        resp_headers = {str(k).lower(): str(v) for k, v in resp.getheaders()}
        body = resp.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise UnsafeURLError("Ukuran respons melebihi batas.")
        location = resp_headers.get("location")
    finally:
        conn.close()
    return SafeFetchResponse(status, resp_headers, body, url), location


def safe_fetch(
    url: str,
    headers: Mapping[str, str] | None = None,
    *,
    timeout: float = 30.0,
    max_bytes: int = MAX_RESPONSE_BYTES,
    max_redirects: int = MAX_REDIRECTS,
    resolver=None,
) -> SafeFetchResponse:
    """Fetch a public URL hop-by-hop with DNS resolution, IP pinning and redirect checks."""
    current = str(url or "").strip()
    for redirect_count in range(max_redirects + 1):
        response, location = _request_once(
            current,
            headers or {},
            timeout,
            max_bytes,
            resolver=resolver,
        )
        if response.status in {301, 302, 303, 307, 308} and location:
            if redirect_count >= max_redirects:
                raise UnsafeURLError("Terlalu banyak redirect.")
            current = urljoin(current, location.strip())
            validate_public_url(current, resolve=True, resolver=resolver)
            continue
        return response
    raise UnsafeURLError("Terlalu banyak redirect.")
