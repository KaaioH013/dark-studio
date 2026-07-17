"""SSRF-safe URL validation and normalization for outbound fetches.

DNS rebinding residual risk
---------------------------
Pre-connect validation resolves the hostname and rejects private/reserved
addresses, but a malicious or compromised DNS server could return public IPs
during validation and later point the same hostname to a private address before
the TCP connection completes (classic DNS rebinding). This module mitigates
common SSRF vectors but does **not** eliminate rebinding without additional
infrastructure controls (e.g. pinning resolved IPs on connect, isolated fetch
sidecars, or network namespaces).
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
from urllib.parse import urlencode, urljoin, urlparse, urlunparse

import idna

ALLOWED_SCHEMES = frozenset({"http", "https"})
ALLOWED_PORTS = frozenset({80, 443})
BLOCKED_HOSTS = frozenset({"localhost"})
BLOCKED_HOST_SUFFIXES = (".local",)
METADATA_IP = ipaddress.ip_address("169.254.169.254")

# Hostnames that look like IPv4 in alternative encodings (decimal, hex, octal, etc.)
_IPV4_ALT_RE = re.compile(
    r"^(?:"
    r"(?:0x[0-9a-f]+|"  # hex
    r"0[0-7]+|"  # octal with leading 0
    r"\d+\.\d+\.\d+\.\d+|"
    r"\d+|"  # pure decimal (e.g. 2130706433)
    r"\[?[0-9a-f:]+\]?)"  # IPv6-ish
    r")$",
    re.IGNORECASE,
)


class UrlSafetyError(ValueError):
    """Raised when a URL fails SSRF validation."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def normalize_url(url: str) -> str:
    """Normalize a URL for deduplication hashing (scheme/host lowercase, default ports dropped)."""
    parsed = urlparse(url.strip())
    if not parsed.scheme or not parsed.netloc:
        raise UrlSafetyError("INVALID_URL", f"Malformed URL: {url!r}")

    scheme = parsed.scheme.lower()
    host, port = _split_host_port(parsed.netloc, scheme)
    host = _normalize_host(host)

    if port is None:
        netloc = host
    else:
        netloc = f"{host}:{port}"

    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    query = urlencode(sorted(_parse_qsl(parsed.query))) if parsed.query else ""
    normalized = urlunparse((scheme, netloc, path, "", query, ""))
    return normalized


def url_hash(normalized: str) -> str:
    """Return SHA-256 hex digest of a normalized URL."""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def validate_url_for_fetch(url: str) -> tuple[str, list[str]]:
    """Validate and normalize *url* for safe HTTP fetching.

    Returns ``(normalized_url, resolved_ips)`` where *resolved_ips* lists every
    unique A/AAAA address returned by DNS for the hostname.

    Raises:
        UrlSafetyError: if the URL is blocked or resolves to unsafe addresses.
    """
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()

    if scheme not in ALLOWED_SCHEMES:
        raise UrlSafetyError("SCHEME_NOT_ALLOWED", f"Scheme not allowed: {scheme!r}")

    if not parsed.netloc:
        raise UrlSafetyError("INVALID_URL", f"Missing host in URL: {url!r}")

    if parsed.username or parsed.password:
        raise UrlSafetyError("USERINFO_NOT_ALLOWED", "URLs with embedded credentials are blocked")

    host, port = _split_host_port(parsed.netloc, scheme)
    host = _normalize_host(host)

    if port is not None and port not in ALLOWED_PORTS:
        raise UrlSafetyError("PORT_NOT_ALLOWED", f"Port not allowed: {port}")

    _assert_host_allowed(host)

    resolved_ips = _resolve_and_validate_ips(host)
    normalized = normalize_url(url)
    return normalized, resolved_ips


def _parse_qsl(query: str) -> list[tuple[str, str]]:
    from urllib.parse import parse_qsl

    return parse_qsl(query, keep_blank_values=True)


def _default_port_for_scheme(scheme: str) -> int:
    return 443 if scheme == "https" else 80


def _split_host_port(netloc: str, scheme: str) -> tuple[str, int | None]:
    """Return (host, port). Port is None only when omitted or equal to scheme default.

    Non-default but allowed combinations (http:443, https:80) keep an explicit port
    so normalization never silently changes the requested destination.
    """
    if netloc.startswith("["):
        end = netloc.find("]")
        if end == -1:
            raise UrlSafetyError("INVALID_URL", f"Malformed IPv6 host in netloc: {netloc!r}")
        host = netloc[1:end]
        rest = netloc[end + 1 :]
        if rest.startswith(":"):
            port = int(rest[1:])
        else:
            port = None
    elif ":" in netloc:
        host, port_str = netloc.rsplit(":", 1)
        port = int(port_str)
    else:
        host = netloc
        port = None

    default_port = _default_port_for_scheme(scheme)
    if port is None or port == default_port:
        return host, None
    return host, port


