from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from hashlib import sha256
from pathlib import Path

from .journal import Direction, JournalEntry, Posting, QuarantineItem, QuarantineReason
from .model import LedgerEvent, Money, ValidationError
from .quarantine import read_quarantine
from .store import read_ledger


class SQLiteStoreError(RuntimeError):
    """Base error for transactional storage failures."""


class SQLiteSchemaError(SQLiteStoreError):
    """Raised when an existing database does not match the supported schema contract."""


class SQLiteConflictError(SQLiteStoreError):
    """Raised when an immutable identity is reused with different content."""


class MigrationConflictError(SQLiteStoreError):
    """Raised when a migration identity is reused for different source bytes."""


class TransactionStage(StrEnum):
    AFTER_EVENTS = "after_events"
    AFTER_JOURNAL = "after_journal"
    AFTER_QUARANTINE = "after_quarantine"
    BEFORE_COMMIT = "before_commit"


class SchemaMigrationStage(StrEnum):
    AFTER_V2_TABLES = "after_v2_tables"


class BackupStage(StrEnum):
    AFTER_COPY = "after_copy"
    BEFORE_REPLACE = "before_replace"


@dataclass(frozen=True, slots=True)
class TransactionMetrics:
    events_inserted: int
    event_duplicates: int
    journal_entries_inserted: int
    journal_entry_duplicates: int
    quarantine_inserted: int
    quarantine_duplicates: int

    def as_dict(self) -> dict[str, int]:
        return {
            "event_duplicates": self.event_duplicates,
            "events_inserted": self.events_inserted,
            "journal_entries_inserted": self.journal_entries_inserted,
            "journal_entry_duplicates": self.journal_entry_duplicates,
            "quarantine_duplicates": self.quarantine_duplicates,
            "quarantine_inserted": self.quarantine_inserted,
        }


@dataclass(frozen=True, slots=True)
class MigrationResult:
    migration_id: str
    replayed: bool
    source_sha256: str
    metrics: TransactionMetrics


@dataclass(frozen=True, slots=True)
class DataQualityReport:
    schema_version: int
    events: int
    journal_entries: int
    postings: int
    quarantine_items: int
    integrity_check: str
    foreign_key_violations: int
    logical_sha256: str

    def as_dict(self) -> dict[str, int | str]:
        return {
            "events": self.events,
            "foreign_key_violations": self.foreign_key_violations,
            "integrity_check": self.integrity_check,
            "journal_entries": self.journal_entries,
            "logical_sha256": self.logical_sha256,
            "postings": self.postings,
            "quarantine_items": self.quarantine_items,
            "schema_version": self.schema_version,
        }


_SCHEMA_VERSION = 2
_HASH_LENGTH = 64
_TABLE_COLUMNS_V1 = {
    "events": (
        "event_id",
        "occurred_at",
        "account_ref",
        "amount",
        "currency",
        "description",
        "content_hash",
    ),
    "migrations": ("migration_id", "ledger_sha256", "quarantine_sha256"),
    "quarantine": ("item_id", "reason", "content_hash"),
}
_TABLE_COLUMNS = {
    **_TABLE_COLUMNS_V1,
    "entry_sources": ("entry_id", "position", "event_id"),
    "journal_entries": (
        "entry_id",
        "occurred_at",
        "correction_of",
        "correction_reason",
        "content_hash",
    ),
    "postings": ("entry_id", "position", "account_ref", "direction", "amount", "currency"),
}


def _validate_event(event: LedgerEvent) -> None:
    if not event.event_id or event.event_id != event.event_id.strip():
        raise ValidationError("event_id must be non-empty and canonical")
    if event.occurred_at.tzinfo is None:
        raise ValidationError("event occurred_at must be timezone-aware")
    if not event.account_ref or event.account_ref != event.account_ref.strip():
        raise ValidationError("account_ref must be non-empty and canonical")
    if not isinstance(event.description, str):
        raise ValidationError("description must be text")


