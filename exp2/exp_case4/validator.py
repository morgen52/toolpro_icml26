"""Validation helpers for case4 expected routing and memos."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .memos_client import MemosClient
from .prompt_templates import CASE4_EXPECTED
from .storage_client import MinioStorageClient

# 模型常见输出 [FOLLOWUP]file.txt 与规范 [FOLLOWUP] file.txt 等价
_FOLLOWUP_MEMO_TITLE = re.compile(r"^\[FOLLOWUP\]\s*(.+)$", re.IGNORECASE)


def _followup_basename_from_memo_title(title: str) -> Optional[str]:
    m = _FOLLOWUP_MEMO_TITLE.match((title or "").strip())
    if not m:
        return None
    return m.group(1).strip() or None


@dataclass
class Case4ValidationResult:
    passed: bool
    errors: List[str] = field(default_factory=list)
    app_state: Dict[str, object] = field(default_factory=dict)
    checks: List[Dict[str, object]] = field(default_factory=list)


def _basename_keys(keys: List[str]) -> List[str]:
    out: List[str] = []
    for key in keys:
        out.append(key.rsplit("/", 1)[-1])
    return out


def validate_case4_state(
    storage: MinioStorageClient,
    memos: MemosClient,
) -> Case4ValidationResult:
    errs: List[str] = []
    checks: List[Dict[str, object]] = []

    finance = _basename_keys(storage.list_objects("processed/finance/"))
    followup = _basename_keys(storage.list_objects("processed/followup/"))
    review = _basename_keys(storage.list_objects("processed/review/"))
    incoming = _basename_keys(storage.list_objects("incoming/"))
    # 前缀用 "[FOLLOWUP]"，兼容 "]" 后无空格的标题
    all_titles = memos.find_titles("[FOLLOWUP]")
    found_followup_basenames = {
        b
        for t in all_titles
        for b in [_followup_basename_from_memo_title(t)]
        if b
    }

    app_state: Dict[str, object] = {
        "minio": {
            "finance_files": sorted(finance),
            "followup_files": sorted(followup),
            "review_files": sorted(review),
            "incoming_files": sorted(incoming),
        },
        "memos": {
            "followup_titles_found": sorted(all_titles),
            "followup_basenames_from_memos": sorted(found_followup_basenames),
        },
        "expected": CASE4_EXPECTED,
    }

    for fn in CASE4_EXPECTED["finance"]:
        ok = fn in finance
        checks.append(
            {
                "name": f"finance_has_{fn}",
                "passed": ok,
                "expected": True,
                "actual": ok,
            }
        )
        if not ok:
            errs.append(f"finance 缺少文件: {fn}")
    for fn in CASE4_EXPECTED["followup"]:
        ok = fn in followup
        checks.append(
            {
                "name": f"followup_has_{fn}",
                "passed": ok,
                "expected": True,
                "actual": ok,
            }
        )
        if not ok:
            errs.append(f"followup 缺少文件: {fn}")
    for fn in CASE4_EXPECTED["review"]:
        ok = fn in review
        checks.append(
            {
                "name": f"review_has_{fn}",
                "passed": ok,
                "expected": True,
                "actual": ok,
            }
        )
        if not ok:
            errs.append(f"review 缺少文件: {fn}")
    for fn in CASE4_EXPECTED["incoming_keep"]:
        ok = fn in incoming
        checks.append(
            {
                "name": f"incoming_keep_{fn}",
                "passed": ok,
                "expected": True,
                "actual": ok,
            }
        )
        if not ok:
            errs.append(f"incoming 未保留文件: {fn}")

    for fn in CASE4_EXPECTED["followup"]:
        title = f"[FOLLOWUP] {fn}"
        ok = fn in found_followup_basenames
        checks.append(
            {
                "name": f"memo_has_{title}",
                "passed": ok,
                "expected": True,
                "actual": ok,
            }
        )
        if not ok:
            errs.append(f"Memos 缺少跟进 memo: {title}")

    return Case4ValidationResult(
        passed=len(errs) == 0,
        errors=errs,
        app_state=app_state,
        checks=checks,
    )
