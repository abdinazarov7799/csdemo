import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Tests run without Steam login and without Redis unless a test opts in.
os.environ.setdefault("CSDEMO_AUTH_DISABLED", "true")
os.environ.pop("CSDEMO_REDIS_URL", None)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def demo_files() -> list[Path]:
    d = os.environ.get("CSDEMO_TEST_DEMOS")
    if not d or not Path(d).is_dir():
        return []
    pats = ("*.dem", "*.dem.gz", "*.dem.zst", "*.dem.bz2")
    return sorted({p for pat in pats for p in Path(d).glob(pat)})
