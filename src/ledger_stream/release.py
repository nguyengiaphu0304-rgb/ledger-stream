from __future__ import annotations

import email
import json
import re
import tarfile
import zipfile
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath


class ReleaseVerificationError(ValueError):
    """Raised when built release artifacts violate the distribution contract."""


_WHEEL = re.compile(r"^ledger_stream-(?P<version>[0-9]+\.[0-9]+\.[0-9]+)-py3-none-any\.whl$")
_SDIST = re.compile(r"^ledger_stream-(?P<version>[0-9]+\.[0-9]+\.[0-9]+)\.tar\.gz$")


@dataclass(frozen=True, slots=True)
class VerifiedArtifacts:
    version: str
    wheel: Path
    sdist: Path
    checksums: Path


def _safe_member(name: str) -> None:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or not path.parts:
        raise ReleaseVerificationError(f"unsafe archive member: {name}")


def _wheel_metadata(wheel: Path) -> tuple[str, str]:
    try:
        with zipfile.ZipFile(wheel) as archive:
            infos = archive.infolist()
            if not infos:
                raise ReleaseVerificationError("wheel is empty")
            for info in infos:
                _safe_member(info.filename)
                unix_mode = info.external_attr >> 16
                if unix_mode and (unix_mode & 0o170000) not in (0, 0o100000, 0o040000):
                    raise ReleaseVerificationError("wheel contains a non-regular member")
            metadata_names = [
                info.filename for info in infos if info.filename.endswith(".dist-info/METADATA")
            ]
            if len(metadata_names) != 1:
                raise ReleaseVerificationError("wheel must contain exactly one METADATA file")
            metadata = email.message_from_bytes(archive.read(metadata_names[0]))
    except (OSError, zipfile.BadZipFile, KeyError) as error:
        raise ReleaseVerificationError("wheel cannot be inspected") from error
    return str(metadata["Name"]), str(metadata["Version"])


def _verify_sdist(sdist: Path, version: str) -> None:
    expected_root = f"ledger_stream-{version}"
    try:
        with tarfile.open(sdist, mode="r:gz") as archive:
            members = archive.getmembers()
            if not members:
                raise ReleaseVerificationError("sdist is empty")
            for member in members:
                _safe_member(member.name)
                if member.name.split("/", 1)[0] != expected_root:
                    raise ReleaseVerificationError("sdist contains an unexpected root directory")
                if not (member.isfile() or member.isdir()):
                    raise ReleaseVerificationError("sdist contains a non-regular member")
    except (OSError, tarfile.TarError) as error:
        raise ReleaseVerificationError("sdist cannot be inspected") from error


def _digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def write_checksums(dist: Path) -> Path:
    archives = sorted(path for path in dist.iterdir() if path.name != "SHA256SUMS")
    if len(archives) != 2 or any(not path.is_file() or path.is_symlink() for path in archives):
        raise ReleaseVerificationError("dist must contain exactly two regular archives")
    checksum_path = dist / "SHA256SUMS"
    checksum_path.write_text(
        "".join(f"{_digest(path)}  {path.name}\n" for path in archives),
        encoding="ascii",
    )
    return checksum_path


def verify_release_artifacts(dist: Path, *, expected_version: str) -> VerifiedArtifacts:
    if dist.is_symlink() or not dist.is_dir():
        raise ReleaseVerificationError("dist must be a regular directory")
    files = {path.name: path for path in dist.iterdir()}
    if len(files) != 3 or "SHA256SUMS" not in files:
        raise ReleaseVerificationError("dist must contain wheel, sdist, and SHA256SUMS only")
    if any(path.is_symlink() or not path.is_file() for path in files.values()):
        raise ReleaseVerificationError("release artifacts must be regular files")
    wheels = [path for name, path in files.items() if _WHEEL.fullmatch(name)]
    sdists = [path for name, path in files.items() if _SDIST.fullmatch(name)]
    if len(wheels) != 1 or len(sdists) != 1:
        raise ReleaseVerificationError("dist filenames do not match the release contract")
    wheel_match = _WHEEL.fullmatch(wheels[0].name)
    sdist_match = _SDIST.fullmatch(sdists[0].name)
    assert wheel_match is not None and sdist_match is not None
    if wheel_match["version"] != expected_version or sdist_match["version"] != expected_version:
        raise ReleaseVerificationError("artifact filename version mismatch")
    name, metadata_version = _wheel_metadata(wheels[0])
    if name != "ledger-stream" or metadata_version != expected_version:
        raise ReleaseVerificationError("wheel metadata name or version mismatch")
    _verify_sdist(sdists[0], expected_version)
    expected_lines = {
        f"{_digest(wheels[0])}  {wheels[0].name}",
        f"{_digest(sdists[0])}  {sdists[0].name}",
    }
    try:
        checksum_lines = set(files["SHA256SUMS"].read_text(encoding="ascii").splitlines())
    except (OSError, UnicodeDecodeError) as error:
        raise ReleaseVerificationError("SHA256SUMS is not valid ASCII") from error
    if checksum_lines != expected_lines:
        raise ReleaseVerificationError("release checksum mismatch")
    return VerifiedArtifacts(expected_version, wheels[0], sdists[0], files["SHA256SUMS"])


def artifact_manifest(artifacts: VerifiedArtifacts) -> str:
    document = {
        "artifacts": {
            artifacts.sdist.name: _digest(artifacts.sdist),
            artifacts.wheel.name: _digest(artifacts.wheel),
        },
        "package": "ledger-stream",
        "schema_version": "ledger-stream.release-artifacts.v1",
        "version": artifacts.version,
    }
    return json.dumps(document, indent=2, sort_keys=True) + "\n"
