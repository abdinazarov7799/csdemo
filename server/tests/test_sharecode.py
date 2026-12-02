import pytest

from csdemo.importer import sharecode

# Known vectors from csgo-sharecode (akiver, MIT) and globaloffensive-sharecode READMEs.
VECTORS = [
    ("CSGO-GADqf-jjyJ8-cSP2r-smZRo-TO2xK", 3230642215713767580, 3230647599455273103, 55788),
    ("CSGO-vGqmL-vb2x2-nTQtU-e9dco-qWHzN", 3354591898827227340, 3354598500191961136, 7780),
]


@pytest.mark.parametrize("code,match_id,outcome_id,token", VECTORS)
def test_decode_known_vectors(code, match_id, outcome_id, token):
    d = sharecode.decode(code)
    assert (d.match_id, d.outcome_id, d.token) == (match_id, outcome_id, token)


@pytest.mark.parametrize("code,match_id,outcome_id,token", VECTORS)
def test_encode_known_vectors(code, match_id, outcome_id, token):
    assert sharecode.encode(match_id, outcome_id, token) == code


def test_encode_truncates_tv_port_to_16_bits():
    # csgo-sharecode README encodes tvPort 599906796 -> same code as token 55788
    assert sharecode.encode(3230642215713767580, 3230647599455273103, 599906796) == VECTORS[0][0]


@pytest.mark.parametrize(
    "vals", [(0, 0, 0), (1, 2, 3), (2**64 - 1, 2**64 - 1, 65535), (3638895521671676017, 3638901437266296867, 1102)]
)
def test_roundtrip(vals):
    code = sharecode.encode(*vals)
    assert sharecode.SHARE_CODE_RE.match(code)
    d = sharecode.decode(code)
    assert (d.match_id, d.outcome_id, d.token) == vals


def test_normalize_accepts_links_and_missing_dashes():
    c = VECTORS[0][0]
    assert sharecode.normalize(f"  {c}  ") == c
    assert sharecode.normalize(c.replace("-", "")) == c
    link = f"steam://rungame/730/76561202255233023/+csgo_download_match%20{c}"
    assert sharecode.normalize(link) == c


@pytest.mark.parametrize("bad", ["", "CSGO-", "CSGO-00000-aaaaa-aaaaa-aaaaa-aaaaa", "hello", "CSGO-GADqf-jjyJ8-cSP2r-smZRo"])
def test_invalid(bad):
    assert not sharecode.is_valid(bad)
    with pytest.raises(sharecode.InvalidShareCode):
        sharecode.decode(bad)
