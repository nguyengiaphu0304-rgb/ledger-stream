from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from ledger_stream import __version__
from ledger_stream.release import verify_release_artifacts, write_checksums


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify built ledger-stream release artifacts")
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--write-checksums", action="store_true")
    arguments = parser.parse_args()
    if arguments.write_checksums:
        write_checksums(arguments.dist)
    artifacts = verify_release_artifacts(arguments.dist, expected_version=__version__)
    with tempfile.TemporaryDirectory(prefix="ledger-stream-wheel-smoke-") as directory:
        environment = Path(directory)
        subprocess.run([sys.executable, "-m", "venv", environment], check=True)
        python = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        subprocess.run(
            [str(python), "-m", "pip", "install", "--no-deps", str(artifacts.wheel)],
            check=True,
        )
        smoke = (
            "import ledger_stream; "
            f"assert ledger_stream.__version__ == {__version__!r}; "
            "from ledger_stream import Money; "
            "from decimal import Decimal; "
            "assert Money(Decimal('1.00'), 'USD').canonical_amount() == '1.00'"
        )
        subprocess.run([str(python), "-I", "-c", smoke], check=True)


if __name__ == "__main__":
    main()
