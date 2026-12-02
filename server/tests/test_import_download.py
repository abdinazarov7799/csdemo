import random

import pytest

from csdemo.importer import config as icfg
from csdemo.importer.download import DemoGone, DownloadError, UrlNotAllowed, check_url, download
from tests.mock_steam import MockSteam


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    icfg.get_import_settings.cache_clear()
    yield
    icfg.get_import_settings.cache_clear()


@pytest.mark.parametrize(
    "url",
    [
        "http://replay129.valve.net/730/003638895521671676017_1102521424.dem.bz2",
        "https://demos-us-east.backblaze.faceit-cdn.net/cs2/1-abc.dem.zst",
        "https://s3.us-east-005.backblazeb2.com/demos/cs2/1-abc.dem.zst?X-Amz-Signature=abc",
    ],
)
def test_allowed_hosts(url):
    assert check_url(url, resolve=False).host


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/730/1_2.dem.bz2",
        "http://localhost:8000/api/health",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
        "ftp://replay1.valve.net/x",
        "http://replay1.valve.net.evil.com/x.dem.bz2",
        "http://evilreplay1.valve.net/x",
        "http://replay1.valve.net:8080/x.dem.bz2",
        "http://user:pw@replay1.valve.net/x.dem.bz2",
        "https://faceit-cdn.net.attacker.io/cs2/x.dem.zst",
        "https://www.faceit.com/api/download/v2/demos/download-url",
        "gopher://replay1.valve.net/",
        "http://[::1]/x",
    ],
)
def test_blocked_urls(url):
    with pytest.raises(UrlNotAllowed):
        check_url(url, resolve=False)


def test_extra_hosts_with_port(monkeypatch):
    monkeypatch.setenv("CSDEMO_IMPORT_EXTRA_HOSTS", "127.0.0.1:8899, mirror.lan")
    assert check_url("http://127.0.0.1:8899/a.dem.bz2").port == 8899
    assert check_url("http://mirror.lan/a.dem").host == "mirror.lan"
    with pytest.raises(UrlNotAllowed):
        check_url("http://127.0.0.1:8900/a.dem.bz2")


def test_display_strips_query():
    c = check_url("https://s3.us-east-005.backblazeb2.com/b/cs2/x.dem.zst?X-Amz-Signature=secret", resolve=False)
    assert "secret" not in c.display and c.display.endswith("/cs2/x.dem.zst")


@pytest.fixture
def mock(monkeypatch):
    with MockSteam() as m:
        monkeypatch.setenv("CSDEMO_IMPORT_EXTRA_HOSTS", f"127.0.0.1:{m.port}")
        yield m


def test_download_resumes_after_dropped_connections(mock, tmp_path):
    body = b"BZh9" + random.Random(1).randbytes(1_000_000)
    mock.files["/730/0001_2.dem.bz2"] = body
    mock.drop_every = 100_000  # Valve's CDN closes connections every few MB
    res = download(f"{mock.base}/730/0001_2.dem.bz2", tmp_path / "d", max_bytes=10**8, retry_delay_s=0)
    assert (tmp_path / "d").read_bytes() == body
    assert res.bytes == len(body) and res.attempts > 1


def test_download_size_cap(mock, tmp_path):
    mock.files["/big.dem"] = b"x" * 3_000_000
    with pytest.raises(DownloadError, match="larger"):
        download(f"{mock.base}/big.dem", tmp_path / "d", max_bytes=1_000_000, retry_delay_s=0)
    assert not (tmp_path / "d").exists()


def test_download_expired_link(mock, tmp_path):
    with pytest.raises(DemoGone):
        download(f"{mock.base}/missing.dem.bz2", tmp_path / "d", max_bytes=10**6, retry_delay_s=0)


def test_redirect_to_disallowed_host_is_blocked(tmp_path, monkeypatch):
    import httpx

    def handler(request):
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/secret"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlNotAllowed):
        download("http://replay1.valve.net/730/1_2.dem.bz2", tmp_path / "d", max_bytes=10**6, client=client)
