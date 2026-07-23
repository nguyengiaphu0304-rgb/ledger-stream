import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from ledger_stream import (
    BackupStage,
    Direction,
    JournalEntry,
    LedgerEvent,
    MigrationConflictError,
    Money,
    Posting,
    QuarantineItem,
    QuarantineReason,
    SchemaMigrationStage,
    SQLiteConflictError,
    SQLiteSchemaError,
    SQLiteStore,
    SQLiteStoreError,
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


def journal_entry(
    entry_id: str,
    source_event_id: str,
    *,
    amount: str = "12.34",
    correction_of: str | None = None,
) -> JournalEntry:
    return JournalEntry(
        entry_id=entry_id,
        occurred_at=datetime(2026, 1, 2, 3, 5, tzinfo=UTC),
        source_event_ids=(source_event_id,),
        postings=(
            Posting("synthetic-cash", Direction.DEBIT, Money(Decimal(amount), "USD")),
            Posting("synthetic-revenue", Direction.CREDIT, Money(Decimal(amount), "USD")),
        ),
        correction_of=correction_of,
        correction_reason="Synthetic correction" if correction_of else None,
    )


def create_v1_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE events (
            event_id TEXT PRIMARY KEY, occurred_at TEXT NOT NULL, account_ref TEXT NOT NULL,
            amount TEXT NOT NULL, currency TEXT NOT NULL, description TEXT NOT NULL,
            content_hash TEXT NOT NULL
        );
        CREATE TABLE quarantine (
            item_id TEXT PRIMARY KEY, reason TEXT NOT NULL, content_hash TEXT NOT NULL
        );
        CREATE TABLE migrations (
            migration_id TEXT PRIMARY KEY, ledger_sha256 TEXT NOT NULL,
            quarantine_sha256 TEXT NOT NULL
        );
        PRAGMA user_version = 1;
        """
    )
    connection.close()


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
        "journal_entries_inserted": 0,
        "journal_entry_duplicates": 0,
        "quarantine_duplicates": 0,
        "quarantine_inserted": 2,
    }
    assert second.as_dict() == {
        "event_duplicates": 1,
        "events_inserted": 0,
        "journal_entries_inserted": 0,
        "journal_entry_duplicates": 0,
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
            entries=[journal_entry("entry-1", "event-1")],
            fault_injector=fail_at,
        )
    assert store.read_events() == ()
    assert store.read_journal() == ()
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
    connection.execute("PRAGMA user_version = 3")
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


def test_journal_round_trip_correction_lineage_and_redelivery(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "ledger.sqlite3")
    original = journal_entry("bút-toán-1", "event-1")
    correction = journal_entry("bút-toán-2", "event-2", amount="10.00", correction_of="bút-toán-1")
    first = store.apply(
        [event("event-1"), event("event-2")],
        [],
        entries=[correction, original],
    )
    replay = store.apply([], [], entries=[original, correction])
    assert first.journal_entries_inserted == 2
    assert first.journal_entry_duplicates == 0
    assert replay.journal_entries_inserted == 0
    assert replay.journal_entry_duplicates == 2
    assert store.read_journal() == (original, correction)


def test_journal_conflict_and_unknown_lineage_roll_back_batch(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "ledger.sqlite3")
    store.apply([event("event-1")], [], entries=[journal_entry("entry-1", "event-1")])
    with pytest.raises(SQLiteConflictError, match="journal identity"):
        store.apply(
            [event("event-new")],
            [quarantine("item-new")],
            entries=[journal_entry("entry-1", "event-1", amount="99.00")],
        )
    assert [value.event_id for value in store.read_events()] == ["event-1"]
    assert store.read_quarantine() == ()

    with pytest.raises(SQLiteConflictError, match="unknown source"):
        store.apply([], [], entries=[journal_entry("entry-2", "missing-event")])
    assert [value.entry_id for value in store.read_journal()] == ["entry-1"]


def test_missing_correction_target_and_corrupt_posting_fail_closed(tmp_path: Path) -> None:
    path = tmp_path / "ledger.sqlite3"
    store = SQLiteStore(path)
    with pytest.raises(SQLiteConflictError, match="relational constraint"):
        store.apply(
            [event("event-1")],
            [],
            entries=[journal_entry("entry-2", "event-1", correction_of="missing-entry")],
        )
    assert store.read_events() == ()
    assert store.read_journal() == ()

    entry = journal_entry("entry-1", "event-1")
    store.apply([event("event-1")], [], entries=[entry])
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE postings SET amount = '11.00' WHERE entry_id = 'entry-1' AND position = 0"
    )
    connection.commit()
    connection.close()
    with pytest.raises(SQLiteSchemaError):
        store.read_journal()


def test_schema_v1_upgrade_is_atomic_and_preserves_rows(tmp_path: Path) -> None:
    path = tmp_path / "ledger.sqlite3"
    value = event("event-1")
    item = quarantine("item-1")
    create_v1_database(path)
    connection = sqlite3.connect(path)
    connection.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            value.event_id,
            value.occurred_at.isoformat(),
            value.account_ref,
            value.money.canonical_amount(),
            value.money.currency,
            value.description,
            value.content_hash,
        ),
    )
    connection.execute(
        "INSERT INTO quarantine VALUES (?, ?, ?)",
        (item.item_id, item.reason.value, item.content_hash),
    )
    connection.commit()
    connection.close()

    store = SQLiteStore(path)
    assert store.read_events() == (value,)
    assert store.read_quarantine() == (item,)
    assert store.read_journal() == ()
    connection = sqlite3.connect(path)
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
    assert {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    } == {
        "entry_sources",
        "events",
        "journal_entries",
        "migrations",
        "postings",
        "quarantine",
    }
    connection.close()


def test_schema_v1_upgrade_failure_rolls_back_tables_and_version(tmp_path: Path) -> None:
    path = tmp_path / "ledger.sqlite3"
    create_v1_database(path)

    def fail_after_tables(stage: SchemaMigrationStage) -> None:
        assert stage is SchemaMigrationStage.AFTER_V2_TABLES
        raise OSError("synthetic schema migration failure")

    with pytest.raises(OSError, match="synthetic schema migration failure"):
        SQLiteStore(path, schema_fault_injector=fail_after_tables)

    connection = sqlite3.connect(path)
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
    assert {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    } == {"events", "migrations", "quarantine"}
    connection.close()


def test_data_quality_report_and_atomic_backup_recovery(tmp_path: Path) -> None:
    source = tmp_path / "ledger.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    store = SQLiteStore(source)
    entry = journal_entry("entry-1", "event-1")
    store.apply([event("event-1")], [quarantine("item-1")], entries=[entry])

    report = store.data_quality_report()
    assert report.as_dict() == {
        "events": 1,
        "foreign_key_violations": 0,
        "integrity_check": "ok",
        "journal_entries": 1,
        "logical_sha256": report.logical_sha256,
        "postings": 2,
        "quarantine_items": 1,
        "schema_version": 2,
    }
    assert len(report.logical_sha256) == 64
    assert store.backup_to(backup) == report
    restored = SQLiteStore(backup)
    assert restored.data_quality_report() == report
    assert restored.read_events() == store.read_events()
    assert restored.read_journal() == store.read_journal()
    assert restored.read_quarantine() == store.read_quarantine()


@pytest.mark.parametrize("stage", list(BackupStage))
def test_backup_failure_preserves_prior_destination(tmp_path: Path, stage: BackupStage) -> None:
    source = tmp_path / "ledger.sqlite3"
    destination = tmp_path / "backup.sqlite3"
    store = SQLiteStore(source)
    store.apply([event("event-1")], [], entries=[journal_entry("entry-1", "event-1")])
    destination.write_bytes(b"prior backup bytes")

    def fail_at(current: BackupStage) -> None:
        if current is stage:
            raise OSError("synthetic backup failure")

    with pytest.raises(OSError, match="synthetic backup failure"):
        store.backup_to(destination, fault_injector=fail_at)
    assert destination.read_bytes() == b"prior backup bytes"
    assert list(tmp_path.glob(".*.tmp")) == []


def test_backup_rejects_source_and_symlink_destination(tmp_path: Path) -> None:
    source = tmp_path / "ledger.sqlite3"
    store = SQLiteStore(source)
    with pytest.raises(SQLiteStoreError, match="differ"):
        store.backup_to(source)
    target = tmp_path / "target.sqlite3"
    target.write_bytes(b"target")
    link = tmp_path / "backup.sqlite3"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links are unavailable")
    with pytest.raises(SQLiteStoreError, match="symbolic link"):
        store.backup_to(link)


def test_data_quality_report_detects_corrupt_domain_rows(tmp_path: Path) -> None:
    path = tmp_path / "ledger.sqlite3"
    store = SQLiteStore(path)
    store.apply([event("event-1")], [], entries=[journal_entry("entry-1", "event-1")])
    connection = sqlite3.connect(path)
    connection.execute("UPDATE postings SET amount = '11.11' WHERE position = 0")
    connection.commit()
    connection.close()
    with pytest.raises(SQLiteSchemaError):
        store.data_quality_report()
