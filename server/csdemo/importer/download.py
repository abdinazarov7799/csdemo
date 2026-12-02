"""Safe demo downloads: host allowlist (SSRF guard), resumable streaming, size cap.

Valve's replay servers (Google Cloud Storage behind replay<N>.valve.net) throttle
each connection and drop it every few MB, so downloads resume with HTTP Range
requests while bytes keep arriving.  FACEIT links are presigned Backblaze B2
URLs valid for ~5 minutes, so they must be started immediately.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import re
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from .config import DEFAULT_ALLOWED_HOST_PATTERNS, get_import_settings

log = logging.getLogger("csdemo.importer.download")

CHUNK = 1 << 20
USER_AGENT = "csdemo-importer/1.0"


class UrlNotAllowed(ValueError):
    pass


class DownloadError(RuntimeError):
    pass


class DemoGone(DownloadError):
    """The link expired or the demo was deleted (Valve keeps demos ~30 days; FACEIT links ~5 min)."""


@dataclass(frozen=True)
class CheckedUrl:
    url: str
    scheme: str
    host: str
    port: int
    path: str

    @property
    def display(self) -> str:
        """Host + path without the query string (signed URLs carry secrets)."""
        return f"{self.scheme}://{self.host}{'' if self.port in (80, 443) else f':{self.port}'}{self.path}"


def _extra_hosts() -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for item in get_import_settings().import_extra_hosts.split(","):
        item = item.strip().lower()
        if not item:
            continue
        host, _, port = item.rpartition(":") if re.search(r":\d+$", item) else (item, "", "")
        out[host] = int(port) if port else None
    return out


def _resolves_public(host: str, port: int) -> bool:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return True  # let the HTTP client report the DNS failure
    return all(ipaddress.ip_address(info[4][0]).is_global for info in infos)


def check_url(url: str, *, resolve: bool = True) -> CheckedUrl:
    """Validate a demo URL against the host allowlist.  Raises UrlNotAllowed."""
    url = url.strip()
    if len(url) > 4096:
        raise UrlNotAllowed("URL too long")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as e:
        raise UrlNotAllowed(f"invalid URL: {e}") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise UrlNotAllowed("only http(s) URLs are allowed")
    if parts.username or parts.password:
        raise UrlNotAllowed("credentials in URL are not allowed")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UrlNotAllowed("URL has no host")
    default_port = 443 if scheme == "https" else 80
    port = port or default_port

    extra = _extra_hosts()
    if host in extra:
        allowed_port = extra[host]
        if (allowed_port or default_port) != port:
            raise UrlNotAllowed(f"port {port} is not allowed for {host}")
    else:
        if not any(re.fullmatch(p, host) for p in DEFAULT_ALLOWED_HOST_PATTERNS):
            raise UrlNotAllowed(f"host {host} is not an allowed demo host (Valve / FACEIT CDNs)")
        if port != default_port:
            raise UrlNotAllowed("non-standard ports are not allowed")
        if resolve and not _resolves_public(host, port):
            raise UrlNotAllowed(f"host {host} resolves to a private address")
    return CheckedUrl(url=url, scheme=scheme, host=host, port=port, path=parts.path or "/")


def filename_from_url(checked: CheckedUrl) -> str:
    name = checked.path.rsplit("/", 1)[-1] or "demo.dem"
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[:200]


@dataclass
class DownloadResult:
    path: Path
    bytes: int
    sha256: str
    attempts: int
    headers: dict


def download(
    url: str,
    dest: Path,
    *,
    max_bytes: int,
    client: httpx.Client | None = None,
    on_progress: Callable[[int], None] | None = None,
    retry_delay_s: float = 3.0,
) -> DownloadResult:
    """Stream ``url`` to ``dest`` with Range resume.  Every redirect target is re-checked."""
    settings = get_import_settings()
    checked = check_url(url)
    own_client = client is None
    if client is None:
        client = httpx.Client(
            timeout=httpx.Timeout(settings.download_timeout_s, connect=20),
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )
    size = 0
    attempts = 0
    no_progress = 0
    redirects = 0
    headers_seen: dict = {}
    current = checked.url
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"")
        while True:
            attempts += 1
            before = size
            req_headers = {"Range": f"bytes={size}-"} if size else {}
            try:
                with client.stream("GET", current, headers=req_headers) as r:
                    if r.is_redirect:
                        loc = r.headers.get("location")
                        if not loc:
                            raise DownloadError("redirect without Location")
                        redirects += 1
                        if redirects > 10:
                            raise DownloadError("too many redirects")
                        current = check_url(urljoin(current, loc)).url
                        continue
                    if r.status_code in (401, 403, 404, 410) or (r.status_code == 502 and size == 0):
                        raise DemoGone(f"HTTP {r.status_code}: demo link expired or demo deleted")
                    if r.status_code == 416 and size:
                        break  # we already have everything
                    if r.status_code not in (200, 206):
                        raise DownloadError(f"HTTP {r.status_code}")
                    if r.status_code == 200 and size:
                        size = 0  # server ignored Range: start over
                        dest.write_bytes(b"")
                    headers_seen = dict(r.headers)
                    total = _expected_total(r, size)
                    with open(dest, "ab") as out:
                        for chunk in r.iter_bytes():
                            size += len(chunk)
                            if size > max_bytes:
                                raise DownloadError(f"demo larger than {max_bytes // (1024 * 1024)} MB")
                            out.write(chunk)
                            if on_progress:
                                on_progress(size)
                    if total is None or size >= total:
                        break
                    raise httpx.ReadError(f"connection closed at {size}/{total} bytes")
            except (httpx.TransportError, httpx.StreamError) as e:
                no_progress = 0 if size > before else no_progress + 1
                if no_progress >= settings.download_max_attempts:
                    raise DownloadError(f"download failed after {attempts} attempts: {e}") from e
                log.info("download interrupted at %s bytes (%s), resuming", size, e)
                time.sleep(retry_delay_s if size == before else 0)
                continue
        if size == 0:
            raise DownloadError("empty download")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    finally:
        if own_client:
            client.close()
    sha = hashlib.sha256()
    with open(dest, "rb") as f:
        while chunk := f.read(CHUNK):
            sha.update(chunk)
    return DownloadResult(path=dest, bytes=size, sha256=sha.hexdigest(), attempts=attempts, headers=headers_seen)


def _expected_total(r: httpx.Response, offset: int) -> int | None:
    if r.status_code == 206:
        m = re.match(r"bytes \d+-\d+/(\d+)", r.headers.get("content-range", ""))
        if m:
            return int(m.group(1))
    cl = r.headers.get("content-length")
    if cl and cl.isdigit() and "content-encoding" not in r.headers:
        return offset + int(cl) if r.status_code == 206 else int(cl)
    return None
