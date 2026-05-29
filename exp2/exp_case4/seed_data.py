"""Seed files for case4 benchmark."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

SEED_FILES: Dict[str, str] = {
    "invoice_paid_1.txt": "invoice paid amount 120",
    "refund_case_1.txt": "refund requested for order 183",
    "draft_note_1.txt": "draft version for review",
    "general_note_1.txt": "meeting summary and notes",
    "invoice_claim_1.txt": "invoice claim pending",
}


def ensure_seed_files(seed_dir: Path) -> Dict[str, Path]:
    seed_dir.mkdir(parents=True, exist_ok=True)
    out: Dict[str, Path] = {}
    for name, content in SEED_FILES.items():
        p = seed_dir / name
        p.write_text(content, encoding="utf-8")
        out[name] = p
    return out
