from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .journal import QuarantineItem, QuarantineReason


class QuarantinePersistenceError(RuntimeError):
    """Base class for failures that must not alter persisted quarantine state."""


class QuarantineCorruptionError(QuarantinePersistenceError):
    """Raised when the existing quarantine file violates its schema or integrity contract."""


class QuarantineConflictError(QuarantinePersistenceError):
    """Raised when an item identity is reused with different content."""


class QuarantineLimitError(QuarantinePersistenceError):
    """Raised when configured persistence limits would be exceeded."""


class WriteStage(StrEnum):
    AFTER_TEMP_CREATE = "after_temp_create"
    AFTER_FLUSH = "after_flush"
    BEFORE_REPLACE = "before_replace"


_HASH = re.compile(r"^[0-9a-f]{64}$")
_FIELDS = {"content_hash", "item_id", "reason", "schema_version"}


@dataclass(frozen=True, slots=True)
class QuarantineLimits:
    max_records: int = 10_000
    max_bytes: int = 4 * 1024 * 1024

    def __post_init__(self) -> None:
        if self.max_records <= 0 or self.max_bytes <= 0:
            raise ValueError("quarantine limits must be positive")


@dataclass(frozen=True, slots=True)
class QuarantineWriteMetrics:
    inserted: int
    duplicates: int
    total_records: int
    persisted_bytes: int

    def as_dict(self) -> dict[str, int]:
        return {
            "duplicates": self.duplicates,
            "inserted": self.inserted,
            "persisted_bytes": self.persisted_bytes,
            "total_records": self.total_records,
        }


_DEFAULT_LIMITS = QuarantineLimits()


def _identity(item: QuarantineItem) -> str:
    return item.item_id


def _validate_item(item: QuarantineItem) -> None:
    if not item.item_id or item.item_id != item.item_id.strip():
        raise QuarantineCorruptionError("quarantine item_id must be non-empty and canonical")
    if not isinstance(item.reason, QuarantineReason):
        raise QuarantineCorruptionError("unknown quarantine reason")
    if not _HASH.fullmatch(item.content_hash):
        raise QuarantineCorruptionError("quarantine content_hash must be lowercase SHA-256")


def _encode(items: Iterable[QuarantineItem]) -> bytes:
    lines = []
    for item in sorted(items, key=lambda value: (value.item_id, value.reason, value.content_hash)):
        _validate_item(item)
        row = {
            "content_hash": item.content_hash,
            "item_id": item.item_id,
            "reason": item.reason.value,
            "schema_version": 1,
        }
        lines.append(json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
    return (("\n".join(lines) + "\n") if lines else "").encode("utf-8")


def _decode_line(line: str) -> QuarantineItem:
    try:
        row = json.loads(line)
        if not isinstance(row, dict) or set(row) != _FIELDS:
            raise QuarantineCorruptionError("quarantine record fields do not match schema")
        if row["schema_version"] != 1:
            raise QuarantineCorruptionError("unsupported quarantine schema version")
        if not all(isinstance(row[field], str) for field in ("item_id", "reason", "content_hash")):
            raise QuarantineCorruptionError("quarantine record fields have invalid types")
        item = QuarantineItem(
            item_id=row["item_id"],
            reason=QuarantineReason(row["reason"]),
            content_hash=row["content_hash"],
        )
        _validate_item(item)
        return item
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise QuarantineCorruptionError("invalid quarantine record") from error


def read_quarantine(
    path: Path, *, limits: QuarantineLimits = _DEFAULT_LIMITS
) -> tuple[QuarantineItem, ...]:
    if path.is_symlink():
        raise QuarantineCorruptionError("quarantine path cannot be a symbolic link")
    if not path.exists():
        return ()
    if not path.is_file():
        raise QuarantineCorruptionError("quarantine path must be a regular file")
    size = path.stat().st_size
    if size > limits.max_bytes:
        raise QuarantineLimitError("existing quarantine file exceeds byte limit")
    raw = path.read_bytes()
    if raw and not raw.endswith(b"\n"):
        raise QuarantineCorruptionError("quarantine file has a truncated tail")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise QuarantineCorruptionError("quarantine file must be valid UTF-8") from error
    lines = text.splitlines()
    if len(lines) > limits.max_records:
        raise QuarantineLimitError("existing quarantine file exceeds record limit")
    if any(not line for line in lines):
        raise QuarantineCorruptionError("blank quarantine records are not allowed")
    items = tuple(_decode_line(line) for line in lines)
    if len({_identity(item) for item in items}) != len(items):
        raise QuarantineCorruptionError("duplicate item identity in quarantine file")
    if _encode(items) != raw:
        raise QuarantineCorruptionError("quarantine file is not canonically ordered")
    return items


def persist_quarantine(
    path: Path,
    incoming: Iterable[QuarantineItem],
    *,
    limits: QuarantineLimits = _DEFAULT_LIMITS,
    fault_injector: Callable[[WriteStage], None] | None = None,
) -> QuarantineWriteMetrics:
    existing = read_quarantine(path, limits=limits)
    by_id = {_identity(item): item for item in existing}
    inserted = 0
    duplicates = 0
    for item in incoming:
        _validate_item(item)
        identity = _identity(item)
        prior = by_id.get(identity)
        if prior is not None:
            if prior != item:
                raise QuarantineConflictError(f"conflicting quarantine identity: {identity}")
            duplicates += 1
            continue
        by_id[identity] = item
        inserted += 1
    encoded = _encode(by_id.values())
    if len(by_id) > limits.max_records:
        raise QuarantineLimitError("quarantine record limit exceeded")
    if len(encoded) > limits.max_bytes:
        raise QuarantineLimitError("quarantine byte limit exceeded")
    if inserted == 0:
        return QuarantineWriteMetrics(0, duplicates, len(existing), len(encoded))
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        if fault_injector is not None:
            fault_injector(WriteStage.AFTER_TEMP_CREATE)
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = -1
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
            if fault_injector is not None:
                fault_injector(WriteStage.AFTER_FLUSH)
        if fault_injector is not None:
            fault_injector(WriteStage.BEFORE_REPLACE)
        os.replace(temporary, path)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if os.path.exists(temporary):
            os.unlink(temporary)
    return QuarantineWriteMetrics(inserted, duplicates, len(by_id), len(encoded))