def _normalize_host(host: str) -> str:
    host = host.strip().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]

    if _looks_like_ip_literal(host):
        addr = _parse_ip_literal(host)
        return str(addr)

    try:
        return idna.encode(host.lower()).decode("ascii")
    except idna.IDNAError as exc:
        raise UrlSafetyError("INVALID_HOST", f"Invalid hostname: {host!r}") from exc


def _looks_like_ip_literal(host: str) -> bool:
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if ":" in host:
        return True
    if _IPV4_ALT_RE.match(host):
        return True
    return False


def _parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    host = host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]

    if re.fullmatch(r"\d+", host):
        value = int(host)
        if value > 0xFFFFFFFF:
            raise UrlSafetyError("INVALID_IP", f"Decimal IP out of range: {host!r}")
        packed = value.to_bytes(4, "big")
        return ipaddress.IPv4Address(packed)

    if re.fullmatch(r"0x[0-9a-f]+", host, re.IGNORECASE):
        value = int(host, 16)
        if value > 0xFFFFFFFF:
            raise UrlSafetyError("INVALID_IP", f"Hex IP out of range: {host!r}")
        return ipaddress.IPv4Address(value.to_bytes(4, "big"))

    if re.fullmatch(r"0[0-7]+", host):
        value = int(host, 8)
        if value > 0xFFFFFFFF:
            raise UrlSafetyError("INVALID_IP", f"Octal IP out of range: {host!r}")
        return ipaddress.IPv4Address(value.to_bytes(4, "big"))

    if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", host):
        parts = host.split(".")
        if any(len(p) > 1 and p.startswith("0") for p in parts):
            raise UrlSafetyError("INVALID_IP", f"Ambiguous IPv4 encoding: {host!r}")
        return ipaddress.IPv4Address(host)

    try:
        return ipaddress.ip_address(host)
    except ValueError as exc:
        raise UrlSafetyError("INVALID_IP", f"Invalid IP address: {host!r}") from exc


def _assert_host_allowed(host: str) -> None:
    lower = host.lower()
    if lower in BLOCKED_HOSTS:
        raise UrlSafetyError("HOST_BLOCKED", f"Blocked host: {host!r}")

    for suffix in BLOCKED_HOST_SUFFIXES:
        if lower == suffix.lstrip(".") or lower.endswith(suffix):
            raise UrlSafetyError("HOST_BLOCKED", f"Blocked host suffix: {host!r}")

    if lower == "metadata.google.internal":
        raise UrlSafetyError("HOST_BLOCKED", f"Blocked metadata host: {host!r}")

    if _looks_like_ip_literal(host):
        addr = _parse_ip_literal(host)
        _assert_ip_allowed(addr)


def _resolve_and_validate_ips(host: str) -> list[str]:
    if _looks_like_ip_literal(host):
        addr = _parse_ip_literal(host)
        _assert_ip_allowed(addr)
        return [str(addr)]

    seen: set[str] = set()
    ordered: list[str] = []
    resolution_errors: list[str] = []

    # A and AAAA lookups are independent: failure in one family must not
    # block a valid answer from the other.
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            infos = socket.getaddrinfo(host, None, family, socket.SOCK_STREAM)
        except socket.gaierror as exc:
            resolution_errors.append(f"{family.name}:{exc}")
            continue

        for info in infos:
            sockaddr = info[4]
            ip_str = sockaddr[0]
            if ip_str in seen:
                continue
            seen.add(ip_str)
            addr = ipaddress.ip_address(ip_str)
            _assert_ip_allowed(addr)
            ordered.append(str(addr))

    if not ordered:
        detail = "; ".join(resolution_errors) if resolution_errors else "no records"
        raise UrlSafetyError(
            "DNS_RESOLUTION_FAILED",
            f"No usable A/AAAA records for {host!r} ({detail})",
        )

    return ordered


def _assert_ip_allowed(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if addr == METADATA_IP:
        raise UrlSafetyError("IP_BLOCKED", f"Blocked metadata address: {addr}")

    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            mapped = addr.ipv4_mapped
            if mapped.is_private or mapped.is_loopback or mapped.is_link_local or mapped.is_reserved:
                raise UrlSafetyError("IP_BLOCKED", f"Blocked IPv4-mapped address: {addr}")

    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        raise UrlSafetyError("IP_BLOCKED", f"Blocked IP address: {addr}")


def resolve_redirect_url(base_url: str, location: str) -> str:
    """Resolve a redirect Location header relative to *base_url*."""
    return urljoin(base_url, location.strip())