def _validate_quarantine(item: QuarantineItem) -> None:
    if not item.item_id or item.item_id != item.item_id.strip():
        raise ValidationError("quarantine item_id must be non-empty and canonical")
    if not isinstance(item.reason, QuarantineReason):
        raise ValidationError("unknown quarantine reason")
    if len(item.content_hash) != _HASH_LENGTH or any(
        character not in "0123456789abcdef" for character in item.content_hash
    ):
        raise ValidationError("quarantine content_hash must be lowercase SHA-256")


def _source_bytes(path: Path, *, max_bytes: int = 8 * 1024 * 1024) -> bytes:
    if path.is_symlink():
        raise SQLiteStoreError("migration source cannot be a symbolic link")
    if not path.exists():
        return b""
    if not path.is_file():
        raise SQLiteStoreError("migration source must be a regular file")
    if path.stat().st_size > max_bytes:
        raise SQLiteStoreError("migration source exceeds byte limit")
    return path.read_bytes()


class SQLiteStore:
    """Transactional adapter for events, journals, and quarantine evidence."""

    def __init__(
        self,
        path: Path,
        *,
        schema_fault_injector: Callable[[SchemaMigrationStage], None] | None = None,
    ) -> None:
        self.path = path
        self._schema_fault_injector = schema_fault_injector
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        if self.path.is_symlink():
            raise SQLiteSchemaError("database path cannot be a symbolic link")
        if self.path.exists() and not self.path.is_file():
            raise SQLiteSchemaError("database path must be a regular file")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if version == 0 and tables:
                raise SQLiteSchemaError("unversioned database contains existing tables")
            if version not in (0, 1, _SCHEMA_VERSION):
                raise SQLiteSchemaError(f"unsupported database schema version: {version}")
            if version == 0:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    self._create_v1_tables(connection)
                    self._create_v2_tables(connection)
                    if self._schema_fault_injector is not None:
                        self._schema_fault_injector(SchemaMigrationStage.AFTER_V2_TABLES)
                    connection.execute("PRAGMA user_version = 2")
                    connection.commit()
                except Exception:
                    connection.rollback()
                    raise
            elif version == 1:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    self._validate_tables(connection, tables, _TABLE_COLUMNS_V1, version=1)
                    self._create_v2_tables(connection)
                    if self._schema_fault_injector is not None:
                        self._schema_fault_injector(SchemaMigrationStage.AFTER_V2_TABLES)
                    connection.execute("PRAGMA user_version = 2")
                    connection.commit()
                except Exception:
                    connection.rollback()
                    raise
            else:
                self._validate_tables(connection, tables, _TABLE_COLUMNS, version=2)
        except sqlite3.DatabaseError as error:
            raise SQLiteSchemaError("database schema validation failed") from error
        finally:
            connection.close()

    @staticmethod
    def _create_v1_tables(connection: sqlite3.Connection) -> None:
        connection.execute(
            """CREATE TABLE events (
                            event_id TEXT PRIMARY KEY,
                            occurred_at TEXT NOT NULL,
                            account_ref TEXT NOT NULL,
                            amount TEXT NOT NULL,
                            currency TEXT NOT NULL,
                            description TEXT NOT NULL,
                            content_hash TEXT NOT NULL
                        )"""
        )
        connection.execute(
            """CREATE TABLE quarantine (
                            item_id TEXT PRIMARY KEY,
                            reason TEXT NOT NULL,
                            content_hash TEXT NOT NULL
                        )"""
        )
        connection.execute(
            """CREATE TABLE migrations (
                            migration_id TEXT PRIMARY KEY,
                            ledger_sha256 TEXT NOT NULL,
                            quarantine_sha256 TEXT NOT NULL
                        )"""
        )

    @staticmethod
    def _create_v2_tables(connection: sqlite3.Connection) -> None:
        connection.execute(
            """CREATE TABLE journal_entries (
                entry_id TEXT PRIMARY KEY,
                occurred_at TEXT NOT NULL,
                correction_of TEXT,
                correction_reason TEXT,
                content_hash TEXT NOT NULL,
                FOREIGN KEY (correction_of) REFERENCES journal_entries(entry_id)
                    DEFERRABLE INITIALLY DEFERRED
            )"""
        )
        connection.execute(
            """CREATE TABLE entry_sources (
                entry_id TEXT NOT NULL,
                position INTEGER NOT NULL,
                event_id TEXT NOT NULL,
                PRIMARY KEY (entry_id, position),
                UNIQUE (entry_id, event_id),
                FOREIGN KEY (entry_id) REFERENCES journal_entries(entry_id),
                FOREIGN KEY (event_id) REFERENCES events(event_id)
            )"""
        )
        connection.execute(
            """CREATE TABLE postings (
                entry_id TEXT NOT NULL,
                position INTEGER NOT NULL,
                account_ref TEXT NOT NULL,
                direction TEXT NOT NULL,
                amount TEXT NOT NULL,
                currency TEXT NOT NULL,
                PRIMARY KEY (entry_id, position),
                UNIQUE (entry_id, account_ref, direction),
                FOREIGN KEY (entry_id) REFERENCES journal_entries(entry_id)
            )"""
        )

    @staticmethod
    def _validate_tables(
        connection: sqlite3.Connection,
        tables: set[str],
        contract: dict[str, tuple[str, ...]],
        *,
        version: int,
    ) -> None:
        if tables != set(contract):
            raise SQLiteSchemaError(f"database tables do not match schema version {version}")
        for table, expected in contract.items():
            actual = tuple(row[1] for row in connection.execute(f"PRAGMA table_info({table})"))
            if actual != expected:
                raise SQLiteSchemaError(
                    f"database columns do not match schema version {version}: {table}"
                )

    @staticmethod
    def _write_events(
        connection: sqlite3.Connection, events: Iterable[LedgerEvent]
    ) -> tuple[int, int]:
        inserted = 0
        duplicates = 0
        for event in events:
            _validate_event(event)
            prior = connection.execute(
                """SELECT occurred_at, account_ref, amount, currency, description, content_hash
                FROM events WHERE event_id = ?""",
                (event.event_id,),
            ).fetchone()
            if prior is not None:
                stored = (
                    prior["occurred_at"],
                    prior["account_ref"],
                    prior["amount"],
                    prior["currency"],
                    prior["description"],
                    prior["content_hash"],
                )
                expected = (
                    event.occurred_at.isoformat(),
                    event.account_ref,
                    event.money.canonical_amount(),
                    event.money.currency,
                    event.description,
                    event.content_hash,
                )
                if stored != expected:
                    raise SQLiteConflictError(f"conflicting event identity: {event.event_id}")
                duplicates += 1
                continue
            connection.execute(
                """INSERT INTO events
                (event_id, occurred_at, account_ref, amount, currency, description, content_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    event.event_id,
                    event.occurred_at.isoformat(),
                    event.account_ref,
                    event.money.canonical_amount(),
                    event.money.currency,
                    event.description,
                    event.content_hash,
                ),
            )
            inserted += 1
        return inserted, duplicates

    @staticmethod
    def _write_quarantine(
        connection: sqlite3.Connection, items: Iterable[QuarantineItem]
    ) -> tuple[int, int]:
        inserted = 0
        duplicates = 0
        for item in items:
            _validate_quarantine(item)
            prior = connection.execute(
                "SELECT reason, content_hash FROM quarantine WHERE item_id = ?", (item.item_id,)
            ).fetchone()
            if prior is not None:
                if (prior["reason"], prior["content_hash"]) != (
                    item.reason.value,
                    item.content_hash,
                ):
                    raise SQLiteConflictError(f"conflicting quarantine identity: {item.item_id}")
                duplicates += 1
                continue
            connection.execute(
                "INSERT INTO quarantine (item_id, reason, content_hash) VALUES (?, ?, ?)",
                (item.item_id, item.reason.value, item.content_hash),
            )
            inserted += 1
        return inserted, duplicates

    @staticmethod
    def _read_journal_entry(connection: sqlite3.Connection, entry_id: str) -> JournalEntry | None:
        row = connection.execute(
            "SELECT * FROM journal_entries WHERE entry_id = ?", (entry_id,)
        ).fetchone()
        if row is None:
            return None
        source_ids = tuple(
            value["event_id"]
            for value in connection.execute(
                "SELECT event_id FROM entry_sources WHERE entry_id = ? ORDER BY position",
                (entry_id,),
            )
        )
        postings = tuple(
            Posting(
                account_ref=value["account_ref"],
                direction=Direction(value["direction"]),
                money=Money(Decimal(value["amount"]), value["currency"]),
            )
            for value in connection.execute(
                "SELECT * FROM postings WHERE entry_id = ? ORDER BY position", (entry_id,)
            )
        )
        entry = JournalEntry(
            entry_id=row["entry_id"],
            occurred_at=datetime.fromisoformat(row["occurred_at"]),
            source_event_ids=source_ids,
            postings=postings,
            correction_of=row["correction_of"],
            correction_reason=row["correction_reason"],
        )
        if entry.content_hash != row["content_hash"]:
            raise SQLiteSchemaError("stored journal content hash mismatch")
        return entry

    @classmethod
    def _write_journal(
        cls, connection: sqlite3.Connection, entries: Iterable[JournalEntry]
    ) -> tuple[int, int]:
        inserted = 0
        duplicates = 0
        for entry in entries:
            prior = cls._read_journal_entry(connection, entry.entry_id)
            if prior is not None:
                if prior != entry:
                    raise SQLiteConflictError(f"conflicting journal identity: {entry.entry_id}")
                duplicates += 1
                continue
            known_events = {
                row["event_id"]
                for row in connection.execute(
                    f"SELECT event_id FROM events WHERE event_id IN "
                    f"({','.join('?' for _ in entry.source_event_ids)})",
                    entry.source_event_ids,
                )
            }
            if known_events != set(entry.source_event_ids):
                raise SQLiteConflictError(f"unknown source event for journal: {entry.entry_id}")
            connection.execute(
                """INSERT INTO journal_entries
                (entry_id, occurred_at, correction_of, correction_reason, content_hash)
                VALUES (?, ?, ?, ?, ?)""",
                (
                    entry.entry_id,
                    entry.occurred_at.isoformat(),
                    entry.correction_of,
                    entry.correction_reason,
                    entry.content_hash,
                ),
            )
            connection.executemany(
                "INSERT INTO entry_sources (entry_id, position, event_id) VALUES (?, ?, ?)",
                (
                    (entry.entry_id, position, event_id)
                    for position, event_id in enumerate(entry.source_event_ids)
                ),
            )
            connection.executemany(
                """INSERT INTO postings
                (entry_id, position, account_ref, direction, amount, currency)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    (
                        entry.entry_id,
                        position,
                        posting.account_ref,
                        posting.direction.value,
                        posting.money.canonical_amount(),
                        posting.money.currency,
                    )
                    for position, posting in enumerate(entry.postings)
                ),
            )
            inserted += 1
        return inserted, duplicates

    def apply(
        self,
        events: Iterable[LedgerEvent],
        quarantine: Iterable[QuarantineItem],
        *,
        entries: Iterable[JournalEntry] = (),
        fault_injector: Callable[[TransactionStage], None] | None = None,
    ) -> TransactionMetrics:
        event_values = tuple(events)
        entry_values = tuple(entries)
        quarantine_values = tuple(quarantine)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            event_counts = self._write_events(connection, event_values)
            if fault_injector is not None:
                fault_injector(TransactionStage.AFTER_EVENTS)
            journal_counts = self._write_journal(connection, entry_values)
            if fault_injector is not None:
                fault_injector(TransactionStage.AFTER_JOURNAL)
            quarantine_counts = self._write_quarantine(connection, quarantine_values)
            if fault_injector is not None:
                fault_injector(TransactionStage.AFTER_QUARANTINE)
                fault_injector(TransactionStage.BEFORE_COMMIT)
            connection.commit()
            return TransactionMetrics(
                event_counts[0],
                event_counts[1],
                journal_counts[0],
                journal_counts[1],
                quarantine_counts[0],
                quarantine_counts[1],
            )
        except sqlite3.IntegrityError as error:
            connection.rollback()
            raise SQLiteConflictError("journal relational constraint failed") from error
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def read_journal(self) -> tuple[JournalEntry, ...]:
        connection = self._connect()
        try:
            entry_ids = tuple(
                row["entry_id"]
                for row in connection.execute(
                    "SELECT entry_id FROM journal_entries ORDER BY entry_id"
                )
            )
            entries = tuple(self._read_journal_entry(connection, value) for value in entry_ids)
            if any(entry is None for entry in entries):
                raise SQLiteSchemaError("stored journal entry disappeared while reading")
            return tuple(entry for entry in entries if entry is not None)
        except (
            sqlite3.DatabaseError,
            InvalidOperation,
            TypeError,
            ValueError,
        ) as error:
            raise SQLiteSchemaError("stored journal validation failed") from error
        finally:
            connection.close()

    def read_events(self) -> tuple[LedgerEvent, ...]:
        connection = self._connect()
        try:
            values: list[LedgerEvent] = []
            for row in connection.execute("SELECT * FROM events ORDER BY event_id"):
                event = LedgerEvent(
                    event_id=row["event_id"],
                    occurred_at=datetime.fromisoformat(row["occurred_at"]),
                    account_ref=row["account_ref"],
                    money=Money(Decimal(row["amount"]), row["currency"]),
                    description=row["description"],
                )
                _validate_event(event)
                if event.content_hash != row["content_hash"]:
                    raise SQLiteSchemaError("stored event content hash mismatch")
                values.append(event)
            return tuple(values)
        except (sqlite3.DatabaseError, InvalidOperation, TypeError, ValueError) as error:
            raise SQLiteSchemaError("stored event validation failed") from error
        finally:
            connection.close()

    def read_quarantine(self) -> tuple[QuarantineItem, ...]:
        connection = self._connect()
        try:
            values = tuple(
                QuarantineItem(
                    item_id=row["item_id"],
                    reason=QuarantineReason(row["reason"]),
                    content_hash=row["content_hash"],
                )
                for row in connection.execute("SELECT * FROM quarantine ORDER BY item_id")
            )
            for item in values:
                _validate_quarantine(item)
            return values
        except (sqlite3.DatabaseError, ValueError) as error:
            raise SQLiteSchemaError("stored quarantine validation failed") from error
        finally:
            connection.close()

    def data_quality_report(self) -> DataQualityReport:
        """Validate relational and domain integrity without exposing transaction payloads."""
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            integrity_rows = tuple(
                str(row[0]) for row in connection.execute("PRAGMA integrity_check")
            )
            if integrity_rows != ("ok",):
                raise SQLiteSchemaError("database integrity check failed")
            foreign_key_violations = tuple(connection.execute("PRAGMA foreign_key_check"))
            if foreign_key_violations:
                raise SQLiteSchemaError("database foreign-key integrity check failed")
            counts = {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in ("events", "journal_entries", "postings", "quarantine")
            }
            hashes = {
                "events": tuple(
                    row[0]
                    for row in connection.execute(
                        "SELECT content_hash FROM events ORDER BY event_id"
                    )
                ),
                "journal_entries": tuple(
                    row[0]
                    for row in connection.execute(
                        "SELECT content_hash FROM journal_entries ORDER BY entry_id"
                    )
                ),
                "quarantine": tuple(
                    row[0]
                    for row in connection.execute(
                        "SELECT content_hash FROM quarantine ORDER BY item_id"
                    )
                ),
            }
            logical_sha256 = sha256(
                json.dumps(hashes, separators=(",", ":"), sort_keys=True).encode("utf-8")
            ).hexdigest()
            connection.rollback()
        except sqlite3.DatabaseError as error:
            connection.rollback()
            raise SQLiteSchemaError("database quality validation failed") from error
        finally:
            connection.close()

        # Domain reads independently verify Decimal values, hashes, ordering and journal balance.
        events = self.read_events()
        entries = self.read_journal()
        quarantine = self.read_quarantine()
        if (len(events), len(entries), len(quarantine)) != (
            counts["events"],
            counts["journal_entries"],
            counts["quarantine"],
        ):
            raise SQLiteSchemaError("database changed during quality validation")
        return DataQualityReport(
            schema_version=_SCHEMA_VERSION,
            events=counts["events"],
            journal_entries=counts["journal_entries"],
            postings=counts["postings"],
            quarantine_items=counts["quarantine"],
            integrity_check="ok",
            foreign_key_violations=len(foreign_key_violations),
            logical_sha256=logical_sha256,
        )

    def backup_to(
        self,
        destination: Path,
        *,
        fault_injector: Callable[[BackupStage], None] | None = None,
    ) -> DataQualityReport:
        """Create and validate an atomic local backup.

        Any prior destination remains unchanged when a pre-replace operation fails.
        """
        if destination == self.path:
            raise SQLiteStoreError("backup destination must differ from source database")
        if destination.is_symlink():
            raise SQLiteStoreError("backup destination cannot be a symbolic link")
        if destination.exists() and not destination.is_file():
            raise SQLiteStoreError("backup destination must be a regular file")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.parent / f".{destination.name}.{os.getpid()}.tmp"
        if temporary.exists() or temporary.is_symlink():
            raise SQLiteStoreError("backup temporary path already exists")
        source = self._connect()
        target: sqlite3.Connection | None = None
        try:
            target = sqlite3.connect(temporary)
            source.backup(target)
            target.commit()
            target.close()
            target = None
            with temporary.open("rb") as handle:
                os.fsync(handle.fileno())
            if fault_injector is not None:
                fault_injector(BackupStage.AFTER_COPY)
            report = SQLiteStore(temporary).data_quality_report()
            if fault_injector is not None:
                fault_injector(BackupStage.BEFORE_REPLACE)
            if destination.is_symlink():
                raise SQLiteStoreError("backup destination became a symbolic link")
            os.replace(temporary, destination)
            directory_fd = os.open(destination.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            return report
        finally:
            source.close()
            if target is not None:
                target.close()
            temporary.unlink(missing_ok=True)

    def migrate_jsonl(
        self, ledger_path: Path, quarantine_path: Path, *, migration_id: str
    ) -> MigrationResult:
        if not migration_id or migration_id != migration_id.strip():
            raise ValueError("migration_id must be non-empty and canonical")
        ledger_bytes = _source_bytes(ledger_path)
        quarantine_bytes = _source_bytes(quarantine_path)
        ledger_hash = sha256(ledger_bytes).hexdigest()
        quarantine_hash = sha256(quarantine_bytes).hexdigest()
        source_hash = sha256((ledger_hash + quarantine_hash).encode()).hexdigest()
        events = read_ledger(ledger_path)
        items = read_quarantine(quarantine_path)
        if ledger_bytes != _source_bytes(ledger_path) or quarantine_bytes != _source_bytes(
            quarantine_path
        ):
            raise SQLiteStoreError("migration source changed while being read")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute(
                "SELECT ledger_sha256, quarantine_sha256 FROM migrations WHERE migration_id = ?",
                (migration_id,),
            ).fetchone()
            if prior is not None:
                if (prior["ledger_sha256"], prior["quarantine_sha256"]) != (
                    ledger_hash,
                    quarantine_hash,
                ):
                    raise MigrationConflictError(
                        f"migration source drift for identity: {migration_id}"
                    )
                connection.rollback()
                return MigrationResult(
                    migration_id,
                    True,
                    source_hash,
                    TransactionMetrics(0, 0, 0, 0, 0, 0),
                )
            event_counts = self._write_events(connection, events)
            quarantine_counts = self._write_quarantine(connection, items)
            connection.execute(
                "INSERT INTO migrations VALUES (?, ?, ?)",
                (migration_id, ledger_hash, quarantine_hash),
            )
            connection.commit()
            return MigrationResult(
                migration_id,
                False,
                source_hash,
                TransactionMetrics(
                    event_counts[0],
                    event_counts[1],
                    0,
                    0,
                    quarantine_counts[0],
                    quarantine_counts[1],
                ),
            )
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
