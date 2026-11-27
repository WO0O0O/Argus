"""Thin CLI: python3 -I scripts/export_ledger_status.py --out /abs/path/status.json  (read-only exporter)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.export.ledger_status import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
