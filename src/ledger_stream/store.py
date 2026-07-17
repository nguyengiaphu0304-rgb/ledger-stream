from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from .model import LedgerEvent, Money


class LedgerCorruptionError(RuntimeError):
    """Raised when stored records are malformed or internally inconsistent."""


@dataclass(frozen=True, slots=True)
class AppendResult:
    inserted: int
    duplicates: int


def _decode(line: str) -> LedgerEvent:
    try:
        row = json.loads(line)
        event = LedgerEvent(
            row["event_id"],
            datetime.fromisoformat(row["occurred_at"]),
            row["account_ref"],
            Money(Decimal(row["amount"]), row["currency"]),
            row["description"],
        )
        if row["content_hash"] != event.content_hash:
            raise LedgerCorruptionError("stored content hash mismatch")
        return event
    except (KeyError, ValueError, json.JSONDecodeError) as error:
        raise LedgerCorruptionError("invalid ledger record") from error


def read_ledger(path: Path) -> tuple[LedgerEvent, ...]:
    if not path.exists():
        return ()
    events = tuple(_decode(line) for line in path.read_text(encoding="utf-8").splitlines() if line)
    if len({event.event_id for event in events}) != len(events):
        raise LedgerCorruptionError("duplicate event IDs in ledger")
    return events


def append_events(path: Path, incoming: Iterable[LedgerEvent]) -> AppendResult:
    existing = read_ledger(path)
    by_id = {event.event_id: event for event in existing}
    inserted: list[LedgerEvent] = []
    duplicates = 0
    for event in incoming:
        prior = by_id.get(event.event_id)
        if prior is not None:
            if prior.content_hash != event.content_hash:
                raise LedgerCorruptionError(f"conflicting reuse of event ID: {event.event_id}")
            duplicates += 1
            continue
        by_id[event.event_id] = event
        inserted.append(event)
    if not inserted:
        return AppendResult(0, duplicates)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            for event in (*existing, *inserted):
                row = {**event.canonical(), "content_hash": event.content_hash}
                payload = json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
                handle.write(payload + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return AppendResult(len(inserted), duplicates)
