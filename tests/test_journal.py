from datetime import UTC, datetime, timedelta

import pytest

from ledger_stream import (
    Direction,
    JournalEntry,
    LedgerEvent,
    Money,
    Posting,
    QuarantineReason,
    ValidationError,
    reconcile,
)

NOW = datetime(2026, 2, 1, tzinfo=UTC)


def event(event_id: str, amount: str = "10.00", *, when: datetime = NOW) -> LedgerEvent:
    return LedgerEvent(
        event_id, when, f"source-{event_id}", Money.parse(amount, "CAD"), "synthetic"
    )


def posting(account: str, direction: Direction, amount: str = "10.00") -> Posting:
    return Posting(account, direction, Money.parse(amount, "CAD"))


def entry(
    entry_id: str,
    *event_ids: str,
    correction_of: str | None = None,
    correction_reason: str | None = None,
) -> JournalEntry:
    return JournalEntry(
        entry_id,
        NOW,
        tuple(event_ids),
        (
            posting("assets:cash", Direction.DEBIT),
            posting("income:synthetic", Direction.CREDIT),
        ),
        correction_of,
        correction_reason,
    )


@pytest.mark.parametrize("amount", ["0", "-1.00"])
def test_postings_must_be_strictly_positive(amount: str) -> None:
    with pytest.raises(ValidationError, match="positive"):
        posting("assets:cash", Direction.DEBIT, amount)


def test_posting_direction_cannot_bypass_enum_validation() -> None:
    with pytest.raises(ValidationError, match="direction"):
        Posting("assets:cash", "debit", Money.parse("10.00", "CAD"))  # type: ignore[arg-type]


def test_journal_requires_exact_balance_and_one_currency() -> None:
    with pytest.raises(ValidationError, match="balanced"):
        JournalEntry(
            "journal-1",
            NOW,
            ("event-1",),
            (
                posting("assets:cash", Direction.DEBIT, "10.00"),
                posting("income:synthetic", Direction.CREDIT, "9.99"),
            ),
        )
    with pytest.raises(ValidationError, match="one currency"):
        JournalEntry(
            "journal-1",
            NOW,
            ("event-1",),
            (
                posting("assets:cash", Direction.DEBIT),
                Posting("income:synthetic", Direction.CREDIT, Money.parse("10.00", "USD")),
            ),
        )


def test_duplicate_posting_and_incomplete_correction_fail_closed() -> None:
    duplicate = posting("assets:cash", Direction.DEBIT)
    with pytest.raises(ValidationError, match="duplicate"):
        JournalEntry(
            "journal-1",
            NOW,
            ("event-1",),
            (duplicate, duplicate, posting("income:synthetic", Direction.CREDIT, "20.00")),
        )
    with pytest.raises(ValidationError, match="provided together"):
        JournalEntry(
            "journal-1",
            NOW,
            ("event-1",),
            (posting("assets:cash", Direction.DEBIT), posting("income:x", Direction.CREDIT)),
            correction_of="journal-0",
        )


def test_reconciliation_is_order_independent_and_duplicate_safe() -> None:
    events = [event("event-2"), event("event-1"), event("event-1")]
    entries = [entry("journal-2", "event-2"), entry("journal-1", "event-1")]
    first = reconcile(events, entries, cutoff=NOW)
    second = reconcile(reversed(events), reversed(entries), cutoff=NOW)
    assert first == second
    assert first.matched_event_ids == ("event-1", "event-2")
    assert first.duplicate_deliveries == 1
    assert first.summary() == {
        "active_entries": 2,
        "duplicate_deliveries": 1,
        "matched_events": 2,
        "quarantined_items": 0,
        "superseded_entries": 0,
        "unmatched_events": 0,
    }


def test_correction_supersedes_without_rewriting_history() -> None:
    original = entry("journal-1", "event-1")
    corrected = entry(
        "journal-2",
        "event-1",
        "event-2",
        correction_of="journal-1",
        correction_reason="Synthetic source correction",
    )
    report = reconcile([event("event-1"), event("event-2")], [original, corrected], cutoff=NOW)
    assert report.active_entry_ids == ("journal-2",)
    assert report.superseded_entry_ids == ("journal-1",)
    assert report.matched_event_ids == ("event-1", "event-2")
    assert original.content_hash != corrected.content_hash


def test_conflicts_late_arrivals_and_orphans_are_quarantined() -> None:
    conflicting = event("event-1", "11.00")
    orphan = entry(
        "journal-orphan",
        "event-2",
        correction_of="missing-entry",
        correction_reason="Synthetic correction",
    )
    report = reconcile(
        [event("event-1"), conflicting, event("event-2"), event("late", when=NOW + timedelta(1))],
        [orphan],
        cutoff=NOW,
    )
    assert report.matched_event_ids == ()
    assert report.unmatched_event_ids == ("event-2",)
    assert {(item.item_id, item.reason) for item in report.quarantined} == {
        ("event-1", QuarantineReason.CONFLICTING_EVENT_ID),
        ("late", QuarantineReason.LATE_EVENT),
        ("journal-orphan", QuarantineReason.ORPHAN_CORRECTION),
    }


def test_duplicate_entry_ids_quarantine_every_candidate() -> None:
    report = reconcile(
        [event("event-1")],
        [entry("journal-1", "event-1"), entry("journal-1", "event-1")],
        cutoff=NOW,
    )
    assert report.active_entry_ids == ()
    assert report.unmatched_event_ids == ("event-1",)
    assert len(report.quarantined) == 2
    assert {item.reason for item in report.quarantined} == {QuarantineReason.DUPLICATE_ENTRY_ID}


def test_correction_cycle_is_quarantined_without_hiding_events() -> None:
    first = entry(
        "journal-1",
        "event-1",
        correction_of="journal-2",
        correction_reason="Synthetic cycle fixture",
    )
    second = entry(
        "journal-2",
        "event-2",
        correction_of="journal-1",
        correction_reason="Synthetic cycle fixture",
    )
    report = reconcile([event("event-1"), event("event-2")], [first, second], cutoff=NOW)
    assert report.active_entry_ids == ()
    assert report.unmatched_event_ids == ("event-1", "event-2")
    assert {(item.item_id, item.reason) for item in report.quarantined} == {
        ("journal-1", QuarantineReason.CORRECTION_CYCLE),
        ("journal-2", QuarantineReason.CORRECTION_CYCLE),
    }


def test_unknown_source_and_naive_cutoff_fail_safely() -> None:
    report = reconcile([event("event-1")], [entry("journal-1", "missing-event")], cutoff=NOW)
    assert report.unmatched_event_ids == ("event-1",)
    assert [(item.item_id, item.reason) for item in report.quarantined] == [
        ("journal-1", QuarantineReason.UNKNOWN_SOURCE_EVENT)
    ]
    with pytest.raises(ValidationError, match="timezone-aware"):
        reconcile([event("event-1")], [], cutoff=datetime(2026, 2, 1))
