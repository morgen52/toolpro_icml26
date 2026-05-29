#!/usr/bin/env python3
"""
从 exp2/实验设计.md 中「Case N 预期最终状态」下的 Markdown 表格解析预期数据，
写入 exp2/baseline/expectations/case{1,2,3}.json。

用法（仓库根目录）：
    python exp2/build_baseline_expectations.py

可选环境变量：
    EXP2_DESIGN_MD   默认：与本脚本同目录下的 实验设计.md
    EXP2_EXPECTATIONS_DIR  默认：exp2/baseline/expectations
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


EXP2_DIR = Path(__file__).resolve().parent
BASELINE_DIR = EXP2_DIR / "baseline"
DEFAULT_DESIGN = EXP2_DIR / "实验设计.md"
DEFAULT_OUT_DIR = BASELINE_DIR / "expectations"

CASE_HEADER_RE = re.compile(
    r"###\s*\*\*Case\s+(\d+)\s+预期最终状态\*\*[^\n]*", re.MULTILINE
)


def parse_md_row(line: str) -> List[str]:
    line = line.strip()
    if not line.startswith("|"):
        return []
    parts = line.split("|")
    cells = [p.strip() for p in parts[1:-1]] if len(parts) >= 2 else []
    return cells


def is_separator_row(line: str) -> bool:
    s = line.strip().replace(" ", "")
    return bool(re.match(r"^\|?[\-:|]+\|?$", s))


def parse_table_after(text: str, pos: int) -> Optional[Tuple[List[str], List[List[str]]]]:
    """从 text[pos:] 起扫描，返回第一个完整 markdown 表格 (headers, rows)，若无则 None。"""
    lines = text[pos:].splitlines()
    headers: Optional[List[str]] = None
    rows: List[List[str]] = []
    started = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if started and headers is not None:
                break
            continue
        if not stripped.startswith("|"):
            if started:
                break
            continue
        if is_separator_row(stripped):
            started = True
            continue
        cells = parse_md_row(stripped)
        if not cells:
            continue
        if headers is None:
            headers = cells
            started = True
            continue
        rows.append(cells)
    if headers is None:
        return None
    return headers, rows


def find_marker_end(text: str, marker: str, start: int = 0) -> int:
    idx = text.find(marker, start)
    return idx + len(marker) if idx >= 0 else -1


def exchange_logs_empty_after(text: str, pos: int) -> bool:
    """**exchange_logs** 段后是否为「无记录」类描述（无表格）。"""
    chunk = text[pos : pos + 800]
    for line in chunk.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("|"):
            return False
        if "exchange_logs" in s and "无记录" in s:
            return True
        if s.startswith("**") and "exchange_logs" not in s:
            # 已进入下一小节（如说明）
            break
    return False


def coerce_cell(key: str, raw: str) -> Any:
    v = raw.strip()
    if v == "":
        return None
    if key in ("id", "customer_id"):
        try:
            return int(v)
        except ValueError:
            return v
    if key == "total":
        try:
            return float(v)
        except ValueError:
            return v
    if key in ("items", "old_items", "new_items"):
        if v.startswith("["):
            try:
                return json.loads(v.replace("'", '"'))
            except json.JSONDecodeError:
                pass
        return v
    return v


def rows_to_records(headers: List[str], rows: List[List[str]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in rows:
        if len(row) < len(headers):
            row = row + [""] * (len(headers) - len(row))
        rec: Dict[str, Any] = {}
        for h, cell in zip(headers, row):
            key = h.strip()
            rec[key] = coerce_cell(key, cell)
        out.append(rec)
    return out


def normalize_exchange_logs_for_validation(
    records: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """
    仅保留唯一且确定的评估字段；不纳入 id、created_at 等。
    """
    deterministic_keys = ("order_number", "old_items", "new_items")
    norm: List[Dict[str, Any]] = []
    for rec in records:
        item = {k: rec[k] for k in deterministic_keys if k in rec}
        norm.append(item)
    return norm


def split_case_blocks(content: str) -> List[Tuple[int, str]]:
    matches = list(CASE_HEADER_RE.finditer(content))
    blocks: List[Tuple[int, str]] = []
    for i, m in enumerate(matches):
        case_id = int(m.group(1))
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        blocks.append((case_id, content[start:end]))
    return blocks


def extract_collections(case_id: int, block: str) -> Dict[str, Any]:
    collections: Dict[str, Any] = {
        "customers": [],
        "orders": [],
        "exchange_logs": [],
    }

    # customers
    cpos = find_marker_end(block, "**customers**")
    if cpos >= 0:
        tbl = parse_table_after(block, cpos)
        if tbl:
            headers, rows = tbl
            collections["customers"] = rows_to_records(headers, rows)

    # orders
    opos = find_marker_end(block, "**orders**")
    if opos >= 0:
        tbl = parse_table_after(block, opos)
        if tbl:
            headers, rows = tbl
            collections["orders"] = rows_to_records(headers, rows)

    # exchange_logs
    epos = find_marker_end(block, "**exchange_logs**")
    if epos >= 0:
        if exchange_logs_empty_after(block, epos):
            collections["exchange_logs"] = []
        else:
            tbl = parse_table_after(block, epos)
            if tbl:
                headers, rows = tbl
                full = rows_to_records(headers, rows)
                collections["exchange_logs"] = normalize_exchange_logs_for_validation(
                    full
                )

    return collections


def build_payload(case_id: int, block: str, source_rel: str) -> Dict[str, Any]:
    title_m = re.search(
        r"###\s*\*\*Case\s+\d+\s+预期最终状态\*\*（([^）]+)）", block
    )
    subtitle = title_m.group(1).strip() if title_m else ""
    return {
        "case_id": case_id,
        "subtitle": subtitle,
        "source_markdown": source_rel,
        "collections": extract_collections(case_id, block),
        "validation": {
            "exchange_logs": {
                "compare_only_fields": ["order_number", "old_items", "new_items"],
                "ignore_fields": ["id", "created_at", "updated_at", "user_created", "user_updated"],
                "notes": "exchange_logs 不按 id/时间戳判定；Case 3 成功时与期望集合做多重集/条数一致比较（实现见验证器）。",
            }
        },
    }


def main() -> None:
    design_path = Path(os.getenv("EXP2_DESIGN_MD", str(DEFAULT_DESIGN)))
    out_dir = Path(os.getenv("EXP2_EXPECTATIONS_DIR", str(DEFAULT_OUT_DIR)))

    if not design_path.is_file():
        raise SystemExit(f"找不到实验设计文档: {design_path}")

    content = design_path.read_text(encoding="utf-8")
    # 每个 Case 块需含标题行以便 subtitle；从全文截取带标题的片段
    matches = list(CASE_HEADER_RE.finditer(content))
    if not matches:
        raise SystemExit("未在 实验设计.md 中找到「Case N 预期最终状态」标题")

    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        source_rel = design_path.relative_to(EXP2_DIR.parent).as_posix()
    except ValueError:
        source_rel = design_path.as_posix()

    for i, m in enumerate(matches):
        case_id = int(m.group(1))
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        block_with_header = content[start:end]
        # extract_collections 从 **customers** 等开始找表；subtitle 需标题行
        inner = block_with_header
        payload = build_payload(case_id, inner, source_rel)
        out_path = out_dir / f"case{case_id}.json"
        out_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[OK] 写入 {out_path}")

    print(f"[DONE] 共生成 {len(matches)} 个 JSON（目录: {out_dir}）")


if __name__ == "__main__":
    main()
