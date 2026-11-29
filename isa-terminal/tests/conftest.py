import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

EXAMPLE_CONFIG = ROOT / "config.example.yaml" if (ROOT / "config.example.yaml").exists() else ROOT / "config.yaml"


def build_project(dest: Path, *, with_data: bool = True) -> Path:
    """A throwaway project directory built from the SHIPPED example files (never from a user's personal ones)."""
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy(EXAMPLE_CONFIG, dest / "config.yaml")
    shutil.copy(ROOT / "handbook.md", dest / "handbook.md")
    if with_data:
        (dest / "data").mkdir(exist_ok=True)
        for name in ("holdings", "contributions"):
            src = ROOT / "data" / f"{name}.example.csv"
            shutil.copy(src if src.exists() else ROOT / "data" / f"{name}.csv", dest / "data" / f"{name}.csv")
            if src.exists():                                   # the shipped layout: live files next to their .example.csv originals
                shutil.copy(src, dest / "data" / src.name)
    return dest


@pytest.fixture
def example_project(tmp_path):
    return build_project(tmp_path / "proj")
