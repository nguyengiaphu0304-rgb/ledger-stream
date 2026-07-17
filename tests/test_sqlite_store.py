import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from ledger_stream import (
    LedgerEvent,
    MigrationConflictError,
    Money,
    QuarantineItem,
    QuarantineReason,
    SQLiteConflictError,
    SQLiteSchemaError,
    SQLiteStore,
    TransactionStage,
    append_events,
    persist_quarantine,
)


def event(event_id: str, *, amount: str = "12.34") -> LedgerEvent:
    return LedgerEvent(
        event_id=event_id,
        occurred_at=datetime(2026, 1, 2, 3, 4, tzinfo=UTC),
        account_ref="synthetic-cash",
        money=Money(Decimal(amount), "USD"),
        description="Synthetic café fixture",
    )


def quarantine(item_id: str, *, salt: str = "a") -> QuarantineItem:
    return QuarantineItem(
        item_id=item_id,
        reason=QuarantineReason.LATE_EVENT,
        content_hash=sha256(f"synthetic-{salt}".encode()).hexdigest(),
    )


def test_transactional_apply_is_ordered_idempotent_and_private(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "ledger.sqlite3")
    first = store.apply(
        [event("sự-kiện-2"), event("sự-kiện-1")],
        [quarantine("mục-2", salt="2"), quarantine("mục-1", salt="1")],
    )
    second = store.apply([event("sự-kiện-1")], [quarantine("mục-1", salt="1")])
    assert first.as_dict() == {
        "event_duplicates": 0,
        "events_inserted": 2,
        "quarantine_duplicates": 0,
        "quarantine_inserted": 2,
    }
    assert second.as_dict() == {
        "event_duplicates": 1,
        "events_inserted": 0,
        "quarantine_duplicates": 1,
        "quarantine_inserted": 0,
    }
    assert [value.event_id for value in store.read_events()] == ["sự-kiện-1", "sự-kiện-2"]
    assert [value.item_id for value in store.read_quarantine()] == ["mục-1", "mục-2"]


def test_conflict_rolls_back_every_table(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "ledger.sqlite3")
    store.apply([event("event-1")], [quarantine("item-1")])
    with pytest.raises(SQLiteConflictError, match="event identity"):
        store.apply(
            [event("event-new"), event("event-1", amount="99.00")],
            [quarantine("item-new", salt="new")],
        )
    assert [value.event_id for value in store.read_events()] == ["event-1"]
    assert [value.item_id for value in store.read_quarantine()] == ["item-1"]


@pytest.mark.parametrize("stage", list(TransactionStage))
def test_injected_failure_rolls_back_all_changes(tmp_path: Path, stage: TransactionStage) -> None:
    store = SQLiteStore(tmp_path / "ledger.sqlite3")

    def fail_at(current: TransactionStage) -> None:
        if current is stage:
            raise OSError(f"synthetic failure at {stage}")

    with pytest.raises(OSError, match="synthetic failure"):
        store.apply(
            [event("event-1")],
            [quarantine("item-1")],
            fault_injector=fail_at,
        )
    assert store.read_events() == ()
    assert store.read_quarantine() == ()


def test_stored_hash_corruption_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "ledger.sqlite3"
    store = SQLiteStore(path)
    store.apply([event("event-1")], [])
    connection = sqlite3.connect(path)
    connection.execute("UPDATE events SET content_hash = ?", ("0" * 64,))
    connection.commit()
    connection.close()
    with pytest.raises(SQLiteConflictError, match="conflicting event"):
        store.apply([event("event-1")], [])
    with pytest.raises(SQLiteSchemaError, match="content hash"):
        store.read_events()

    invalid_amount = tmp_path / "invalid-amount.sqlite3"
    store = SQLiteStore(invalid_amount)
    store.apply([event("event-1")], [])
    connection = sqlite3.connect(invalid_amount)
    connection.execute("UPDATE events SET amount = 'not-decimal'")
    connection.commit()
    connection.close()
    with pytest.raises(SQLiteSchemaError, match="stored event validation"):
        store.read_events()


def test_schema_version_tables_and_symlinks_fail_closed(tmp_path: Path) -> None:
    unsupported = tmp_path / "unsupported.sqlite3"
    connection = sqlite3.connect(unsupported)
    connection.execute("PRAGMA user_version = 2")
    connection.close()
    with pytest.raises(SQLiteSchemaError, match="unsupported"):
        SQLiteStore(unsupported)

    unversioned = tmp_path / "unversioned.sqlite3"
    connection = sqlite3.connect(unversioned)
    connection.execute("CREATE TABLE unexpected (value TEXT)")
    connection.close()
    with pytest.raises(SQLiteSchemaError, match="unversioned"):
        SQLiteStore(unversioned)

    wrong_columns = tmp_path / "wrong-columns.sqlite3"
    connection = sqlite3.connect(wrong_columns)
    connection.execute("CREATE TABLE events (event_id TEXT PRIMARY KEY)")
    connection.execute("CREATE TABLE quarantine (item_id TEXT PRIMARY KEY)")
    connection.execute("CREATE TABLE migrations (migration_id TEXT PRIMARY KEY)")
    connection.execute("PRAGMA user_version = 1")
    connection.close()
    with pytest.raises(SQLiteSchemaError, match="columns"):
        SQLiteStore(wrong_columns)

    link = tmp_path / "linked.sqlite3"
    link.symlink_to(unsupported)
    with pytest.raises(SQLiteSchemaError, match="symbolic link"):
        SQLiteStore(link)


def test_jsonl_migration_is_fingerprinted_idempotent_and_drift_safe(tmp_path: Path) -> None:
    ledger_path = tmp_path / "ledger.jsonl"
    quarantine_path = tmp_path / "quarantine.jsonl"
    append_events(ledger_path, [event("event-1")])
    persist_quarantine(quarantine_path, [quarantine("item-1")])
    store = SQLiteStore(tmp_path / "ledger.sqlite3")

    first = store.migrate_jsonl(ledger_path, quarantine_path, migration_id="local-v1")
    replay = store.migrate_jsonl(ledger_path, quarantine_path, migration_id="local-v1")
    assert first.replayed is False
    assert first.metrics.events_inserted == 1
    assert first.metrics.quarantine_inserted == 1
    assert len(first.source_sha256) == 64
    assert replay.replayed is True
    assert replay.source_sha256 == first.source_sha256

    append_events(ledger_path, [event("event-2")])
    with pytest.raises(MigrationConflictError, match="source drift"):
        store.migrate_jsonl(ledger_path, quarantine_path, migration_id="local-v1")
    assert [value.event_id for value in store.read_events()] == ["event-1"]


def test_migration_conflict_does_not_record_partial_state(tmp_path: Path) -> None:
    ledger_path = tmp_path / "ledger.jsonl"
    quarantine_path = tmp_path / "quarantine.jsonl"
    append_events(ledger_path, [event("event-1", amount="99.00")])
    persist_quarantine(quarantine_path, [quarantine("item-new", salt="new")])
    store = SQLiteStore(tmp_path / "ledger.sqlite3")
    store.apply([event("event-1")], [])

    with pytest.raises(SQLiteConflictError):
        store.migrate_jsonl(ledger_path, quarantine_path, migration_id="conflict-v1")
    assert store.read_quarantine() == ()

    append_events(tmp_path / "empty-ledger.jsonl", [])
    result = store.migrate_jsonl(
        tmp_path / "empty-ledger.jsonl", quarantine_path, migration_id="conflict-v1"
    )
    assert result.replayed is False
    assert [value.item_id for value in store.read_quarantine()] == ["item-new"]
