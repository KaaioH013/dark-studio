import socket
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.research.fetch import SafeUrlFetcher
from src.research.url_safety import UrlSafetyError, validate_url_for_fetch


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/resource",
    ],
)
def test_reject_disallowed_schemes(url: str):
    with pytest.raises(UrlSafetyError) as exc:
        validate_url_for_fetch(url)
    assert exc.value.code == "SCHEME_NOT_ALLOWED"


@pytest.mark.parametrize(
    "url",
    [
        "http://user:pass@example.com/path",
        "https://admin:secret@example.com/",
    ],
)
def test_reject_userinfo_credentials(url: str):
    with pytest.raises(UrlSafetyError) as exc:
        validate_url_for_fetch(url)
    assert exc.value.code == "USERINFO_NOT_ALLOWED"


def test_reject_nonstandard_port():
    with pytest.raises(UrlSafetyError) as exc:
        validate_url_for_fetch("http://example.com:8080/article")
    assert exc.value.code == "PORT_NOT_ALLOWED"


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/secret",
        "http://127.0.0.1/admin",
        "http://10.0.0.1/internal",
        "http://192.168.1.50/local",
        "http://172.16.0.1/local",
    ],
)
def test_reject_localhost_and_private_ips(url: str):
    with pytest.raises(UrlSafetyError) as exc:
        validate_url_for_fetch(url)
    assert exc.value.code in {"HOST_BLOCKED", "IP_BLOCKED"}


def test_reject_metadata_ip():
    with pytest.raises(UrlSafetyError) as exc:
        validate_url_for_fetch("http://169.254.169.254/latest/meta-data/")
    assert exc.value.code == "IP_BLOCKED"


@pytest.mark.asyncio
async def test_safe_url_fetcher_uses_trust_env_false():
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.headers = {"content-type": "text/html"}

    async def _iter_bytes():
        yield b"<html><body>ok</body></html>"

    mock_response.aiter_bytes = _iter_bytes
    mock_response.aclose = AsyncMock()

    mock_stream_cm = MagicMock()
    mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_response)
    mock_stream_cm.__aexit__ = AsyncMock(return_value=None)

    mock_client = AsyncMock()
    mock_client.stream = MagicMock(return_value=mock_stream_cm)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("src.research.fetch.httpx.AsyncClient", return_value=mock_client) as client_cls:
        with patch(
            "src.research.fetch.validate_url_for_fetch",
            return_value=("http://example.com", ["93.184.216.34"]),
        ):
            fetcher = SafeUrlFetcher(timeout_s=1.0, max_bytes=1024, max_redirects=0)
            result = await fetcher.fetch("http://example.com")

    assert result.error_code is None
    client_cls.assert_called_once()
    assert client_cls.call_args.kwargs["trust_env"] is False
    assert client_cls.call_args.kwargs["follow_redirects"] is False
    mock_client.stream.assert_called()


def test_validate_rejects_private_ipv4_from_dns(monkeypatch):
    def fake_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        if family == socket.AF_INET:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 0))]
        if family == socket.AF_INET6:
            return []
        return []

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    with pytest.raises(UrlSafetyError) as exc:
        validate_url_for_fetch("http://rebind-target.example/path")
    assert exc.value.code == "IP_BLOCKED"


def test_validate_rejects_private_ipv6_from_dns(monkeypatch):
    def fake_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        if family == socket.AF_INET6:
            return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fc00::1", 0, 0, 0))]
        if family == socket.AF_INET:
            return []
        return []

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    with pytest.raises(UrlSafetyError) as exc:
        validate_url_for_fetch("http://ipv6-private.example/path")
    assert exc.value.code == "IP_BLOCKED"


def test_validate_rejects_ipv4_mapped_loopback_from_aaaa(monkeypatch):
    def fake_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        if family == socket.AF_INET6:
            return [
                (
                    socket.AF_INET6,
                    socket.SOCK_STREAM,
                    6,
                    "",
                    ("::ffff:127.0.0.1", 0, 0, 0),
                )
            ]
        if family == socket.AF_INET:
            return []
        return []

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    with pytest.raises(UrlSafetyError) as exc:
        validate_url_for_fetch("http://mapped-loopback.example/path")
    assert exc.value.code == "IP_BLOCKED"
