"""
Baseline 初始化器：将 Directus 表单恢复为 exp2 共享初始数据（调用 init_directus_forms）。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

_BASELINE_DIR = Path(__file__).resolve().parent
_EXP2_DIR = _BASELINE_DIR.parent
_REPO_ROOT = _EXP2_DIR.parent
_INIT_SCRIPT = _EXP2_DIR / "init_directus_forms.py"


class InitializerError(RuntimeError):
    pass


def initialize_directus(
    *,
    capture_output: bool = False,
    timeout: Optional[float] = 120.0,
) -> subprocess.CompletedProcess:
    """
    子进程执行 exp2/init_directus_forms.py（与方案文档一致）。
    使用当前环境变量中的 DIRECTUS_*。

    :param capture_output: True 时不向终端打印子进程输出（仍可通过 result.stdout 调试）
    :raises InitializerError: 脚本不存在或非 0 退出
    """
    if not _INIT_SCRIPT.is_file():
        raise InitializerError(f"找不到初始化脚本: {_INIT_SCRIPT}")

    kwargs = {
        "cwd": str(_REPO_ROOT),
        "env": os.environ.copy(),
        "timeout": timeout,
    }
    if capture_output:
        kwargs["capture_output"] = True
        kwargs["text"] = True

    try:
        proc = subprocess.run(
            [sys.executable, str(_INIT_SCRIPT)],
            check=False,
            **kwargs,
        )
    except subprocess.TimeoutExpired as e:
        raise InitializerError("init_directus_forms 执行超时") from e

    if proc.returncode != 0:
        err_tail = ""
        if capture_output and proc.stderr:
            err_tail = proc.stderr[-2000:]
        raise InitializerError(
            f"init_directus_forms 失败 (exit {proc.returncode}). {err_tail}"
        )
    return proc


def initialize_directus_in_process() -> None:
    """
    同进程调用 init 的 run()，避免子进程开销；仍会打印脚本内日志。
    """
    from ._directus import get_init_module

    mod = get_init_module()
    if not hasattr(mod, "run"):
        raise InitializerError("init_directus_forms 无 run()")
    mod.run()
