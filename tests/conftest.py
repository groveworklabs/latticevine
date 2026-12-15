from pathlib import Path

import pytest

from latticevine import parcel_desk

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def pinned_clone() -> Path:
    """The pinned parcel-desk release that `make setup` clones; never skipped."""
    clone = ROOT / ".parcel-desk"
    assert clone.is_dir(), f"no parcel-desk clone at {clone}: run `make setup`"
    parcel_desk.verify(clone)
    return clone
