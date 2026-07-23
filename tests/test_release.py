import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from ledger_stream.release import (
    ReleaseVerificationError,
    verify_release_artifacts,
    write_checksums,
)


def _dist(root: Path, *, unsafe_wheel: bool = False) -> Path:
    dist = root / "dist"
    dist.mkdir(parents=True)
    wheel = dist / "ledger_stream-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(
            "ledger_stream-1.0.0.dist-info/METADATA",
            "Metadata-Version: 2.4\nName: ledger-stream\nVersion: 1.0.0\n",
        )
        archive.writestr("../escape.py" if unsafe_wheel else "ledger_stream/__init__.py", "")
    sdist = dist / "ledger_stream-1.0.0.tar.gz"
    with tarfile.open(sdist, "w:gz") as archive:
        content = b"[project]\nname='ledger-stream'\nversion='1.0.0'\n"
        info = tarfile.TarInfo("ledger_stream-1.0.0/pyproject.toml")
        info.size = len(content)
        archive.addfile(info, io.BytesIO(content))
    return dist


def test_release_artifacts_verify_names_metadata_archives_and_checksums(tmp_path: Path) -> None:
    dist = _dist(tmp_path)
    write_checksums(dist)
    verified = verify_release_artifacts(dist, expected_version="1.0.0")
    assert verified.version == "1.0.0"
    assert verified.wheel.name == "ledger_stream-1.0.0-py3-none-any.whl"
    assert verified.sdist.name == "ledger_stream-1.0.0.tar.gz"


def test_release_rejects_hash_drift_and_extra_artifacts(tmp_path: Path) -> None:
    dist = _dist(tmp_path)
    write_checksums(dist)
    (dist / "ledger_stream-1.0.0.tar.gz").write_bytes(b"tampered")
    with pytest.raises(ReleaseVerificationError):
        verify_release_artifacts(dist, expected_version="1.0.0")

    dist = _dist(tmp_path / "extra")
    write_checksums(dist)
    (dist / "unexpected.whl").write_bytes(b"unexpected")
    with pytest.raises(ReleaseVerificationError, match="wheel, sdist"):
        verify_release_artifacts(dist, expected_version="1.0.0")


def test_release_rejects_unsafe_member_and_version_drift(tmp_path: Path) -> None:
    dist = _dist(tmp_path, unsafe_wheel=True)
    write_checksums(dist)
    with pytest.raises(ReleaseVerificationError, match="unsafe archive"):
        verify_release_artifacts(dist, expected_version="1.0.0")

    dist = _dist(tmp_path / "version")
    write_checksums(dist)
    with pytest.raises(ReleaseVerificationError, match="version mismatch"):
        verify_release_artifacts(dist, expected_version="2.0.0")
