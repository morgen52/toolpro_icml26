"""
统一源码 → WASM 编译入口（语言枚举 + 与 CompilationEngine 对齐的返回 dict）。

当前支持：
- rust：走 ``CompilationEngine.compile_rust_to_wasm``（wasm32-unknown-unknown 宿主模板 + ``call_mcp_tool_host``）
- go：走 ``go_wasip1_compiler.compile_go_to_wasip1_wasm``（WASI 组件；与 Rust 宿主 ABI 不同）。
  ToolPro 可选 ``--go-execution-backend rust_wasm_core``：从 Go 源块注释抽取 ``TOOLPRO_RUST_GUEST_*`` 内嵌 Rust 后，与 rust 相同走 ``SeparatedExecutionEngine``（见 ``exp2/ToolPro/go_rust_guest_extract.py``）。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


async def compile_source_to_wasm(
    language: str,
    source_code: str,
    semantic_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Args:
        language: ``rust`` | ``go``（``golang`` 同义）
        source_code: 语言源码
        semantic_info: Rust 编译语义信息；缺省时为 Rust 填默认占位

    Returns:
        与 ``compile_rust_to_wasm`` 对齐的 dict（Go 分支额外含 ``backend``）
    """
    lang = (language or "rust").strip().lower()
    sem = semantic_info or {}

    if lang in ("rust", "rs"):
        from .compilation_engine import CompilationEngine

        engine = CompilationEngine()
        merged: Dict[str, Any] = dict(sem)
        merged.setdefault("module_id", "unified_compile")
        merged.setdefault("source_type", "rust")
        merged.setdefault("compilation_target", "wasm")
        merged.setdefault("features", ["std", "serde", "serde_json"])
        return await engine.compile_rust_to_wasm(source_code, merged)

    if lang in ("go", "golang"):
        from .go_wasip1_compiler import compile_go_to_wasip1_wasm

        return compile_go_to_wasip1_wasm(source_code)

    raise ValueError(f"不支持的编译语言: {language!r}（支持 rust、go）")
