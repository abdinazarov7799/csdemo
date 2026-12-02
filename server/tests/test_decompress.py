import bz2
import gzip

import pytest
import zstandard

from csdemo.decompress import DEMO_MAGIC, InvalidDemoError, decompress_to, sniff

PAYLOAD = DEMO_MAGIC + b"\x00" * 1000 + b"demo body"


@pytest.mark.parametrize(
    "name,compress,kind",
    [
        ("a.dem", lambda b: b, "dem"),
        ("a.dem.gz", gzip.compress, "gz"),
        ("a.dem.bz2", bz2.compress, "bz2"),
        ("a.dem.zst", lambda b: zstandard.ZstdCompressor().compress(b), "zst"),
    ],
)
def test_roundtrip(tmp_path, name, compress, kind):
    src = tmp_path / name
    src.write_bytes(compress(PAYLOAD))
    assert sniff(src) == kind
    out = decompress_to(src, tmp_path / "out.dem")
    assert out.read_bytes() == PAYLOAD


def test_rejects_non_demo(tmp_path):
    src = tmp_path / "x.dem"
    src.write_bytes(b"HL2DEMO\x00 csgo demo")
    with pytest.raises(InvalidDemoError):
        decompress_to(src, tmp_path / "out.dem")
    gz = tmp_path / "x.dem.gz"
    gz.write_bytes(gzip.compress(b"not a demo"))
    with pytest.raises(InvalidDemoError):
        decompress_to(gz, tmp_path / "out2.dem")


def test_size_limit(tmp_path):
    src = tmp_path / "big.dem.gz"
    src.write_bytes(gzip.compress(DEMO_MAGIC + b"\x00" * 5_000_000))
    with pytest.raises(InvalidDemoError):
        decompress_to(src, tmp_path / "out.dem", max_bytes=1_000_000)
