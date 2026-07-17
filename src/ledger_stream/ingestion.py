from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256

from .model import LedgerEvent, Money, ValidationError


class IngestionError(ValueError):
    """Raised when a batch violates its declared contract."""


HEADERS = ("event_id", "occurred_at", "account_ref", "amount", "currency", "description")


@dataclass(frozen=True, slots=True)
class BatchProvenance:
    source_url: str
    license_note: str
    retrieved_at: datetime
    schema_version: int
    sha256: str


def _validate_provenance(raw: bytes, value: BatchProvenance, now: datetime) -> None:
    if not value.source_url.startswith("https://"):
        raise IngestionError("source_url must use HTTPS")
    if not value.license_note.strip() or value.schema_version != 1:
        raise IngestionError("license and supported schema version are required")
    if value.retrieved_at.tzinfo is None or value.retrieved_at > now:
        raise IngestionError("retrieved_at must be timezone-aware and not in the future")
    if sha256(raw).hexdigest() != value.sha256:
        raise IngestionError("batch SHA-256 mismatch")


def ingest_csv(
    raw: bytes, provenance: BatchProvenance, *, now: datetime | None = None
) -> tuple[LedgerEvent, ...]:
    _validate_provenance(raw, provenance, now or datetime.now(UTC))
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise IngestionError("batch must be valid UTF-8") from error
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if tuple(reader.fieldnames or ()) != HEADERS:
        raise IngestionError("CSV headers must exactly match schema v1")
    events: list[LedgerEvent] = []
    seen: set[str] = set()
    for line, row in enumerate(reader, start=2):
        if None in row:
            raise IngestionError(f"unexpected field on line {line}")
        try:
            occurred_at = datetime.fromisoformat(row["occurred_at"])
            if occurred_at.tzinfo is None or occurred_at > (now or datetime.now(UTC)):
                raise ValidationError("occurred_at must be timezone-aware and not in the future")
            event_id = row["event_id"].strip()
            account_ref = row["account_ref"].strip()
            description = row["description"].strip()
            if not event_id or not account_ref or not description:
                raise ValidationError("event_id, account_ref and description are required")
            event = LedgerEvent(
                event_id,
                occurred_at,
                account_ref,
                Money.parse(row["amount"], row["currency"]),
                description,
            )
        except (KeyError, ValueError) as error:
            raise IngestionError(f"invalid record on line {line}: {error}") from error
        if event_id in seen:
            raise IngestionError(f"duplicate event_id in batch: {event_id}")
        seen.add(event_id)
        events.append(event)
    if not events:
        raise IngestionError("batch contains no records")
    return tuple(events)
