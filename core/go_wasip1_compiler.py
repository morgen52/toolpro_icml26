"""
Go → WASM（WASI）：在临时目录写入源码并调用 go 工具链。

GOOS=wasip1 GOARCH=wasm（Go 1.21+），产出独立 WASI 组件。
与 ToolPro 第一层标记校验解耦；由调用方先做读写标记检查。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict

_PACKAGE_RE = re.compile(r"^\s*package\s+(\S+)\s*$", re.MULTILINE)

_GO_MOD_STAGING = """module toolpro_go_staging

go 1.21
"""


def prepare_main_go(user_code: str) -> str:
    """补全 package main；若源码已含 package 行则原样返回（加换行）。"""
    code = user_code.strip()
    if not code:
        raise ValueError("Go 源码为空")
    if _PACKAGE_RE.search(code):
        return code + "\n"
    return "package main\n\n" + code + "\n"


def compile_go_to_wasip1_wasm(source_code: str) -> Dict[str, Any]:
    """
    返回与 compile_rust_to_wasm 相近的字典：
    success, wasm_bytes|None, error, cached=False, template_hit=False, backend
    """
    go = shutil.which("go")
    if not go:
        return {
            "success": False,
            "error": "未找到 go 可执行文件（请安装 Go 1.21+ 并加入 PATH）",
            "wasm_bytes": None,
            "cached": False,
            "template_hit": False,
            "backend": "go_wasip1",
        }

    try:
        main_go = prepare_main_go(source_code)
    except ValueError as e:
        return {
            "success": False,
            "error": str(e),
            "wasm_bytes": None,
            "cached": False,
            "template_hit": False,
            "backend": "go_wasip1",
        }

    env_host = os.environ.copy()
    env_wasip1 = os.environ.copy()
    env_wasip1["GOOS"] = "wasip1"
    env_wasip1["GOARCH"] = "wasm"
    env_wasip1["CGO_ENABLED"] = "0"

    try:
        with tempfile.TemporaryDirectory(prefix="toolpro_go_") as tmp:
            root = Path(tmp)
            (root / "main.go").write_text(main_go, encoding="utf-8")
            (root / "go.mod").write_text(_GO_MOD_STAGING, encoding="utf-8")

            pr = subprocess.run(
                [go, "mod", "tidy"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=300,
                env=env_host,
            )
            if pr.returncode != 0:
                err = (pr.stderr or "") + (pr.stdout or "")
                return {
                    "success": False,
                    "error": f"go mod tidy 失败:\n{err[-8000:]}",
                    "wasm_bytes": None,
                    "cached": False,
                    "template_hit": False,
                    "backend": "go_wasip1",
                }

            out_wasm = root / "toolpro_out.wasm"
            pr = subprocess.run(
                [go, "build", "-o", str(out_wasm), "."],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=300,
                env=env_wasip1,
            )
            if pr.returncode != 0:
                err = (pr.stderr or "") + (pr.stdout or "")
                return {
                    "success": False,
                    "error": f"go build wasip1/wasm 失败:\n{err[-8000:]}",
                    "wasm_bytes": None,
                    "cached": False,
                    "template_hit": False,
                    "backend": "go_wasip1",
                }

            if not out_wasm.is_file():
                return {
                    "success": False,
                    "error": "go build 未生成 wasm 文件",
                    "wasm_bytes": None,
                    "cached": False,
                    "template_hit": False,
                    "backend": "go_wasip1",
                }

            data = out_wasm.read_bytes()
            return {
                "success": True,
                "wasm_bytes": data,
                "error": None,
                "cached": False,
                "template_hit": False,
                "backend": "go_wasip1",
            }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": "Go 编译超时",
            "wasm_bytes": None,
            "cached": False,
            "template_hit": False,
            "backend": "go_wasip1",
        }
    except Exception as e:
        return {
            "success": False,
            "error": f"Go WASI 编译异常: {e}",
            "wasm_bytes": None,
            "cached": False,
            "template_hit": False,
            "backend": "go_wasip1",
        }
