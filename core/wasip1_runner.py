"""
在 Wasmtime 中直接运行 Go（或其它）编译出的 **wasip1/wasm** 组件（WASI preview1）。

与 Rust 的 ``wasm32-unknown-unknown`` + 自定义 ``env`` 导入不同，此处使用
``Linker.define_wasi()`` + ``Store.set_wasi(WasiConfig)``；Go 正常退出通过
``proc_exit`` 会触发 ``ExitTrap``，``code == 0`` 视为成功。
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

import wasmtime

logger = logging.getLogger(__name__)


def run_wasip1_wasm_bytes(
    wasm_bytes: bytes,
    *,
    inherit_env: bool = True,
    capture_output: bool = True,
) -> Dict[str, Any]:
    """
    实例化并调用导出 ``_start``（典型 Go wasip1 入口）。

    Returns:
        dict: success, exit_code, error, stdout_tail, stderr_tail, strategy, execution_mode
    """
    engine = wasmtime.Engine()
    store = wasmtime.Store(engine)
    cfg = wasmtime.WasiConfig()

    stdout_path: Optional[Path] = None
    stderr_path: Optional[Path] = None
    tmpdir: Optional[tempfile.TemporaryDirectory[str]] = None

    if capture_output:
        tmpdir = tempfile.TemporaryDirectory(prefix="wasip1_run_")
        root = Path(tmpdir.name)
        stdout_path = root / "stdout.txt"
        stderr_path = root / "stderr.txt"
        cfg.stdout_file = str(stdout_path)
        cfg.stderr_file = str(stderr_path)
    else:
        cfg.inherit_stdout()
        cfg.inherit_stderr()

    if inherit_env:
        cfg.inherit_env()

    store.set_wasi(cfg)
    linker = wasmtime.Linker(engine)
    linker.define_wasi()

    try:
        module = wasmtime.Module(engine, wasm_bytes)
        instance = linker.instantiate(store, module)
        exports = instance.exports(store)
        if "_start" not in exports:
            return {
                "success": False,
                "error": "WASI 模块缺少导出 _start",
                "strategy": "wasip1_wasmtime",
                "execution_mode": "wasip1",
            }
        start = exports["_start"]
        try:
            start(store)
            exit_code = 0
        except wasmtime.ExitTrap as et:
            exit_code = int(et.code)
        except wasmtime.WasmtimeError as e:
            return {
                "success": False,
                "error": str(e),
                "strategy": "wasip1_wasmtime",
                "execution_mode": "wasip1",
            }

        out_tail = ""
        err_tail = ""
        if capture_output and stdout_path and stderr_path:
            try:
                if stdout_path.is_file():
                    out_tail = stdout_path.read_text(encoding="utf-8", errors="replace")[
                        -4000:
                    ]
                if stderr_path.is_file():
                    err_tail = stderr_path.read_text(encoding="utf-8", errors="replace")[
                        -4000:
                    ]
            except OSError as oe:
                logger.warning("读取 WASI 捕获输出失败: %s", oe)

        ok = exit_code == 0
        err_msg = None if ok else f"进程退出码 {exit_code}"
        if not ok and err_tail.strip():
            err_msg = (err_msg or "") + "\n" + err_tail.strip()[-2000:]
        if not ok and out_tail.strip():
            err_msg = (err_msg or "") + "\nstdout:\n" + out_tail.strip()[-2000:]

        return {
            "success": ok,
            "exit_code": exit_code,
            "error": err_msg,
            "stdout_tail": out_tail,
            "stderr_tail": err_tail,
            "strategy": "wasip1_wasmtime",
            "execution_mode": "wasip1",
        }
    finally:
        if tmpdir is not None:
            tmpdir.cleanup()
