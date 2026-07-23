import json
from pathlib import Path

import pytest

from ledger_stream import DemoError, generate_demo, verify_demo


def test_demo_is_reproducible_private_and_verifiable(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first_manifest = generate_demo(first)
    second_manifest = generate_demo(second)
    assert first_manifest == second_manifest
    assert (first / "summary.md").read_bytes() == (second / "summary.md").read_bytes()
    assert (first / "synthetic-transactions.csv").read_bytes() == (
        second / "synthetic-transactions.csv"
    ).read_bytes()
    serialized = (first / "manifest.json").read_text(encoding="utf-8")
    for forbidden in ("Synthetic invoice", "Synthetic receipt", "12.34", "56.78"):
        assert forbidden not in serialized
    verify_demo(first)


def test_demo_rejects_tampering_extra_files_and_nonempty_output(tmp_path: Path) -> None:
    output = tmp_path / "demo"
    generate_demo(output)
    (output / "summary.md").write_text("tampered", encoding="utf-8")
    with pytest.raises(DemoError, match="summary SHA-256"):
        verify_demo(output)

    output = tmp_path / "extra"
    generate_demo(output)
    (output / "unexpected.txt").write_text("unexpected", encoding="utf-8")
    with pytest.raises(DemoError, match="file set"):
        verify_demo(output)

    with pytest.raises(DemoError, match="must be empty"):
        generate_demo(output)


def test_demo_rejects_schema_version_and_hash_drift(tmp_path: Path) -> None:
    output = tmp_path / "demo"
    generate_demo(output)
    manifest_path = output / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["synthetic"] = False
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(DemoError, match="synthetic marker"):
        verify_demo(output)

    output = tmp_path / "hash-drift"
    generate_demo(output)
    (output / "synthetic-transactions.csv").write_bytes(b"corrupt")
    with pytest.raises(DemoError, match="CSV SHA-256"):
        verify_demo(output)
