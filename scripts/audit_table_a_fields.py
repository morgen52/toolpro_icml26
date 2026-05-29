#!/usr/bin/env python3
"""
§3.2.6 表 A 跨层字段——静态核对（Pydantic 模型 + ToolPro run_entry 键提示）。

用法（仓库根目录）:
    python scripts/audit_table_a_fields.py
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 表 A 文档列出的字段名（含 3.3 合并格拆成独立名）
TABLE_A_FIELDS = [
    "fallback_triggered",
    "fallback_reason",
    "replay_conflict_type",
    "prefix_conflict_at_index",
    "replay_allowed",
    "fallback_to_stepwise_success",
    "final_mode",
    "replay_events",
    "replay_seconds",
    "intent_instance_id",
    "replay_nondeterministic_endpoint_hit",
    "client_precheck_passed",
    "client_precheck_failures",
    "configured_extra_rtt_ms",
    "effective_rtt_ms",
    "selected_mode",
    "mode_switch_count",
]

# §10.0.6 验收最小集（与计划文档一致）
MINIMAL_FALLBACK_AUDIT = (
    "fallback_triggered",
    "fallback_reason",
    "fallback_to_stepwise_success",
    "final_mode",
)


def _pydantic_model_fields(py_file: Path, class_name: str) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"))
    out: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    out.add(item.target.id)
            return out
    return out


def _run_entry_keys_from_run_toolpro() -> set[str]:
    text = (ROOT / "exp2" / "ToolPro" / "run_toolpro.py").read_text(encoding="utf-8")
    m = re.search(r"run_entry:\s*Dict\[str,\s*Any\]\s*=\s*\{", text)
    if not m:
        return set()
    start = m.end() - 1
    depth = 0
    i = start
    while i < len(text):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                block = text[start : i + 1]
                return set(re.findall(r'"([a-zA-Z0-9_]+)"\s*:', block))
        i += 1
    return set()


def main() -> int:
    server = ROOT / "server_service.py"
    client = ROOT / "client_service.py"
    cer = _pydantic_model_fields(server, "CompileExecuteResponse")
    gcr = _pydantic_model_fields(client, "GenerateCodeResponse")
    ccr_client = _pydantic_model_fields(client, "CompileExecuteResponse")
    run_keys = _run_entry_keys_from_run_toolpro()

    print("=== §3.2.6 表 A 静态核对 ===\n")
    print("CompileExecuteResponse (server_service):", sorted(cer))
    print("\nGenerateCodeResponse (client_service):", sorted(gcr))
    print("\nCompileExecuteResponse (client_service 转发):", sorted(ccr_client))
    print("\nToolPro run_entry 键（run_toolpro.py 提取）:", sorted(run_keys))

    missing_min_server = [f for f in MINIMAL_FALLBACK_AUDIT if f not in cer]
    missing_min_client_fwd = [f for f in MINIMAL_FALLBACK_AUDIT if f not in ccr_client]

    print("\n--- §10.0.6 最小集 ---")
    if missing_min_server:
        print("[FAIL] server CompileExecuteResponse 缺:", missing_min_server)
        return 1
    print("[OK] server CompileExecuteResponse 含 §10.0.6 四字段")
    if missing_min_client_fwd:
        print("[WARN] client CompileExecuteResponse 缺:", missing_min_client_fwd)
    else:
        print("[OK] client CompileExecuteResponse 含 §10.0.6 四字段")

    missing_table_in_run = sorted(set(TABLE_A_FIELDS) - run_keys)
    print("\n--- ToolPro run_entry 相对表 A 未出现的键（多为预期缺失）---")
    for k in missing_table_in_run:
        print(f"  - {k}")
    print(
        "\n说明: run_entry 使用 engine_* 等前缀属正常；"
        "完整表 A 落盘见 Docs/table_a_cross_layer_audit.md。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
