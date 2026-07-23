from __future__ import annotations

import argparse
from pathlib import Path

from ledger_stream.evidence import generate_release_evidence, verify_release_evidence_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate or verify synthetic release evidence")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--verify", type=Path)
    arguments = parser.parse_args()
    if arguments.output is not None:
        generate_release_evidence(arguments.output)
    else:
        verify_release_evidence_file(arguments.verify)


if __name__ == "__main__":
    main()
