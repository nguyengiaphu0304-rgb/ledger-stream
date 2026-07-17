import json
from hashlib import sha256
from pathlib import Path

import pytest

from ledger_stream import (
    QuarantineConflictError,
    QuarantineCorruptionError,
    QuarantineItem,
    QuarantineLimitError,
    QuarantineLimits,
    QuarantineReason,
    WriteStage,
    persist_quarantine,
    read_quarantine,
)


def item(item_id: str, *, salt: str = "a") -> QuarantineItem:
    return QuarantineItem(
        item_id,
        QuarantineReason.LATE_EVENT,
        sha256(f"synthetic-{salt}".encode()).hexdigest(),
    )


def test_persistence_is_canonical_private_and_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "quarantine.jsonl"
    first = persist_quarantine(path, [item("mục-2", salt="2"), item("mục-1", salt="1")])
    original = path.read_bytes()
    second = persist_quarantine(path, [item("mục-1", salt="1"), item("mục-1", salt="1")])
    assert first.as_dict() == {
        "duplicates": 0,
        "inserted": 2,
        "persisted_bytes": len(original),
        "total_records": 2,
    }
    assert second.as_dict() == {
        "duplicates": 2,
        "inserted": 0,
        "persisted_bytes": len(original),
        "total_records": 2,
    }
    assert path.read_bytes() == original
    assert [value.item_id for value in read_quarantine(path)] == ["mục-1", "mục-2"]
    assert "account_ref" not in original.decode()
    assert "description" not in original.decode()


def test_conflicting_identity_fails_without_altering_file(tmp_path: Path) -> None:
    path = tmp_path / "quarantine.jsonl"
    persist_quarantine(path, [item("item-1")])
    original = path.read_bytes()
    with pytest.raises(QuarantineConflictError, match="conflicting"):
        persist_quarantine(path, [item("item-1", salt="changed")])
    assert path.read_bytes() == original


@pytest.mark.parametrize("stage", list(WriteStage))
def test_injected_failures_preserve_prior_bytes_and_clean_temp_files(
    tmp_path: Path, stage: WriteStage
) -> None:
    path = tmp_path / "quarantine.jsonl"
    persist_quarantine(path, [item("item-1")])
    original = path.read_bytes()

    def fail_at(current: WriteStage) -> None:
        if current is stage:
            raise OSError(f"synthetic failure at {stage}")

    with pytest.raises(OSError, match="synthetic failure"):
        persist_quarantine(path, [item("item-2", salt="2")], fault_injector=fail_at)
    assert path.read_bytes() == original
    assert list(tmp_path.glob(".quarantine.jsonl.*")) == []


@pytest.mark.parametrize(
    "row",
    [
        {"item_id": "x", "reason": "late_event", "content_hash": "0" * 64},
        {
            "schema_version": 2,
            "item_id": "x",
            "reason": "late_event",
            "content_hash": "0" * 64,
        },
        {
            "schema_version": 1,
            "item_id": "x",
            "reason": "unknown",
            "content_hash": "0" * 64,
        },
        {
            "schema_version": 1,
            "item_id": "x",
            "reason": "late_event",
            "content_hash": "invalid",
            "extra": True,
        },
    ],
)
def test_schema_corruption_fails_closed(tmp_path: Path, row: dict[str, object]) -> None:
    path = tmp_path / "quarantine.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(QuarantineCorruptionError):
        read_quarantine(path)


def test_truncated_duplicate_and_noncanonical_files_fail_closed(tmp_path: Path) -> None:
    path = tmp_path / "quarantine.jsonl"
    persist_quarantine(path, [item("item-1")])
    canonical = path.read_bytes()
    path.write_bytes(canonical.rstrip(b"\n"))
    with pytest.raises(QuarantineCorruptionError, match="truncated"):
        read_quarantine(path)
    path.write_bytes(canonical + canonical)
    with pytest.raises(QuarantineCorruptionError, match="duplicate"):
        read_quarantine(path)


def test_noncanonical_order_and_symlink_are_rejected(tmp_path: Path) -> None:
    first = tmp_path / "first.jsonl"
    second = tmp_path / "second.jsonl"
    persist_quarantine(first, [item("item-1")])
    persist_quarantine(second, [item("item-2", salt="2")])
    combined = tmp_path / "combined.jsonl"
    combined.write_bytes(second.read_bytes() + first.read_bytes())
    with pytest.raises(QuarantineCorruptionError, match="canonically ordered"):
        read_quarantine(combined)
    link = tmp_path / "link.jsonl"
    link.symlink_to(first)
    with pytest.raises(QuarantineCorruptionError, match="symbolic link"):
        read_quarantine(link)
    broken = tmp_path / "broken.jsonl"
    broken.symlink_to(tmp_path / "missing.jsonl")
    with pytest.raises(QuarantineCorruptionError, match="symbolic link"):
        read_quarantine(broken)


def test_limits_apply_before_replace(tmp_path: Path) -> None:
    path = tmp_path / "quarantine.jsonl"
    with pytest.raises(ValueError, match="positive"):
        QuarantineLimits(max_records=0)
    with pytest.raises(QuarantineLimitError, match="record"):
        persist_quarantine(
            path,
            [item("item-1"), item("item-2", salt="2")],
            limits=QuarantineLimits(max_records=1),
        )
    assert not path.exists()
    with pytest.raises(QuarantineLimitError, match="byte"):
        persist_quarantine(path, [item("item-1")], limits=QuarantineLimits(max_bytes=1))
    assert not path.exists()

    persist_quarantine(path, [item("item-1")])
    with pytest.raises(QuarantineLimitError, match="existing"):
        read_quarantine(path, limits=QuarantineLimits(max_bytes=1))


def test_empty_batch_does_not_create_file(tmp_path: Path) -> None:
    path = tmp_path / "quarantine.jsonl"
    metrics = persist_quarantine(path, [])
    assert metrics.as_dict() == {
        "duplicates": 0,
        "inserted": 0,
        "persisted_bytes": 0,
        "total_records": 0,
    }
    assert not path.exists()
