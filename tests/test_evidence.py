from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ledger_stream.evidence import (
    EvidenceError,
    generate_release_evidence,
    verify_release_evidence,
    verify_release_evidence_file,
)


def test_release_evidence_proves_concurrency_quality_and_recovery(tmp_path: Path) -> None:
    output = tmp_path / "evidence.json"
    document = generate_release_evidence(output, writers=2, events_per_writer=8)
    verify_release_evidence_file(output)
    assert document["workload"] == {
        "events_per_writer": 8,
        "postings_per_entry": 2,
        "synthetic": True,
        "writers": 2,
    }
    assert document["data_quality"]["events"] == 16
    assert document["data_quality"] == document["recovery_quality"]
    assert "Synthetic release-evidence event" not in output.read_text(encoding="utf-8")
    assert "synthetic-source" not in output.read_text(encoding="utf-8")


def test_evidence_verifier_rejects_unknown_fields_and_budget_failure(tmp_path: Path) -> None:
    output = tmp_path / "evidence.json"
    document = generate_release_evidence(output, writers=2, events_per_writer=2)
    document["unexpected"] = True
    with pytest.raises(EvidenceError, match="fields"):
        verify_release_evidence(document)

    document = json.loads(output.read_text(encoding="utf-8"))
    document["measurements"]["concurrent_write_ms"] = 10_001
    with pytest.raises(EvidenceError, match="budget"):
        verify_release_evidence(document)

    document = json.loads(output.read_text(encoding="utf-8"))
    document["generated_at"] = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    with pytest.raises(EvidenceError, match="freshness"):
        verify_release_evidence(document)


@pytest.mark.parametrize("contents", [b"not json", b"\xff"])
def test_evidence_file_rejects_malformed_bytes(tmp_path: Path, contents: bytes) -> None:
    path = tmp_path / "evidence.json"
    path.write_bytes(contents)
    with pytest.raises(EvidenceError, match="UTF-8 JSON"):
        verify_release_evidence_file(path)
