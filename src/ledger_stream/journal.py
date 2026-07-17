from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from hashlib import sha256

from .model import LedgerEvent, Money, ValidationError


class Direction(StrEnum):
    DEBIT = "debit"
    CREDIT = "credit"


class QuarantineReason(StrEnum):
    CONFLICTING_EVENT_ID = "conflicting_event_id"
    DUPLICATE_ENTRY_ID = "duplicate_entry_id"
    UNKNOWN_SOURCE_EVENT = "unknown_source_event"
    ORPHAN_CORRECTION = "orphan_correction"
    CORRECTION_CYCLE = "correction_cycle"
    LATE_EVENT = "late_event"


@dataclass(frozen=True, slots=True)
class Posting:
    account_ref: str
    direction: Direction
    money: Money

    def __post_init__(self) -> None:
        if not isinstance(self.direction, Direction):
            raise ValidationError("posting direction must be debit or credit")
        if not self.account_ref.strip() or self.account_ref != self.account_ref.strip():
            raise ValidationError("posting account_ref must be non-empty and canonical")
        if self.money.amount <= 0:
            raise ValidationError("posting amount must be positive")

    def canonical(self) -> dict[str, str]:
        return {
            "account_ref": self.account_ref,
            "amount": self.money.canonical_amount(),
            "currency": self.money.currency,
            "direction": self.direction.value,
        }


@dataclass(frozen=True, slots=True)
class JournalEntry:
    entry_id: str
    occurred_at: datetime
    source_event_ids: tuple[str, ...]
    postings: tuple[Posting, ...]
    correction_of: str | None = None
    correction_reason: str | None = None

    def __post_init__(self) -> None:
        if not self.entry_id.strip() or self.entry_id != self.entry_id.strip():
            raise ValidationError("entry_id must be non-empty and canonical")
        if self.occurred_at.tzinfo is None:
            raise ValidationError("journal occurred_at must be timezone-aware")
        if not self.source_event_ids or any(
            not value.strip() or value != value.strip() for value in self.source_event_ids
        ):
            raise ValidationError("source event lineage must be non-empty and canonical")
        if len(set(self.source_event_ids)) != len(self.source_event_ids):
            raise ValidationError("source event lineage cannot contain duplicates")
        if len(self.postings) < 2:
            raise ValidationError("journal entry requires at least two postings")
        currencies = {posting.money.currency for posting in self.postings}
        if len(currencies) != 1:
            raise ValidationError("journal entry must use exactly one currency")
        posting_keys = [(posting.account_ref, posting.direction) for posting in self.postings]
        if len(set(posting_keys)) != len(posting_keys):
            raise ValidationError("duplicate account and direction posting")
        totals: defaultdict[str, int] = defaultdict(int)
        for posting in self.postings:
            sign = 1 if posting.direction is Direction.DEBIT else -1
            totals[posting.money.currency] += sign * int(posting.money.amount * 100)
        if any(total != 0 for total in totals.values()):
            raise ValidationError("journal entry is not balanced")
        if (self.correction_of is None) != (self.correction_reason is None):
            raise ValidationError("correction target and reason must be provided together")
        if self.correction_of is not None and (
            not self.correction_of.strip() or self.correction_of != self.correction_of.strip()
        ):
            raise ValidationError("correction target must be non-empty and canonical")
        if self.correction_of == self.entry_id:
            raise ValidationError("journal entry cannot correct itself")
        if self.correction_reason is not None and (
            not self.correction_reason.strip()
            or self.correction_reason != self.correction_reason.strip()
        ):
            raise ValidationError("correction reason must be non-empty and canonical")

    def canonical(self) -> dict[str, object]:
        return {
            "correction_of": self.correction_of,
            "correction_reason": self.correction_reason,
            "entry_id": self.entry_id,
            "occurred_at": self.occurred_at.isoformat(),
            "postings": [posting.canonical() for posting in self.postings],
            "source_event_ids": list(self.source_event_ids),
        }

    @property
    def content_hash(self) -> str:
        payload = json.dumps(
            self.canonical(), ensure_ascii=False, separators=(",", ":"), sort_keys=True
        )
        return sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class QuarantineItem:
    item_id: str
    reason: QuarantineReason
    content_hash: str


@dataclass(frozen=True, slots=True)
class ReconciliationReport:
    matched_event_ids: tuple[str, ...]
    unmatched_event_ids: tuple[str, ...]
    active_entry_ids: tuple[str, ...]
    superseded_entry_ids: tuple[str, ...]
    quarantined: tuple[QuarantineItem, ...]
    duplicate_deliveries: int

    def summary(self) -> dict[str, int]:
        return {
            "active_entries": len(self.active_entry_ids),
            "duplicate_deliveries": self.duplicate_deliveries,
            "matched_events": len(self.matched_event_ids),
            "quarantined_items": len(self.quarantined),
            "superseded_entries": len(self.superseded_entry_ids),
            "unmatched_events": len(self.unmatched_event_ids),
        }


