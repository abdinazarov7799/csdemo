"""Download the real-demo regression set listed in MANIFEST.txt.

Usage: python fetch.py <target_dir>
Then run the suite with CSDEMO_TEST_DEMOS=<target_dir>.
Re-run after every CS2 update to catch parser regressions (owner's rule).
"""
import gzip
import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

GITLAB_RAW = "https://gitlab.com/akiver/cs-demos/-/raw/main/"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    target = Path(sys.argv[1])
    target.mkdir(parents=True, exist_ok=True)
    manifest = Path(__file__).with_name("MANIFEST.txt")
    bad = 0
    for line in manifest.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, digest, src = line.split()
        dest = target / name
        if dest.exists() and sha256(dest) == digest:
            print(f"ok      {name}")
            continue
        url = src if src.startswith("http") else GITLAB_RAW + src
        print(f"fetch   {name} <- {url}")
        tmp = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(url) as r, tmp.open("wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        if sha256(tmp) != digest:
            print(f"MISMATCH {name} (source changed?)")
            bad += 1
        tmp.replace(dest)
    # gzip copy used by the decompression test
    src = target / "laihoe_test_demo.dem"
    gz = target / "laihoe_test_demo_copy.dem.gz"
    if src.exists() and not gz.exists():
        with src.open("rb") as i, gzip.open(gz, "wb") as o:
            shutil.copyfileobj(i, o)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
