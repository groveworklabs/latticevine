import shutil
from pathlib import Path

import pytest
from verifier_replies import accept

from latticevine import parcel_desk

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def pinned_clone() -> Path:
    """The pinned parcel-desk release that `make setup` clones; never skipped."""
    clone = ROOT / ".parcel-desk"
    assert clone.is_dir(), f"no parcel-desk clone at {clone}: run `make setup`"
    parcel_desk.verify(clone)
    return clone


@pytest.fixture
def own_clone(pinned_clone: Path, tmp_path: Path) -> Path:
    """A copy of the pinned clone, .git included, that a test may change."""
    copy = tmp_path / "parcel-desk"
    shutil.copytree(pinned_clone, copy, symlinks=True)
    return copy


@pytest.fixture
def checkout(pinned_clone: Path, tmp_path: Path) -> Path:
    destination = tmp_path / "app"
    parcel_desk.checkout(pinned_clone, destination)
    return destination


@pytest.fixture
def ledger(tmp_path: Path) -> Path:
    ledger = tmp_path / "ledger"
    accept(ledger)
    return ledger