def _event_inventory(
    events: Iterable[LedgerEvent], cutoff: datetime
) -> tuple[dict[str, LedgerEvent], int, list[QuarantineItem]]:
    if cutoff.tzinfo is None:
        raise ValidationError("reconciliation cutoff must be timezone-aware")
    grouped: dict[str, list[LedgerEvent]] = defaultdict(list)
    for event in events:
        grouped[event.event_id].append(event)
    accepted: dict[str, LedgerEvent] = {}
    duplicates = 0
    quarantined: list[QuarantineItem] = []
    for event_id in sorted(grouped):
        values = grouped[event_id]
        hashes = {event.content_hash for event in values}
        if len(hashes) != 1:
            digest = sha256("".join(sorted(hashes)).encode()).hexdigest()
            quarantined.append(
                QuarantineItem(event_id, QuarantineReason.CONFLICTING_EVENT_ID, digest)
            )
            continue
        duplicates += len(values) - 1
        event = values[0]
        if event.occurred_at > cutoff:
            quarantined.append(
                QuarantineItem(event_id, QuarantineReason.LATE_EVENT, event.content_hash)
            )
            continue
        accepted[event_id] = event
    return accepted, duplicates, quarantined


def _valid_entries(
    entries: Iterable[JournalEntry], known_event_ids: set[str]
) -> tuple[dict[str, JournalEntry], list[QuarantineItem]]:
    values = tuple(entries)
    counts = Counter(entry.entry_id for entry in values)
    accepted: dict[str, JournalEntry] = {}
    quarantined: list[QuarantineItem] = []
    for entry in sorted(values, key=lambda item: (item.entry_id, item.content_hash)):
        if counts[entry.entry_id] > 1:
            quarantined.append(
                QuarantineItem(
                    entry.entry_id, QuarantineReason.DUPLICATE_ENTRY_ID, entry.content_hash
                )
            )
            continue
        if not set(entry.source_event_ids) <= known_event_ids:
            quarantined.append(
                QuarantineItem(
                    entry.entry_id, QuarantineReason.UNKNOWN_SOURCE_EVENT, entry.content_hash
                )
            )
            continue
        accepted[entry.entry_id] = entry
    return accepted, quarantined


def _correction_state(
    entries: dict[str, JournalEntry],
) -> tuple[set[str], set[str], list[QuarantineItem]]:
    invalid: set[str] = set()
    quarantined: list[QuarantineItem] = []
    for entry in entries.values():
        if entry.correction_of is not None and entry.correction_of not in entries:
            invalid.add(entry.entry_id)
            quarantined.append(
                QuarantineItem(
                    entry.entry_id, QuarantineReason.ORPHAN_CORRECTION, entry.content_hash
                )
            )
    for start in sorted(entries):
        path: list[str] = []
        current: str | None = start
        while current is not None and current in entries and current not in path:
            path.append(current)
            current = entries[current].correction_of
        if current is not None and current in path:
            cycle = path[path.index(current) :]
            for entry_id in cycle:
                if entry_id not in invalid:
                    invalid.add(entry_id)
                    quarantined.append(
                        QuarantineItem(
                            entry_id,
                            QuarantineReason.CORRECTION_CYCLE,
                            entries[entry_id].content_hash,
                        )
                    )
    corrected = {
        entry.correction_of
        for entry in entries.values()
        if entry.entry_id not in invalid and entry.correction_of is not None
    }
    active = set(entries) - invalid - corrected
    return active, corrected, quarantined


def reconcile(
    events: Iterable[LedgerEvent], entries: Iterable[JournalEntry], *, cutoff: datetime
) -> ReconciliationReport:
    accepted_events, duplicates, quarantined = _event_inventory(events, cutoff)
    accepted_entries, entry_quarantine = _valid_entries(entries, set(accepted_events))
    quarantined.extend(entry_quarantine)
    active, superseded, correction_quarantine = _correction_state(accepted_entries)
    quarantined.extend(correction_quarantine)
    referenced = {
        event_id for entry_id in active for event_id in accepted_entries[entry_id].source_event_ids
    }
    return ReconciliationReport(
        matched_event_ids=tuple(sorted(set(accepted_events) & referenced)),
        unmatched_event_ids=tuple(sorted(set(accepted_events) - referenced)),
        active_entry_ids=tuple(sorted(active)),
        superseded_entry_ids=tuple(sorted(superseded)),
        quarantined=tuple(
            sorted(quarantined, key=lambda item: (item.item_id, item.reason, item.content_hash))
        ),
        duplicate_deliveries=duplicates,
    )
